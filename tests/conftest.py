"""A made-up Alfred bundle in a temporary folder. The real one is never used."""

import json
import plistlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from alfred_mcp import alfred

Make = Callable[..., Path]


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point every path the server uses at a temporary home folder."""
    home = tmp_path / "home"
    support = home / "Library/Application Support/Alfred"
    (support / "Alfred.alfredpreferences/workflows").mkdir(parents=True)
    (home / "Downloads").mkdir()
    (support / "prefs.json").write_text(
        json.dumps({"current": str(support / "Alfred.alfredpreferences")})
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ALFRED_MCP_SUPPORT_DIR", str(support))
    monkeypatch.setenv("ALFRED_MCP_STATE_DIR", str(tmp_path / "state"))

    def fake_trash(path: Path) -> None:
        path.rename(tmp_path / f"trashed-{path.name}")

    monkeypatch.setattr(alfred, "trash", fake_trash)
    return home


@pytest.fixture
def workflows(home: Path) -> Path:
    return (
        home / "Library/Application Support/Alfred/Alfred.alfredpreferences/workflows"
    )


@pytest.fixture
def make(workflows: Path) -> Make:
    """Create a keyword -> script workflow, with any plist values overridden."""

    def build(number: int, name: str, **changes: Any) -> Path:
        folder = workflows / f"user.workflow.{number:08d}-AAAA"
        folder.mkdir()
        info = {
            "name": name,
            "bundleid": f"test.{number}",
            "objects": [
                {
                    "type": "alfred.workflow.input.keyword",
                    "uid": "KEY",
                    "version": 1,
                    "config": {
                        "keyword": f"kw{number}",
                        "text": name,
                        "subtext": "",
                        "argumenttype": 1,
                        "withspace": True,
                    },
                },
                {
                    "type": "alfred.workflow.action.script",
                    "uid": "RUN",
                    "version": 2,
                    "config": {
                        "script": "echo one\necho two",
                        "type": 5,
                        "scriptfile": "",
                        "scriptargtype": 1,
                        "escaping": 102,
                        "concurrently": False,
                    },
                },
            ],
            "connections": {
                "KEY": [
                    {
                        "destinationuid": "RUN",
                        "modifiers": 0,
                        "modifiersubtext": "",
                        "vitoclose": False,
                    }
                ]
            },
            "uidata": {"KEY": {"xpos": 50, "ypos": 50}},
            **changes,
        }
        (folder / "info.plist").write_bytes(plistlib.dumps(info))
        return folder

    return build
