"""One test for each way the original server could cause harm."""

import json
import os
import plistlib
import subprocess
import types
import zipfile
from pathlib import Path
from typing import Any

import pytest
from conftest import Make
from mcp.server.mcpserver.exceptions import ToolError

from alfred_mcp import alfred, store
from alfred_mcp import tools_edit as edit
from alfred_mcp import tools_read as read
from alfred_mcp import tools_workflow as whole
from alfred_mcp.bundle import tree_digest, workflows_dir
from alfred_mcp.errors import AlfredError

SECRET = "mango-" * 3
WRITTEN = "hunter2" * 2


def info_of(folder: Path) -> dict[str, Any]:
    content: dict[str, Any] = plistlib.loads((folder / "info.plist").read_bytes())
    return content


# --- finding the bundle ------------------------------------------------------


def test_follows_the_current_pointer(home: Path, make: Make, tmp_path: Path) -> None:
    make(1, "In the default place")
    moved = tmp_path / "elsewhere/Alfred.alfredpreferences"
    (moved / "workflows").mkdir(parents=True)
    pointer = home / "Library/Application Support/Alfred/prefs.json"
    pointer.write_text(json.dumps({"current": str(moved)}))
    assert workflows_dir() == (moved / "workflows").resolve()
    assert read.alfred_list_workflows()["total"] == 0


@pytest.mark.parametrize("content", ["", "{}", '{"current": 3}', '{"current": "/no"}'])
def test_bad_pointer_fails_and_creates_nothing(home: Path, content: str) -> None:
    pointer = home / "Library/Application Support/Alfred/prefs.json"
    pointer.write_text(content)
    with pytest.raises(AlfredError):
        workflows_dir()
    assert not Path("/no").exists()


def test_refuses_a_cloud_storage_bundle(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cloud = home / "Library/CloudStorage/Drive/Alfred.alfredpreferences"
    (cloud / "workflows").mkdir(parents=True)
    link = home / "innocent"
    link.symlink_to(cloud)
    pointer = home / "Library/Application Support/Alfred/prefs.json"
    for path in (cloud, link):
        pointer.write_text(json.dumps({"current": str(path)}))
        with pytest.raises(AlfredError, match="cloud storage"):
            workflows_dir()
    monkeypatch.setenv("ALFRED_MCP_ALLOW_CLOUD_STORAGE", "1")
    assert workflows_dir() == (cloud / "workflows").resolve()


# --- path escape -------------------------------------------------------------

ESCAPES = ["../x.sh", "a/../../x.sh", "/tmp/x.sh", "~/x.sh", "", ".", "a//b", "a\0b"]


@pytest.mark.parametrize("name", ESCAPES)
def test_files_cannot_leave_the_workflow(make: Make, home: Path, name: str) -> None:
    make(1, "One")
    before = tree_digest(home)
    with pytest.raises(ToolError):
        edit.alfred_edit_file("One", name, "x")
    with pytest.raises(ToolError):
        edit.alfred_delete_file("One", name)
    with pytest.raises(ToolError):
        read.alfred_read_file("One", name)
    assert tree_digest(home) == before


def test_files_cannot_go_through_links(make: Make, home: Path) -> None:
    folder = make(1, "One")
    outside = home / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("private")
    (folder / "dir").symlink_to(outside)
    (folder / "file.txt").symlink_to(outside / "private.txt")
    for name in ("dir/private.txt", "dir/new.txt", "file.txt"):
        with pytest.raises(ToolError, match="symbolic link"):
            edit.alfred_edit_file("One", name, "x")
        with pytest.raises(ToolError, match="symbolic link"):
            read.alfred_read_file("One", name)
    assert [p.name for p in outside.iterdir()] == ["private.txt"]


@pytest.mark.parametrize("name", ["info.plist", "INFO.plist", "prefs.plist"])
def test_property_lists_are_not_plain_files(make: Make, name: str) -> None:
    make(1, "One")
    with pytest.raises(ToolError):
        edit.alfred_edit_file("One", name, "garbage")
    with pytest.raises(ToolError):
        read.alfred_read_file("One", name)


@pytest.mark.parametrize("bad", ["user.workflow./../..", "user.workflow.x/../.."])
def test_identifiers_cannot_leave_the_bundle(make: Make, bad: str) -> None:
    make(1, "One")
    with pytest.raises(ToolError):
        whole.alfred_delete_workflow(bad, confirm=True)
    with pytest.raises(ToolError):
        whole.alfred_restore_snapshot(bad, "20260101T000000000000Z-x")
    with pytest.raises(ToolError):
        whole.alfred_restore_snapshot("user.workflow.1", "../../x")


# --- AppleScript injection ---------------------------------------------------


def test_trigger_values_are_only_arguments(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    trigger = 't" & (do shell script "id") & "'
    argument = '\\" & (do shell script "id")\n-e "'
    node = {
        "type": "alfred.workflow.trigger.external",
        "uid": "T",
        "version": 1,
        "config": {"triggerid": trigger, "availableviaurlhandler": False},
    }
    make(1, "One", objects=[node], connections={})
    calls: list[tuple[list[str], str]] = []

    def fake_run(command: list[str], **options: Any) -> types.SimpleNamespace:
        calls.append((command, options["input"]))
        return types.SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(alfred, "is_live", lambda: True)
    monkeypatch.setattr(subprocess, "run", fake_run)
    whole.alfred_run_trigger("One", trigger, argument)
    command, script = calls[0]
    assert command == ["/usr/bin/osascript", "-", trigger, "test.1", argument]
    assert script == alfred.TRIGGER


def test_trigger_must_exist_and_be_enabled(make: Make) -> None:
    make(1, "One")
    make(2, "Off", disabled=True)
    with pytest.raises(ToolError, match="No external trigger"):
        whole.alfred_run_trigger("One", "nope")
    with pytest.raises(ToolError, match="disabled"):
        whole.alfred_run_trigger("Off", "nope")


# --- matching and deleting ---------------------------------------------------


def test_delete_needs_an_exact_match_and_confirmation(
    make: Make, workflows: Path
) -> None:
    folder = make(1, "Alpha Tool")
    make(2, "Beta")
    before = tree_digest(workflows)
    with pytest.raises(ToolError, match="Similar names: Alpha Tool"):
        whole.alfred_delete_workflow("Alpha", confirm=True)
    assert whole.alfred_delete_workflow("alpha tool")["applied"] is False
    assert tree_digest(workflows) == before
    assert whole.alfred_delete_workflow("Alpha Tool", confirm=True)["applied"]
    assert not folder.exists()
    assert read.alfred_list_workflows()["total"] == 1


def test_a_shared_name_is_refused(make: Make, workflows: Path) -> None:
    make(1, "Same")
    make(2, "same")
    before = tree_digest(workflows)
    with pytest.raises(ToolError, match="matches 2 workflows"):
        whole.alfred_delete_workflow("Same", confirm=True)
    assert tree_digest(workflows) == before


def test_deleted_workflow_can_be_restored(make: Make, workflows: Path) -> None:
    folder = make(1, "One")
    before = tree_digest(workflows)
    done = whole.alfred_delete_workflow("One", confirm=True)
    listed = read.alfred_list_snapshots()["snapshots"]
    assert listed[0]["workflow_still_exists"] is False
    whole.alfred_restore_snapshot(folder.name, done["snapshot_id"])
    assert tree_digest(workflows) == before


# --- saving ------------------------------------------------------------------


def test_failed_save_restores_every_file(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = make(1, "One")
    before = tree_digest(folder)
    real, calls = os.replace, []

    def fail_second(source: Any, target: Any) -> None:
        calls.append(target)
        if len(calls) == 2:
            raise OSError("disk full")
        real(source, target)

    monkeypatch.setattr(os, "replace", fail_second)
    with pytest.raises(OSError, match="disk full"):
        store.save_plists(
            folder,
            {
                "info.plist": plistlib.dumps({"name": "New"}),
                "prefs.plist": plistlib.dumps({"a": "b"}),
            },
        )
    assert tree_digest(folder) == before


def test_unsaveable_value_changes_nothing(make: Make) -> None:
    folder = make(1, "One")
    before = tree_digest(folder)
    with pytest.raises(ToolError, match="Not changed"):
        edit.alfred_update_workflow_info("One", readme="bad \x00 character")
    assert tree_digest(folder) == before


def test_edit_made_in_alfred_meanwhile_is_kept(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = make(1, "One")
    real = store.snapshot

    def snapshot_then_outside_edit(*args: Any) -> str:
        name = real(*args)
        info = info_of(folder) | {"readme": "typed by the user"}
        (folder / "info.plist").write_bytes(plistlib.dumps(info))
        return name

    monkeypatch.setattr(store, "snapshot", snapshot_then_outside_edit)
    with pytest.raises(ToolError, match="changed on disk"):
        edit.alfred_update_workflow_info("One", description="mine")
    assert info_of(folder)["readme"] == "typed by the user"


def test_dry_run_changes_nothing(make: Make, home: Path) -> None:
    make(1, "One")
    before = tree_digest(home)
    shown = edit.alfred_update_script_node("One", "echo new", dry_run=True)
    assert "+echo new" in shown["diff"].replace("\t", "").replace("<string>", "")
    assert shown["applied"] is False
    edit.alfred_edit_file("One", "a.txt", "x", dry_run=True)
    whole.alfred_duplicate_workflow("One", "Two", "test.two", dry_run=True)
    whole.alfred_create_workflow("Three", dry_run=True)
    assert tree_digest(home) == before


# --- secrets -----------------------------------------------------------------


def secretive(make: Make) -> Path:
    folder = make(
        1,
        "One",
        variables={"api_key": SECRET, "listed": "not-exported-value", "city": "Oslo"},
        variablesdontexport=["listed"],
        userconfigurationconfig=[
            {
                "type": "textfield",
                "variable": "login_token",
                "label": "Token",
                "description": "",
                "config": {"default": "", "placeholder": "", "required": True},
            }
        ],
    )
    (folder / "prefs.plist").write_bytes(plistlib.dumps({"login_token": "tok-987654"}))
    (folder / "main.py").write_text(f'call("{SECRET}")\npassword = {WRITTEN!r}\n')
    return folder


HIDDEN_VALUES = [SECRET, "not-exported-value", "tok-987654", WRITTEN]


def test_secrets_are_never_returned(make: Make) -> None:
    secretive(make)
    shown = json.dumps(
        [
            read.alfred_get_workflow("One"),
            read.alfred_get_variables("One"),
            read.alfred_read_file("One", "main.py"),
            edit.alfred_edit_file("One", "main.py", "x", old_text="call"),
            # The key can only change once no copy of the old one is left behind.
            edit.alfred_delete_file("One", "main.py"),
            edit.alfred_set_variable("One", "api_key", "brand-new-value"),
            edit.alfred_set_config("One", "login_token", "another-new-value"),
        ]
    )
    for value in [*HIDDEN_VALUES, "brand-new-value", "another-new-value"]:
        assert value not in shown
    assert "Oslo" in shown


def test_placeholder_cannot_overwrite_the_secret(make: Make) -> None:
    folder = secretive(make)
    before = tree_digest(folder)
    shown = read.alfred_read_file("One", "main.py")["content"]
    with pytest.raises(ToolError, match="placeholder"):
        edit.alfred_edit_file("One", "main.py", shown)
    with pytest.raises(ToolError, match="placeholder"):
        edit.alfred_set_variable("One", "api_key", "[hidden-by-alfred-mcp]")
    assert tree_digest(folder) == before


def test_export_leaves_out_secrets_and_linked_files(make: Make, home: Path) -> None:
    folder = secretive(make)
    # A copy of a variable's value would make the export refuse; see test_audit.py.
    (folder / "main.py").write_text(f"password = {WRITTEN!r}\n")
    (home / "private.txt").write_text("private")
    (folder / "link.txt").symlink_to(home / "private.txt")
    done = whole.alfred_export_workflow("One")
    with zipfile.ZipFile(done["file_path"]) as archive:
        assert sorted(archive.namelist()) == ["info.plist", "main.py"]
        info = plistlib.loads(archive.read("info.plist"))
    assert info["variables"] == {"api_key": "", "listed": "", "city": "Oslo"}
    assert done["variables_blanked"] == ["api_key", "listed"]
    assert done["links_left_out"] == ["link.txt"]
    assert done["check_for_secrets_before_sharing"] == ["main.py"]


def test_export_stays_put_and_never_replaces(make: Make, home: Path) -> None:
    make(1, "../../evil/name")
    done = whole.alfred_export_workflow("../../evil/name")
    path = Path(done["file_path"])
    assert path.parent == (home / "Downloads").resolve()
    content = path.read_bytes()
    with pytest.raises(ToolError, match="already exists"):
        whole.alfred_export_workflow("../../evil/name")
    assert path.read_bytes() == content
    cloud = home / "Library/CloudStorage/Drive"
    cloud.mkdir(parents=True)
    for folder in ("/tmp", str(cloud), str(home / "missing"), str(workflows_dir())):
        with pytest.raises(ToolError):
            whole.alfred_export_workflow("../../evil/name", folder)


# --- importing ---------------------------------------------------------------


def archive_with(path: Path, *entries: zipfile.ZipInfo | str) -> str:
    info = {"name": "Imported", "bundleid": "test.import", "objects": []}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("info.plist", plistlib.dumps(info))
        for entry in entries:
            archive.writestr(entry, "x")
    return str(path)


def link_entry() -> zipfile.ZipInfo:
    entry = zipfile.ZipInfo("link")
    entry.external_attr = 0o120777 << 16
    return entry


@pytest.mark.parametrize(
    "entry", ["../out.sh", "/abs.sh", "a\\..\\b", "INFO.PLIST", link_entry()]
)
def test_unsafe_archives_are_refused(
    tmp_path: Path, workflows: Path, entry: zipfile.ZipInfo | str
) -> None:
    file = archive_with(tmp_path / "bad.alfredworkflow", entry)
    with pytest.raises(ToolError):
        whole.alfred_import_workflow(file, confirm=True)
    assert list(workflows.iterdir()) == []


def test_import_needs_confirmation_and_arrives_disabled(
    tmp_path: Path, workflows: Path
) -> None:
    file = archive_with(tmp_path / "ok.alfredworkflow", "scripts/a.sh", "prefs.plist")
    assert whole.alfred_import_workflow(file)["applied"] is False
    assert list(workflows.iterdir()) == []
    done = whole.alfred_import_workflow(file, confirm=True)
    assert done["disabled"] is True
    folder = workflows / done["workflow_id"]
    assert (folder / "scripts/a.sh").read_text() == "x"
    assert not (folder / "prefs.plist").exists()
    with pytest.raises(ToolError, match="already uses the bundle ID"):
        whole.alfred_import_workflow(file, confirm=True)
