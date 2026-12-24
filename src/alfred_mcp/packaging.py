"""Create, copy and delete whole workflows."""

import copy
import re
import shutil
from pathlib import Path
from typing import Any

from . import alfred
from .bundle import (
    Plist,
    list_files,
    load,
    load_all,
    resolve,
)
from .errors import AlfredError
from .nodes import renew_uids, strip_hotkeys
from .store import dump, install, locked, prune, snapshot, staging
from .validate import clashes, problems

BUNDLE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
JUNK = {".DS_Store", "__MACOSX", "__pycache__"}


def check_bundleid(bundleid: str, ignore: str | None = None) -> None:
    """Refuse a malformed bundle ID or one another workflow already uses."""
    if not BUNDLE_ID_RE.fullmatch(bundleid):
        raise AlfredError(f"'{bundleid}' is not a valid bundle ID.")
    for other in load_all()[0]:
        same = other.bundleid.casefold() == bundleid.casefold()
        if same and other.id != ignore:
            raise AlfredError(f"'{other.name}' already uses the bundle ID {bundleid}.")


# --- create, duplicate, delete -----------------------------------------------


def create(info: Plist, dry_run: bool) -> dict[str, Any]:
    raw = dump(info, "info.plist")
    if dry_run:
        return {"applied": False, "dry_run": True, "info_plist": raw.decode()}
    with locked(), staging() as stage:
        (stage / "new").mkdir()
        (stage / "new" / "info.plist").write_bytes(raw)
        return install_folder(stage / "new")


def install_folder(prepared: Path) -> dict[str, Any]:
    """Check the finished folder first, so a failure means nothing was added."""
    draft = load(prepared)
    found = problems(draft) + clashes(draft, load_all()[0])
    workflow = install(prepared)
    return {
        "applied": True,
        "workflow_id": workflow.id,
        "name": workflow.name,
        "bundleid": workflow.bundleid,
        "disabled": bool(workflow.info.get("disabled")),
        "problems": found,
        "alfred_reload": alfred.reload(workflow.id, new=True),
    }


def duplicate(
    identifier: str, name: str, bundleid: str, enabled: bool, dry_run: bool
) -> dict[str, Any]:
    with locked():
        source = resolve(identifier)
        if bundleid:
            check_bundleid(bundleid)
        elif source.bundleid:
            raise AlfredError("The original has a bundle ID; give the copy a new one.")
        info = copy.deepcopy(source.info)
        info.update(name=name, bundleid=bundleid, disabled=not enabled)
        renew_uids(info)
        cleared = strip_hotkeys(info)
        if dry_run:
            return {
                "applied": False,
                "dry_run": True,
                "would_copy": source.name,
                "hotkeys_cleared": cleared,
            }
        with staging() as stage:
            shutil.copytree(source.path, stage / "new", symlinks=True)
            (stage / "new" / "info.plist").write_bytes(dump(info, "info.plist"))
            return install_folder(stage / "new") | {"hotkeys_cleared": cleared}


def delete(identifier: str, confirm: bool) -> dict[str, Any]:
    with locked():
        workflow = resolve(identifier)
        found = {
            "workflow_id": workflow.id,
            "name": workflow.name,
            "bundleid": workflow.bundleid,
            "files": len(list_files(workflow.path)),
        }
        if not confirm:
            return found | {
                "applied": False,
                "note": "Not deleted. Call again with confirm=true to move this "
                "workflow to the Trash.",
            }
        snapshot_id = snapshot(workflow, "delete")
        alfred.trash(workflow.path)
        prune(workflow.id)
    return found | {"applied": True, "snapshot_id": snapshot_id}
