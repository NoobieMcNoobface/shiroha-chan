"""Give the synced folder its new name in Syncthing, on devices that still use the old one.

Syncthing can't change the ID of a folder. So the same folder on the disk is added once
more under the new ID, paused. Then the old entry is taken out, and the new one goes on.
No save is moved, changed or deleted. Every step can be repeated, so after an interruption
the same command finishes the work.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from . import syncthing
from .linking import checkpoint
from .syncthing import FOLDER_ID, LABEL, OLD_ID, SyncthingError
from .text import say, sentences


@dataclass
class Plan:
    old: Optional[dict] = None  # the entries that Syncthing has now
    new: Optional[dict] = None
    steps: List[str] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)


def make_plan(client):
    """Work out what has to change. Only asks Syncthing, changes nothing."""
    folders = {f["id"]: f for f in client.call("/rest/config/folders")}
    plan = Plan(folders.get(OLD_ID), folders.get(FOLDER_ID))
    old, new = plan.old, plan.new
    if not old and not new:
        plan.problems.append(say("rename_folder.the_synced_folder_is_not_set_up"))
    elif old:
        if new and not syncthing.same_path(old["path"], new["path"]):
            plan.problems.append(say("rename_folder.syncthing_has_two_synced_folders_in", folder=old["path"],
                                     folder2=new["path"]))
        elif not Path(old["path"]).expanduser().is_dir():
            plan.problems.append(say("rename_folder.the_folder_is_not_there", folder=old["path"]))
        elif not new:  # once it was begun, finishing it is the safest
            plan.problems += [say("common.the_folder_is_paused_in_syncthing")] if old.get("paused") \
                else syncthing.not_ready(client, old)
            plan.steps.append(say("rename_folder.add_the_same_folder_to_syncthing_as", folder=LABEL))
        plan.steps += [say("rename_folder.take_the_old_entry_out_of_syncthing", folder=old.get("label") or OLD_ID),
                       say("rename_folder.start_syncing", folder=LABEL)]
    elif new.get("paused"):
        plan.steps.append(say("rename_folder.start_syncing", folder=LABEL))
    return plan


def apply(client, plan):
    if plan.problems:
        raise SyncthingError(sentences(*plan.problems))
    if not plan.steps:
        return
    before = _others(client)
    path = Path((plan.old or plan.new)["path"]).expanduser()
    if plan.old:
        if not plan.new:
            client.call("/rest/config/folders", "POST",
                        dict(plan.old, id=FOLDER_ID, label=LABEL, paused=True))
            checkpoint("added")
        if FOLDER_ID not in {f["id"] for f in client.call("/rest/config/folders")}:
            raise SyncthingError(say("rename_folder.syncthing_did_not_take_over_the_new"))
        client.call("/rest/config/folders/" + OLD_ID, "DELETE")
        checkpoint("removed")
    if not path.is_dir():
        raise SyncthingError(say("rename_folder.the_folder_is_not_there", folder=path))
    # Syncthing takes its marker away together with the old entry.
    (path / ".stfolder").mkdir(exist_ok=True)
    client.call("/rest/config/folders/" + FOLDER_ID, "PATCH", {"paused": False})
    checkpoint("resumed")
    if _others(client) != before:
        raise SyncthingError(say("common.another_syncthing_folder_changed_at_the"))
    syncthing.wait_until_ready(client, path)


def _others(client):
    return {f["id"]: f for f in client.call("/rest/config/folders")
            if f["id"] not in (OLD_ID, FOLDER_ID)}
