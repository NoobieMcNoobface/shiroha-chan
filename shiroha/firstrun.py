"""The first-run screen: from a device with nothing on it to the first games, one step after the other.

Nothing is stored about how far the user got. Every step looks for itself if it is done, so it does not
matter what was done here, on the other device or in Syncthing.
"""

from PySide6 import QtCore, QtGui

from . import backend, widgets, window
from .text import ands, say

WINDOWS_SYNCTHING = "https://github.com/Bill-Stewart/SyncthingWindowsSetup/releases/latest"
DECK_SYNCTHING = "appstream:com.github.zocker_160.SyncThingy"  # for Discover. With // the name would lose its capitals



def names():
    return {"syncthing": say("first_run.syncthing"), "game mode": say("first_run.syncing_in_game_mode"),
            "pairing": say("first_run.your_other_device"),
            "games": say("first_run.your_games")}


class FirstRun:
    def __init__(self, main):
        self.main, self.backend, self.skipped = main, main.backend, set()

    def start(self):
        self.main.work(self.backend.first_steps, self.show)

    def skip(self, step):
        self.skipped.add(step)
        self.start()

    def show(self, found):
        """found: backend.FirstSteps"""
        shown = names()
        steps = [step for step in shown if step != "game mode" or found.game_mode is not None]
        done = found.done
        now = next((step for step in steps if step not in done and step not in self.skipped), None)
        # Without Syncthing nothing else is possible, so that step can't be left out.
        parts = [widgets.Speech(window.label(say("first_run.shiroha_chan_keeps_the_saves_of_your"), "says"))]
        for number, step in enumerate(steps, 1):
            if step == now:
                under, buttons = getattr(self, "_" + step.replace(" ", "_"))(found)
                parts.append(widgets.step_card(number, shown[step], "now", *under, buttons=buttons))
            elif step in done:
                parts.append(widgets.step_card(number, shown[step], "done", window.label(done[step], "quiet")))
            else:
                parts.append(widgets.step_card(number, shown[step], "later", state=say(
                    "first_run.left_out_for_now") if step in self.skipped else say("first_run.comes_later")))
        if now is None:
            finish = window.button(say("first_run.finish"), self.finish, "main")
            parts.append(widgets.picture_card(widgets.tile("check"), window.label(
                say("first_run.ready"), "heading"), window.label(
                say("first_run.play_as_you_always_do_when_you")), buttons=[finish]))
        else:
            parts.append(window.card(buttons=[window.button(say("first_run.finish_this_later"), self.later)]))
        self.main.show_page(say("first_run.set_up_shiroha_chan"), parts, place="first run")
        self.main.follow = lambda: self.main.follow_moving(self.backend.first_steps, found, self.show)

    def later(self):
        self.main.first_run = False
        self.main.go_back()

    def finish(self):
        self.main.first_run = False
        self.main.work(self.backend.finish_first_run, lambda _: self.main.go_back())

    # ------------------------------------------------------------ the steps

    # Each returns what its card shows, and the buttons.

    @staticmethod
    def _open(address):
        return lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl(address))

    def _syncthing(self, found):
        goes_on = widgets.state_line("wait", say("first_run.this_page_goes_on_by_itself_once"), "wait")
        deck = found.system != "win32"
        if found.syncthing == backend.SILENT:
            return [window.label(say("first_run.syncthing_is_there_but_it_does_not")),
                    window.label(say("first_run.open_syncthingy_from_the_application_menu") if deck else
                                 say("first_run.start_it_from_the_start_menu_if")),
                    window.label(found.problem, "quiet"), goes_on], []
        what = window.label(say("first_run.syncthing_is_a_free_program_that_carries"))
        if deck:
            return [what, widgets.listed([
                say("first_run.open_discover_in_desktop_mode_search_for"),
                say("first_run.open_syncthingy_once_if_it_shows_a")]), goes_on], [
                window.button(say("first_run.open_it_in_discover"), self._open(DECK_SYNCTHING), "main")]
        return [what, widgets.listed([
            say("first_run.download_syncthing_windows_setup_exe_from"),
            say("first_run.install_it_only_for_you_and_keep"),
            say("first_run.if_windows_asks_about_the_network_allow")]), goes_on], [
            window.button(say("first_run.open_the_download_page"), self._open(WINDOWS_SYNCTHING), "main", "ext")]

    def _game_mode(self, found):
        return [window.label(say("first_run.syncthingy_only_runs_in_desktop_mode")), widgets.listed([
            say("first_run.right_click_the_syncthingy_icon_near_the"),
            say("first_run.press_install_as_system_service_then_copy"),
            say("first_run.open_konsole_from_the_application_menu"),
            say("first_run.restart_the_deck_and_open_shiroha_chan")])], [
            window.button(say("window.look_again"), self.start, "main"),
            window.button(say("first_run.leave_this_out_for_now"), lambda: self.skip("game mode"))]

    def _pairing(self, found):
        parts, buttons = [], [window.button(say("common.add_a_device"), self.main.add_device, "main")]
        paired = [other for other in found.others if not other.left]
        if found.waiting.offers:
            offer = found.waiting.offers[0]
            parts += [window.label(offer.text), window.label(say("common.nothing_is_shared_until_you_agree"), "quiet")]
            buttons = [window.button(say("common.look_at_it"), lambda: self.main.choose_gets(offer.id), "main")]
        elif found.waiting.requests:
            parts += [window.label(request.text) for request in found.waiting.requests]
            buttons = [window.button(say("common.look_at_it"), self.main.add_device, "main")]
        elif paired:
            parts += [window.label(say("first_run.paired_with_now_choose_if_it_gets",
                                       devices=ands(other.name for other in paired))),
                      window.label(say("first_run.if_you_have_chosen_that_on_the"), "quiet")]
            buttons = [window.button(say("first_run.choose_what_gets", device=other.name) if len(paired) > 1
                                     else say("common.choose_what_it_gets"),
                                     lambda other=other: self.main.choose_gets(other.id), "main") for other in paired]
            buttons.append(window.button(say("first_run.add_another_device"), self.main.add_device))
        else:
            parts += [window.label(say("first_run.install_shiroha_chan_and_syncthing_on_the")),
                      window.label(say("first_run.only_one_of_the_two_has_to"), "quiet")]
        return parts, [*buttons, window.button(say("first_run.leave_this_out_for_now"), lambda: self.skip("pairing"))]

    def _games(self, found):
        return [window.label(say("first_run.pick_the_games_whose_saves_you_want")),
                window.label(say("first_run.if_you_picked_them_on_the_other"), "quiet")], [
            window.button(say("first_run.pick_games"), self.main.add_games, "main"),
            window.button(say("first_run.leave_this_out_for_now"), lambda: self.skip("games"))]
