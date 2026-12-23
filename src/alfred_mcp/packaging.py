"""Create, copy, delete and export whole workflows."""

import copy
import plistlib
import re
import shutil
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from . import alfred
from .bundle import (
    RESERVED_FILES,
    Plist,
    Workflow,
    in_cloud_storage,
    is_inside,
    list_files,
    load,
    load_all,
    resolve,
    workflows_dir,
)
from .errors import AlfredError
from .exposure import MAX_TEXT, exposed_place
from .nodes import renew_uids, short_type, strip_hotkeys
from .redact import HIDDEN, Redactor, secret_name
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


# --- export ------------------------------------------------------------------


def _shaped(value: Any) -> set[str]:
    """The secrets inside a value that can be told by their shape."""
    redactor = Redactor()
    redactor.learn(value)
    found = set(redactor.values)
    for login in redactor.values:
        if isinstance(value, str) and f"://{login}@" in value:
            password = login.partition(":")[2]
            # Only letters is often a placeholder, such as "password".
            found |= {
                text
                for text in (password, unquote(password))
                if len(text) >= 6 and not text.isalpha()
            }
    return found


def _exportable(workflow: Workflow) -> tuple[Plist, list[str], list[str], set[str]]:
    """The property list without private values, and which ones were blanked.

    The last item holds the secrets found by their shape in what was blanked.
    """
    info = copy.deepcopy(workflow.info)
    redactor = Redactor(workflow)
    blanked = []
    shaped: set[str] = set()
    for name, value in [*workflow.variables.items(), *workflow.prefs.items()]:
        if redactor.is_secret(name):
            shaped |= _shaped(value)
    for name, value in info.get("variables", {}).items():
        if value and redactor.is_secret(name):
            info["variables"][name] = ""
            blanked.append(name)
    defaults = []
    for item in info.get("userconfigurationconfig", []):
        name = str(item.get("variable", ""))
        default = item.get("config", {}).get("default")
        # Being marked "Don't Export" protects the user's value, not this default.
        # The choices of a menu are part of the workflow, so its default is no secret.
        named = secret_name(name) and item.get("type") != "popupbutton"
        inside = _shaped(default)
        shaped |= inside
        if inside or (named and redactor.named(name, default) == HIDDEN):
            item["config"]["default"] = ""
            defaults.append(name)
    return info, sorted(blanked), sorted(defaults), shaped


def _leaks(workflow: Workflow, info: Plist, files: list[Path]) -> list[str]:
    """Places that still seem to hold a secret after blanking the variables."""
    redactor = Redactor(workflow)
    found = [
        f"node {node.get('uid')} ({short_type(node)})"
        for node in info.get("objects", [])
        if redactor.hides(node)
    ]
    found += [
        f"default of configuration field '{item.get('variable')}'"
        for item in info.get("userconfigurationconfig", [])
        if redactor.hides({"userconfigurationconfig": [item]})
    ]
    listed = ("objects", "userconfigurationconfig")
    found += [
        key for key in info if key not in listed and redactor.hides({key: info[key]})
    ]
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if redactor.hides(text):
            found.append(str(path.relative_to(workflow.path)))
    return found


def _is_text(content: bytes) -> bool:
    """Whether the check of ordinary text has already covered this file."""
    try:
        content.decode()
    except UnicodeDecodeError:
        return False
    return len(content) <= MAX_TEXT


def _strings(value: Any) -> Iterator[str | bytes]:
    """Every text and binary value in nested plist content, including the keys."""
    if isinstance(value, str | bytes):
        yield value
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)


def _copy_left(
    workflow: Workflow, info: Plist, files: list[Path], shaped: set[str]
) -> str | None:
    """Where a private value is left that the check of ordinary text cannot see.

    That check knows the values of secret variables, but not the secrets found by
    their shape inside a blanked value. Those must be gone from the settings and
    every file.
    """
    everywhere = [value.encode() for value in shaped]
    values = shaped.union(Redactor(workflow).values)
    plain = [v.encode() for v in values]
    wide = [v.encode(e) for v in values for e in ("utf-16-le", "utf-16-be")]
    for item in _strings(info):
        if isinstance(item, bytes):
            found = any(value in item for value in plain + wide)
        else:
            found = any(value in item for value in shaped)
        if found:
            return "the workflow's settings"
    names = [path.relative_to(workflow.path).as_posix() for path in files]
    if any(value in name for value in values for name in names):
        return "a file name"
    for path in files if values else []:
        content = path.read_bytes()
        wanted = wide + (everywhere if _is_text(content) else plain)
        if any(value in content for value in wanted):
            return path.relative_to(workflow.path).as_posix()
    return None


def export(identifier: str, output_dir: str | None) -> dict[str, Any]:
    """Write a .alfredworkflow file without settings, secrets or linked files."""
    workflow = resolve(identifier)
    folder = Path(output_dir or "~/Downloads").expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise AlfredError(f"{folder} is not an existing folder.")
    folder = folder.resolve()
    if not is_inside(folder, Path.home()) or in_cloud_storage(folder):
        raise AlfredError("Exports must go to a local folder in your home folder.")
    if is_inside(folder, workflows_dir().parent):
        raise AlfredError("Exports cannot go inside Alfred's own preferences.")
    stem = re.sub(r"[^\w. -]+", "_", workflow.name).strip(" .") or "workflow"
    target = folder / f"{stem}.alfredworkflow"
    info, blanked, defaults, shaped = _exportable(workflow)
    everything = [
        p
        for p in list_files(workflow.path)
        if not JUNK & set(p.relative_to(workflow.path).parts)
        and str(p.relative_to(workflow.path)).casefold() not in RESERVED_FILES
    ]
    env_files = [p for p in everything if p.name.casefold().startswith(".env")]
    files = [p for p in everything if not p.is_symlink() and p not in env_files]
    left_out = {p.relative_to(workflow.path).as_posix(): "" for p in env_files}
    place = exposed_place(
        workflow, Workflow(workflow.path, info, {}), left_out
    ) or _copy_left(workflow, info, files, shaped)
    if place:
        # The value would no longer be known as a secret once this is imported.
        raise AlfredError(
            f"Not exported: {place} holds a copy of a private value. Use the "
            "variable there instead, or export the workflow in Alfred."
        )
    try:
        # "x" refuses to replace an existing file.
        with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("info.plist", plistlib.dumps(info))
            for path in files:
                archive.write(path, path.relative_to(workflow.path).as_posix())
    except FileExistsError as exc:
        raise AlfredError(f"{target} already exists. Not replaced.") from exc
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {
        "file_path": str(target),
        "files": len(files) + 1,
        "variables_blanked": blanked,
        "config_defaults_blanked": defaults,
        "links_left_out": [
            str(p.relative_to(workflow.path)) for p in everything if p.is_symlink()
        ],
        "env_files_left_out": [str(p.relative_to(workflow.path)) for p in env_files],
        "check_for_secrets_before_sharing": _leaks(workflow, info, files),
    }
