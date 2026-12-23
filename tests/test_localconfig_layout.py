"""Tests for tools/localconfig_layout.py, with made-up files only."""

import contextlib
import io
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "tools"))

import localconfig_layout as layout  # noqa: E402

TOKEN = "eyMadeUpHeader000." + "MadeUpBody" * 4 + "." + "MadeUpEnd" * 4
# Everything in here that starts with "private" or is a long number must never be printed.
MADE_UP = r'''"UserLocalConfigStore"
{
	"friends"
	{
		"76500000000000001"
		{
			"name"		"privateFriend"
			"avatar"		"privateavatar"
		}
		"PersonaName"		"privateMe {not a section}"
	}
	"Software"
	{
		"Valve"
		{
			"Steam"
			{
				"apps"
				{
					"1234567"
					{
						"LastPlayed"		"1700000000"
						"LaunchOptions"		"\"D:\\privateFolder\\game.exe\" %command%"
					}
					"7654321"
					{
						"LaunchOptions"		""
					}
					"-1111111"
					{
						"OverlayAppEnable"		"1"
						"privateSetting"		"privateValue"
					}
				}
			}
		}
	}
	"SharedAuth"
	{
		"AuthData"		"privateauthdata"
	}
	"privateLoginName"		"privatesecret"
	"WebStorage"
	{
		"privatePage"		"%TOKEN%"
		"privateJson"		"{\"a\":\"privatejson\"}"
	}
}
'''.replace("%TOKEN%", TOKEN)


def run(*arguments):
    out, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
        code = layout.main(list(arguments))
    return code, out.getvalue() + errors.getvalue()


class Layout(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "localconfig.vdf"

    def show(self, content):
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        self.file.write_bytes(data)
        code, text = run(str(self.file))
        self.assertEqual(self.file.read_bytes(), data)
        self.assertEqual([p.name for p in self.file.parent.iterdir()], [self.file.name])
        return code, text

    def assert_nothing_private(self, text):
        self.assertNotIn("private", text.lower())
        self.assertNotIn("MadeUp", text)
        self.assertNotIn("%command%", text)
        self.assertIsNone(re.search(r"\d{6,}", text), "a long number was printed")

    def test_shows_the_layout_and_nothing_private(self):
        code, text = self.show(MADE_UP)
        self.assertEqual(code, 0)
        self.assert_nothing_private(text)
        apps = "UserLocalConfigStore > Software > Valve > Steam > apps"
        self.assertIn(apps + " > <number>: 3", text)
        self.assertIn(apps + " > <number> > LaunchOptions: 2", text)
        self.assertIn(apps + " > <number> > <other>: 1", text)
        self.assertIn("UserLocalConfigStore > friends > <number> > name: 1", text)
        self.assertIn("  all: 2\n  filled in: 1\n  with a quote mark: 1", text)

    def test_counts_what_looks_like_a_login(self):
        _, text = self.show(MADE_UP)
        names, values = text.split("NAMES THAT LOOK LIKE")[1].split("VALUES THAT LOOK LIKE")
        self.assertIn("UserLocalConfigStore: 1 (section)", names)
        self.assertIn("UserLocalConfigStore: 1 (setting, filled in)", names)
        self.assertIn("UserLocalConfigStore > SharedAuth: 1 (setting, filled in)", names)
        self.assertIn("UserLocalConfigStore > WebStorage: 1", values)

    def test_only_names_from_the_list_are_ever_printed(self):
        _, text = self.show(MADE_UP)
        for line in text.split("SECTIONS")[1].splitlines()[1:]:
            if " > " in line:
                for name in re.sub(r": \d+( \(.*\))?$", "", line).strip().split(" > "):
                    self.assertTrue(name in ("<number>", "<other>") or name.lower() in layout.KNOWN)

    def test_line_ends_marker_and_long_lines(self):
        content = MADE_UP.replace("\n", "\r\n").replace("privatejson", "privatejson" * 200000)
        code, text = self.show(b"\xef\xbb\xbf" + content.encode())
        self.assertEqual(code, 0)
        self.assertIn("line ends: Windows", text)
        self.assertIn("(BOM): yes", text)
        self.assertIn("longest line: about 2200 thousand", text)
        self.assert_nothing_private(text.replace("2200 thousand", ""))

    def test_long_values_are_quick(self):
        for value in ("a" * 2000000, "a." * 1000000, ("a" * 30 + ".") * 60000, '\\"' * 1000000):
            with self.subTest(value[:4]):
                started = time.monotonic()
                code, _ = self.show('"UserLocalConfigStore" { "name" "%s" }' % value)
                self.assertEqual(code, 0)
                self.assertLess(time.monotonic() - started, 10)

    def test_damaged_files_show_nothing_from_the_file(self):
        damaged = {
            "cut off": MADE_UP[:len(MADE_UP) // 2], "inside a word": MADE_UP[:300],
            "too many ends": MADE_UP + "}", "no name": '{ "private" "private" }',
            "one quote": MADE_UP + '"private', "not text": b'"private\xff\xfe" "private"',
        }
        for what, content in damaged.items():
            with self.subTest(what):
                code, text = self.show(content)
                self.assertEqual(code, 1)
                self.assertTrue(text.startswith("Stopped: "), text)
                self.assert_nothing_private(text)

    def test_missing_file_does_not_show_its_path(self):
        code, text = run(str(self.file.with_name("private.vdf")))
        self.assertEqual(code, 1)
        self.assert_nothing_private(text)

    def test_uses_nothing_that_could_send_or_write(self):
        source = Path(layout.__file__).read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^(?:import|from) (\w+)", source, re.M), ["re", "sys", "collections"])
        self.assertEqual(re.findall(r"\bopen\(.*", source), ['open(arguments[0], "rb") as file:'])


if __name__ == "__main__":
    unittest.main()
