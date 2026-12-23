"""Read and change the files that sit next to a workflow's info.plist."""

from pathlib import Path
from typing import Any

from . import alfred
from .bundle import RESERVED_FILES, Workflow, file_in, resolve
from .errors import AlfredError
from .exposure import MAX_TEXT, refuse_exposure
from .nodes import replace_once
from .redact import TRUNCATED, Redactor
from .store import atomic_write, locked, prune, snapshot, text_diff

MAX_CHARS = 40_000


def _text(path: Path, name: str) -> str:
    if not path.is_file():
        raise AlfredError(f"No file '{name}' in the workflow.")
    if path.stat().st_size > MAX_TEXT:
        raise AlfredError(f"{name} is too large to handle as text.")
    try:
        # newline="" keeps the file's own line endings
        with open(path, encoding="utf-8", newline="") as source:
            return source.read()
    except UnicodeDecodeError as exc:
        raise AlfredError(f"{name} is not a text file.") from exc


def _target(workflow: Workflow, name: str) -> Path:
    if name.casefold() in RESERVED_FILES:
        raise AlfredError(
            f"{name} is only available through the node, info, variable and "
            "configuration tools."
        )
    return file_in(workflow.path, name)


def read(identifier: str, name: str, start_line: int, max_lines: int) -> dict[str, Any]:
    workflow = resolve(identifier)
    path = _target(workflow, name)
    # Hide secrets first, so one that spans several lines is still recognised.
    lines = Redactor(workflow).text(_text(path, name)).splitlines()
    first = max(start_line, 1) - 1
    shown = "\n".join(lines[first : first + max(max_lines, 1)])
    if len(shown) > MAX_CHARS:
        shown = f"{shown[:MAX_CHARS]}\n{TRUNCATED}"
    return {
        "workflow_id": workflow.id,
        "file": name,
        "total_lines": len(lines),
        "start_line": first + 1,
        "executable": bool(path.stat().st_mode & 0o100),
        "content": shown,
    }


def _ensure_unchanged(path: Path, name: str, before: bytes | None) -> None:
    """Stop if someone else saved the file while we were working."""
    now = path.read_bytes() if path.exists() else None
    if now != before:
        raise AlfredError(f"{name} changed on disk meanwhile. Try again.")


def edit(
    identifier: str,
    name: str,
    content: str,
    old_text: str | None,
    executable: bool | None,
    dry_run: bool,
) -> dict[str, Any]:
    with locked():
        workflow = resolve(identifier)
        path = _target(workflow, name)
        if path.is_dir():
            raise AlfredError(f"'{name}' is a folder.")
        exists = path.exists()
        if old_text is not None and not exists:
            raise AlfredError(f"No file '{name}' in the workflow.")
        old = _text(path, name) if exists else ""
        redactor = Redactor(workflow)
        new = replace_once(old, old_text, content, redactor)
        old_mode = path.stat().st_mode & 0o777 if exists else 0o644
        mode = old_mode
        if executable is not None:
            mode = old_mode | 0o111 if executable else old_mode & ~0o111
        result = {"workflow_id": workflow.id, "file": name, "created": not exists}
        if exists and new == old and mode == old_mode:
            return result | {"applied": False, "note": "Nothing to change."}
        refuse_exposure(workflow, workflow, {name: new})
        redactor.learn(old, new)
        result["diff"] = text_diff(redactor.text(old), redactor.text(new), name)
        if mode != old_mode:
            result["executable"] = bool(mode & 0o100)
        if dry_run:
            return result | {"applied": False, "dry_run": True}
        result["snapshot_id"] = snapshot(workflow, "edit_file")
        _ensure_unchanged(path, name, old.encode() if exists else None)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, new.encode(), mode)
        prune(workflow.id)
        return result | {"applied": True, "alfred_reload": alfred.reload(workflow.id)}


def delete(identifier: str, name: str, dry_run: bool) -> dict[str, Any]:
    with locked():
        workflow = resolve(identifier)
        path = _target(workflow, name)
        if not path.is_file():
            raise AlfredError(f"No file '{name}' in the workflow.")
        before = path.read_bytes()
        result = {"workflow_id": workflow.id, "file": name, "bytes": len(before)}
        if dry_run:
            return result | {"applied": False, "dry_run": True}
        result["snapshot_id"] = snapshot(workflow, "delete_file")
        _ensure_unchanged(path, name, before)
        path.unlink()
        prune(workflow.id)
        return result | {"applied": True, "alfred_reload": alfred.reload(workflow.id)}
