"""The window of the uninstaller. A program of its own, so that the app can be removed while it is not running."""

import sys

from PySide6 import QtCore, QtWidgets
from PySide6.QtCore import Qt

from . import controller, startup, theme, widgets, window
from .text import say, sentences, short_text
from .widgets import button, card, label


class Uninstall(QtWidgets.QMainWindow):
    """chosen: (everything, records) once all is done but deleting the files. None if the user left."""

    def __init__(self, removal):
        super().__init__()
        self.removal, self.preview, self.chosen = removal, removal.preview, None
        self.everything, self.records, self.from_steam = True, True, True
        self.tasks = set()
        self.pool = QtCore.QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        theme.choose(removal.settings.theme)
        self.setStyleSheet(theme.sheet())
        self.setWindowTitle(say("removing.uninstall_shiroha_chan"))
        self.setWindowIcon(window.icon())
        self.setMinimumSize(760, 560)
        self.resize(900, 760)
        self.area = QtWidgets.QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setFocusPolicy(Qt.NoFocus)
        self.setCentralWidget(self.area)
        self.look()

    # ------------------------------------------------------------ work in the background

    def work(self, function, then, failed):
        task = window._Task(function)
        self.tasks.add(task)

        def finish(action, value):
            self.tasks.discard(task)
            action(value)

        task.signals.done.connect(lambda value: finish(then, value))
        task.signals.failed.connect(lambda text: finish(failed, text))
        self.pool.start(task)

    def closeEvent(self, event):
        if self.tasks:  # never in the middle of a change
            event.ignore()
        else:
            event.accept()

    # ------------------------------------------------------------ pages

    def show_page(self, *parts):
        page = window.Page()
        for part in [widgets.Title(say("removing.uninstall_shiroha_chan"))] + [
                widgets.notice("preview", say("window.preview_nothing_can_be_changed"))] * self.preview + list(parts):
            page.column.addWidget(part)
        page.column.addStretch()
        old = self.area.takeWidget()
        if old:
            old.deleteLater()
        self.page = page
        self.area.setWidget(page)
        QtWidgets.QScroller.grabGesture(self.area.viewport(), QtWidgets.QScroller.TouchGesture)

    def wait(self, text):
        self.show_page(widgets.picture_card(widgets.tile("wait"), label(text, "heading")))

    def look(self):
        """Find out what would happen, and show it."""
        self.wait(say("removing.looking"))
        self.work(lambda: self.removal.plan(self.everything, self.records, self.from_steam), self.show_plan, self.show_error)

    def show_error(self, text):
        self.show_page(widgets.notice("error", label(say("window.that_did_not_work"), "heading"), short_text(text)), card(
            buttons=[button(say("removing.look_again"), self.look, "main"), button(say("common.cancel"), self.close)]))

    def show_plan(self, plan):
        if plan.problems:
            self.show_page(
                widgets.notice("error", label(say("removing.not_everything_can_be_removed_now"), "heading"),
                               *plan.problems),
                card(label(say("removing.or_only_the_program"), "heading"),
                     label(sentences(say("removing.you_can_remove_only_the_program"),
                                     say("removing.the_saves_stay_entrusted")), "quiet"),
                     buttons=[button(say("removing.remove_only_the_program"), self.only_program)]),
                card(buttons=[button(say("removing.look_again"), self.look, "main"),
                              button(say("common.cancel"), self.close)]))
            return
        parts = [widgets.notice("warning", plan.warning)] * bool(plan.warning)
        parts += [card(*[label(note) for note in plan.notes], gap=6)] * bool(plan.notes)
        parts.append(widgets.steps_card(say("window.this_will_happen"), plan.steps))
        ticks = []
        if self.everything:
            ticks.append(self.tick("records", say("removing.also_delete_settings_and_records"),
                                   say("removing.a_new_installation_would_start_fresh")))
        if plan.entries:
            ticks.append(self.tick("from_steam", say("removing.also_remove_it_from_steam"),
                                   say("removing.steam_restarts_for_it") if plan.restarts else ""))
        parts += [card(*ticks, gap=14)] * bool(ticks)
        go = button(say("removing.uninstall"), lambda: self.carry_out(plan), "main")
        if self.preview:
            go.setText(say("window.not_in_preview", action=go.text()))
            go.setEnabled(False)
        parts.append(card(buttons=[go, button(say("common.cancel"), self.close)]))
        self.show_page(*parts)

    def tick(self, name, text, more):
        made = widgets.Tick(text, getattr(self, name), more)

        def changed(on):
            setattr(self, name, on)
            self.look()

        made.toggled.connect(changed)
        return made

    def only_program(self):
        self.everything = False
        self.look()

    def carry_out(self, plan):
        chosen = self.everything, self.records
        self.wait(say("removing.uninstalling"))

        def done(_):
            self.chosen = chosen
            self.close()

        self.work(lambda: self.removal.carry_out(plan, *chosen, self.from_steam), done, self.show_error)


def run(removal):
    """Returns (everything, records) if the user wants it and all is ready for deleting the files, else None."""
    if startup.system() == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Shiroha-chan")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("Shiroha-chan")
    app.setDesktopFileName("shiroha-chan")
    made = Uninstall(removal)
    if removal.work:
        controller.use(made, removal.work.changes.client)
    if made.screen().availableGeometry().height() <= 830:  # like on the Deck
        made.showMaximized()
    else:
        made.show()
    made.raise_()
    made.activateWindow()
    app.exec()
    return made.chosen
