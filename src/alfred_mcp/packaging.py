"""Read, write and copy whole workflows, including .alfredworkflow files."""

import copy
import os
import plistlib
import re
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from . import alfred
from .bundle import (
    RESERVED_FILES,
    Plist,
    Workflow,
    check_shape,
    file_in,
    in_cloud_storage,
    is_inside,
    list_files,
    load,
    load_all,
    parse_plist,
    resolve,
    workflows_dir,
)
from .errors import AlfredError
from .exposure import MAX_TEXT, exposed_place
from .languages import LANGUAGE_NAMES
from .nodes import SCRIPT_TYPES, renew_uids, short_type, strip_hotkeys
from .redact import HIDDEN, Redactor, shorten
from .store import dump, install, locked, prune, snapshot, staging
from .validate import clashes, problems

MAX_ENTRIES = 10_000
MAX_BYTES = 300 * 1024 * 1024
BUNDLE_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
MAX_SCRIPT = 20_000
MAX_SETTING = 4_000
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
        return _install(stage / "new")


def _install(prepared: Path) -> dict[str, Any]:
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
            return _install(stage / "new") | {"hotkeys_cleared": cleared}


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


def _exportable(workflow: Workflow) -> tuple[Plist, list[str]]:
    """The property list with private variable values blanked, as Alfred does."""
    info = copy.deepcopy(workflow.info)
    redactor = Redactor(workflow)
    blanked = []
    for name, value in info.get("variables", {}).items():
        if value and redactor.is_secret(name):
            info["variables"][name] = ""
            blanked.append(name)
    return info, sorted(blanked)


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


def _binary_copy(workflow: Workflow, files: list[Path]) -> str | None:
    """A file that is too large or not text, and holds a private value."""
    values = Redactor(workflow).values
    wanted = [v.encode(e) for v in values for e in ("utf-8", "utf-16-le", "utf-16-be")]
    for path in files if wanted else []:
        content = path.read_bytes()
        try:
            if len(content) <= MAX_TEXT and content.decode():
                continue
        except UnicodeDecodeError:
            pass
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
    info, blanked = _exportable(workflow)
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
    ) or _binary_copy(workflow, files)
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
        "links_left_out": [
            str(p.relative_to(workflow.path)) for p in everything if p.is_symlink()
        ],
        "env_files_left_out": [str(p.relative_to(workflow.path)) for p in env_files],
        "check_for_secrets_before_sharing": _leaks(workflow, info, files),
    }


# --- import ------------------------------------------------------------------


def _entries(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Every file in the archive, after refusing anything unsafe to unpack."""
    entries = [e for e in archive.infolist() if not e.is_dir()]
    if len(entries) > MAX_ENTRIES or sum(e.file_size for e in entries) > MAX_BYTES:
        raise AlfredError("The archive is too large to import.")
    seen = set()
    for entry in entries:
        kind = stat.S_IFMT(entry.external_attr >> 16)
        if kind not in (0, stat.S_IFREG):
            raise AlfredError(f"The archive holds a link or device: {entry.filename}")
        if "\\" in entry.filename:
            raise AlfredError(f"Unsafe file name in the archive: {entry.filename}")
        file_in(Path("/nonexistent"), entry.filename)
        folded = entry.filename.casefold()
        if folded in seen:
            raise AlfredError(f"The archive repeats the file {entry.filename}")
        seen.add(folded)
    return [e for e in entries if not JUNK & set(PurePosixPath(e.filename).parts)]


def _open(file_path: str) -> tuple[zipfile.ZipFile, list[zipfile.ZipInfo], Plist]:
    path = Path(file_path).expanduser()
    if path.suffix != ".alfredworkflow" or not path.is_file():
        raise AlfredError(f"{path} is not an .alfredworkflow file.")
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise AlfredError(f"{path.name} is not a valid archive.") from exc
    try:
        entries = _entries(archive)
        if "info.plist" not in [e.filename for e in entries]:
            raise AlfredError("The archive has no info.plist at its top level.")
        info = parse_plist(_content(archive, "info.plist"), "info.plist")
        check_shape(info, "info.plist")
    except BaseException:
        archive.close()
        raise
    return archive, entries, info


def _content(archive: zipfile.ZipFile, name: str) -> bytes:
    try:
        return archive.read(name)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError) as exc:
        raise AlfredError(f"Cannot unpack {name}: {exc}") from exc


def inspect(file_path: str) -> dict[str, Any]:
    """Describe an archive without unpacking it to disk.

    Only values that are secret in an installed workflow are hidden. The archive has no
    say in it, and neither has the shape of a text, because either would let it hide
    its own code from this review.
    """
    archive, entries, info = _open(file_path)
    archive.close()
    secrets = _installed_secrets()
    sources: set[str] = set()
    info = _hide(info, secrets, sources)
    workflow = Workflow(Path("/nonexistent"), info, {})
    settings = {k: v for k, v in info.items() if k not in ("objects", "uidata")}
    return {
        **_plain(settings, MAX_SETTING),
        "nodes": [_reviewed(node) for node in workflow.objects],
        "files": [f"{e.filename} ({e.file_size} bytes)" for e in entries][:300],
        "file_count": len(entries),
        "hidden_because_secret_in": sorted(sources),
    }


def _installed_secrets() -> dict[str, str]:
    """What is hidden in the installed workflows, longest first, and in which one."""
    known: dict[str, str] = {}
    for workflow in load_all()[0]:
        redactor = Redactor(workflow)
        redactor.learn({**workflow.info, "prefs": workflow.prefs})
        known |= dict.fromkeys(redactor.values, redactor.text(workflow.name))
    return dict(sorted(known.items(), key=lambda pair: len(pair[0]), reverse=True))


def _hide(value: Any, secrets: dict[str, str], sources: set[str]) -> Any:
    """Hide the secrets, and note which workflows they came from."""
    if isinstance(value, str):
        for secret, source in secrets.items():
            if secret in value:
                value = value.replace(secret, HIDDEN)
                sources.add(source)
        return value
    if isinstance(value, dict):
        return {key: _hide(item, secrets, sources) for key, item in value.items()}
    if isinstance(value, list):
        return [_hide(item, secrets, sources) for item in value]
    return value


def _plain(value: Any, limit: int) -> Any:
    """Plist content that can be shown as JSON; anything cut short is marked."""
    if isinstance(value, str):
        return shorten(value, limit)
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if isinstance(value, dict):
        return {str(k): _plain(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(item, limit) for item in value]
    return value if isinstance(value, bool | int | float) else str(value)


def _reviewed(node: Plist) -> Plist:
    shown: Plist = _plain(node, MAX_SCRIPT)
    config = shown.get("config", {})
    if short_type(node) in SCRIPT_TYPES:
        number: Any = config.get("type")
        config["type"] = LANGUAGE_NAMES.get(number, f"unknown ({number})")
    return shown | {"type": short_type(node)}


def import_file(
    file_path: str, bundleid: str | None, enable: bool, confirm: bool
) -> dict[str, Any]:
    """Install an archive as a new workflow. Never replaces an existing one."""
    if not confirm:
        return inspect(file_path) | {
            "applied": False,
            "note": "Not imported. This is code that will run on this Mac: review "
            "it, then call again with confirm=true. The contents of the files in "
            "the archive are not shown here, long text is marked where it is cut, and "
            f"{HIDDEN} stands for a value that is secret in an installed workflow, "
            "named in hidden_because_secret_in. If you do not trust that workflow, "
            "treat the hidden text as code nobody has reviewed.",
        }
    archive, entries, info = _open(file_path)
    with archive, locked():
        if bundleid is not None:
            info["bundleid"] = bundleid
        if info.get("bundleid"):
            check_bundleid(str(info["bundleid"]))
        info["disabled"] = not enable
        cleared = strip_hotkeys(info)
        with staging() as stage:
            new = stage / "new"
            new.mkdir()
            for entry in entries:
                if entry.filename.casefold() in RESERVED_FILES:
                    continue
                target = file_in(new, entry.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_content(archive, entry.filename))
                runnable = (entry.external_attr >> 16) & 0o111
                os.chmod(target, 0o755 if runnable else 0o644)
            (new / "info.plist").write_bytes(dump(info, "info.plist"))
            return _install(new) | {"hotkeys_cleared": cleared}
