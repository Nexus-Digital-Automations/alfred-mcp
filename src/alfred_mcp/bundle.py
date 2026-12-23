"""Find the active Alfred preferences bundle and resolve names inside it."""

import hashlib
import json
import os
import plistlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import AlfredError

Plist = dict[str, Any]

SUPPORT_ENV = "ALFRED_MCP_SUPPORT_DIR"
CLOUD_ENV = "ALFRED_MCP_ALLOW_CLOUD_STORAGE"
FOLDER_RE = re.compile(r"user\.workflow\.[A-Za-z0-9-]+")
# Changed only through their own tools, because a bad write breaks the workflow.
RESERVED_FILES = {"info.plist", "prefs.plist"}


def support_dir() -> Path:
    override = os.environ.get(SUPPORT_ENV)
    if override:
        return Path(override)
    return Path.home() / "Library/Application Support/Alfred"


def is_live() -> bool:
    """False when pointed at a test copy, so Alfred itself is never contacted."""
    return not os.environ.get(SUPPORT_ENV)


def in_cloud_storage(path: Path) -> bool:
    library = Path.home() / "Library"
    clouds = (library / "CloudStorage", library / "Mobile Documents")
    return any(is_inside(path, cloud) for cloud in clouds)


def is_inside(path: Path, folder: Path) -> bool:
    """Compare the folders themselves: on a Mac, "library" and "Library" are one."""
    if not folder.exists():
        return False
    path = path.resolve()
    return any(p.exists() and p.samefile(folder) for p in (path, *path.parents))


def workflows_dir() -> Path:
    """Return the workflows folder Alfred is using now, or fail. Never create it."""
    pointer = support_dir() / "prefs.json"
    try:
        current = json.loads(pointer.read_text(encoding="utf-8"))["current"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AlfredError(
            f"Cannot read the active preferences location from {pointer}."
        ) from exc
    if not isinstance(current, str) or not current:
        raise AlfredError(f"The 'current' value in {pointer} is not a path.")
    folder = Path(current).expanduser() / "workflows"
    if not folder.is_dir():
        raise AlfredError(f"Alfred points at {folder}, which does not exist.")
    if in_cloud_storage(folder) and os.environ.get(CLOUD_ENV) != "1":
        raise AlfredError(
            f"Alfred points at a cloud storage folder ({folder}). Refusing to use it. "
            f"Set {CLOUD_ENV}=1 if that is really the live bundle."
        )
    return folder.resolve()


@dataclass
class Workflow:
    """One workflow folder with its parsed property lists."""

    path: Path
    info: Plist
    prefs: Plist
    info_raw: bytes = b""
    prefs_raw: bytes | None = None

    @property
    def id(self) -> str:
        return self.path.name

    @property
    def name(self) -> str:
        return str(self.info.get("name", ""))

    @property
    def bundleid(self) -> str:
        return str(self.info.get("bundleid", ""))

    @property
    def objects(self) -> list[Plist]:
        objects: list[Plist] = self.info.setdefault("objects", [])
        return objects

    @property
    def connections(self) -> dict[str, list[Plist]]:
        links: dict[str, list[Plist]] = self.info.setdefault("connections", {})
        return links

    @property
    def variables(self) -> Plist:
        variables: Plist = self.info.get("variables", {})
        return variables

    @property
    def config_fields(self) -> list[Plist]:
        fields: list[Plist] = self.info.get("userconfigurationconfig", [])
        return fields

    def node(self, uid: str) -> Plist:
        for obj in self.objects:
            if obj.get("uid") == uid:
                return obj
        raise AlfredError(f"No node with uid '{uid}' in '{self.name}'.")


def parse_plist(raw: bytes, label: str) -> Plist:
    try:
        content = plistlib.loads(raw)
    except Exception as exc:  # plistlib raises many types on malformed input
        raise AlfredError(f"{label} is not a valid property list.") from exc
    if not isinstance(content, dict):
        raise AlfredError(f"{label} is not a dictionary.")
    return content


def check_shape(info: Plist, label: str) -> None:
    """Refuse a property list whose parts have types Alfred never writes."""

    def expect(value: Any, kind: type, what: str) -> None:
        if value is not None and not isinstance(value, kind):
            raise AlfredError(f"{label} is malformed: {what} has the wrong type.")

    def entries(holder: Plist, key: str) -> list[Plist]:
        expect(holder.get(key), list, key)
        for item in holder.get(key) or []:
            if not isinstance(item, dict):
                raise AlfredError(f"{label} is malformed: {key} has the wrong type.")
        return holder.get(key) or []

    for key in ("name", "bundleid"):
        expect(info.get(key), str, key)
    for key in ("connections", "variables", "uidata"):
        expect(info.get(key), dict, key)
    expect(info.get("variablesdontexport"), list, "variablesdontexport")
    for name in info.get("variablesdontexport", []):
        expect(name, str, "variablesdontexport")
    for spot in info.get("uidata", {}).values():
        expect(spot, dict, "uidata")
    for item in entries(info, "userconfigurationconfig"):
        expect(item.get("config"), dict, "config")
    for source in info.get("connections", {}):
        for link in entries(info["connections"], source):
            expect(link.get("destinationuid"), str, "destinationuid")
            expect(link.get("sourceoutputuid"), str, "sourceoutputuid")
            expect(link.get("modifiers"), int, "modifiers")
    for node in entries(info, "objects"):
        if not isinstance(node.get("uid"), str) or not isinstance(
            node.get("type"), str
        ):
            raise AlfredError(f"{label} is malformed: a node has no uid or type.")
        expect(node.get("config"), dict, "config")
        expect(node.get("inboundconfig"), dict, "inboundconfig")
        config = node.get("config", {})
        for key in ("triggerid", "scriptfile", "externaltriggerid", "workflowbundleid"):
            expect(config.get(key), str, key)
        if isinstance(config.get("type"), dict | list):
            raise AlfredError(f"{label} is malformed: type has the wrong type.")
        if node["type"].endswith("utility.conditional"):
            for condition in entries(config, "conditions"):
                expect(condition.get("uid"), str, "uid")


def load(path: Path) -> Workflow:
    info_path, prefs_path = path / "info.plist", path / "prefs.plist"
    if path.is_symlink() or info_path.is_symlink() or prefs_path.is_symlink():
        raise AlfredError(f"{path.name} uses symbolic links; refusing to touch it.")
    try:
        info_raw = info_path.read_bytes()
        prefs_raw = prefs_path.read_bytes() if prefs_path.exists() else None
    except OSError as exc:
        raise AlfredError(f"Cannot read {path.name}: {exc.strerror}.") from exc
    prefs = parse_plist(prefs_raw, f"{path.name}/prefs.plist") if prefs_raw else {}
    info = parse_plist(info_raw, f"{path.name}/info.plist")
    check_shape(info, f"{path.name}/info.plist")
    return Workflow(path, info, prefs, info_raw, prefs_raw)


def load_all() -> tuple[list[Workflow], list[dict[str, str]]]:
    """Return every readable workflow, plus the unreadable ones with the reason."""
    found, broken = [], []
    for path in sorted(workflows_dir().iterdir()):
        if not FOLDER_RE.fullmatch(path.name):
            continue
        try:
            found.append(load(path))
        except AlfredError as exc:
            broken.append({"id": path.name, "error": str(exc)})
    return found, broken


def resolve(identifier: str) -> Workflow:
    """Match a folder ID, bundle ID or name exactly. Never guess."""
    if FOLDER_RE.fullmatch(identifier):
        # The disk ignores letter case, so ask for the exact name.
        if identifier in os.listdir(workflows_dir()):
            return load(workflows_dir() / identifier)
        raise AlfredError(f"No workflow folder '{identifier}'.")
    wanted = identifier.strip().casefold()
    if not wanted:
        raise AlfredError("A workflow ID, bundle ID or name is required.")
    everything, _ = load_all()
    hits = [
        w for w in everything if wanted in (w.bundleid.casefold(), w.name.casefold())
    ]
    if len(hits) == 1:
        return hits[0]
    if hits:
        ids = ", ".join(w.id for w in hits)
        raise AlfredError(
            f"'{identifier}' matches {len(hits)} workflows. Use one ID: {ids}."
        )
    close = [f"{w.name} ({w.id})" for w in everything if wanted in w.name.casefold()]
    hint = f" Similar names: {'; '.join(close[:5])}." if close else ""
    raise AlfredError(f"No workflow is exactly '{identifier}'.{hint}")


def file_in(workflow: Path, relative: str) -> Path:
    """Resolve a relative file path, refusing anything outside the workflow."""
    parts = relative.split("/")
    if (
        "\0" in relative
        or relative.startswith("~")
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise AlfredError(f"'{relative}' is not a plain path inside the workflow.")
    target = workflow
    for part in parts:
        target = target / part
        if target.is_symlink():
            raise AlfredError(f"'{relative}' goes through a symbolic link.")
    if not target.resolve().is_relative_to(workflow.resolve()):
        raise AlfredError(f"'{relative}' is outside the workflow folder.")
    return target


def list_files(folder: Path) -> list[Path]:
    """Every file and symbolic link below a folder, without following links."""
    files: list[Path] = []
    for root, dirs, names in os.walk(folder, followlinks=False):
        base = Path(root)
        files += [base / n for n in names]
        files += [base / d for d in dirs if (base / d).is_symlink()]
    return sorted(files)


def tree_digest(folder: Path) -> str:
    """Hash of every path, mode and content, to prove a folder did not change."""
    digest = hashlib.sha256()
    for path in list_files(folder):
        digest.update(str(path.relative_to(folder)).encode() + b"\0")
        digest.update(oct(path.lstat().st_mode).encode() + b"\0")
        if path.is_symlink():
            digest.update(str(path.readlink()).encode())
        else:
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()
