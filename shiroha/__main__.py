"""Command line.

    python -m shiroha games [NAME]
    python -m shiroha saves [NAME] [--hours N] [--everywhere]
    python -m shiroha cloud [NAME]
    python -m shiroha setup [FOLDER] [--share DEVICE] [--no-versions] [--apply]
    python -m shiroha setup-transfer [FOLDER] [--share DEVICE] [--apply]
    python -m shiroha rename-folder [--apply]
    python -m shiroha move [NAME] [--apply]
    python -m shiroha link NAME [--folder SAVES] [--despite-cloud] [--apply]
    python -m shiroha send NAME [--folder FOLDER] [--installer EXE] [--as NAME] [--include FILE] [--apply]
    python -m shiroha arrived
    python -m shiroha install-game NAME [--to FOLDER] [--title NAME] [--account NUMBER] [--japanese]
                                        [--older-graphics] [--no-sync] [--apply]
    python -m shiroha offers
    python -m shiroha accept NAME [--keep here|synced] [--game NAME] [--folder SAVES]
                                  [--create] [--despite-cloud] [--apply]
    python -m shiroha conflicts
    python -m shiroha resolve NAME --keep current|copy [--file FILE] [--apply]
    python -m shiroha restore NAME [--version ID] [--apply]
    python -m shiroha undo NAME [--apply]
    python -m shiroha recover [--apply]
    python -m shiroha ignore NAME [--stop] [--apply]
    python -m shiroha tray [--preview]
    python -m shiroha window [--preview]
    python -m shiroha helper [--apply]
    python -m shiroha install [--apply]      (on the Steam Deck)
    python -m shiroha status
    python -m shiroha selftest

games, saves, cloud, arrived, offers, conflicts and status only read. selftest only uses a mock folder of
its own.
The others only show what they would do, unless --apply is given.
"""

import argparse
import sys
import time
from pathlib import Path

from . import (__version__, app_in_steam, attention, backend, cloud, deck, formats, helper, history, installing,
               linking, links, migrate, notes, packing, relocate, removing, rename, saves, selftest, startup, steam,
               steamchanges, syncthing, vdf)
from .gamelist import GameList
from .settings import IGNORE, BusyError, Settings, lock
from .text import about, commas, count, place_name, say, sentences, use_setting, with_more
from .text import short as _short
from .text import short_text as _short_text
from .unsynced import Unsynced


# What to run for an item on the "needs attention" list.
HINTS = {attention.RECOVER: "recover", attention.OFFER: "offers", attention.CONFLICT: "conflicts",
         attention.UPDATE: "window", attention.SEND: "window", attention.INSTALLED: "window", attention.LOST: "window"}


def _hint(kind):
    return say("cli.link_or_ignore") if kind == attention.LINK else \
        say("cli.saves_then_link_with_folder") if kind == attention.CHOOSE else HINTS.get(kind, "")


def _open_library(arguments):
    root = arguments.steam or steam.find_steam()
    if not root or not Path(root).is_dir():
        print(sentences(steam.not_found(), say("cli.use_steam_to_give_its_folder")))
        return None
    return steam.scan(root)


def _matches(game, name):
    wanted = saves.plain(name)
    folder = game.folder.name if game.folder else ""
    return wanted in saves.plain(game.name) or wanted in saves.plain(folder)


def show_games(arguments):
    library = _open_library(arguments)
    if library is None:
        return 1
    print(say("cli.steam", folder=_short(library.root)))
    for folder in library.folders[1:]:
        print(say("cli.library", folder=_short(folder))
              + ("" if folder.is_dir() else "  " + say("cli.not_available")))
    found = [g for g in library.games if not arguments.name or _matches(g, arguments.name)]
    others = [g for g in found if not g.folder]
    for title, from_steam in ((say("cli.added_by_hand"), False), (say("cli.from_steam"), True)):
        games = [g for g in found if g.from_steam == from_steam and g.folder]
        print("\n== %s ==" % about(title, len(games)))
        for game in games:
            print("\n%s  [%d]" % (game.name, game.app_id))
            if not from_steam:
                print("  " + say("cli.exe", file=_short(game.exe))
                      + ("" if game.exe.is_file() else "  " + say("cli.missing")))
                if game.how != "exe":
                    print("  " + say("cli.starts", program=say("starts." + game.how.replace(" ", "_"))))
            print("  " + say("cli.folder", folder=_short(game.folder))
                  + ("" if game.folder.is_dir() else "  " + say("cli.missing")))
            if sys.platform != "win32":
                print("  " + (say("cli.prefix", folder=_short(game.prefix)) if game.prefix
                              else say("cli.prefix_none_yet")))
    if others:
        print("\n" + say("cli.left_alone_entries_that_start_a_script", count=len(others)))
    for problem in library.problems:
        print("\n" + say("cli.problem", problem=problem))
    print("\n" + say("common.nothing_was_changed"))
    return 0


def show_cloud(arguments):
    library = _open_library(arguments)
    if library is None:
        return 1
    games = [g for g in library.games if g.from_steam
             and (not arguments.name or _matches(g, arguments.name))]
    for game in games:
        found = cloud.check(game)
        print("\n%s  [%d]" % (game.name, game.app_id))
        print("  " + (sentences(say("cli.steam_cloud_cant_tell"), found.problem) if found.uses is None
                      else say("cli.steam_cloud_yes") if found.uses else say("cli.steam_cloud_no")))
        for text in found.synced:
            print("  " + say("cli.syncs", files=text))
    print("\n" + say("cli.games_from_steam_nothing_was_changed", count=len(games)))
    return 0


def _synced_folders():
    try:
        return syncthing.other_folders(syncthing.connect())
    except syncthing.SyncthingError:
        return []  # it is asked again before anything is linked


def show_saves(arguments):
    library = _open_library(arguments)
    if library is None:
        return 1
    if arguments.name:
        games = [g for g in library.games if g.folder and _matches(g, arguments.name)]
    else:
        games = [g for g in library.games if g.folder and not g.from_steam]
    if not games:
        print(say("cli.no_game_matches_that_name"))
        return 1
    since = None if arguments.hours is None else time.time() - arguments.hours * 3600
    folders = _synced_folders()
    for game in games:
        print("\n%s  [%d]" % (game.name, game.app_id))
        result = saves.find(game, since, others=[g for g in library.games if g is not game],
                            everywhere=arguments.everywhere, folders=folders)
        if not result.searched:
            print("  " + say("cli.its_folder_is_not_available"))
            continue
        if not result.candidates and not result.loose:
            print("  " + (say("cli.no_save_folder_found_with_changes") if since else say("cli.no_save_folder_found")))
        if result.widened and result.candidates:
            print("  " + say("cli.nothing_in_the_likely_places_these_changed"))
        for item in result.candidates[:5]:
            mark = "*" if item is result.sure else "-"
            print("  %s %s" % (mark, _short(item.path)))
            print("      " + say("cli.score", place=place_name(item.place), score=item.score,
                                 reasons=commas(map(saves.shown_reason, item.reasons))))
            if item.files:
                print("      " + say("cli.files_newest", count=item.files,
                                     time=time.strftime("%Y-%m-%d %H:%M", time.localtime(item.newest))))
            if item.blocked:
                print("      " + say("cli.leave_alone", reason=_short_text(item.blocked)))
        if len(result.candidates) > 5:
            print("  " + say("cli.and_less_likely_folders", count=len(result.candidates) - 5))
        if result.loose:
            print("  " + say("cli.beside_the_exe_files_that_may_hold", count=len(result.loose),
                             file=result.loose[0].name))
        if since is not None and result.candidates:
            print("  " + (say("cli.clearly_right_yes_marked") if result.sure
                          else say("cli.clearly_right_no_would_ask_you")))
    print("\n" + say("cli.nothing_was_changed_no_save_was_opened"))
    return 0




def _despite_cloud():
    return say("cli.steam_cloud_needs_your_decision_to_link")


def _preview():
    return "\n" + say("cli.this_was_a_preview_nothing_was_changed")




def _warn_unfinished(journal):
    for entry in journal.unfinished():
        print(say("cli.unfinished_of_from_run_recover", change=say("changes." + entry["kind"]), game=entry["game"],
                  time=entry["stamp"]))


def _publish(arguments, vnsaves, library=None):
    """Tell the other devices which games are linked here."""
    settings, journal = Settings(arguments.state), linking.Journal(arguments.state)
    if settings.vnsaves is None or Path(vnsaves).absolute() != settings.vnsaves.absolute():
        return  # a folder that was only given with --vnsaves
    if library is None and notes.entries_in(vnsaves, journal):
        library = _open_library(arguments)
        if library is None:
            return
    try:
        games = library.games if library else []
        note = attention.publish(settings, journal, attention.Store(arguments.state), games,
                                 offers=migrate.offers(settings, games, syncthing.connect, journal))
    except OSError as error:
        print(say("cli.note_the_notes_for_your_other_devices", problem=error.strerror))
        return
    print(say("cli.notes_for_your_other_devices_linked_games", count=len(note["games"])))


def _keep_listed(arguments, game, library):
    """A game that was linked stays on the list, even if the link goes away later."""
    GameList(Settings(arguments.state), linking.Journal(arguments.state)).add([game], library.games)


def set_up_vnsaves(arguments):
    settings = Settings(arguments.state)
    place = arguments.folder or settings.vnsaves
    if place is None:
        print(say("cli.choose_where_the_synced_folder_goes_for"))
        return 1
    config = arguments.syncthing or syncthing.find_config()
    if config is None:
        print(say("common.syncthing_was_not_found_on_this_device"))
        return 1
    client = syncthing.Client(config)
    plan = syncthing.plan_setup(client, place, arguments.share, not arguments.no_versions)
    print(say("cli.synced_folder", folder=_short(plan.path))
          + ("  " + say("cli.already_in_syncthing") if plan.exists else ""))
    print(say("cli.devices_that_syncthing_knows", devices=commas(plan.known)) if plan.known
          else say("cli.devices_that_syncthing_knows_none"))
    for number, change in enumerate(plan.changes, 1):
        print("  %d. %s" % (number, _short_text(change)))
    if not plan.changes and not plan.problems:
        print("  " + say("cli.everything_is_already_set_up"))
    print("  " + say("cli.write_this_devices_notes_into_the_synced"))
    if not plan.exists and not plan.share:
        print("  " + say("cli.note_use_share_with_a_device_name"))
    if arguments.no_versions:
        print("  " + say("cli.note_an_older_save_can_then_only"))
    for problem in plan.problems:
        print("  " + say("cli.problem_2", problem=_short_text(problem)))
    if not arguments.apply:
        print(_preview())
        return 1 if plan.problems else 0
    syncthing.apply_setup(client, plan)
    settings.vnsaves = plan.path
    settings.remember_syncthing(syncthing.known_devices(client)[0], plan.keep_versions)
    print("\n" + say("cli.done_the_synced_folder_is_ready_and"))
    _publish(arguments, plan.path)
    return 0


def set_up_transfer(arguments):
    settings = Settings(arguments.state)
    config = arguments.syncthing or syncthing.find_config()
    if config is None:
        print(say("common.syncthing_was_not_found_on_this_device"))
        return 1
    client = syncthing.Client(config)
    folder = syncthing.transfer_folder(client)
    place = Path(folder["path"]) if folder else arguments.folder or settings.transfer
    if place is None:
        print(say("cli.choose_where_games_wait_on_their_way"))
        return 1
    plan = syncthing.plan_setup(client, place, arguments.share, False, syncthing.TRANSFER)
    print(say("cli.transfer_folder", folder=_short(plan.path))
          + ("  " + say("cli.already_in_syncthing") if plan.exists else ""))
    print(say("cli.devices_that_syncthing_knows", devices=commas(plan.known)) if plan.known
          else say("cli.devices_that_syncthing_knows_none"))
    for number, change in enumerate(plan.changes, 1):
        print("  %d. %s" % (number, _short_text(change)))
    if not plan.changes and not plan.problems:
        print("  " + say("cli.everything_is_already_set_up"))
    if not plan.exists and not plan.share:
        print("  " + say("cli.note_use_share_with_a_device_name_2"))
    for problem in plan.problems:
        print("  " + say("cli.problem_2", problem=_short_text(problem)))
    if not arguments.apply:
        print(_preview())
        return 1 if plan.problems else 0
    syncthing.apply_setup(client, plan)
    settings.transfer = plan.path
    print("\n" + say("cli.done_the_transfer_folder_is_ready_and"))
    return 0


def _choose_folder(result):
    """Return the folder to link if there is only one real choice."""
    real = [c for c in result.candidates if saves.BACKUP_REASON not in c.reasons]
    if result.loose or not real or real[0].blocked:
        return None
    if len(real) > 1 and real[0].score - real[1].score < 2:
        return None
    return real[0].path


def link_saves(arguments):
    if Settings(arguments.state).left:
        print(backend.turned_off())
        return 1
    library = _open_library(arguments)
    if library is None:
        return 1
    games = [g for g in library.games if g.folder and _matches(g, arguments.name)]
    if len(games) != 1:
        print(say("cli.that_name_fits_games_be_more_exact", count=len(games)))
        for game in games[:10]:
            print("  " + game.name)
        return 1
    game = games[0]
    store = attention.Store(arguments.state)
    source = arguments.folder or store.folder(game.name)
    if source is None:
        others = [g for g in library.games if g is not game]
        source = _choose_folder(saves.find(game, others=others, folders=_synced_folders()))
    if source is None:
        print(say("cli.no_save_folder_is_clearly_right_run"))
        return 1

    vnsaves = arguments.vnsaves or Settings(arguments.state).vnsaves
    if vnsaves is None:
        print(say("cli.the_synced_folder_is_not_set_up"))
        return 1
    journal = linking.Journal(arguments.state)
    _warn_unfinished(journal)
    left_out = Unsynced(Settings(arguments.state), journal)
    if notes.left_behind(vnsaves, Settings(arguments.state).device_id, game, library.games, journal, left_out.names):
        print(say("cli.its_saves_were_entrusted_before", game=game.name))
        return 1
    own = left_out.names(linking.folder_name(game.name))
    plan = linking.make_plan(game, source, vnsaves, left_out=own)
    taken = syncthing.folder_problem(syncthing.connect, source) or (
        syncthing.arrival_problem(syncthing.connect, plan.target.name) if plan.empty else "")
    if taken:
        plan.problems.append(taken)
    undecided = plan.warning and not arguments.despite_cloud
    if undecided:
        plan.problems.append(_despite_cloud())
    print("%s  [%d]" % (game.name, game.app_id))
    for number, step in enumerate(plan.steps(), 1):
        print("  %d. %s" % (number, _short_text(step)))
    for note in plan.notes:
        print("  " + say("cli.note", note=_short_text(note)))
    for problem in plan.problems:
        print("  " + say("cli.problem_2", problem=_short_text(problem)))
    if not arguments.apply:
        print(_preview())
        return 1 if plan.problems else 0
    if taken or undecided:
        return 1
    entry = linking.link(game, source, vnsaves, journal, cloud_ok=arguments.despite_cloud, left_out=own)
    print("\n" + say("cli.linked_your_original_saves_are_kept_in", folder=_short(entry["backup"])))
    store.clear(game.name)
    _keep_listed(arguments, game, library)
    _publish(arguments, vnsaves, library)
    return 0


def move_folder(arguments):
    """List the folders that were synced by hand before, or move the saves of one."""
    library, settings = _open_library(arguments), Settings(arguments.state)
    if library is None:
        return 1
    if settings.vnsaves is None:
        print(say("cli.the_synced_folder_is_not_set_up"))
        return 1
    made = backend.Backend(library.root, arguments.state)
    made.library = library
    found, others = made.older_folders()
    wanted = saves.plain(arguments.name or "")
    fits = [old for old in found if wanted in saves.plain(old.name)
            or old.game and _matches(old.game, arguments.name or "")]
    if arguments.name and len(fits) == 1 and not fits[0].problem:
        change = made.move(fits[0].id)
        print(say("cli.syncthing_folder", game=change.title, folder=fits[0].name))
        for number, step in enumerate(change.steps, 1):
            print("  %d. %s" % (number, step))
        for note in change.notes:
            print("  " + say("cli.note", note=note))
        for problem in change.problems:
            print("  " + say("cli.problem_2", problem=problem))
        if change.problems or not arguments.apply:
            print(_preview() if not arguments.apply else "\n" + say("common.nothing_was_changed"))
            return 1 if change.problems else 0
        print("\n" + change.action())
        _publish(arguments, settings.vnsaves, library)
        return 0
    for old in fits:
        print("\n" + (say("cli.syncthing_folder_2", game=old.game.name, folder=old.name) if old.game
                      else say("cli.not_one_game_syncthing_folder", folder=old.name)))
        print("  %s" % _short(old.path))
        print("  " + (say("cli.leave_alone", reason=_short_text(old.problem)) if old.problem
                      else say("cli.can_be_moved")))
    print("\n" + say("cli.other_syncthing_folders_hold_no_saves_of", count=others))
    print(say("common.nothing_was_changed"))
    return 1 if arguments.name else 0


def rename_folder(arguments):
    """Switch from the old name of the synced folder to the new one."""
    client, settings = syncthing.connect(), Settings(arguments.state)
    journal, games = linking.Journal(arguments.state), []
    if settings.vnsaves is not None:
        library = _open_library(arguments)  # to see if a linked game is open
        games = library.games if library else []
    plan = rename.make_plan(client)
    disk = relocate.make_plan(client, settings, journal, games)
    print(about(syncthing.LABEL, _short((plan.old or plan.new or {}).get("path"))))
    problems = plan.problems + [p for p in disk.problems if p not in plan.problems]
    for problem in problems:
        print("  " + say("cli.problem_2", problem=_short_text(problem)))
    if problems:
        return 1
    if not plan.steps and not disk.steps:
        print("  " + say("cli.the_new_name_is_used_everywhere_already"))
        return 0
    for number, step in enumerate(plan.steps + disk.steps, 1):
        print("  %d. %s" % (number, _short_text(step)))
    print("  " + say("cli.no_save_is_copied_changed_or_deleted"))
    if not arguments.apply:
        print(_preview())
        return 0
    if plan.steps:
        rename.apply(client, plan)
    if disk.steps:
        relocate.apply(client, settings, journal, games)
        print("\n" + say("cli.the_folder_is_now", folder=_short(disk.new)))
    print("\n" + sentences(say("cli.done_on_this_device"), say("cli.saves_sync_again_once_the_other_devices")
                           if plan.steps else say("cli.the_name_on_the_disk_is_this")))
    return 0


def _find_offers(arguments, library):
    settings = Settings(arguments.state)
    if settings.vnsaves is None:
        print(say("cli.the_synced_folder_is_not_set_up"))
        return None
    return migrate.offers(settings, library.games, syncthing.connect,
                          linking.Journal(arguments.state))


def show_offers(arguments):
    library = _open_library(arguments)
    offers = None if library is None else _find_offers(arguments, library)
    if offers is None:
        return 1
    for offer in offers:
        print("\n" + say("cli.from", game=offer.title, device=offer.device))
        if offer.game:
            print("  " + say("cli.game_here_found_by", game=offer.game.name, id=offer.game.app_id, how=offer.how))
        if offer.source:
            state = "" if offer.source.exists() else "  " + say("cli.does_not_exist_here")
            if links.points_to(offer.source, offer.target):
                state = "  " + say("cli.already_linked")
            print("  " + say("cli.folder_2", folder=_short(offer.source), note=state))
        if offer.problem:
            print("  " + say("cli.problem_2", problem=offer.problem))
    if not offers:
        print(say("cli.no_other_device_shares_a_game_yet"))
    print("\n" + say("common.nothing_was_changed"))
    return 0


def accept_saves(arguments):
    if Settings(arguments.state).left:
        print(backend.turned_off())
        return 1
    library = _open_library(arguments)
    offers = None if library is None else _find_offers(arguments, library)
    if offers is None:
        return 1
    wanted = saves.plain(arguments.name)
    found = {}
    for offer in offers:
        if wanted in saves.plain(offer.title) or (
                offer.game and _matches(offer.game, arguments.name)):
            found.setdefault(offer.target, offer)
    if not found:  # saves that were entrusted here before
        settings, journal = Settings(arguments.state), linking.Journal(arguments.state)
        left_out = Unsynced(settings, journal)
        for game in library.games:
            offer = game.folder and _matches(game, arguments.name) and notes.left_behind(
                settings.vnsaves, settings.device_id, game, library.games, journal, left_out.names)
            if offer:
                found[offer.target] = offer
    if len(found) != 1:
        print(say("cli.that_name_fits_games_from_your_other", count=len(found)))
        return 1
    offer = list(found.values())[0]
    game, source = offer.game, offer.source
    if arguments.game:
        games = [g for g in library.games if g.folder and _matches(g, arguments.game)]
        if len(games) != 1:
            print(say("cli.the_name_after_game_fits_games_here", count=len(games)))
            return 1
        game = games[0]
        source = offer.source if offer.before else notes.local_folder(offer.entry, game)
    source = arguments.folder or source
    if game is None or source is None:
        print(about(offer.title, offer.problem or say("cli.its_save_folder_is_not_known_here")))
        print(say("cli.use_game_to_name_the_game_on"))
        return 1

    journal = linking.Journal(arguments.state)
    _warn_unfinished(journal)
    choices = dict(keep=arguments.keep, create=arguments.create)
    left_out = Unsynced(Settings(arguments.state), journal)
    old = None if arguments.folder or arguments.game else offer.old
    own, check = left_out.names(offer.target.name), None
    if old:
        check = migrate.check(syncthing.connect(), old, offer.target.name, first=False)
        own |= set(check.left_out)
        waiting = migrate.accept_problem(old, library.games, GameList(
            Settings(arguments.state), journal).here(library.games)) or sentences(*check.problems)
    else:
        waiting = syncthing.folder_problem(syncthing.connect, source)
    plan = linking.make_accept_plan(game, source, offer.target, **choices, unsynced=own,
                                    old=old.id if old else "")
    waiting = waiting or syncthing.arrival_problem(syncthing.connect, offer.target.name)
    if waiting:
        plan.problems.append(waiting)
    undecided = plan.warning and not arguments.despite_cloud
    if undecided:
        plan.problems.append(_despite_cloud())
    print("%s  [%d]" % (game.name, game.app_id) if offer.before else
          say("cli.from_2", game=game.name, id=game.app_id, device=offer.device))
    for note in plan.notes + (check.notes if check else []):
        print("  " + note)
    if not plan.problems:
        steps = plan.steps()
        if old:
            steps.insert(0, say("common.pause_the_syncthing_folder_on_this_device", folder=old.name))
        for number, step in enumerate(steps, 1):
            print("  %d. %s" % (number, _short_text(step)))
    for problem in plan.problems:
        print("  " + say("cli.problem_2", problem=_short_text(problem)))
    if not arguments.apply:
        print(_preview())
        return 1 if plan.problems else 0
    if waiting or undecided:
        return 1
    if old:
        entry = migrate.accept(syncthing.connect, arguments.state, journal, left_out, offer,
                               check.left_out, cloud_ok=arguments.despite_cloud, **choices)
    else:
        entry = linking.accept(
            game, source, offer.target, journal, cloud_ok=arguments.despite_cloud, again=offer.record,
            unsynced=left_out.prepare(syncthing.connect, offer.target.name), **choices)
    print("\n" + say("cli.linked"))
    for kept in (entry["backup"], entry["aside"]):
        if kept:
            print(say("common.kept_as_a_backup", folder=_short(kept)))
    _keep_listed(arguments, game, library)
    _publish(arguments, offer.target.parent, library)
    return 0


def _progress(text):
    """Print how far it is, every 5 percent."""
    shown = [-1]

    def report(done, size):
        step = done * 20 // max(size, 1)
        if step > shown[0]:
            shown[0] = step
            print("  %s %d%%" % (text, step * 5), flush=True)
    return report


def send_game(arguments):
    """Show what would be sent to another device, and with --apply send it."""
    library = _open_library(arguments)
    if library is None:
        return 1
    if arguments.installer:
        title, exe = arguments.name, arguments.installer
        folder = arguments.folder or Path(exe).absolute().parent
    else:
        games = [g for g in library.games if g.folder and g.exe and _matches(g, arguments.name)]
        if len(games) != 1:
            print(say("cli.that_name_fits_games_that_were_added", count=len(games)))
            for game in games[:10]:
                print("  " + game.name)
            return 1
        title, exe, folder = games[0].name, games[0].exe, arguments.folder or games[0].folder
    settings = Settings(arguments.state)
    transfer = settings.transfer
    if arguments.apply and transfer is None:
        print(say("cli.the_transfer_folder_is_not_set_up"))
        return 1
    plan = packing.make_plan(title, folder, exe, transfer, settings.vnsaves,
                             installer=bool(arguments.installer), name=arguments.as_name or "",
                             send=arguments.include, others=library.games)
    print(say("common.its_installer", game=plan.title) if arguments.installer else plan.title)
    print("  " + say("cli.from_3", folder=_short(plan.source)))
    print("  " + say("cli.exe_2", program=plan.exe or _short(exe)))
    print("  " + say("cli.folder_on_the_other_device", folder=plan.folder))
    print("  " + say("cli.sends_files", count=len(plan.files), size=formats.size(plan.size)))
    for why, heading in ((packing.SAVES, say("common.saves_never_sent")),
                         (packing.MAYBE, say("cli.looks_like_saves_so_it_is_left")),
                         (packing.PC_ONLY, say("cli.only_needed_on_the_pc")),
                         (packing.LINK, say("common.links_never_followed")),
                         (packing.SYNCTHING, say("common.belongs_to_syncthing"))):
        items = [item for item in plan.left_out if item.why == why]
        if items:
            print("\n  " + heading)
        for item in items:
            newest = time.strftime("%Y-%m-%d %H:%M", time.localtime(item.newest)) if item.newest else ""
            size = formats.size(item.size)
            print("    " + with_more(
                item.path, say("cli.link_to", folder=_short(item.target)) if item.target else
                say("cli.newest", files=count(item.files, "files"), size=size, time=newest)
                if newest else say("cli.text", files=count(item.files, "files"), size=size)))
    for text in plan.warnings:
        print("\n  " + say("cli.careful", warning=_short_text(text)))
    for text in plan.problems:
        print("\n  " + say("cli.problem", problem=_short_text(text)))
    if not arguments.apply:
        print("\n" + sentences(say("cli.this_is_only_a_preview_nothing_was"),
                               "" if plan.problems else say("cli.add_apply_to_send_it")))
        return 1 if plan.problems else 0
    if plan.problems:
        print("\n" + say("cli.not_sent"))
        return 1
    print()
    path = packing.pack(plan, transfer, settings.device()["id"], arguments.state, _progress(say("common.copied")))
    print("\n" + say("cli.done_it_is_in_syncthing_sends_it", folder=_short(path)))
    return 0


def _packages(settings):
    """Return the packages that other devices sent, and the problems with any of them."""
    found, problems = [], []
    for path in packing.packages(settings.transfer):
        try:
            package = packing.read(path)
        except linking.LinkError as error:
            problems.append(str(error))
            continue
        if package is None:
            problems.append(say("cli.is_arriving_its_list_of_files_is", game=path.name))
        elif package.device != settings.device_id:
            found.append(package)
    return found, problems


def _sender(settings, package):
    vnsaves = settings.vnsaves
    names = {note["id"]: note["device"] for note in notes.read_others(vnsaves, settings.device_id)} \
        if vnsaves and vnsaves.is_dir() else {}
    return names.get(package.device, say("devices.another"))


def show_arrived(arguments):
    settings = Settings(arguments.state)
    if settings.transfer is None or not settings.transfer.is_dir():
        print(say("cli.the_transfer_folder_is_not_set_up"))
        return 1
    found, problems = _packages(settings)
    for package in found:
        there, size = packing.arrived(package)
        about = {"game": package.title, "device": _sender(settings, package),
                 "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(package.sent))}
        print(say("cli.its_installer_from_sent", **about)
              if package.kind == packing.INSTALLER else say("cli.from_sent", **about))
        print("  " + (say("cli.complete_install_it_with_install_game", size=formats.size(size))
                      if there == size else say("cli.still_arriving_of", done="%.2f" % (there / 1e9),
                                                size=formats.size(size))))
    for problem in problems:
        print(say("cli.problem", problem=problem))
    if not found and not problems:
        print(say("cli.no_games_from_other_devices_are_here"))
    print("\n" + say("common.nothing_was_changed"))
    return 0


def install_game(arguments):
    """Install a game that another device sent. Its entry waits for a restart of Steam."""
    settings = Settings(arguments.state)
    if settings.transfer is None or not settings.transfer.is_dir():
        print(say("cli.the_transfer_folder_is_not_set_up"))
        return 1
    root = arguments.steam or steam.find_steam()
    if not root or not Path(root).is_dir():
        print(sentences(steam.not_found(), say("cli.use_steam_to_give_its_folder")))
        return 1
    changes = steamchanges.SteamChanges(root, arguments.state)
    if arguments.apply:
        for outcome in installing.recover(changes, arguments.state):
            print(_short_text(outcome))
    found, problems = _packages(settings)
    fits = [p for p in found if saves.plain(arguments.name) in saves.plain(p.title)
            or saves.plain(arguments.name) in saves.plain(p.folder)]
    if len(fits) != 1:
        print(say("cli.that_name_fits_games_from_other_devices", count=len(fits)))
        for package in fits[:10]:
            print("  " + package.title)
        for problem in problems:
            print(say("cli.problem", problem=problem))
        return 1
    package = fits[0]
    place = arguments.to or settings.games or Path(root) / "steamapps" / "common"
    plan = installing.make_plan(package, place, changes, settings.transfer, settings.vnsaves,
                                arguments.account or "", arguments.title or "", arguments.japanese,
                                not arguments.no_sync, leproc=arguments.japanese and (
                                    changes.locale_emulator() or settings.locale_emulator),
                                older=arguments.older_graphics)
    print(say("cli.from", game=plan.title, device=_sender(settings, package)))
    print("  " + say("cli.goes_to", folder=_short(plan.target)))
    print("  " + say("cli.exe_3", program=package.exe))
    if plan.shortcut:
        print("  " + (say("common.launch_options", options=plan.shortcut.options) if plan.shortcut.options
                      else say("common.launch_options_none")))
    print("  " + (say("common.sync_its_saves_yes_once_you_have") if plan.sync else say("common.sync_its_saves_no")))
    for number, step in enumerate(plan.steps(), 1):
        print("  %d. %s" % (number, _short_text(step)))
    for note in plan.notes:
        print("  " + say("cli.note", note=note))
    for problem in plan.problems:
        print("  " + say("cli.problem_2", problem=_short_text(problem)))
    if not arguments.apply:
        print(_preview())
        return 1 if plan.problems else 0
    if plan.problems:
        print("\n" + say("cli.not_installed"))
        return 1
    print()
    installing.install(plan, changes, arguments.state, _progress(say("cli.copied_and_checked")))
    settings.games = place
    print("\n" + say("cli.done_waits_for_a_restart_of_steam", game=plan.title))
    return 0


def ignore_game(arguments):
    library = _open_library(arguments)
    if library is None:
        return 1
    games = [g for g in library.games if g.folder and _matches(g, arguments.name)]
    if len(games) != 1:
        print(say("cli.that_name_fits_games_be_more_exact", count=len(games)))
        for game in games[:10]:
            print("  " + game.name)
        return 1
    game, settings = games[0], Settings(arguments.state)
    print("%s  [%d]" % (game.name, game.app_id))
    print("  " + (say("cli.the_helper_will_ask_about_this_game") if arguments.stop
                  else say("cli.the_helper_will_no_longer_ask_about")))
    if not arguments.apply:
        print(_preview())
        return 0
    settings.choose(game, None if arguments.stop else IGNORE)
    attention.Store(arguments.state).clear(game.name)
    if settings.vnsaves is not None and settings.vnsaves.is_dir():
        _publish(arguments, settings.vnsaves, library)
    return 0


def run_helper(arguments):
    root = arguments.steam or steam.find_steam()
    if not root or not Path(root).is_dir():
        print(sentences(steam.not_found(), say("cli.use_steam_to_give_its_folder")))
        return 1

    def report(text):
        print("%s  %s" % (time.strftime("%H:%M:%S"), _short_text(text)), flush=True)

    if not arguments.apply:
        print(say("cli.preview_the_helper_only_says_what_it"))
    print(say("cli.press_ctrl_c_to_stop_it"), flush=True)
    try:
        helper.Helper(root, arguments.state, arguments.apply, report).run()
    except KeyboardInterrupt:
        print(say("cli.the_helper_was_stopped"))
    return 0


def open_window(arguments):
    """Open only the window, or the tray icon with the helper."""
    if deck.has_qt(arguments.state):
        sys.path.append(str(deck.qt_folder(arguments.state)))
    try:
        from . import tray, window
    except ImportError as error:
        if not (error.name or "").startswith(("PySide6", "shiboken6")):
            raise
        print(say("cli.the_window_needs_qt_install_it_with")
              if startup.system() == "win32" else say("cli.the_window_needs_qt_run_install"))
        return 1
    if startup.refuses_links():
        return window.explain_refused_links()
    if arguments.command == "tray":
        return tray.run(arguments.steam, arguments.state, arguments.preview, arguments.open)
    root = arguments.steam or steam.find_steam()
    if not root or not Path(root).is_dir():
        print(sentences(steam.not_found(), say("cli.use_steam_to_give_its_folder")))
        return 1
    return window.run(root, arguments.state, arguments.preview)


def _install_steps(state, has_qt):
    steps = [say("common.copy_this_version_of_the_app_to", folder=_short(deck.qt_folder(state).with_name("app")))]
    if not has_qt:
        steps.insert(0, say("cli.download_qt_from_pypi_org_81_mb", version=deck.QT_VERSION,
                            note=_short(deck.qt_folder(state))))
    return steps + [say("cli.add_shiroha_chan_to_the_application_menu"),
                    say("common.start_the_helper_now_and_at_every")]


def _helper_note():
    return say("cli.the_helper_only_looks_after_the_games")


def _steam_step():
    return say("cli.add_shiroha_chan_to_steam_so_that")


def _renew_pictures(in_steam):
    """Let the new pictures of the app's own entry wait for a restart of Steam. The caller holds the lock for
    changes. Returns what to say about it."""
    try:
        in_steam.renew_pictures()
    except (linking.LinkError, vdf.VdfError, OSError) as error:
        return sentences(say("cli.the_new_pictures_are_not_in_steam"), _short_text(str(error)))
    return say("cli.the_new_pictures_come_the_next_time")


def _add_to_steam(in_steam):
    """Let the app wait for a restart of Steam. The caller holds the lock for changes. Returns why that is
    not possible, or an empty text."""
    try:
        in_steam.add()
    except (linking.LinkError, vdf.VdfError, OSError) as error:
        return str(error)
    return ""


def _finish_in_steam(state, in_steam):
    """Let the helper put the app into Steam, now or later. Returns how it went."""
    try:
        if in_steam.steam_is_open():
            if not deck.ask(say("cli.restart_steam_now_to_add_shiroha_chan"), say("cli.restart_steam"),
                            say("common.later")):
                return say("cli.it_is_added_to_steam_the_next")
            with lock("changes", state, patience=30):  # the helper may just have started its work
                in_steam.restart()
        print("\n" + say("cli.adding_it_to_steam_this_can_take"), flush=True)
        return in_steam.outcome()
    except (linking.LinkError, BusyError, vdf.VdfError, OSError) as error:
        return sentences(say("cli.it_is_not_in_steam_yet"), _short_text(str(error)))


def ask_to_install(arguments):
    """Install the app on a Steam Deck with buttons to press, for the file that is double-clicked."""
    state = arguments.state
    has_qt, problems = deck.has_qt(state), deck.problems(state)
    if problems:
        deck.tell(say("cli.shiroha_chan_cant_be_installed_now") + "\n\n" + "\n".join(problems), wrong=True)
        return 1
    now, in_steam = startup.state(state), app_in_steam.AppInSteam(state)
    installed, missing = has_qt and now == startup.ON, in_steam.is_missing()
    old_pictures = in_steam.old_pictures() is not None
    in_steam_step = _steam_step() if missing else say("cli.give_the_entry_in_steam_the_new_pictures")
    text = say("cli.this_version_of_shiroha_chan_is_already")
    if not installed or missing and not in_steam.is_waiting() or old_pictures:
        steps = ([] if installed else _install_steps(state, has_qt)) + [in_steam_step] * (missing or old_pictures)
        if now == startup.OLD:
            steps.insert(0, say("cli.replace_the_version_of_the_app_that"))
        if not deck.ask("%s\n\n%s" % (text, in_steam_step) if installed else "\n\n".join((
                say("cli.install_shiroha_chan_on_this_steam_deck"),
                "\n".join("%d. %s" % line for line in enumerate(steps, 1)), _helper_note(),
                say("cli.it_needs_no_password"))), say("common.install") if not installed else
                        say("common.add_it") if missing else say("common.continue"), say("common.cancel")):
            print("\n" + say("common.nothing_was_changed"))
            return 0
        print("\n" + say("cli.installing_this_window_closes_by_itself"), flush=True)
        try:
            with lock("changes", state):
                if not has_qt:
                    deck.install_qt(state)
                if not installed:
                    startup.enable(state)
                if missing:
                    in_steam.problem = _add_to_steam(in_steam)
                renewed = _renew_pictures(in_steam) if old_pictures else ""
        except (linking.LinkError, BusyError, OSError) as error:
            deck.tell(say("cli.shiroha_chan_was_not_installed") + "\n\n" + _short_text(str(error)), wrong=True)
            return 1
        text = say("cli.shiroha_chan_is_installed_you_find_it")
        if renewed:
            text += "\n\n" + renewed
    if in_steam.problem:
        text += "\n\n" + sentences(say("common.it_was_not_added_to_steam"), _short_text(in_steam.problem))
    elif missing:
        text += "\n\n" + _finish_in_steam(state, in_steam)
    print("\n" + text)
    if deck.ask(text, say("cli.open_it_now"), say("cli.close")):
        deck.open_app(state)
    return 0


def uninstall_app(arguments):
    """Uninstall the app itself. Its own window shows what happens, and asks."""
    state, root = arguments.state, arguments.steam or steam.find_steam()
    if not (root and Path(root).is_dir()):
        root = None  # then saves can't be given back, but the rest goes
    windows = startup.system() == "win32"
    removal = removing.Removal(root, state, preview=arguments.preview or not (arguments.ask or arguments.really))  # it takes the lock itself
    if not arguments.ask:
        plan = removal.plan()
        for number, step in enumerate(plan.steps, 1):
            print("  %d. %s" % (number, _short_text(step)))
        for problem in plan.problems:
            print("  " + say("cli.problem_2", problem=_short_text(problem)))
        for note in plan.notes:
            print("  " + say("cli.note", note=note))
        if windows and arguments.really:
            print("\n" + say("removing.use_the_settings_of_windows"))
            return 1
        if removal.preview or plan.problems:
            print(_preview() if removal.preview else "\n" + say("common.nothing_was_changed"))
            return 1 if plan.problems else 0
        removal.carry_out(plan)
        print("\n" + removal.delete())
        return 0
    if deck.has_qt(state):
        sys.path.append(str(deck.qt_folder(state)))
    from . import removing_window
    chosen = removing_window.run(removal)
    if chosen is None:
        return 0
    text = removal.delete(*chosen)  # the window is gone, because the app can't load anything after this
    if windows:
        if arguments.left:
            arguments.left.write_text(text, encoding="utf-8-sig")  # the setup program shows it at the end
        return removing.APPROVED
    deck.tell(text)
    return 0


def change_login(arguments):
    """For the Windows setup program: start this copy of the app at login, or not."""
    if startup.system() != "win32":
        print(say("cli.this_command_is_only_for_windows"))
        return 1
    if arguments.when == "on":
        with lock("changes", arguments.state):
            startup.enable(arguments.state)
    else:  # without the lock: the uninstaller has deleted the app's folder already, and it would make a new one
        startup.disable(only_own=True)
    return 0


def install_on_deck(arguments):
    """Install or update the app on a Steam Deck."""
    if startup.system() != "linux":
        print(say("cli.this_command_is_only_for_the_steam"))
        return 1
    if arguments.ask:
        return ask_to_install(arguments)
    state = arguments.state
    has_qt, problems = deck.has_qt(state), deck.problems(state)
    in_steam = app_in_steam.AppInSteam(state)
    installed, missing = has_qt and not problems and startup.state(state) == startup.ON, in_steam.is_missing()
    old_pictures = in_steam.old_pictures() is not None
    if installed:
        print(say("cli.this_version_is_already_installed_and_the"))
        if (not missing or in_steam.is_waiting()) and not old_pictures:
            return 0
    steps = ([] if installed else _install_steps(state, has_qt)) + [_steam_step()] * missing + [
        say("cli.give_the_entry_in_steam_the_new_pictures")] * old_pictures
    for number, step in enumerate(steps, 1):
        print("  %d. %s" % (number, step))
    print("  " + say("cli.note", note=_helper_note()))
    for problem in problems:
        print("  " + say("cli.problem_2", problem=problem))
    if not arguments.apply:
        print(_preview())
    if problems or not arguments.apply:
        return 1 if problems else 0
    if not has_qt:
        print(say("cli.downloading"), flush=True)
        deck.install_qt(state)
    if not installed:
        startup.enable(state)
    print("\n" + say("cli.done_the_helper_is_running_the_window"))
    problem = missing and _add_to_steam(in_steam) or in_steam.problem
    if problem:
        print(sentences(say("common.it_was_not_added_to_steam"), _short_text(problem)))
    elif missing:
        print(say("cli.it_is_added_to_steam_the_next_2"))
    if old_pictures:
        print(_renew_pictures(in_steam))
    return 0


def show_status(arguments):
    settings = Settings(arguments.state)
    vnsaves = settings.vnsaves
    if vnsaves is None or not vnsaves.is_dir():
        print(say("cli.the_synced_folder_is_not_set_up"))
        return 1
    library = _open_library(arguments)
    if library is None:
        return 1
    print(say("cli.synced_folder", folder=_short(vnsaves)))
    config = arguments.syncthing or syncthing.find_config()
    try:
        if config is None:
            raise syncthing.SyncthingError(say("cli.syncthing_was_not_found_on_this_device"))
        client = syncthing.Client(config)
        problem = syncthing.trouble(lambda: client)
        if problem:
            raise syncthing.SyncthingError(problem)
        for device in syncthing.device_states(client):
            seen = say("cli.connected") if device["connected"] else say("common.never_seen") if device["last_seen"] is None else say("common.last_seen", time=time.strftime("%Y-%m-%d %H:%M", time.localtime(device["last_seen"])))
            print("  " + (say("cli.changes_still_to_send", device=device["name"], seen=seen, count=device["missing"])
                          if device["missing"]
                          else say("cli.has_all_saves", device=device["name"], seen=seen)))
    except syncthing.SyncthingError as error:
        print("  " + say("cli.problem_2", problem=error))
    journal = linking.Journal(arguments.state)
    linked = notes.entries_in(vnsaves, journal)
    print("\n" + say("cli.linked_here", count=len(linked)))
    for entry in linked:
        print("  " + entry["game"])
    items = attention.shared(attention.Store(arguments.state), journal, migrate.offers(
        settings, library.games, syncthing.connect, journal), settings,
        GameList(settings, journal).here(library.games)) + attention.conflicts(vnsaves) \
        + attention.updates(settings, arguments.state) \
        + attention.newer(vnsaves, settings.device_id) \
        + attention.from_others(vnsaves, settings.device_id)
    print("\n" + say("cli.needs_attention", count=len(items)))
    for item in items:
        print("  %s\n      %s" % (say("cli.on", game=item.game, device=item.device) if item.device
                                  else item.game, item.text))
        if _hint(item.kind):
            print("      " + (say("cli.run_there", command=_hint(item.kind)) if item.device
                              else say("cli.run", command=_hint(item.kind))))
    print("\n" + say("common.nothing_was_changed"))
    return 0


def run_selftest(arguments):
    print(say("cli.trying_every_kind_of_change_on_mock"))
    try:
        selftest.run(arguments.folder)
    except (AssertionError, linking.LinkError, OSError) as error:
        print(say("cli.failed", problem=_short_text(str(error))))
        return 1
    print("\n" + say("cli.all_passed_the_mock_folders_were_removed"))
    return 0


def _find_link(arguments, journal):
    """Return (link made by the app, its game, library) for a name, or Nones."""
    _warn_unfinished(journal)
    active = journal.active_links()
    library = _open_library(arguments)
    titles = {g.name for g in library.games if _matches(g, arguments.name)} if library else set()
    wanted = saves.plain(arguments.name)
    found = [e for e in active if wanted in saves.plain(e["game"]) or e["game"] in titles]
    if len(found) != 1:
        print(say("cli.that_name_fits_links_made_by_the", count=len(found)))
        for entry in active:
            print("  " + entry["game"])
        return None, None, library
    entry = found[0]
    print(entry["game"])
    game = linking.game_of(entry, library.games) if library else None
    if game:  # one from Steam can start another exe
        made = backend.Backend(library.root, arguments.state)
        game = made.played(game)
    return entry, game, library


def _not_in_steam():
    return "\n" + say("cli.the_game_is_not_in_steam_any")


def _file_time(value):
    size, when = value
    return say("cli.text_2", time=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(when)),
               size="%.1f KB" % (size / 1000))


def _print_conflicts(folder, found):
    owners = syncthing.conflict_owners(syncthing.connect, folder, found)[1]
    for item, (now, aside) in zip(found, owners):
        print("  " + item.original)
        time_now = _file_time(item.current) if item.current else say("cli.deleted")
        print("    " + (say("cli.current_from", time=time_now, device=now) if now
                        else say("cli.current", time=time_now)))
        print("    " + (say("cli.copy_from", time=_file_time(item.other), device=aside) if aside
                        else say("cli.copy", time=_file_time(item.other))))
        print("             %s" % item.copy)


def show_conflicts(arguments):
    vnsaves = Settings(arguments.state).vnsaves
    if vnsaves is None or not vnsaves.is_dir():
        print(say("cli.the_synced_folder_is_not_set_up"))
        return 1
    found = {folder.name: history.conflicts(folder) for folder in notes.game_folders(vnsaves)}
    for name, items in found.items():
        if items:
            print("\n" + about(name, count(len(items), "conflict_copies")))
            _print_conflicts(name, items)
    if not any(found.values()):
        print(say("cli.there_are_no_conflicts"))
    print("\n" + say("common.nothing_was_changed"))
    return 0


def resolve_conflicts(arguments):
    journal = linking.Journal(arguments.state)
    entry, game, _ = _find_link(arguments, journal)
    if entry is None:
        return 1
    found = history.conflicts(entry["target"])
    if not found:
        print("  " + say("cli.there_are_no_conflicts"))
        return 0
    chosen = history.choose(found, arguments.file)
    _print_conflicts(Path(entry["target"]).name, chosen)
    picks = [(conflict, arguments.keep) for conflict in chosen]
    problem = history.resolve_problem(picks)
    if problem and len(chosen) > 1:
        problem = sentences(problem, say("cli.name_it_with_file"))
    if game is None:
        print(_not_in_steam())
        return 1
    problems = [problem] if problem else linking.change_problems(entry, game)
    if not problems:
        print("  " + say("cli.1_keep_a_backup_of_all_current",
                         folder=_short(linking.backups_folder(Path(entry["target"])))))
        print("  2. " + (
            say("cli.use_the_copy_of_files_and_take", count=len(chosen))
            if arguments.keep == "copy" else
            say("cli.use_the_current_one_of_files_and", count=len(chosen))))
    return _finish_change(arguments, problems, lambda: history.resolve(
        entry, picks, journal, game))


def _finish_change(arguments, problems, action):
    for problem in problems:
        print("  " + say("cli.problem_2", problem=_short_text(problem)))
    if not arguments.apply:
        print(_preview())
        return 1 if problems else 0
    if problems:
        return 1
    done = action()
    print("\n" + say("cli.done_all_saves_from_before_are_kept", folder=_short(done["backup"])))
    return 0


def restore_saves(arguments):
    journal = linking.Journal(arguments.state)
    entry, game, _ = _find_link(arguments, journal)
    if entry is None:
        return 1
    moments = history.moments(entry["target"])
    if not moments:
        print("  " + say("cli.this_device_has_kept_no_older_saves"))
        return 0
    if arguments.version is None:
        print("  " + say("cli.saves_that_can_be_restored_newest_first"))
        for moment in moments:
            print("  " + say("cli.version", id=moment.id))
            about = {"count": len(moment.files),
                     "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(moment.newest))}
            print("      " + (say("cli.backup_by_the_app_files_newest", **about) if moment.whole
                              else say("cli.before_a_sync_files_newest", **about)))
        print("\n" + say("common.nothing_was_changed"))
        return 0
    moment = next((m for m in moments if m.id == arguments.version), None)
    if moment is None:
        print("  " + say("cli.there_is_no_version_with_that_id"))
        return 1
    if game is None:
        print(_not_in_steam())
        return 1
    problems = linking.change_problems(entry, game)
    unsynced = Unsynced(Settings(arguments.state), journal).names(Path(entry["target"]).name)
    back, away = history.changes(entry["target"], moment, unsynced)
    if not back and not away:
        problems.append(say("common.the_saves_are_already_the_same_as"))
    if not problems:
        print("  " + say("cli.1_keep_a_backup_of_all_current",
                         folder=_short(linking.backups_folder(Path(entry["target"])))))
        print("  " + say("cli.2_put_back_files", count=len(back)))
        for name in back:
            print("       " + with_more(name, _file_time(history.size_and_time(moment.files[name]))))
        if away:
            print("  3. " + say("cli.take_newer_files_out_of_the_synced", count=len(away), files=commas(away)))
        print("  " + say("common.your_other_devices_get_these_saves_too"))
    return _finish_change(arguments, problems, lambda: history.restore(
        entry, moment, journal, game, unsynced=unsynced))


def undo_link(arguments):
    journal = linking.Journal(arguments.state)
    entry, game, library = _find_link(arguments, journal)
    if entry is None:
        return 1
    if library is None:
        return 1
    made = backend.Backend(library.root, arguments.state)
    made.library = library
    made.journal.know(library.games)
    change = made.unlink(entry["game"]) if game else made.let_go(entry["id"])
    for number, step in enumerate(change.steps, 1):
        print("  %d. %s" % (number, step))
    for note in change.notes:
        print("  " + say("cli.note", note=note))
    for problem in change.problems:
        print("  " + say("cli.problem_2", problem=problem))
    if change.problems or not arguments.apply:
        print(_preview() if not arguments.apply else "\n" + say("common.nothing_was_changed"))
        return 1 if change.problems else 0
    print("\n" + sentences(say("cli.done"), change.action()))
    _publish(arguments, Path(entry["target"]).parent, library)
    return 0


def recover_changes(arguments):
    journal, moving = linking.Journal(arguments.state), migrate.interrupted(arguments.state)
    if not journal.unfinished() and not moving:
        print(say("cli.nothing_is_unfinished"))
        return 0
    _warn_unfinished(journal)
    if moving:
        print(say("cli.unfinished_moving_the_syncthing_folder", folder=moving))
    if not arguments.apply:
        print(_preview())
        return 0
    for outcome in linking.recover(journal):
        print(_short_text(outcome))
    outcome = migrate.recover(syncthing.connect, arguments.state, journal)
    if outcome:
        print(outcome)
    return 1 if journal.unfinished() else 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(prog="shiroha", description=say("common.shiroha_chan"))
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, action, text in (
        ("games", show_games, say("cli.list_the_games_in_steam_changes_nothing")),
        ("saves", show_saves, say("cli.look_for_save_folders_changes_nothing")),
        ("cloud", show_cloud, say("cli.list_which_games_from_steam_use_steam")),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("name", nargs="?", help=say("cli.only_games_with_this_in_their_name"))
        command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
        command.set_defaults(action=action)
        if name == "saves":
            command.add_argument("--hours", type=float,
                                 help=say("cli.only_look_at_files_changed_in_the"))
            command.add_argument("--everywhere", action="store_true",
                                 help=say("cli.with_hours_also_show_changes_outside_the"))
    command = commands.add_parser("setup", help=say("cli.create_the_synced_folder_in_syncthing"))
    command.add_argument("folder", nargs="?", type=Path,
                         help=say("cli.where_the_synced_folder_goes_on_this"))
    command.add_argument("--share", action="append", default=[], metavar="DEVICE",
                         help=say("cli.name_of_a_device_to_share_it"))
    command.add_argument("--no-versions", action="store_true",
                         help=say("cli.keep_no_old_versions_of_saves_on"))
    command.add_argument("--syncthing", type=Path, help=say("cli.syncthings_config_xml_if_not_found"))
    command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.add_argument("--apply", action="store_true", help=say("cli.really_do_it"))
    command.set_defaults(action=set_up_vnsaves)

    command = commands.add_parser("setup-transfer", help=say("cli.create_the_folder_through_which_games_are"))
    command.add_argument("folder", nargs="?", type=Path, help=say("cli.where_it_goes_on_this_device"))
    command.add_argument("--share", action="append", default=[], metavar="DEVICE",
                         help=say("cli.name_of_a_device_that_gets_games"))
    command.add_argument("--syncthing", type=Path, help=say("cli.syncthings_config_xml_if_not_found"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.add_argument("--apply", action="store_true", help=say("cli.really_do_it"))
    command.set_defaults(action=set_up_transfer)

    command = commands.add_parser("rename-folder", help=say("cli.give_the_synced_folder_its_new_name"))
    command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
    command.add_argument("--apply", action="store_true", help=say("cli.really_do_it"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)
    command.set_defaults(action=rename_folder)
    command = commands.add_parser("move", help=say("cli.move_saves_that_you_synced_with_an"))
    command.add_argument("name", nargs="?", help=say("cli.the_game_or_the_folder_without_it"))
    command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
    command.add_argument("--apply", action="store_true", help=say("cli.really_do_it"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)
    command.set_defaults(action=move_folder)
    command = commands.add_parser("send", help=say("cli.send_a_game_to_the_devices_that"))
    command.add_argument("name", help=say("cli.part_of_the_games_name_with_installer"))
    command.add_argument("--folder", type=Path, help=say("cli.the_games_folder_if_it_is_not"))
    command.add_argument("--installer", type=Path, metavar="EXE",
                         help=say("cli.send_the_folder_of_this_installer_instead"))
    command.add_argument("--as", dest="as_name", metavar="NAME",
                         help=say("cli.another_name_for_its_folder_on_the"))
    command.add_argument("--include", action="append", default=[], metavar="FILE",
                         help=say("cli.send_this_too_although_it_looks_like"))
    command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.add_argument("--apply", action="store_true", help=say("cli.really_do_it"))
    command.set_defaults(action=send_game)
    command = commands.add_parser("arrived", help=say("cli.list_games_from_other_devices_changes"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.set_defaults(action=show_arrived)
    command = commands.add_parser("install-game", help=say("cli.install_a_game_from_another_device_preview"))
    command.add_argument("name", help=say("cli.part_of_the_games_name"))
    command.add_argument("--to", type=Path, metavar="FOLDER",
                         help=say("cli.the_folder_for_games_on_this_device"))
    command.add_argument("--title", help=say("cli.its_name_in_steam_if_not_the"))
    command.add_argument("--account", metavar="NUMBER", help=say("cli.the_steam_account_if_there_are_several"))
    command.add_argument("--japanese", action="store_true", help=say("cli.start_it_with_a_japanese_locale"))
    command.add_argument("--older-graphics", action="store_true",
                         help=say("cli.start_it_with_the_older_graphics_mode"))
    command.add_argument("--no-sync", action="store_true", help=say("cli.dont_sync_its_saves"))
    command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.add_argument("--apply", action="store_true", help=say("cli.really_do_it"))
    command.set_defaults(action=install_game)
    command = commands.add_parser("selftest", help=say("cli.try_linking_on_mock_folders_on_this"))
    command.add_argument("folder", nargs="?", type=Path, help=say("cli.where_to_put_the_mock_folders"))
    command.set_defaults(action=run_selftest)
    command = commands.add_parser("offers", help=say("cli.list_games_from_your_other_devices_changes"))
    command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.set_defaults(action=show_offers)
    for name, text in (("tray", say("cli.run_the_helper_with_an_icon_beside")),
                       ("window", say("cli.open_only_the_window"))):
        command = commands.add_parser(name, help=text)
        command.add_argument("--preview", action="store_true", help=say("cli.show_everything_change_nothing"))
        command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
        command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
        command.set_defaults(action=open_window, command=name)
        if name == "tray":
            command.add_argument("--open", action="store_true", help=say("cli.open_the_window_too"))
    command = commands.add_parser("install", help=say("cli.install_or_update_the_app_on_a"))
    how = command.add_mutually_exclusive_group()
    how.add_argument("--apply", action="store_true", help=say("cli.really_do_it"))
    how.add_argument("--ask", action="store_true", help=say("cli.show_the_steps_in_a_window_with"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.set_defaults(action=install_on_deck)
    command = commands.add_parser("uninstall", help=say("cli.uninstall_the_app_itself"))
    how = command.add_mutually_exclusive_group()
    how.add_argument("--apply", dest="really", action="store_true", help=say("cli.really_do_it"))
    how.add_argument("--ask", action="store_true", help=say("cli.show_the_steps_in_a_window_with"))
    command.add_argument("--preview", action="store_true", help=say("cli.show_everything_change_nothing"))
    command.add_argument("--left", type=Path, help=argparse.SUPPRESS)  # for the Windows setup program
    command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.set_defaults(action=uninstall_app)
    command = commands.add_parser("login", help=say("cli.for_the_windows_setup_program"))
    command.add_argument("when", choices=("on", "off"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.set_defaults(action=change_login)
    command = commands.add_parser("status", help=say("cli.show_devices_links_and_what_needs"))
    command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
    command.add_argument("--syncthing", type=Path, help=say("cli.syncthings_config_xml_if_not_found"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.set_defaults(action=show_status)
    command = commands.add_parser("conflicts", help=say("cli.list_conflict_copies_changes_nothing"))
    command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
    command.set_defaults(action=show_conflicts)
    for name, action, text in (
        ("accept", accept_saves, say("cli.use_saves_from_another_device_here")),
        ("link", link_saves, say("cli.move_a_games_saves_into_the_synced")),
        ("resolve", resolve_conflicts, say("cli.choose_which_saves_to_keep_after_a")),
        ("restore", restore_saves, say("cli.list_older_saves_or_put_one_back")),
        ("ignore", ignore_game, say("cli.never_ask_about_syncing_this_game")),
        ("undo", undo_link, say("cli.turn_a_link_back_into_a_normal")),
        ("recover", recover_changes, say("cli.finish_or_undo_an_interrupted_change")),
        ("helper", run_helper, say("cli.link_and_sync_saves_when_games_close")),
    ):
        command = commands.add_parser(name, help=say("cli.preview_unless_apply", command=text))
        if name not in ("recover", "helper"):
            command.add_argument("name", help=say("cli.part_of_the_games_name"))
        if name == "link":
            command.add_argument("--vnsaves", type=Path,
                                 help=say("cli.the_synced_folder_if_not_the_one"))
        if name == "ignore":
            command.add_argument("--stop", action="store_true", help=say("cli.ask_about_it_again"))
        if name == "resolve":
            command.add_argument("--keep", choices=("current", "copy"), required=True,
                                 help=say("cli.the_saves_the_game_uses_now_or"))
            command.add_argument("--file", help=say("cli.only_this_file_instead_of_all_of"))
        if name == "restore":
            command.add_argument("--version", metavar="ID", help=say("cli.which_saves_to_put_back"))
        if name == "accept":
            command.add_argument("--keep", choices=("here", "synced"),
                                 help=say("cli.which_saves_to_use_if_both_devices"))
            command.add_argument("--game", help=say("cli.name_of_the_game_on_this_device"))
            command.add_argument("--create", action="store_true",
                                 help=say("cli.go_on_if_the_save_folder_does"))
        if name in ("link", "accept"):
            command.add_argument("--folder", type=Path, help=say("cli.the_save_folder_if_it_is_not"))
            command.add_argument("--despite-cloud", action="store_true",
                                 help=say("cli.go_on_although_steam_cloud_may_sync"))
        command.add_argument("--steam", type=Path, help=say("cli.steam_folder_if_it_is_not_found"))
        command.add_argument("--state", type=Path, help=argparse.SUPPRESS)  # for tests
        command.add_argument("--apply", action="store_true", help=say("cli.really_do_it"))
        command.set_defaults(action=action)
    arguments = parser.parse_args(argv)
    try:
        # These take the locks themselves, for the parts that need them: copying a game takes long.
        if getattr(arguments, "apply", False) \
                and arguments.action not in (run_helper, send_game, install_game):
            with lock("changes", arguments.state):
                return arguments.action(arguments)
        return arguments.action(arguments)
    except (linking.LinkError, syncthing.SyncthingError, BusyError) as error:
        print("\n" + sentences(say("cli.not_done"), _short_text(str(error))))
        return 1


def follow_language(words):
    """Use the language of the settings, before the first text is needed."""
    state = next((after for word, after in zip(words, words[1:]) if word == "--state"), None)
    use_setting(Settings(state).language)


def start():
    """Start the packed app. Without this its exit code would always be 0."""
    follow_language(sys.argv)
    sys.exit(main())


if __name__ == "__main__":
    start()
