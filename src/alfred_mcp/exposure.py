"""Stop an edit from making a hidden secret visible."""

from collections.abc import Iterator
from typing import Any

from .bundle import RESERVED_FILES, Workflow, list_files
from .errors import AlfredError
from .redact import Redactor

MAX_TEXT = 2_000_000


def refuse_exposure(
    before: Workflow, after: Workflow, new_files: dict[str, str] | None = None
) -> None:
    """Fail if a value that is hidden now could be read after the edit.

    That happens when the text beside it changes, or when a secret variable changes
    while a copy of its old value stays behind in a script or file.
    """
    files = _texts(before)
    known = Redactor(before)
    known.learn(_everything(before), files)
    # One long text is much faster to search than thousands of short ones.
    old = _shown(before, files)
    shown_before = "\0".join(old.values())
    changed = new_files or {}
    if _same_rules(before, after):
        # Unchanged files look the same as before, so only scan the rest.
        shown_after = old | _shown(after, changed)
    else:
        shown_after = _shown(after, files | changed)
    for value in known.values:
        if value in shown_before:
            continue
        for place, text in shown_after.items():
            if value in text:
                raise AlfredError(
                    f"Not changed: a hidden value would become readable in {place}. "
                    "Make this change in Alfred or a text editor instead."
                )


def _same_rules(before: Workflow, after: Workflow) -> bool:
    one, two = Redactor(before), Redactor(after)
    return (one.names, one.values) == (two.names, two.values)


def _everything(workflow: Workflow) -> dict[str, Any]:
    return {**workflow.info, "prefs": workflow.prefs}


def _texts(workflow: Workflow) -> dict[str, str]:
    found = {}
    for path in list_files(workflow.path):
        name = path.relative_to(workflow.path).as_posix()
        if path.is_symlink() or name.casefold() in RESERVED_FILES:
            continue
        try:
            if path.stat().st_size <= MAX_TEXT:
                found[name] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
    return found


def _shown(workflow: Workflow, files: dict[str, str]) -> dict[str, str]:
    """All text the server would show for this version, and where it is."""
    redactor = Redactor(workflow)
    settings = redactor.tree(_everything(workflow))
    shown = {"the workflow's settings": "\0".join(_strings(settings))}
    return shown | {name: redactor.text(text) for name, text in files.items()}


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
