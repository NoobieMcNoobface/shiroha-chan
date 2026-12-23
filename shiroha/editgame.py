"""The pages for editing a game that is in Steam already: its name, sort name, exe, locale and pictures."""

from pathlib import Path

from . import artpages, backend, widgets, window
from .addgame import AddGame, find_locale_emulator, locale_hint, older_hint, sort_line, sorting
from .text import say


class EditGame(AddGame):
    @property
    def heading(self):
        return say("edit_game.change_the_name")

    @property
    def hint(self):
        return say("edit_game.the_app_shows_you_the_change_before")

    def __init__(self, main, item):
        """item: its row on the page with all games"""
        super().__init__(main)
        self.item, self.number, self.leave = item, item.app_id, self.show

    def steps(self, now):
        return []

    def card(self):
        """What the page of a game shows about this."""
        return window.card(window.label(say("edit_game.in_steam"), "heading"), window.label(
            say("edit_game.change_its_name_sort_name_exe_japanese"), "quiet"),
            buttons=[window.button(say("edit_game.edit"), self.show)])

    def show(self):
        self.main.work(lambda: self.backend.entry(self.number), self.show_entry)

    def show_entry(self, entry):
        parts = [window.row(say("edit_game.name"), entry.name, lambda: self.edit_name(entry), "choice"),
                 window.row(say("common.sort_name"), entry.sort_as or say("common.none"),
                            lambda: self.edit_sort_name(entry), "choice")]
        if not entry.special:
            parts += [window.row(say("common.exe"), entry.program, lambda: self.edit_exe(entry), "choice"),
                      window.row(say("common.japanese_locale"), say("common.yes") if entry.japanese
                                 else say("common.no"),
                                 lambda: self.edit_locale(entry), "choice")]
            if not self.backend.changes.windows:
                parts.append(window.row(say("add_game.older_graphics_mode"), say("common.yes") if entry.older
                                        else say("common.no"), lambda: self.edit_older(entry), "choice"))
        parts += [window.row(say("edit_game.pictures"), "", lambda: self.edit_art(entry), "choice"),
                  *([window.label(entry.special, "quiet")] if entry.special else []),
                  window.label(say("edit_game.this_only_changes_its_entry_in_steam"), "quiet")]
        if entry.waiting:
            parts.append(widgets.picture_card(
                widgets.tile("wait"), window.label(say("edit_game.your_changes_wait_for_a_restart_of"), "heading"),
                buttons=[window.button(say("common.look_at_them"), self.show_steam, "main")]))
        self.main.show_page(say("edit_game.edit_2", game=entry.name), parts, lambda: self.main.show_game(self.item))
        parts[0].setFocus()  # else the focus goes to a button at the side

    def confirm(self, **changes):
        def make():
            return self.backend.edit_game(self.number, **changes)

        self.main.work(make, lambda change: self.main.show_change(
            change, make, self.show) if change else self.show())

    # ------------------------------------------------------------ name, exe and pictures

    def edit_name(self, entry):
        self.start = backend.Start(entry.exe, entry.name, ())
        self.show_search(entry.name)

    def use_title(self, name, japanese):
        self.confirm(name=name)

    def edit_sort_name(self, entry):
        line = sort_line(entry.sort_as)

        def go_on():
            self.confirm(sort_as=line.text())

        line.returnPressed.connect(go_on)
        self.main.show_page(say("edit_game.change_the_sort_name"), [window.card(
            window.label(entry.name, "heading"), line, window.label(sorting(), "quiet"),
            buttons=[window.button(say("common.continue"), go_on, "main")])], self.show)
        line.setFocus()

    def edit_locale(self, entry):
        on, windows = not entry.japanese, self.backend.changes.windows

        def change():
            if on and windows:
                find_locale_emulator(self.main, lambda program: self.confirm(
                    japanese_locale=True, leproc=program), self.show)
            else:
                self.confirm(japanese_locale=on)

        self.main.show_page(say("edit_game.change_the_japanese_locale"), [window.card(
            window.label(say("edit_game.starts_without_a_japanese_locale_now", game=entry.name) if on else
                         say("edit_game.starts_with_a_japanese_locale_now", game=entry.name), "heading"),
            window.label(locale_hint(windows, entry.exe), "quiet"),
            buttons=[window.button(say("edit_game.start_it_with_one") if on else say("edit_game.start_it_without_one"),
                                   change, "main")])],
            self.show)

    def edit_older(self, entry):
        self.main.show_page(say("edit_game.change_the_graphics_mode"), [window.card(
            window.label(say("edit_game.starts_with_the_older_graphics_mode_now", game=entry.name) if entry.older else
                         say("edit_game.starts_without_the_older_graphics_mode_now", game=entry.name), "heading"),
            window.label(older_hint(), "quiet"),
            buttons=[window.button(say("edit_game.switch_it_off") if entry.older else say("edit_game.switch_it_on"),
                                   lambda: self.confirm(older=not entry.older), "main")])], self.show)

    def edit_exe(self, entry):
        def use(exe):
            if entry.japanese and self.backend.changes.windows:  # the new one needs Locale Emulator too
                find_locale_emulator(self.main, lambda program: self.confirm(exe=exe, leproc=program), self.show)
            else:
                self.confirm(exe=exe)

        def arrived(found):
            text = say("edit_game.it_starts_with_now_these_programs_were",
                       program=Path(found.installer).name) if found.programs else \
                say("edit_game.the_app_found_no_other_program_in")
            self.show_found(found, text, use, self.show)

        self.main.work(lambda: self.backend.other_programs(self.number), arrived)

    def edit_art(self, entry):
        def arrived(now):
            artpages.ArtPages(self.main, entry.name, None, self.show, self.use_art,
                              Path(entry.exe).parent, now).start()

        self.main.work(lambda: self.backend.art_of(self.number), arrived)

    def use_art(self, art):
        if art:
            self.confirm(art=art)
        else:
            self.show()
