"""The pages for pairing this device with another one. They work like Syncthing's own page."""

from pathlib import Path

from PySide6 import QtGui, QtWidgets

from . import always_on, backend, syncthing, widgets, window
from .text import say, sentences

PC, PHONE, ALWAYS_ON = range(3)  # the kinds of devices to add
LOOKS = 40  # so many looks, about 100 seconds, without any device before the page says what can be wrong


class Pairing:
    def __init__(self, main):
        self.main, self.backend, self.looks = main, main.backend, 0

    def start(self):
        self.main.work(self.backend.around, self.show)

    def look(self):
        self.looks += 1
        return self.backend.around(), self.looks > LOOKS

    def page(self, chosen, *parts):
        """Show the page. chosen: which kind of device, PC, PHONE or ALWAYS_ON"""
        kinds = widgets.box(QtWidgets.QVBoxLayout, *(
            widgets.side_choice(icon, title, text, kind == chosen, action) for kind, icon, title, text, action in (
                (PC, "devices", say("pairing_page.add_a_pc_or_a_steam_deck"), "", self.main.add_device),
                (PHONE, "phone", say("pairing_page.add_a_phone"), say("pairing_page.it_can_carry_your_saves_to_your"),
                 self.main.add_phone),
                (ALWAYS_ON, "server", say("pairing_page.add_an_always_on_device"),
                 say("pairing_page.like_a_raspberry_pi_with_one_your"), self.main.add_always_on))), gap=12)
        self.main.show_page(say("common.add_a_device"), [widgets.held(widgets.Aside(
            kinds, widgets.box(QtWidgets.QVBoxLayout, *parts, gap=18)))], self.main.leave_devices)

    def requests(self, found):
        return [widgets.group(say("pairing_page.these_devices_want_to_connect"),
                              *map(self.request_card, found.requests), gap=12)] if found.requests else []

    def own_card(self, found):
        return window.card(window.label(say("common.this_device"), "heading"), window.id_label(found.own_id),
                           window.label(say("pairing_page.this_is_its_id_in_syncthing_the"), "quiet"), buttons=[
            widgets.copy_button(say("pairing_page.copy_the_id"), lambda: found.own_id)])

    def show(self, found, long=False):
        """found: pairing.Around. long: nothing was found for a while"""
        nearby = [window.card(window.id_label(device, False), buttons=[window.button(
            say("common.choose"), lambda device=device: self.choose(device), "main")]) for device in found.nearby]
        if not nearby:
            nearby = [window.card(widgets.state_line("search", say("pairing_page.looking_for_devices_syncthing_has_to_run")))]
        if long and not found.nearby and not found.requests:
            nearby.append(window.card(window.label(say("pairing_page.nothing_was_found_yet"), "heading"), window.label(
                say("pairing_page.are_both_devices_on_the_same_network")), window.label(
                say("pairing_page.you_can_also_type_or_paste_the"))))
        self.page(PC, *self.requests(found), self.own_card(found),
                  widgets.group(say("pairing_page.devices_nearby"), *nearby, gap=12),
                  window.card(window.label(say("pairing_page.it_is_not_in_the_list"), "heading"), window.label(
                      say("pairing_page.the_other_device_shows_its_id_on"), "quiet"), buttons=[
                      window.button(say("pairing_page.type_or_paste_its_id"), self.type_id)]))
        shown = (found, long)
        self.main.follow = lambda: self.main.follow_moving(self.look, shown, lambda new: self.show(*new))

    def request_card(self, request):
        ignore = window.button(say("pairing_page.ignore"),
                               lambda: self.main.propose(lambda: self.backend.ignore_device(request)))
        dismiss = window.button(say("pairing_page.dismiss"), lambda: self.main.work(
            lambda: self.backend.dismiss_device(request), lambda _: self.start()))
        self.main.guard(dismiss)
        return window.card(
            window.label(request.name or say("pairing_page.a_device_without_a_name"), "heading"),
            window.id_label(request.id, False),
            window.label(say("pairing_page.from", address=request.address), "quiet"), buttons=[
                window.button(say("pairing_page.add"), lambda: self.choose(request.id), "main"), ignore, dismiss])

    def choose(self, device):
        self.main.propose(lambda: self.backend.pair(device))

    def type_id(self, text="", problem=""):
        line = QtWidgets.QLineEdit(text)
        line.setMaxLength(200)
        line.setAccessibleName(say("pairing_page.id_of_the_other_device"))
        line.setProperty("wrong", bool(problem))

        def go_on():
            try:
                device = window.pairing.full_id(line.text())
            except window.SyncthingError as error:
                self.type_id(line.text(), str(error))
            else:
                self.choose(device)

        line.returnPressed.connect(go_on)
        parts = [window.card(window.label(say("pairing_page.id_of_the_other_device"), "heading"), window.label(
            say("pairing_page.it_has_8_groups_of_7_letters"), "quiet"), line,
            *([widgets.state_line("x", problem, "bad")] if problem else []),
            buttons=[window.button(say("common.continue"), go_on, "main")])]
        self.main.show_page(say("common.add_a_device"), parts, self.start)
        line.setFocus()


class Phone(Pairing):
    """The phone scans this device's ID, and its request then shows up here."""

    def start(self):
        self.main.work(lambda: (self.backend.around(), self.backend.qr_code()), self.show_code)

    def show_code(self, result):
        found, self.code = result
        self.show(found)

    def show(self, found):
        picture = QtGui.QPixmap()
        picture.loadFromData(self.code)
        parts = [window.id_label(found.own_id), window.label(
            say("pairing_page.an_iphone_or_ipad_only_syncs_while"), "quiet")]
        if not picture.isNull():
            shown = QtWidgets.QLabel(objectName="code")
            shown.setPixmap(picture)
            shown.setAccessibleName(say("pairing_page.qr_code_with_the_id_of_this"))
            parts.insert(0, widgets.held(widgets.ButtonLine(), shown))
        steps = widgets.steps_card(say("pairing_page.add_a_phone"), [
            say("pairing_page.1_install_a_syncthing_app_on_the"),
            say("pairing_page.2_add_a_device_there_and_scan") if not picture.isNull() else
            say("pairing_page.2_add_a_device_there_and_type"),
            say("pairing_page.3_the_phone_shows_up_here_add")])
        waiting = [] if found.requests else [widgets.state_line(
            "wait", say("pairing_page.waiting_for_the_phone_this_can_take"), "wait")]
        self.page(PHONE, *self.requests(found), steps, window.card(*parts, buttons=[
            widgets.copy_button(say("pairing_page.copy_the_id"), lambda: found.own_id)], gap=12), *waiting)
        self.main.follow = lambda: self.main.follow_moving(self.backend.around, found, self.show)

    def choose(self, device):
        self.main.phones.add(device)
        super().choose(device)


class AlwaysOn(Pairing):
    """One pasted command sets up a device without a screen, and its request then shows up here."""

    def start(self):
        self.main.work(lambda: (self.backend.around(), self.backend.always_on()), self.show_choice)

    def show_choice(self, result):
        found, (self.own, self.others, self.saves_id) = result
        self.left_out = {device for device, name in self.others if backend.is_phone(name)}
        self.games = self.keeps = True
        self.show(found)

    def command(self):
        chosen = [self.own] + [other for other in self.others if other[0] not in self.left_out]
        return always_on.command(chosen, self.saves_id, self.games, self.keeps)

    def show(self, found):
        def again(**new):
            self.__dict__.update(new)
            self.show(found)

        choices = [widgets.Switch(say("pairing_page.connect_it_to_too", device=name), device not in self.left_out,
                                  lambda device=device: again(left_out=self.left_out ^ {device}))
                   for device, name in self.others]
        choices += [widgets.Switch(say("pairing_page.keep_old_versions_of_saves_there"), self.keeps,
                                   lambda: again(keeps=not self.keeps)),
                    widgets.Switch(say("pairing_page.carry_the_games_that_you_send"), self.games,
                                   lambda: again(games=not self.games))]
        steps = widgets.steps_card(say("pairing_page.add_an_always_on_device"), [
            say("pairing_page.1_open_a_terminal_on_that_device"),
            say("pairing_page.2_copy_the_command_paste_it_there"),
            say("pairing_page.3_the_device_shows_up_here_add")])
        waiting = [] if found.requests else [widgets.state_line(
            "wait", say("pairing_page.waiting_for_the_device_this_can_take"), "wait")]
        self.page(ALWAYS_ON, *self.requests(found),
                  widgets.rows_card(choices, window.label(say("pairing_page.what_it_does"), "heading")), steps,
                  window.card(widgets.command(self.command()), window.label(
                      say("pairing_page.the_command_installs_syncthing_if_it_is"), "quiet"),
                      buttons=[widgets.copy_button(say("pairing_page.copy_the_command"), self.command, "main")]),
                  *waiting)
        self.main.follow = lambda: self.main.follow_moving(self.backend.around, found, self.show)


class Gets:
    """What one paired device gets: the saves, games or both. Also how this device agrees to what it offers."""

    def __init__(self, main, device):
        self.main, self.backend, self.device = main, main.backend, device
        self.saves = self.games = self.place = self.transfer = None
        self.keeps = True

    def start(self):
        self.main.work(self.backend.devices, self.show)

    def show(self, devices):
        other = next((o for o in devices.others if o.id == self.device), None)
        if other is None:
            self.main.show_error(say("common.syncthing_does_not_know_this_device_any"))
            return
        phone = other.id in self.main.phones or backend.is_phone(other.name)
        if self.saves is None:  # games are large, so a phone only gets them if the user says so
            self.saves, self.games = True, other.games or other.offers_games or not phone
            self.place = self.backend.suggested_place()
        again = lambda **new: (self.__dict__.update(new), self.show(devices))
        offered = say("pairing_page.it_offers_them_to_this_device_already")
        parts = [self.choice(say("pairing_page.saves"), sentences(say("pairing_page.the_saves_of_the_games_on_your"),
                                                   offered if other.offers_saves else ""),
                             other.shared, self.saves, lambda: again(saves=not self.saves)),
                 self.choice(say("common.games"), sentences(say("pairing_page.games_that_you_send_on_their_way"),
                                                   offered if other.offers_games else ""),
                             other.games, self.games, lambda: again(games=not self.games))]
        new_saves = self.saves and not other.shared and not devices.path
        new_games = self.games and not other.games and not devices.transfer
        transfer = self.transfer or self.backend.suggested_transfer(self.place if new_saves else None)
        if new_saves:
            parts += [self.place_card(say("pairing_page.where_the_synced_saves_go_on_this"), "", self.place,
                                      syncthing.LABEL, lambda place: again(place=place)),
                      window.card(widgets.Switch(say("pairing_page.keep_old_versions_here_so_you_can"), self.keeps,
                                                 lambda: again(keeps=not self.keeps)), margins=(14, 10, 22, 10))]
        if new_games:
            parts.append(self.place_card(
                say("common.where_games_wait_on_this_device"), say("common.use_a_drive_with_room_for_the"),
                transfer, syncthing.TRANSFER_LABEL, lambda place: again(transfer=place)))
        go_on = window.button(say("common.continue"), lambda: self.main.propose(lambda: self.backend.share(
            other.id, self.saves, self.games, self.place, transfer, self.keeps if new_saves else None, phone)),
            "main")
        go_on.setEnabled(self.saves and not other.shared or self.games and not other.games)
        parts.append(window.card(buttons=[go_on, window.button(say("common.cancel"), self.main.leave_devices)]))
        self.main.show_page(say("common.share_with", device=other.name), parts, self.main.leave_devices)

    @staticmethod
    def choice(title, text, already, chosen, action):
        if already:
            return window.card(window.label(title, "heading"),
                               widgets.state_line("check", say("pairing_page.it_gets_them_already"), "ok"))
        return window.card(window.label(title, "heading"), window.label(text, "quiet"),
                           widgets.Switch(say("pairing_page.share_them_with_it"), chosen, action))

    def place_card(self, title, text, path, name, chosen):
        def browse():
            folder = self.main.choose_folder(title, path)
            if folder:
                place = Path(folder)
                chosen(place if place.name.casefold() == name.casefold() else place / name)

        return self.main.place_card(title, path, browse, text)
