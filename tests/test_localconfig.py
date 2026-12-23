"""Tests for changing launch options in made-up contents of a localconfig.vdf."""

import sys
import time
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tools"))

from pretend_steam import localconfig as made_up  # noqa: E402
from shiroha import launch, localconfig  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402

LINE = '"D:\\Games\\new 青\\it\'s.exe" %command%'


class LocalConfigTest(unittest.TestCase):
    def setUp(self):
        self.data = made_up({100: None, 200: '"C:\\a.exe" -x', 300: ""})

    def test_reads_only_the_right_place(self):
        self.assertEqual([localconfig.options(self.data, n) for n in (100, 200, 300)], ["", '"C:\\a.exe" -x', ""])

    def test_change_and_back(self):
        for ending in (b"\n", b"\r\n"):
            data = self.data.replace(b"\n", ending)
            for number, was in ((200, '"C:\\a.exe" -x'), (300, "")):
                new = localconfig.change(data, number, LINE, was)
                self.assertEqual(localconfig.options(new, number), LINE)
                self.assertEqual(localconfig.change(new, number, LINE, was), new)  # again
                self.assertEqual(localconfig.change(new, number, was, LINE), data)
            new = localconfig.change(data, 100, LINE, "")  # it had no such line
            added = [line for line in new.split(ending) if line not in data.split(ending)]
            self.assertEqual(added, [('\t\t\t\t\t\t"LaunchOptions"\t\t"\\"D:\\\\Games\\\\new 青\\\\it\'s.exe\\"'
                                      ' %command%"').encode()])
            self.assertEqual(new.replace(added[0] + ending, b""), data)

    def test_bytes_that_are_not_text_stay(self):
        data = b"\xef\xbb\xbf" + self.data.replace("青".encode(), b"\xff\xfe\xe9")
        new = localconfig.change(data, 200, LINE, '"C:\\a.exe" -x')
        self.assertIn(b"\xff\xfe\xe9", new)
        self.assertEqual(localconfig.change(new, 200, '"C:\\a.exe" -x', LINE), data)

    def test_changed_in_the_meantime(self):
        with self.assertRaisesRegex(LinkError, "changed in Steam in the meantime"):
            localconfig.change(self.data, 200, LINE, "-other")

    def test_odd_files_are_left_alone(self):
        whole = self.data
        game = whole[whole.index(b'\t\t\t\t\t"200"'):whole.index(b'\t\t\t\t\t"300"')]
        for wrong in (b"", b"{", whole[:-3], whole + b"}", whole.replace(game, game * 2),
                      whole.replace(b'"LaunchOptions"\t\t"\\"C:', b'"launchoptions"\t\t"x"\n"LaunchOptions"\t\t"\\"C:'),
                      whole.replace(b'"Software"', b'"Other"'), whole.replace(b'"200"\n', b'"200"\t"x"\n', 1),
                      whole.replace(b'"\\"C:\\\\a.exe\\" -x"', b"bare")):
            with self.subTest(wrong[:40]), self.assertRaises(LinkError) as caught:
                localconfig.change(wrong, 200, LINE, '"C:\\a.exe" -x' if b"bare" not in wrong else "bare")
            self.assertIn("isn’t as the app expects", str(caught.exception))
            for private in ("MADE UP", "SECRET", "200"):
                self.assertNotIn(private, str(caught.exception))
        with self.assertRaisesRegex(LinkError, "no settings for this game yet"):
            localconfig.change(whole, 999, LINE, "")
        with self.assertRaisesRegex(LinkError, "character"):
            localconfig.change(whole, 200, "a\nb", "")

    def test_a_big_file_is_quick(self):
        data = made_up({number: '"C:\\a.exe" -x' for number in range(100, 8000)})
        started = time.perf_counter()
        new = localconfig.change(data, 5000, LINE, '"C:\\a.exe" -x')
        self.assertLess(time.perf_counter() - started, 5)
        self.assertEqual(len(new) - len(data), len(localconfig.change(self.data, 200, LINE, '"C:\\a.exe" -x'))
                         - len(self.data))

    def test_lines_are_like_the_working_examples(self):
        exe = "D:\\Games\\eden Plus Mosaic\\eden_pm_dl.exe"
        self.assertEqual(launch.swapped(exe), '"%s" %%command%%' % exe)
        line = launch.swapped(exe, "C:\\LocaleEmulator\\LEProc.exe")
        self.assertEqual(line, '"C:\\LocaleEmulator\\LEProc.exe" -run "%s" %%command%%' % exe)
        for options in (launch.swapped(exe), line):
            self.assertEqual((launch.resolve("", "", options).exe, launch.resolve("", "", options).how), (exe,
                             "swapped"))
        for wrong in ("game.exe", "D:\\a.bat", 'D:\\a".exe', "D:\\%command%.exe", "D:\\a\n.exe"):
            with self.assertRaises(LinkError):
                launch.swapped(wrong)


if __name__ == "__main__":
    unittest.main()
