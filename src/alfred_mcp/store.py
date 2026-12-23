"""Every change to a workflow goes through here: lock, snapshot, save, verify."""

import contextlib
import copy
import difflib
import fcntl
import json
import os
import plistlib
import re
import shutil
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import alfred
from .bundle import (
    FOLDER_RE,
    Plist,
    Workflow,
    list_files,
    load,
    load_all,
    parse_plist,
    resolve,
    tree_digest,
    workflows_dir,
)
from .errors import AlfredError
from .exposure import refuse_exposure
from .redact import Redactor, shorten
from .validate import clashes, new_problems

STATE_ENV = "ALFRED_MCP_STATE_DIR"
KEEP_SNAPSHOTS = 20
MAX_DIFF = 12_000
SNAPSHOT_RE = re.compile(r"\d{8}T\d{12}Z-[a-z_]+")


def state_dir() -> Path:
    override = os.environ.get(STATE_ENV)
    default = Path.home() / "Library/Application Support/alfred-mcp"
    path = Path(override) if override else default
    # Snapshots hold the same secrets as the workflows, so keep them private.
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


@contextlib.contextmanager
def locked() -> Iterator[None]:
    """One writer at a time, across every running copy of this server."""
    with open(state_dir() / "lock", "w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        yield


# --- snapshots ---------------------------------------------------------------


def _snapshot_root(folder_id: str) -> Path:
    if not FOLDER_RE.fullmatch(folder_id):
        raise AlfredError(f"'{folder_id}' is not a workflow folder ID.")
    return state_dir() / "snapshots" / folder_id


def snapshot(workflow: Workflow, reason: str) -> str:
    """Copy the whole workflow folder and prove the copy is identical."""
    root = _snapshot_root(workflow.id)
    name = f"{datetime.now(UTC):%Y%m%dT%H%M%S%f}Z-{reason}"
    partial = root / f".partial-{uuid.uuid4()}"
    partial.mkdir(mode=0o700, parents=True)
    try:
        shutil.copytree(workflow.path, partial / "workflow", symlinks=True)
        if tree_digest(partial / "workflow") != tree_digest(workflow.path):
            raise AlfredError("The snapshot did not match the workflow. Not changed.")
        meta = {"name": workflow.name, "bundleid": workflow.bundleid, "reason": reason}
        (partial / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        partial.rename(root / name)
    except OSError as exc:
        raise AlfredError(f"Could not take a snapshot: {exc}. Not changed.") from exc
    finally:
        shutil.rmtree(partial, ignore_errors=True)
    return name


def prune(folder_id: str) -> None:
    """Drop the oldest snapshots. Only after a success, so failures keep them all."""
    root = _snapshot_root(folder_id)
    for old in _snapshot_names(root)[KEEP_SNAPSHOTS:]:
        shutil.rmtree(root / old)


def _snapshot_names(root: Path) -> list[str]:
    """Newest first."""
    if not root.is_dir():
        return []
    names = [p.name for p in root.iterdir() if SNAPSHOT_RE.fullmatch(p.name)]
    return sorted(names, reverse=True)


def list_snapshots(folder_id: str | None) -> list[dict[str, Any]]:
    base = state_dir() / "snapshots"
    if folder_id:
        roots = [_snapshot_root(folder_id)]
    else:
        roots = sorted(base.iterdir()) if base.is_dir() else []
    live = workflows_dir()
    out = []
    for root in roots:
        for name in _snapshot_names(root):
            meta = json.loads((root / name / "meta.json").read_text(encoding="utf-8"))
            out.append(
                {
                    "workflow_id": root.name,
                    "snapshot_id": name,
                    **meta,
                    "workflow_still_exists": (live / root.name).is_dir(),
                }
            )
    return out


def snapshot_path(folder_id: str, snapshot_id: str) -> Path:
    root = _snapshot_root(folder_id)
    path = root / snapshot_id / "workflow"
    # The disk ignores letter case; a restored folder must keep its exact name.
    known = root.is_dir() and folder_id in os.listdir(root.parent)
    if not known or not SNAPSHOT_RE.fullmatch(snapshot_id) or not path.is_dir():
        raise AlfredError(f"No snapshot '{snapshot_id}' for {folder_id}.")
    return path


# --- saving ------------------------------------------------------------------


def atomic_write(path: Path, content: bytes, mode: int | None = None) -> None:
    """Replace a file in one step, so a crash leaves the old or the new version."""
    _write_each({path: content}, mode)


def dump(content: Plist, label: str) -> bytes:
    try:
        raw = plistlib.dumps(content)
    except (TypeError, ValueError, OverflowError) as exc:
        raise AlfredError(f"{label} cannot be saved: {exc}. Not changed.") from exc
    if parse_plist(raw, label) != content:
        raise AlfredError(f"{label} would not read back the same. Not changed.")
    return raw


def save_plists(folder: Path, writes: dict[str, bytes | None]) -> None:
    """Write several files, putting all of them back if any one fails."""
    paths = {folder / name: content for name, content in writes.items()}
    before = {p: p.read_bytes() if p.exists() else None for p in paths}
    try:
        _write_each(paths)
        load(folder)
    except BaseException:
        _write_each(before)
        raise


def _write_each(files: dict[Path, bytes | None], mode: int | None = None) -> None:
    """Write every new version beside its file first, then swap them all in.

    A full disk therefore shows up before the first file has changed.
    """
    temps: dict[Path, Path] = {}
    try:
        for path, content in files.items():
            if content is not None:
                temps[path] = path.with_name(f".{path.name}.{uuid.uuid4()}.tmp")
                _write_temp(temps[path], content, mode or _mode(path))
        for path in files:
            if path in temps:
                os.replace(temps[path], path)
            else:
                path.unlink(missing_ok=True)
    finally:
        for temp in temps.values():
            temp.unlink(missing_ok=True)
    for path, content in files.items():
        if content is not None and path.read_bytes() != content:
            raise AlfredError(f"{path.name} did not read back as written.")


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777 if path.exists() else 0o644


def _write_temp(temp: Path, content: bytes, mode: int) -> None:
    with open(temp, "xb") as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    temp.chmod(mode)


def text_diff(old: str, new: str, label: str) -> str:
    lines = difflib.unified_diff(
        old.splitlines(),
        new.splitlines(),
        f"{label} (now)",
        f"{label} (new)",
        lineterm="",
    )
    return shorten("\n".join(lines), MAX_DIFF)


def workflow_diff(before: Workflow, after: Workflow) -> str:
    # Either version may be the one that marks a value as secret.
    redactor = Redactor(before, after)
    # Hide what either version hides, even where the other shows it in the open.
    for version in (before, after):
        redactor.learn(version.info, {"prefs": version.prefs})

    def render(content: Plist) -> str:
        return plistlib.dumps(redactor.tree(content)).decode()

    parts = [
        text_diff(render(before.info), render(after.info), "info.plist"),
        text_diff(
            render({"prefs": before.prefs}), render({"prefs": after.prefs}), "prefs"
        ),
    ]
    hidden = {
        name
        for old, new in (
            (before.variables, after.variables),
            (before.prefs, after.prefs),
        )
        for name in old.keys() | new.keys()
        if redactor.is_secret(name) and old.get(name) != new.get(name)
    }
    if hidden:
        parts.append(f"Hidden values that change: {', '.join(sorted(hidden))}")
    return "\n".join(part for part in parts if part)


def change(
    identifier: str,
    reason: str,
    dry_run: bool,
    edit: Callable[[Workflow], dict[str, Any] | None],
) -> dict[str, Any]:
    """Apply `edit` to a workflow's property lists, or only show what it would do."""
    with locked():
        workflow = resolve(identifier)
        before = copy.deepcopy(workflow)
        extra = edit(workflow) or {}
        result = {"workflow_id": workflow.id, "name": workflow.name, **extra}
        writes: dict[str, bytes | None] = {}
        if workflow.info != before.info:
            writes["info.plist"] = dump(workflow.info, "info.plist")
        if workflow.prefs != before.prefs:
            prefs = dump(workflow.prefs, "prefs.plist") if workflow.prefs else None
            writes["prefs.plist"] = prefs
        if not writes:
            return result | {"applied": False, "note": "Nothing to change."}
        refuse_exposure(before, workflow)
        result["diff"] = workflow_diff(before, workflow)
        problems = new_problems(before, workflow)
        if problems:
            result["new_problems"] = problems
        if dry_run:
            return result | {"applied": False, "dry_run": True}
        saved = snapshot(before, reason)
        result["snapshot_id"] = saved
        ensure_unchanged(before)
        try:
            save_plists(workflow.path, writes)
        except OSError as exc:
            raise AlfredError(
                f"Saving failed: {exc.strerror}. The old files were put back; if "
                f"anything is wrong, restore snapshot {saved}."
            ) from exc
        prune(workflow.id)
        return result | {"applied": True, "alfred_reload": alfred.reload(workflow.id)}


def ensure_unchanged(workflow: Workflow) -> None:
    """Stop if Alfred Preferences saved the workflow while we were working."""
    now = load(workflow.path)
    if (now.info_raw, now.prefs_raw) != (workflow.info_raw, workflow.prefs_raw):
        raise AlfredError("The workflow changed on disk meanwhile. Try again.")


# --- whole folders -----------------------------------------------------------


@contextlib.contextmanager
def staging() -> Iterator[Path]:
    """A hidden folder next to the workflows, so moving it in is one rename."""
    path = workflows_dir() / f".alfred-mcp-{uuid.uuid4()}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def install(prepared: Path) -> Workflow:
    """Move a finished folder into place as a new workflow."""
    load(prepared)
    target = workflows_dir() / f"user.workflow.{str(uuid.uuid4()).upper()}"
    prepared.rename(target)
    return load(target)


def restore(folder_id: str, snapshot_id: str, dry_run: bool) -> dict[str, Any]:
    """Put a snapshot back, whether or not the workflow still exists."""
    with locked():
        source = snapshot_path(folder_id, snapshot_id)
        target = workflows_dir() / folder_id
        result: dict[str, Any] = {"workflow_id": folder_id}
        if target.is_dir():
            result["files_that_differ"] = _differing(source, target)
        else:
            result["note"] = "The workflow was deleted; this brings it back."
        if dry_run:
            return result | {"applied": False, "dry_run": True}
        with staging() as stage:
            shutil.copytree(source, stage / "new", symlinks=True)
            if tree_digest(stage / "new") != tree_digest(source):
                raise AlfredError("Copying the snapshot failed. Nothing changed.")
            replacing = target.is_dir()
            if replacing:
                saved = _snapshot_any(target)
                result["snapshot_id"] = saved
                target.rename(stage / "old")
            try:
                if replacing and tree_digest(stage / "old") != tree_digest(
                    snapshot_path(folder_id, saved)
                ):
                    raise AlfredError("The workflow changed on disk meanwhile.")
                (stage / "new").rename(target)
            except BaseException:
                if (stage / "old").is_dir():
                    (stage / "old").rename(target)
                raise
        prune(folder_id)
        result["problems"] = _clashes_of(target)
        return result | {
            "applied": True,
            "alfred_reload": alfred.reload(folder_id, not replacing),
        }


def _clashes_of(path: Path) -> list[dict[str, Any]]:
    try:
        return clashes(load(path), load_all()[0])
    except AlfredError as exc:
        return [{"level": "error", "message": str(exc)}]


def _snapshot_any(path: Path) -> str:
    """Snapshot a folder even when its property list can no longer be read."""
    try:
        workflow = load(path)
    except AlfredError:
        workflow = Workflow(path, {"name": "(unreadable)"}, {})
    return snapshot(workflow, "before_restore")


def _differing(one: Path, two: Path) -> list[str]:
    def contents(root: Path) -> dict[str, bytes]:
        return {
            str(p.relative_to(root)): (
                str(p.readlink()).encode() if p.is_symlink() else p.read_bytes()
            )
            for p in list_files(root)
        }

    a, b = contents(one), contents(two)
    return sorted(name for name in a.keys() | b.keys() if a.get(name) != b.get(name))
