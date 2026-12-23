"""Review and import .alfredworkflow files."""

import os
import stat
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Any

from .bundle import (
    RESERVED_FILES,
    Plist,
    Workflow,
    check_shape,
    file_in,
    in_cloud_storage,
    load_all,
    parse_plist,
)
from .errors import AlfredError
from .languages import LANGUAGE_NAMES
from .nodes import SCRIPT_TYPES, short_type, strip_hotkeys
from .packaging import JUNK, check_bundleid, install_folder
from .redact import HIDDEN, Redactor, shorten
from .store import dump, locked, staging

MAX_ENTRIES = 10_000
MAX_BYTES = 300 * 1024 * 1024
CHUNK = 64 * 1024
MAX_SCRIPT = 20_000
MAX_SETTING = 4_000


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
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise AlfredError(f"Unsupported compression: {entry.filename}")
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
    if in_cloud_storage(path):
        raise AlfredError(
            "This server does not read cloud storage. Copy the file to a local folder."
        )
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
        # Small reads: one large read unpacks everything before it checks the size.
        with archive.open(name) as source:
            return b"".join(iter(lambda: source.read(CHUNK), b""))
    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        RuntimeError,
        NotImplementedError,
        OSError,
    ) as exc:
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
    sources: dict[str, str] = {}
    info = _hide(info, secrets, sources)
    workflow = Workflow(Path("/nonexistent"), info, {})
    settings = {k: v for k, v in info.items() if k not in ("objects", "uidata")}
    return {
        **_plain(settings, MAX_SETTING),
        "nodes": [_reviewed(node) for node in workflow.objects],
        "files": [f"{e.filename} ({e.file_size} bytes)" for e in entries][:300],
        "file_count": len(entries),
        "hidden_because_secret_in": [
            {"workflow_id": key, "name": sources[key]} for key in sorted(sources)
        ],
    }


def _installed_secrets() -> dict[str, dict[str, str]]:
    """What is hidden in the installed workflows, longest first.

    Each value comes with the IDs and names of all workflows that hide it, because
    names can be shared or chosen to mislead.
    """
    known: dict[str, dict[str, str]] = {}
    for workflow in load_all()[0]:
        redactor = Redactor(workflow)
        redactor.learn({**workflow.info, "prefs": workflow.prefs})
        name = redactor.text(workflow.name)
        for value in redactor.values:
            known.setdefault(value, {})[workflow.id] = name
    return dict(sorted(known.items(), key=lambda pair: len(pair[0]), reverse=True))


def _hide(
    value: Any, secrets: dict[str, dict[str, str]], sources: dict[str, str]
) -> Any:
    """Hide the secrets, and note which workflows they came from."""
    if isinstance(value, str):
        for secret, source in secrets.items():
            if secret in value:
                value = value.replace(secret, HIDDEN)
                sources.update(source)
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
            return install_folder(new) | {"hotkeys_cleared": cleared}
