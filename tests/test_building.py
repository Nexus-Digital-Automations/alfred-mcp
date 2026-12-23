"""Building and editing workflows through the tools."""

import plistlib
import time
from pathlib import Path
from typing import Any

import anyio
import pytest
from conftest import Make
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

from alfred_mcp import alfred, store
from alfred_mcp import tools_edit as edit
from alfred_mcp import tools_read as read
from alfred_mcp import tools_workflow as whole
from alfred_mcp.bundle import tree_digest
from alfred_mcp.catalogue import NODE_TYPES, PREFIX
from alfred_mcp.errors import AlfredError
from alfred_mcp.redact import secret_name
from alfred_mcp.server import mcp


def info_of(folder: Path) -> dict[str, Any]:
    content: dict[str, Any] = plistlib.loads((folder / "info.plist").read_bytes())
    return content


def test_every_node_type_can_be_added(make: Make) -> None:
    folder = make(1, "One")
    for kind, spec in NODE_TYPES.items():
        done = edit.alfred_add_node("One", kind)
        node = next(
            o for o in info_of(folder)["objects"] if o["uid"] == done["node_uid"]
        )
        assert (node["type"], node["version"]) == (PREFIX + kind, spec.version)
        assert node.get("config", {}) == spec.defaults


def test_build_a_branching_workflow_from_nothing(workflows: Path) -> None:
    made = whole.alfred_create_workflow(
        "Built",
        "external_trigger",
        "test.built",
        script="print(1)",
        language="python3",
        trigger_id="go",
    )
    wid, uids = made["workflow_id"], made["nodes"]
    assert made["problems"] == []
    branch = edit.alfred_add_node(
        wid,
        "utility.conditional",
        {
            "conditions": [
                {"inputstring": "{query}", "matchstring": "a", "outputlabel": "is a"}
            ]
        },
        connect_from=uids["script"],
    )["node_uid"]
    end = edit.alfred_add_node(wid, "output.clipboard")["node_uid"]
    edit.alfred_connect_nodes(wid, branch, end, output="is a")
    edit.alfred_connect_nodes(wid, branch, uids["notification"], ["cmd", "shift"], "Hi")
    with pytest.raises(ToolError, match="already connected"):
        edit.alfred_connect_nodes(wid, branch, end, output="is a")
    info = info_of(workflows / wid)
    condition = next(o for o in info["objects"] if o["uid"] == branch)["config"]
    links = info["connections"][branch]
    assert links[0]["sourceoutputuid"] == condition["conditions"][0]["uid"]
    assert links[1]["modifiers"] == (1 << 20) + (1 << 17)
    script = next(o for o in info["objects"] if o["uid"] == uids["script"])
    assert script["config"]["type"] == 9
    assert script["config"]["script"] == "print(1)"
    shown = read.alfred_get_workflow(wid)["connections"]
    assert {"from": branch, "to": end, "output": "is a"} in shown
    assert read.alfred_validate_workflow(wid)["with_problems"] == []
    assert edit.alfred_remove_node(wid, branch)["connections_removed"] == 3
    assert branch not in str(info_of(workflows / wid))


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"scirpt": "x"}, "no setting"),
        ({"concurrently": 1}, "must be bool"),
        ({"type": "cobol"}, "Unknown language"),
    ],
)
def test_wrong_settings_are_refused(
    make: Make, config: dict[str, Any], message: str
) -> None:
    folder = make(1, "One")
    before = tree_digest(folder)
    with pytest.raises(ToolError, match=message):
        edit.alfred_edit_node("One", "RUN", config)
    assert tree_digest(folder) == before


def test_script_edits(make: Make) -> None:
    folder = make(1, "One")
    edit.alfred_update_script_node("One", "echo 2", old_text="echo two")
    config = info_of(folder)["objects"][1]["config"]
    assert config["script"] == "echo one\necho 2"
    assert config["type"] == 5
    with pytest.raises(ToolError, match="exactly once"):
        edit.alfred_update_script_node("One", "x", old_text="echo")
    with pytest.raises(ToolError, match="no keyword"):
        edit.alfred_update_script_node("One", "x", keyword="kw")
    edit.alfred_add_node("One", "action.script")
    with pytest.raises(ToolError, match="Say which script"):
        edit.alfred_update_script_node("One", "x")


def test_external_script_node_points_to_its_file(make: Make) -> None:
    make(1, "One")
    edit.alfred_edit_node("One", "RUN", {"type": "external", "scriptfile": "go.sh"})
    with pytest.raises(ToolError, match=r"go\.sh"):
        edit.alfred_update_script_node("One", "x")
    problems = read.alfred_validate_workflow("One")["with_problems"][0]["problems"]
    assert problems[0]["message"] == "go.sh is missing."
    edit.alfred_edit_file("One", "go.sh", "#!/bin/sh\n")
    problems = read.alfred_validate_workflow("One")["with_problems"][0]["problems"]
    assert problems[0]["message"] == "go.sh is not executable."
    edit.alfred_edit_file("One", "go.sh", "#!/bin/sh\n", executable=True)
    assert read.alfred_validate_workflow("One")["with_problems"] == []


def test_file_edit_keeps_mode_and_line_endings(make: Make) -> None:
    folder = make(1, "One")
    path = folder / "run.sh"
    path.write_bytes(b"one\r\ntwo\r\n")
    path.chmod(0o755)
    edit.alfred_edit_file("One", "run.sh", "2", old_text="two")
    assert path.read_bytes() == b"one\r\n2\r\n"
    assert path.stat().st_mode & 0o777 == 0o755


def test_configuration_fields(make: Make) -> None:
    folder = make(1, "One")
    edit.alfred_define_config_field(
        "One", "size", "popupbutton", "Size", config={"pairs": [["S", "s"], ["L", "l"]]}
    )
    with pytest.raises(ToolError, match="Choose one of"):
        edit.alfred_set_config("One", "size", "xl")
    edit.alfred_set_config("One", "size", "l")
    assert plistlib.loads((folder / "prefs.plist").read_bytes()) == {"size": "l"}
    field = read.alfred_get_variables("One")["configuration"][0]
    assert (field["value"], field["set_by_user"]) == ("l", True)
    edit.alfred_set_config("One", "size", None)
    assert not (folder / "prefs.plist").exists()


def test_new_secret_variables_are_not_exported(make: Make) -> None:
    folder = make(1, "One")
    edit.alfred_set_variable("One", "api_key", "abcdefgh")
    edit.alfred_set_variable("One", "city", "Oslo")
    assert info_of(folder)["variablesdontexport"] == ["api_key"]


def test_duplicate_is_independent(make: Make, workflows: Path) -> None:
    hotkey = {
        "type": "alfred.workflow.trigger.hotkey",
        "uid": "HOT",
        "version": 2,
        "config": {"hotkey": 12, "hotmod": 1 << 20, "action": 0},
    }
    folder = make(1, "One", objects=[hotkey], connections={})
    before = tree_digest(folder)
    with pytest.raises(ToolError, match="new one"):
        whole.alfred_duplicate_workflow("One", "Two")
    done = whole.alfred_duplicate_workflow("One", "Two", "test.two")
    copy = info_of(workflows / done["workflow_id"])
    assert copy["disabled"] is True
    assert copy["objects"][0]["uid"] != "HOT"
    assert "hotkey" not in copy["objects"][0]["config"]
    assert tree_digest(folder) == before


def test_restore_undoes_an_edit_and_can_be_undone(make: Make) -> None:
    folder = make(1, "One")
    before = tree_digest(folder)
    edited = edit.alfred_edit_file("One", "new.txt", "x")
    after = tree_digest(folder)
    undo = whole.alfred_restore_snapshot(folder.name, edited["snapshot_id"])
    assert undo["files_that_differ"] == ["new.txt"]
    assert tree_digest(folder) == before
    whole.alfred_restore_snapshot(folder.name, undo["snapshot_id"])
    assert tree_digest(folder) == after


def test_old_snapshots_are_pruned(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    make(1, "One")
    monkeypatch.setattr(store, "KEEP_SNAPSHOTS", 3)
    for number in range(5):
        edit.alfred_update_workflow_info("One", version=str(number))
    assert len(read.alfred_list_snapshots("One")["snapshots"]) == 3


def test_validation_finds_breakage(make: Make) -> None:
    link = {"destinationuid": "GONE", "modifiers": 0}
    make(1, "One", connections={"KEY": [link]})
    clash = make(2, "Two")
    info = info_of(clash)
    info["objects"][0]["config"]["keyword"] = "kw1"
    (clash / "info.plist").write_bytes(plistlib.dumps(info))
    report = read.alfred_validate_workflow("One")["with_problems"][0]["problems"]
    messages = " ".join(p["message"] for p in report)
    assert "missing node GONE" in messages
    assert "'Two' also uses keyword 'kw1'" in messages


def test_unreadable_workflow_is_reported(make: Make) -> None:
    folder = make(1, "One")
    (folder / "info.plist").write_text("garbage")
    listed = read.alfred_list_workflows()
    assert listed["total"] == 0
    assert listed["unreadable"][0]["id"] == folder.name


@pytest.mark.parametrize(
    ("name", "secret"),
    [
        ("API_KEY", True),
        ("apiKey", True),
        ("key", True),
        ("openai_token", True),
        ("db_password", True),
        ("keyword", False),
        ("search_keyword", False),
        ("hotkey", False),
        ("author", False),
        ("monkey", False),
        ("path", False),
    ],
)
def test_secret_names(name: str, secret: bool) -> None:
    assert secret_name(name) is secret


def test_tools_work_over_the_protocol(make: Make) -> None:
    make(1, "One")

    async def talk() -> None:
        async with Client(mcp) as client:
            tools = (await client.list_tools()).tools
            assert len(tools) == 31
            assert all(t.description and t.annotations for t in tools)
            good = await client.call_tool("alfred_list_workflows", {})
            assert not good.is_error
            assert '"total":1' in str(good.content[0])
            bad = await client.call_tool("alfred_get_workflow", {"identifier": "x"})
            assert bad.is_error
            assert "No workflow is exactly" in str(bad.content[0])

    anyio.run(talk)


def test_calls_within_the_same_workflow_are_understood(make: Make) -> None:
    def call(target: str) -> dict[str, Any]:
        return {
            "type": "alfred.workflow.output.callexternaltrigger",
            "uid": f"CALL-{target}",
            "version": 1,
            "config": {"workflowbundleid": "self", "externaltriggerid": target},
        }

    listing = {
        "type": "alfred.workflow.input.listfilter",
        "uid": "LIST",
        "version": 1,
        "config": {"items": "x" * 5_000},
        "inboundconfig": {"externalid": "show"},
    }
    make(1, "One", objects=[listing, call("show"), call("gone")], connections={})
    report = read.alfred_validate_workflow("One")["with_problems"][0]["problems"]
    errors = [p["message"] for p in report if p["level"] == "error"]
    assert errors == ["Calls trigger 'gone', which is missing."]
    shown = read.alfred_get_workflow("One")["nodes"][0]["config"]["items"]
    assert len(shown) < 4_100
    full = read.alfred_get_workflow("One", node_uid="LIST")["node"]["config"]["items"]
    assert len(full) == 5_000


def test_new_workflow_waits_until_alfred_knows_it(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    make(1, "One")
    answers = ["Workflow not found", "Workflow not found", ""]
    calls = []

    def fake_osascript(*args: str) -> None:
        calls.append(args)
        answer = answers.pop(0)
        if answer:
            raise AlfredError(answer)

    monkeypatch.setattr(alfred, "is_live", lambda: True)
    monkeypatch.setattr(alfred, "osascript", fake_osascript)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    assert whole.alfred_create_workflow("New")["alfred_reload"] == "ok"
    assert len(calls) == 3
    answers[:] = ["Not allowed"]
    done = whole.alfred_create_workflow("Newer")
    assert done["alfred_reload"] == "failed: Not allowed"
