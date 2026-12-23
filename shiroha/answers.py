"""Carry out an answer that was given on another device.

An answer only names a question of this device and one of the choices it offered.
It never holds a folder: this device looks that up in its own records. The same
checks apply as for a change that is made here, and the same backups are kept.
"""

from . import attention, linking, notes, syncthing
from .gamelist import GameList
from .linking import LinkError
from .settings import IGNORE
from .text import say
from .unsynced import Unsynced


def carry_out(item, option, games, settings, journal, store, connect):
    """Do what the user chose for one of this device's own questions."""
    if option not in dict(item.options):
        raise LinkError(say("answers.this_is_not_one_of_the_choices"))
    if option == attention.REPAIR:
        linking.recover(journal)
        return
    fits = [g for g in games if g.name == item.game and g.folder]
    if len(fits) != 1:
        raise LinkError(say("common.games_in_steam_have_this_name", count=len(fits)))
    game = fits[0]
    if option == attention.DONT_ASK:
        settings.choose(game, IGNORE)
    elif item.kind == attention.OFFER:
        offer = next((o for o in notes.offers(settings.vnsaves, settings.device_id, games,
                                             known=GameList(settings, journal).known(games))
                      if o.game is game and o.source and attention.offer_text(o) == item.text), None)
        if offer is None:
            raise LinkError(say("common.these_saves_are_not_offered_any_more"))
        problem = syncthing.folder_problem(connect, offer.source) \
            or syncthing.arrival_problem(connect, offer.target.name)
        if problem:
            raise LinkError(problem)
        linking.accept(game, offer.source, offer.target, journal, create=option == "create",
                       keep=option if option in ("here", "synced") else None,
                       unsynced=Unsynced(settings, journal).prepare(connect, offer.target.name))
    else:
        folder = store.folder_for(item.game, option)
        if folder is None:
            raise LinkError(say("answers.the_save_folder_is_not_known_any"))
        problem = syncthing.folder_problem(connect, folder)
        if problem:
            raise LinkError(problem)
        linking.link(game, folder, settings.vnsaves, journal)
    store.clear(game.name)
