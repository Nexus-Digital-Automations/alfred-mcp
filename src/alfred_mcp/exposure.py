"""Stop an edit from making a hidden secret visible."""

from typing import Any, NamedTuple

from .bundle import RESERVED_FILES, Workflow, list_files
from .errors import AlfredError
from .redact import Redactor

MAX_TEXT = 2_000_000
MASK = "\0"
# No file can have an empty name, so this cannot be mistaken for one.
SETTINGS = ""


class _View(NamedTuple):
    """A text, and a copy of the same length with every hidden character masked."""

    raw: str
    masked: str

    def visible(self, value: str) -> set[int]:
        """Which characters of the value can be read, wherever it occurs."""
        found: set[int] = set()
        start = self.raw.find(value)
        while start >= 0:
            part = self.masked[start : start + len(value)]
            if part.strip(MASK):
                found |= {i for i, char in enumerate(part) if char != MASK}
            start = self.raw.find(value, start + len(value))
        return found


def _join(views: list[_View]) -> _View:
    # One long text is much faster to search than thousands of short ones.
    return _View(MASK.join(v.raw for v in views), MASK.join(v.masked for v in views))


class _Recorder(Redactor):
    """Keeps every text that would be shown, instead of returning it redacted."""

    def __init__(self, workflow: Workflow) -> None:
        super().__init__(workflow)
        self.views: list[_View] = []

    def text(self, text: str) -> str:
        self.views.append(self.view(text))
        return text

    def view(self, text: str) -> _View:
        out, position = [], 0
        for start, end, _ in self._spans(text):
            if end > position:
                start = max(start, position)
                out += [text[position:start], MASK * (end - start)]
                position = end
        return _View(text, "".join([*out, text[position:]]))


def refuse_exposure(
    before: Workflow, after: Workflow, new_files: dict[str, str] | None = None
) -> None:
    """Fail if a value that is hidden now could be read after the edit."""
    place = exposed_place(before, after, new_files)
    if place:
        raise AlfredError(
            f"Not changed: a hidden value would become readable in {place}. "
            "Make this change in Alfred or a text editor instead."
        )


def exposed_place(
    before: Workflow, after: Workflow, new_files: dict[str, str] | None = None
) -> str | None:
    """Where a value that is hidden now could be read, even partly, afterwards.

    That happens when the text beside it changes, or when a secret variable changes
    while a copy of its old value stays behind in a script or file.
    """
    files = _texts(before)
    known = Redactor(before)
    known.learn(_everything(before), files)
    old = _shown(before, files)
    everything_before = _join(list(old.values()))
    changed = new_files or {}
    if _same_rules(before, after):
        # Unchanged files look the same as before, so only scan the rest.
        shown_after = old | _shown(after, changed)
    else:
        shown_after = _shown(after, files | changed)
    for value in known.values:
        readable = everything_before.visible(value)
        for place, view in shown_after.items():
            if view.visible(value) - readable:
                return place or "the workflow's settings"
    return None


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
                found[name] = path.read_bytes().decode()
        except (OSError, UnicodeDecodeError):
            continue
    return found


def _shown(workflow: Workflow, files: dict[str, str]) -> dict[str, _View]:
    """All text the server would show for this version, by file name."""
    recorder = _Recorder(workflow)
    recorder.tree(_everything(workflow))
    shown = {SETTINGS: _join(recorder.views)}
    return shown | {name: recorder.view(text) for name, text in files.items()}
