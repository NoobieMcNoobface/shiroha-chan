"""The pages for putting a new game into Steam: exe, title, check, and restarting Steam."""

from dataclasses import replace
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from . import artpages, backend, chooser, vndb, widgets, window
from .linking import LinkError
from .settings import BusyError
from .text import say, sentences
from .widgets import text_line


DOWNLOAD = "https://github.com/xupefei/Locale-Emulator/releases"
GONE = object()  # Steam was closed in Game Mode


def sorting():
    return say("add_game.steam_sorts_your_library_by_this_but")


def sort_line(text):
    return text_line(text, say("common.sort_name"))


def locale_hint(windows, exe):
    """Say who needs a Japanese locale. exe: of the game"""
    if not windows:
        return say("add_game.many_japanese_games_need_it_english")
    return sentences(say("add_game.with_yes_it_starts_through_locale_emulator"),
                     "" if (Path(exe).parent.name + Path(exe).name).isascii()
                     else say("add_game.this_one_has_other_names"))


def older_hint():
    return say("add_game.a_few_games_only_work_with_this")


def older_row(older, switch):
    """For the Deck only"""
    return widgets.Switch(say("add_game.older_graphics_mode"), older, switch, older_hint())


def locale_row(japanese, switch, windows, exe):
    return widgets.Switch(say("common.japanese_locale"), japanese, switch, locale_hint(windows, exe))


def find_locale_emulator(main, then, back):
    """Call then(path of LEProc.exe). If the app can't find it, the user is asked first."""
    def browse():
        chosen = chooser.file(
            main, say("add_game.choose_leproc_exe"), "", say("add_game.locale_emulator_leproc_exe"))
        if chosen:
            then(str(Path(chosen)))

    def arrived(program):
        if program:
            then(program)
            return
        main.show_page(say("add_game.where_is_locale_emulator"), [window.card(
            window.label(say("add_game.the_app_did_not_find_it"), "heading"),
            window.label(say("add_game.choose_leproc_exe_in_the_folder_of"), "quiet"),
            buttons=[window.button(say("common.browse"), browse, "main"),
                     window.button(say("add_game.open_its_download_page"), lambda: main.open_page(DOWNLOAD), "", "ext")])], back)

    main.work(main.backend.locale_emulator, arrived)


class AddGame:
    @property
    def heading(self):
        return say("common.put_a_new_game_into_steam")

    @property
    def hint(self):
        return say("add_game.you_can_still_change_it_on_the")

    def __init__(self, main, name=""):
        """name: of a game that is on the list, but not in Steam on this device."""
        self.main, self.backend, self.name = main, main.backend, name
        self.start = self.game = self.novel = self.art = None
        self.leave = main.show_games  # where the first page goes back to

    # ------------------------------------------------------------ the new game

    def steps(self, now):
        """Where the user is, for the top of a page."""
        return [widgets.StepBar([
            say("common.exe"), say("add_game.title"), say("common.japanese_locale"), say("edit_game.pictures"),
            say("add_game.summary")], now)]

    def exe_card(self, *more):
        return window.card(window.label(say("add_game.the_exe"), "heading"),
                           widgets.state_line("file", window.short(self.start.exe)), *more)

    def choose_exe(self):
        exe = chooser.file(
            self.main, say("add_game.choose_the_exe_of_the_game"), "", say("add_game.programs_exe_exe_exe"))
        if exe:
            self.main.work(lambda: self.backend.start_adding(exe), self.chosen)

    def chosen(self, start):
        self.start = start
        if len(start.accounts) == 1:
            self.use_account(start.accounts[0][0])
            return
        self.main.show_page(say("add_game.which_steam_account"), self.steps(0) + [
            window.label(say("add_game.several_accounts_were_used_on_this_device"), "quiet"),
            *[window.row(say("add_game.account", count=number),
                         say("add_game.added_by_hand", games=window.count(games, "games"))
                         if games is not None else say("add_game.its_list_is_damaged"),
                         lambda number=number: self.use_account(number), "choice")
              for number, games in start.accounts]], self.main.show_games)

    def use_account(self, account):
        self.game = backend.NewGame(self.start.exe, self.name, account)
        if self.backend.changes.windows:
            self.ask_for_title()
        else:  # there it has to run in the prefix of the game, so Steam has to start it
            self.ask_about_installer()

    def ask_about_installer(self):
        def answer(installer):
            self.game = replace(self.game, installer=installer)
            self.ask_for_title()

        rows = [widgets.big_choice("games", say("add_game.the_game_itself"), "", lambda: answer(False)),
                widgets.big_choice("down", say("add_game.its_installer"),
                                   say("add_game.with_an_installer_you_start_it_from"), lambda: answer(True))]
        rows = rows[::-1] if self.start.installer else rows
        self.main.show_page(say("add_game.is_this_the_game_or_its_installer"), [
            *self.steps(0), self.exe_card(), *rows], self.main.show_games)
        rows[0].setFocus()  # else the focus goes to a button at the side

    def ask_for_title(self):
        if self.name:  # the other device has settled the title already
            self.use_title(self.name, vndb.looks_japanese(self.name))
        else:
            self.show_search(self.start.words)

    def show_search(self, words, results=None, problem=""):
        line = text_line(words, say("add_game.title"))

        def search():
            wanted = line.text()
            if wanted.strip():
                self.main.work(lambda: self.find(wanted), lambda found: self.show_search(wanted, *found))

        def as_it_is():
            if line.text().strip():
                self.novel = None
                self.use_title(line.text().strip(), vndb.looks_japanese(line.text()))

        line.returnPressed.connect(search)
        parts = self.steps(1) + [self.exe_card(
            *([widgets.state_line("warn", self.start.remark, "wait")] if self.start.remark else []))]
        parts.append(window.card(
            window.label(say("add_game.what_is_the_game_called"), "heading"), line,
            window.label(say("add_game.searching_sends_only_this_text_to_vndb"), "quiet"),
            buttons=[window.button(say("add_game.search_vndb"), search, "main", "search"),
                     window.button(say("add_game.use_it_as_it_is"), as_it_is)]))
        if problem:
            parts.append(widgets.notice("error", problem))
        elif results is not None and not results:
            parts.append(window.card(window.label(say("add_game.vndb_found_nothing"), "heading"), window.label(
                say("add_game.try_a_shorter_title_or_the_japanese"), "quiet")))
        parts += [window.row(novel.title, novel.year, lambda novel=novel: self.show_titles(
            novel, words, results), "choice") for novel in results or []]
        self.main.show_page(self.heading, parts, self.leave)
        line.setFocus()

    def find(self, words):
        """Return (what VNDB found, what went wrong)."""
        try:
            return self.backend.find_titles(words), ""
        except LinkError as error:
            return None, str(error)

    def show_titles(self, novel, words, results):
        self.novel = novel
        choices = [window.row(title.text, title.shown, lambda title=title: self.use_title(
            title.text, title.japanese), "choice") for title in novel.titles]
        self.main.show_page(say("add_game.which_title_should_steam_show"), [*self.steps(1), *choices,
            window.card(window.label(self.hint, "quiet"), *self.main.about_pages(), buttons=[
                window.button(say("add_game.open_its_vndb_page"), lambda: self.main.open_page(novel.page), "", "ext")])], lambda: self.show_search(words, results))
        choices[0].setFocus()  # else the focus goes to a button at the side

    def use_title(self, name, japanese):
        # On the PC most Japanese games run without it, so there the user chooses it.
        windows = self.backend.changes.windows
        self.game = replace(self.game, name=name, japanese=japanese and not windows,
                            sort_as=self.novel.sort_name(name) if self.novel else "")
        self.show_details()

    def show_details(self):
        """Its name and its sort name, which can still be changed."""
        line = text_line(self.game.name, say("add_game.name_in_steam"))
        sort = sort_line(self.game.sort_as)

        def go_on():
            self.game = replace(self.game, name=line.text(), sort_as=sort.text())
            self.check_name()

        line.returnPressed.connect(go_on)
        self.main.show_page(say("common.put_a_new_game_into_steam"), [
            *self.steps(1), window.card(window.label(say("add_game.name_in_steam"), "heading"), line),
            window.card(window.label(say("common.sort_name"), "heading"), sort, window.label(sorting(), "quiet")),
            window.card(buttons=[window.button(say("common.continue"), go_on, "main"),
                                 window.button(say("common.cancel"), self.main.show_games)])],
            self.main.show_games if self.name else lambda: self.show_search(self.game.name))
        line.setFocus()

    def check_name(self):
        """Find problems before the user goes on."""
        def make():
            return self.backend.new_game(self.game)

        self.main.work(make, lambda change: self.main.show_change(
            change, make, self.show_details) if change.problems else self.show_locale())

    def show_locale(self):
        """Ask how it starts: with a Japanese locale, and on the Deck also with the older graphics mode."""
        windows = self.backend.changes.windows

        def choose(japanese, program=""):
            self.game = replace(self.game, japanese=japanese, leproc=program)
            self.show_locale()

        def yes():
            if windows and not self.game.japanese:
                find_locale_emulator(self.main, lambda program: choose(True, program), self.show_locale)
            else:
                choose(True, self.game.leproc)

        def older():
            self.game = replace(self.game, older=not self.game.older)
            self.show_locale()

        japanese = self.game.japanese
        found = widgets.answers((say("common.no"), "", not japanese, lambda: choose(False)),
                                (say("common.yes"), "", japanese, yes))
        why = [say("add_game.some_games_need_a_japanese_system")] + [say("add_game.what_locale_emulator_is")] * windows
        self.main.show_page(say("common.put_a_new_game_into_steam"), [
            *self.steps(2), window.label(say("common.should_it_start_with_a_japanese_locale"), "question"), found,
            widgets.picture_card(
                widgets.tile(self.main.own_sign()), window.label(say("add_game.why_some_games_need_this"), "heading"),
                window.label(sentences(*why)), window.label(locale_hint(windows, self.game.exe), "quiet")),
            *([] if windows else [window.card(older_row(self.game.older, older), margins=(14, 10, 22, 10))]),
            window.card(buttons=[window.button(say("common.continue"), self.ask_about_saves, "main"),
                                 window.button(say("common.cancel"), self.main.show_games)])], self.show_details)
        found.layout().itemAt(int(japanese)).widget().setFocus()

    def ask_about_saves(self):
        def answer(sync):
            self.game = replace(self.game, sync=sync)
            self.show_art()

        yes = widgets.big_choice("check", say("common.yes"), say("add_game.with_yes_the_game_goes_on_your"),
                                 lambda: answer(True))
        no = widgets.big_choice("x", say("common.no"), sentences(
            say("add_game.with_no_it_is_only_added_to"), say("add_game.this_answer_is_only_for_this_device")
            if self.name else say("add_game.you_can_still_add_it_to_your")), lambda: answer(False))
        self.main.show_page(say("common.put_a_new_game_into_steam"), [
            *self.steps(2), window.label(say("add_game.sync_this_games_saves"), "question"), yes, no,
            window.label(say("add_game.next_the_app_looks_for_pictures_on"), "quiet")], self.show_locale)
        yes.setFocus()  # else the focus goes to a button at the side

    def show_art(self):
        known = self.game.name, self.novel
        if self.art is None or (self.art.name, self.art.novel) != known:
            self.art = artpages.ArtPages(self.main, *known, self.ask_about_saves, self.check,
                                         Path(self.game.exe).parent, top=lambda: self.steps(3))
        self.art.start()

    def check(self, art):
        """Show everything once more. Going back keeps what was chosen."""
        game = replace(self.game, art=art)

        def make():
            return self.backend.new_game(game)

        self.main.work(make, lambda change: self.main.show_change(
            change, make, self.show_details if change.problems else self.show_art, self.steps(4)))

    # ------------------------------------------------------------ Steam's list

    def notes(self):
        """What the page with all games says about this: [(text, function that shows more)], the most important first."""
        work = self.main.overview.steam
        texts = [say("add_game.a_change_to_steam_was_interrupted") if work.stuck else "",
                 say("add_game.steam_is_being_restarted") if work.working and not work.stuck else "",
                 say("window.games_wait_there_is_no_hurry", count=len(work.waiting)) if work.waiting else "",
                 work.message,
                 say("add_game.games_start_with_an_installer", count=len(work.installers)) if work.installers else ""]
        return [(text, self.show_steam) for text in texts if text]

    def show_steam(self):
        work, main = self.main.overview.steam, self.main
        if work.working:
            main.show_page(say("common.steam"), [widgets.picture_card(
                widgets.tile("wait"), window.label(say("add_game.steam_is_being_restarted_2"), "heading"),
                window.label(say("add_game.this_can_take_a_minute_or_two"), "quiet"))],
                main.show_games)
            self.wait(main.page)
            return
        if work.stuck:
            main.show_page(say("common.steam"), [widgets.picture_card(
                widgets.tile("warn"), window.label(say("add_game.a_change_to_steam_was_interrupted_2"), "heading"),
                window.label(say("add_game.the_app_can_finish_it_now_steam"), "quiet"),
                buttons=[self.changing(say("common.finish_it"), lambda: main.carry_out(
                    self.backend.finish_steam()), "main")])], main.show_games)
            return
        parts = []
        if work.message:
            parts.append(widgets.picture_card(
                widgets.tile("steam"), window.label(say("add_game.the_last_change"), "heading"),
                window.label(work.message), buttons=[self.changing(say("common.ok"), self.seen)]))
        if work.waiting:
            lines = []
            for _, name, held, changes in work.waiting:
                text = say("add_game.remove", game=name) if changes == "remove" else name
                lines.append(widgets.state_line("wait", say("add_game.did_not_work_last_time", game=text)
                                                if held else text, "wait"))
            parts.append(widgets.picture_card(
                widgets.tile("steam"), window.label(say("add_game.waiting_for_a_restart_of_steam"), "heading"), *lines,
                window.label(say("add_game.restart_now_closes_steam_changes_its_list"), "quiet"),
                *([widgets.state_line("moon", say("add_game.in_game_mode_the_screen_goes_dark"))]
                  if self.backend.game_mode() else []),
                buttons=[self.changing(say("common.restart_now"), self.restart, "main"),
                         window.button(say("common.later"), main.show_games),
                         window.button(say("add_game.add_another_game"), AddGame(main).choose_exe)]))
            parts += [window.row(name, say("common.keep_it_in_steam") if changes == "remove" else
                                 say("common.dont_change_it") if changes else say("common.dont_add_it"),
                                 lambda number=number: main.propose(
                                     lambda: self.backend.drop_new_game(number)))
                      for number, name, _, changes in work.waiting]
        parts += [self.installer_card(*installer) for installer in work.installers]
        parts.append(window.card(buttons=[
            window.button(say("add_game.restore_an_older_list"), self.show_backups, "", "history")]))
        main.show_page(say("common.steam"), parts, main.show_games)

    # ------------------------------------------------------------ after an installer

    def installer_card(self, app_id, name, closed):
        choose = window.button(say("add_game.choose_its_exe"), lambda: self.show_programs(app_id), "main")
        cover = self.main.thumb(name)
        if not closed:
            return widgets.picture_card(cover, window.label(name, "heading"), window.label(
                say("add_game.it_starts_with_its_installer_start_it"), "quiet"), buttons=[choose])
        return widgets.picture_card(
            cover, window.label(name, "heading"),
            window.label(say("common.its_installer_was_closed_which_exe_starts"), "quiet"),
            buttons=[choose, self.changing(say("add_game.not_installed_yet"), lambda: self.main.carry_out(
                self.backend.not_installed_yet(app_id)))])

    def show_programs(self, app_id):
        """Let the user choose the exe of a game that was installed."""
        main = self.main

        def arrived(found):
            text = say("add_game.these_programs_were_found_where_the") if found.programs else \
                say("add_game.the_app_found_no_installed_program_start")
            self.show_found(
                found, text, lambda exe: main.propose(lambda: self.backend.choose_exe(app_id, exe)),
                lambda: main.reload(self.show_steam), [window.button(
                    say("add_game.keep_the_installer"), lambda: main.propose(
                        lambda: self.backend.keep_installer(app_id)))])

        main.work(lambda: self.backend.installed(app_id), arrived)

    def show_found(self, found, text, use, back, buttons=()):
        """Show programs to choose from. use: gets the exe"""
        def browse():
            exe = chooser.file(self.main, say("add_game.choose_the_exe_of_the_game"), found.folder,
                               say("add_game.programs_exe_exe_exe"))
            if exe:
                use(exe)

        rows = [window.row(Path(exe).name, place, lambda exe=exe: use(exe), "choice")
                for exe, place in found.programs]
        self.main.show_page(say("add_game.which_exe_starts", game=found.name), [
            window.label(text, "quiet"), *rows,
            window.card(window.label(say("add_game.is_the_right_one_not_here"), "heading"), buttons=[
                window.button(say("common.browse"), browse), *buttons])], back)
        if rows:
            rows[0].setFocus()  # else the focus goes to a button at the side

    # ------------------------------------------------------------ restarting Steam

    def changing(self, text, action, name=""):
        return self.main.guard(window.button(text, action, name))

    def seen(self):
        self.main.work(lambda: self.backend.do(self.backend.steam_message_seen()),
                       lambda text: self.main.reload(self.main.show_games))

    def restart(self):
        self.main.carry_out(self.backend.restart_steam())

    def wait(self, page):
        """Look every second if Steam is back, unless the user went elsewhere."""
        main = self.main

        def look_at_it():
            try:
                client = self.backend.changes.client
                if client.game_mode() and not client.is_open():
                    return GONE
                return self.backend.steam_work()
            except (LinkError, BusyError, OSError):
                return None  # it is just being written

        def arrived(work):
            if work is GONE:
                main.close()  # Steam does not know this window any more. The helper goes on
                return
            if main.page is not page:
                return
            if work is None or work.working:
                self.wait(page)
            else:
                main.reload(self.show_steam)

        def look():
            if main.page is not page or not main.isVisible():
                return
            if main.tasks:
                self.wait(page)
            else:
                main.work(look_at_it, arrived, quiet=True)

        QtCore.QTimer.singleShot(window.NEWS, main, look)

    def show_backups(self):
        def arrived(options):
            parts = [widgets.rows_card([widgets.version_row(
                option.title, option.text, window.button(say("common.restore_this"), lambda option=option: (
                    self.main.propose(lambda: self.backend.restart_steam(option.key))))) for option in options])] \
                if options else []
            self.main.show_page(say("add_game.older_lists_of_games_in_steam"), parts or [window.card(
                window.label(say("add_game.there_is_no_older_list_yet"), "heading"), window.label(
                    say("add_game.the_app_keeps_one_before_every_change"), "quiet"))], self.show_steam)

        self.main.work(self.backend.steam_backups, arrived)
