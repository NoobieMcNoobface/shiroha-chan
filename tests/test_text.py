"""Tests for the texts: the strings file fits the code, and another language falls back to English."""

import ast
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import always_on, builds, linking, startup, text  # noqa: E402

CODE = {path.name: ast.parse(path.read_text(encoding="utf-8")) for path in (
    *(PROJECT / "shiroha").glob("*.py"), PROJECT / "tools/build_setup.py", PROJECT / "tools/build_deck.py")}
NAMES = {"SteamGridDB"}  # the same in every language
SHOWS = {"label", "button", "row", "LinkError", "SyncthingError", "BusyError", "showMessage", "setToolTip"}


def name_of(call):
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def calls(names):
    for module, tree in CODE.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and name_of(node) in names:
                yield "%s:%d" % (module, node.lineno), node


class StringsFileTest(unittest.TestCase):
    def setUp(self):
        self.english = text.entries(text.ENGLISH)

    def test_every_entry_is_complete(self):
        for key, entry in self.english.items():
            with self.subTest(key):
                self.assertIn(set(text.forms(entry)), ({"text"}, {"one", "other"}))
                self.assertLessEqual(text.holes(entry.get("one", "")), text.holes(entry.get("other", "")))
                self.assertTrue(entry["note"])
                self.assertIn(entry["voice"], ("plain", "shiroha"))
                self.assertLessEqual(set(entry), {"text", "one", "other", "note", "voice"})

    def test_other_languages_fit_the_english_file(self):
        files = [path.stem for path in (PROJECT / "shiroha/strings").glob("*.toml") if path.stem != text.ENGLISH]
        self.assertIn("ja", files)
        for language in files:
            made = text.entries(language)
            self.assertTrue(made, language)
            for key, entry in made.items():
                with self.subTest(key, language=language):
                    self.assertIn(key, self.english)
                    self.assertIsNotNone(text._found(key, language))  # else people see the English text
                    for form in ("text", "one", "other"):  # no brace is left over
                        self.assertNotRegex(text._HOLE.sub("", entry.get(form, "")), "[{}]")

    def test_the_code_and_the_file_fit_together(self):
        used, starts = set(), set()
        script = {"and"} | set(text.area("always_on_device"))
        for where, call in calls({"say"}):
            key = call.args[0]
            if where.startswith("always_on_script"):
                self.assertIn(key.value, script, where)
                key = ast.Constant("always_on_device." + key.value)
            if isinstance(key, ast.Name):  # in text.py
                continue
            if isinstance(key, ast.BinOp):  # such as say("places." + place)
                starts.add(key.left.value)
                continue
            self.assertIsInstance(key, ast.Constant, where)
            used.add(key.value)
            if key.value == "always_on_device.and" or any(value.arg is None for value in call.keywords):
                continue
            with self.subTest(where):
                self.assertIn(key.value, self.english)
                texts = text.forms(self.english[key.value])
                given = {value.arg for value in call.keywords}
                holes = text.holes(texts.get("text") or texts["other"])
                self.assertEqual(holes - given, set())
                self.assertLessEqual(given - holes, {"count"})
                self.assertTrue("text" in texts or "count" in given)
        for where, call in calls({"count"}):
            if len(call.args) == 2 and isinstance(call.args[1], ast.Constant):
                self.assertIn("units." + call.args[1].value, self.english, where)
        unused = [key for key in self.english if key not in used and not key.startswith(tuple(starts))]
        self.assertEqual(unused, [])

    def test_no_text_is_made_before_the_language_is_known(self):
        for module, tree in CODE.items():
            waiting = list(tree.body)
            while waiting:
                node = waiting.pop()
                if isinstance(node, ast.Call):
                    self.assertNotEqual(name_of(node), "say", "%s:%d" % (module, node.lineno))
                if isinstance(node, (ast.FunctionDef, ast.Lambda)):  # only its defaults are worked out right away
                    waiting += [*node.args.defaults, *filter(None, node.args.kw_defaults)]
                else:
                    waiting += ast.iter_child_nodes(node)

    def test_no_text_is_left_in_the_code(self):
        for where, call in calls(SHOWS):
            first = call.args[0] if call.args else None
            while isinstance(first, ast.BinOp):
                first = first.left
            if isinstance(first, ast.Constant) and isinstance(first.value, str) \
                    and first.value not in NAMES:
                bare = first.value.replace("%s", "").replace("%d", "")
                self.assertFalse(any(letter.isalpha() for letter in bare), where)


class LanguageTest(unittest.TestCase):
    def use(self, content):
        """Show a made-up Japanese file."""
        real = text.pkgutil.get_data
        patch = mock.patch.object(text.pkgutil, "get_data", side_effect=lambda package, name: content.encode()
                                  if name == "strings/ja.toml" else real(package, name))
        patch.start()
        text.entries.cache_clear()
        text.use("ja")
        self.addCleanup(text.entries.cache_clear)
        self.addCleanup(patch.stop)
        self.addCleanup(text.use, text.ENGLISH)

    def test_what_is_there_is_used_and_the_rest_is_english(self):
        self.use('[common]\ncancel = { text = "キャンセル" }\n[units]\nfiles = { other = "{count}個のファイル" }\n')
        self.assertEqual(text.say("common.cancel"), "キャンセル")
        self.assertEqual(text.say("common.browse"), "Browse")
        self.assertEqual([text.count(number, "files") for number in (0, 1, 2)],
                         ["0個のファイル", "1個のファイル", "2個のファイル"])  # one form is enough
        self.assertEqual(text.count(1, "games"), "1 game")

    def test_an_entry_that_does_not_fit_is_english(self):
        self.use('[units]\nfiles = { other = "{number}個" }\ngames = "ゲーム"\n[joins]\nfull_stop = { text = "。" }\n'
                 '[common]\ncancel = { text = "" }\n')
        self.assertEqual(text.count(2, "files"), "2 files")
        self.assertEqual(text.count(2, "games"), "2 games")
        self.assertEqual(text.say("joins.full_stop", text="Yes"), "Yes.")
        self.assertEqual(text.say("common.cancel"), "Cancel")

    def test_sentences_in_japanese_have_no_space_between_them(self):
        self.use('[joins]\nsentence = { text = "" }\n')
        self.assertEqual(text.sentences("保存しました。", "", None, "終わりです。"), "保存しました。終わりです。")
        self.use('[joins]\ncomma = { text = "、" }\n')  # not there at all, so as in English
        self.assertEqual(text.sentences("One.", "Two."), "One. Two.")

    def test_words_for_other_programs_stay_the_same(self):
        self.use('[linking]\ngame = { text = "ゲーム" }\n[pictures]\nbearer = { text = "持参人" }\n')
        self.assertEqual(linking.folder_name("con"), "Game con")
        for key in ("linking.game", "pictures.bearer"):
            self.assertNotIn(key, text.entries(text.ENGLISH))

    def test_help_in_japanese_can_go_into_a_file(self):
        told = subprocess.run([sys.executable, "-B", "-m", "shiroha", "--help"], cwd=PROJECT, capture_output=True,
                              env=dict(os.environ, SHIROHA_LANGUAGE="ja", PYTHONIOENCODING="cp1252", PYTHONUTF8="0"))
        self.assertEqual(told.returncode, 0, told.stderr)

    def test_no_file_or_a_broken_one(self):
        for language in ("fr", "../en", ""):
            text.use(language)
            self.addCleanup(text.use, text.ENGLISH)
            self.assertEqual(text.say("common.cancel"), "Cancel")
        self.use("[common\n")
        self.assertEqual(text.say("common.cancel"), "Cancel")

    def test_values_stay_as_they_are(self):
        self.assertEqual(text.say("joins.full_stop", text="{text} 100% {other}"), "{text} 100% {other}.")
        self.assertEqual(text.count(1, "files"), "1 file")
        self.assertEqual(text.listing(["a", "b", "c"]), "a, b and c")

    def test_command_for_an_always_on_device(self):
        self.use('[always_on_device]\npreview = { text = "プレビュー" }\n')
        self.assertEqual(always_on.texts()["preview"], "プレビュー")
        self.assertEqual(always_on.texts()["help_in"], "where the folders go")
        self.assertTrue(always_on.command([("A", "PC")], "vnsaves").isascii())


class PackedTest(unittest.TestCase):
    def test_the_setup_program_gets_its_texts(self):
        sys.path.insert(0, str(PROJECT / "tools"))
        self.addCleanup(sys.path.remove, str(PROJECT / "tools"))
        import build_setup
        given = [word[2:].split("=", 1) for word in build_setup.texts()]
        script = (PROJECT / "tools/setup.iss").read_text("utf-8")
        self.assertEqual({name for name, _ in given}, set(re.findall(r"\{#(Text\w+)\}", script)))
        for name, said in given:
            self.assertFalse(set(said) & set('"{}\n'), name)

    def test_the_packed_app_brings_its_texts(self):
        files = startup.modules()
        self.assertEqual(tomllib.loads(files["shiroha/strings/en.toml"].decode())["common"]["cancel"]["text"], "Cancel")
        self.assertIn("shiroha/strings/ja.toml", files)
        with tempfile.TemporaryDirectory() as folder:
            packed = startup.pack(Path(folder) / "shiroha.pyz", files)
            self.assertEqual(builds.read(packed, startup.build_id(files)), files)  # another device takes it
            told = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1])\n"
                                   "from shiroha import text; print(text.__file__, text.say('common.cancel'))", packed],
                                  capture_output=True, text=True, cwd=folder, check=True).stdout
        self.assertIn(".pyz", told)
        self.assertTrue(told.strip().endswith(" Cancel"))


if __name__ == "__main__":
    unittest.main()
