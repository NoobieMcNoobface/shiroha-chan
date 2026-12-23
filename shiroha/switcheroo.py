"""The pages for switcheroos: a game from Steam that starts another exe, such as the Japanese version."""

from pathlib import Path

from . import picker, widgets, window
from .addgame import AddGame, find_locale_emulator, locale_row, older_row
from .text import ands, say, sentences
from .widgets import text_line


class Switcheroos(AddGame):
    def show(self):
        self.main.work(self.backend.switcheroos, self.show_list)

    def show_list(self, found):
        parts = [widgets.picture_card(widgets.tile("swap"), window.label(
            say("switcheroo.a_switcheroo_lets_a_game_from_steam")),
            buttons=[window.button(say("switcheroo.set_one_up"), self.pick, "main")])]
        parts += [window.row(made.name, made.program, lambda made=made: self.look_at(made.app_id, made.name))
                  for made in found]
        self.main.show_page(say("common.switcheroos"), parts, self.main.show_games)

    def pick(self):
        """Let the user choose one game from Steam in a pop-up."""
        def arrived(picks):
            self.main.picker = made = picker.Chooser(picks, self.main)
            made.accepted.connect(lambda: self.look_at(made.chosen.app_id, made.chosen.name))
            made.finished.connect(made.deleteLater)
            made.open()

        self.main.work(self.backend.steam_picks, arrived)

    def look_at(self, app_id, name):
        self.number, self.name = app_id, name
        self.main.work(lambda: self.backend.switch(app_id), self.show_switch)

    def show_switch(self, now):
        """now: how the game starts today"""
        self.now, windows = now, self.backend.changes.windows
        choose = window.button(say("switcheroo.choose_the_exe"), self.choose_exe, "main")
        parts = []
        if now.waiting:
            parts.append(widgets.picture_card(
                widgets.tile("wait"), window.label(say("switcheroo.a_change_waits_for_a_restart_of"), "heading"),
                buttons=[window.button(say("common.look_at_it"), self.show_steam, "main")]))
        if now.problem:
            parts.append(widgets.notice("error", now.problem, window.label(
                say("switcheroo.you_can_still_choose_the_exe_the"), "quiet"), buttons=[choose]))
        elif now.ours:
            parts += [
                window.row(say("common.exe"), window.short(Path(now.exe).name), self.choose_exe, "choice"),
                widgets.rows_card([
                    locale_row(now.japanese, lambda: self.show_line(
                        now.exe, not now.japanese, older=now.older), windows, now.exe),
                    self.script_row(now.script, lambda: self.show_line(now.exe, True, script=not now.script))
                    if windows else older_row(now.older, lambda: self.show_line(
                        now.exe, now.japanese, older=not now.older))]),
                window.card(window.label(say("switcheroo.launch_options_in_steam"), "heading"),
                            window.label(now.options or say("common.none"), "command"),
                            *([window.label(say("switcheroo.they_were_changed_in_steam_since_the"), "quiet")]
                              if now.changed else []),
                            buttons=[window.button(say("common.its_saves"), lambda: self.show_saves(
                                self.number, self.name, lambda: self.look_at(self.number, self.name)), "main"),
                                window.button(say("common.remove_the_switcheroo"), lambda: self.main.propose(
                                lambda: self.backend.remove_switch(self.number, self.name)))])]
        elif now.options:
            text = say("switcheroo.it_starts_already_without_the_help_of", program=Path(now.exe).name) if now.exe else \
                say("switcheroo.if_you_set_up_a_switcheroo_it")
            parts.append(window.card(window.label(say("switcheroo.it_already_has_launch_options_in_steam"), "heading"),
                                     window.label(now.options, "command"), window.label(text, "quiet"),
                                     buttons=[window.button(say("switcheroo.replace_them"), self.choose_exe),
                                              window.button(say("switcheroo.leave_them"), self.show, "main")]))
        else:
            parts.append(window.card(window.label(say("switcheroo.it_starts_normally_now"), "heading"), window.label(
                say("switcheroo.choose_the_exe_that_steam_should_start"), "quiet"), buttons=[choose]))
        self.main.show_page(self.name, parts, self.show)

    def show_saves(self, app_id, name, back):
        """Where the version that starts keeps its saves, and how Steam Cloud can sync them."""
        propose = self.main.propose

        def share(folder):
            propose(lambda: self.backend.share_saves(app_id, folder))

        def browse(start):
            folder = self.main.choose_folder(say("common.choose_the_save_folder"), start)
            if folder:
                share(Path(folder))

        def add():
            self.main.work(lambda: self.backend.do(self.backend.add_games([app_id])),
                           lambda text: self.main.reload(lambda: self.main.show_folders(name)))

        def arrived(now):
            label, button = window.label, window.button

            def card(*parts, icon="cloud", buttons=()):
                return widgets.picture_card(widgets.tile(icon), *parts, buttons=buttons)

            if now.target:
                parts = [card(label(say("switcheroo.steam_cloud_syncs_its_saves"), "heading"),
                              *([label(say("switcheroo.you_have_set_this_up_yourself_and"))] if now.by_hand else []),
                              label(say("switcheroo.is_a_link_to", folder=now.source, folder2=now.target), "quiet"),
                              *([widgets.state_line("x", now.problem, "bad")] if now.problem else []),
                              buttons=[] if now.by_hand else [button(say("common.stop_sharing"), lambda: propose(
                                  lambda: self.backend.unshare_saves(app_id)))])]
                if now.skipped:
                    parts.append(card(label(say("switcheroo.steam_has_not_synced_these_files"), "heading"), label(
                        say("switcheroo.files_that_you_just_saved_show_up"), "quiet"),
                        *[label(file) for file in now.skipped[:20]],
                        *([label(say("common.and_more", count=len(now.skipped) - 20))] if len(now.skipped) > 20
                          else [])))
                elif now.checked:
                    parts.append(widgets.state_line("check", say("switcheroo.steam_has_a_record_of_all_files"), "ok"))
            elif now.problem:
                parts = [widgets.notice("error", label(
                    say("switcheroo.the_app_cant_share_its_saves"), "heading"), now.problem)]
            elif not now.cloud:
                make = button(say("switcheroo.look_for_its_saves"), (lambda: self.main.show_folders(name)) if now.listed
                              else add,
                              "main")
                self.main.guard(make) if not now.listed else None
                parts = [card(label(say("switcheroo.steams_version_does_not_use_steam_cloud"), "heading"),
                              label(sentences(
                    say("switcheroo.so_the_app_can_sync_the_saves"),
                    "" if now.listed else say("switcheroo.this_also_puts_the_game_on_your")), "quiet"), buttons=[make])]
            else:
                parts = [card(label(say("switcheroo.which_folder_does_save_into", program=now.exe), "heading"),
                              label(say("switcheroo.steam_cloud_only_syncs_the_save_folder", folder=ands(now.steams),
                                        program=now.exe), "quiet"))]
                parts += [card(label(option.key.name, "heading"), label(option.title, "quiet"),
                               label(option.text, "quiet"), icon="folder", buttons=[
                    button(say("common.use_this_folder"), lambda option=option: share(option.key), "main")])
                    for option in now.folders]
                if not now.folders:
                    parts.append(card(label(say("common.no_save_folder_was_found"), "heading"), label(
                        say("common.play_until_you_have_saved_once_or"), "quiet"), icon="search"))
                if now.remarks:
                    parts.append(window.card(*[label(text, "quiet") for text in now.remarks]))
                parts.append(window.card(label(say("common.is_it_another_folder"), "quiet"),
                                  buttons=[button(say("common.browse"), lambda: browse(now.start))]))
            self.main.show_page(name, parts, back)

        self.main.work(lambda: self.backend.shared_saves(app_id), arrived)

    @staticmethod
    def script_row(script, switch):
        return widgets.Switch(say("switcheroo.start_it_through_the_script"), script, switch,
                              say("switcheroo.try_this_only_if_the_game_shows"))

    def choose_exe(self):
        def arrived(found):
            text = say("switcheroo.these_programs_were_found_in_the_folder") if found.programs else \
                say("switcheroo.the_app_found_no_program_in_the")
            now = self.now
            self.show_found(found, text, lambda exe: self.show_line(
                exe, now.japanese, script=now.script, older=now.older), lambda: self.show_switch(now))

        self.main.work(lambda: self.backend.switch_programs(self.number), arrived)

    def show_line(self, exe, japanese, leproc="", script=False, older=False):
        """Show the finished launch options. script: start it through that, always with a Japanese locale.
        older: on the Deck, the older graphics mode"""
        windows = self.backend.changes.windows
        exe = str(Path(exe)) if windows else Path(exe).as_posix()
        if japanese and not leproc and windows:
            find_locale_emulator(self.main, lambda program: self.show_line(exe, True, program, script),
                                 lambda: self.show_switch(self.now))
            return

        def make():
            return self.backend.set_switch(self.number, self.name, exe, leproc, script,
                                           japanese and not windows, older)

        def do_it():
            self.main.work(make, lambda change: self.main.show_change(
                change, make, lambda: self.show_line(exe, japanese, leproc, script, older)) if change else self.show())

        def arrived(line):
            now = self.now
            replaced = [window.label(say("switcheroo.this_replaces", options=now.options), "quiet")] \
                if now.options and not now.ours else []
            by_app = window.button(say("switcheroo.let_the_app_do_it"), do_it, "main")
            by_app.setEnabled(not now.problem)
            special = self.script_row(script, lambda: self.show_line(exe, True, leproc, not script)) if windows \
                else older_row(older, lambda: self.show_line(exe, japanese, older=not older))
            self.main.show_page(self.name, [
                window.row(say("common.exe"), window.short(Path(exe).name), self.choose_exe, "choice"),
                widgets.rows_card([locale_row(japanese, lambda: self.show_line(exe, not japanese, older=older),
                                              windows, exe), special]),
                window.card(window.label(say("switcheroo.its_launch_options"), "heading"), window.label(line, "command"),
                            *replaced),
                window.card(window.label(say("switcheroo.the_app_can_write_this_into_steams"), "quiet"),
                            buttons=[by_app, window.button(say("switcheroo.show_me_the_line"), lambda: self.by_hand(
                                exe, japanese, leproc, line, script, older), "" if by_app.isEnabled() else "main")]),
            ], lambda: self.show_switch(now))

        self.main.work(lambda: self.backend.switch_line(
            exe, leproc, script, japanese, older, self.now.options), arrived)

    def by_hand(self, exe, japanese, leproc, line, script, older):
        """What to paste into Steam."""
        shown = text_line(line, say("switcheroo.launch_options"), 32767)
        shown.setReadOnly(True)
        shown.setCursorPosition(0)  # show its start
        copy = widgets.copy_button(say("switcheroo.copy_it"), lambda: line, "main")

        def show(missing):
            parts = [window.card(window.label(say("switcheroo.copy_this_line"), "heading"), shown, buttons=[copy]),
                     widgets.steps_card(say("switcheroo.then_in_steam"), [
                         say("switcheroo.1_right_click_and_choose_properties", game=self.name),
                         say("switcheroo.2_paste_the_line_under_launch_options")]),
                     window.label(say("switcheroo.the_app_does_not_know_about_a"), "quiet")]
            if missing:
                parts.insert(1, window.card(
                    window.label(say("switcheroo.locale_emulator_needs_more_beside_the_exe"), "heading"),
                    window.label(say("switcheroo.this_is_missing_without_it_the_game", files=missing), "quiet"),
                    buttons=[self.changing(say("common.create_it"), create)]))
            self.main.show_page(self.name, parts, lambda: self.show_line(exe, japanese, leproc, script, older))

        def create():
            self.main.work(lambda: self.backend.do(self.backend.create_beside(exe, leproc, script)),
                           lambda text: self.by_hand(exe, japanese, leproc, line, script, older))

        self.main.work(lambda: self.backend.missing_beside(exe, leproc, script), show)
