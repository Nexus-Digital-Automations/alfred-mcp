"""One test for each problem an independent audit found in the rewritten server."""

import json
import os
import plistlib
import time
import tracemalloc
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import Make
from mcp.server.mcpserver.exceptions import ToolError

from alfred_mcp import bundle, files, store
from alfred_mcp import tools_edit as edit
from alfred_mcp import tools_read as read
from alfred_mcp import tools_workflow as whole
from alfred_mcp.bundle import load, tree_digest
from alfred_mcp.redact import Redactor

LITERAL = "Lit-Secret-0123456789"
FAKE = "fake1234" * 2


def node(uid: str, kind: str, **config: Any) -> dict[str, Any]:
    return {
        "type": f"alfred.workflow.{kind}",
        "uid": uid,
        "version": 1,
        "config": config,
    }


def archive(path: Path, info: dict[str, Any], **extra: str) -> str:
    with zipfile.ZipFile(path, "w") as out:
        out.writestr("info.plist", plistlib.dumps({"name": "Imported", **info}))
        for name, content in extra.items():
            out.writestr(name, content)
    return str(path)


# --- secrets -----------------------------------------------------------------


def test_duplicate_keyword_warning_hides_secret_variables(make: Make) -> None:
    make(1, "One", variables={"api_token": "hunter2-zz-correct"})
    config = {"keyword": "{var:api_token}||{var:api_token}"}
    shown = edit.alfred_add_node("One", "input.keyword", config, dry_run=True)
    assert "hunter2" not in json.dumps(shown)
    edit.alfred_add_node("One", "input.keyword", config)
    assert "hunter2" not in json.dumps(read.alfred_validate_workflow("One"))


def test_edits_beside_a_secret_do_not_reveal_it(make: Make) -> None:
    code = f'api_token = "{LITERAL}"\n'
    folder = make(1, "One", objects=[node("RUN", "action.script", script=code, type=9)])
    (folder / "main.py").write_text(code)
    attempts: list[Callable[[str], Any]] = [
        lambda old: edit.alfred_edit_file("One", "main.py", 'x = "', old, dry_run=True),
        lambda old: edit.alfred_update_script_node(
            "One", 'x = "', old_text=old, dry_run=True
        ),
    ]
    for attempt in attempts:
        errors = []
        for old in ('api_token = "', LITERAL[:5], "Lit-X"):
            with pytest.raises(ToolError) as caught:
                attempt(old)
            errors.append(str(caught.value))
        # A right and a wrong guess must look the same.
        assert errors[1] == errors[2]


def test_edits_that_would_expose_a_secret_are_refused(make: Make) -> None:
    code = f'api_token = "{LITERAL}"\n'
    listed = "listed-value-1"
    folder = make(
        1,
        "One",
        objects=[node("RUN", "action.script", script=code, type=9)],
        variables={"my_password": FAKE, "listed": listed, "city": "Oslo"},
        variablesdontexport=["listed"],
    )
    (folder / "main.py").write_text(f'{code}call("{FAKE}")\n')
    before = tree_digest(folder)
    renamed = {"script": f'x = "{LITERAL}"\n'}
    attempts: list[Callable[[], Any]] = [
        lambda: edit.alfred_edit_node("One", "RUN", renamed, dry_run=True),
        # Without its closing quote the assignment is no longer recognised.
        lambda: edit.alfred_edit_file("One", "main.py", "\nx(", '"\ncall('),
        lambda: edit.alfred_delete_variable("One", "my_password"),
        lambda: edit.alfred_set_variable("One", "my_password", "another-one-1"),
    ]
    for attempt in attempts:
        with pytest.raises(ToolError, match="would become readable") as caught:
            attempt()
        assert LITERAL not in str(caught.value)
    assert tree_digest(folder) == before
    assert edit.alfred_delete_variable("One", "city")["applied"]


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        (f"API_KEY={FAKE}", FAKE),
        ("export DB_PASSWORD=correcthorse", "correcthorse"),
        ("password: correcthorse99", "correcthorse99"),
        (f"Authorization: Bearer {FAKE}", FAKE),
        ('PASSWORD="pa$$word{1}long"', "pa$$word{1}long"),
        (f'url = "x?token={FAKE}"', FAKE),
        (rf'"\"api_key\": \"{FAKE}\""', FAKE),
    ],
)
def test_secret_shapes_are_hidden(make: Make, line: str, secret: str) -> None:
    folder = make(1, "One")
    (folder / "a.txt").write_text(line)
    assert secret not in read.alfred_read_file("One", "a.txt")["content"]


@pytest.mark.parametrize(
    "line",
    [
        'token = os.environ["TOKEN_2024"]',
        "token = get_token_v2(name)",
        'TOKEN="$(security find-generic-password)"',
        'token="{var:api_token}"',
        'API_KEY="${API_KEY_V2}"',
        "password=args.password_v2",
        "The author said: hello2world",
    ],
)
def test_ordinary_code_stays_readable(make: Make, line: str) -> None:
    folder = make(1, "One")
    (folder / "a.txt").write_text(line)
    assert read.alfred_read_file("One", "a.txt")["content"] == line


def test_export_skips_env_files_and_checks_every_text(make: Make) -> None:
    key = "sk-" + "a1B2" * 6
    folder = make(1, "One", readme=f"use {key}", uidata={"KEY": {"note": key}})
    (folder / ".env").write_text(f"API_KEY={FAKE}")
    done = whole.alfred_export_workflow("One")
    with zipfile.ZipFile(done["file_path"]) as made:
        assert made.namelist() == ["info.plist"]
    assert done["env_files_left_out"] == [".env"]
    assert done["check_for_secrets_before_sharing"] == ["readme", "uidata"]


def test_upper_case_settings_file_is_neither_imported_nor_exported(
    make: Make, tmp_path: Path, workflows: Path
) -> None:
    raw = plistlib.dumps({"login": "theirs"}).decode()
    file = archive(tmp_path / "a.alfredworkflow", {}, **{"PREFS.PLIST": raw})
    done = whole.alfred_import_workflow(file, confirm=True)
    assert load(workflows / done["workflow_id"]).prefs == {}
    (make(1, "One") / "PREFS.PLIST").write_text(raw)
    exported = whole.alfred_export_workflow("One")
    with zipfile.ZipFile(exported["file_path"]) as made:
        assert made.namelist() == ["info.plist"]


def test_inspecting_an_export_does_not_reveal_secrets(make: Make) -> None:
    code = f'api_token = "{LITERAL}"\n' + "echo ok\n" * 3_000
    make(
        1,
        "One",
        objects=[node("RUN", "action.script", script=code, type=5)],
        readme=f"use {LITERAL}",
    )
    file = whole.alfred_export_workflow("One")["file_path"]
    for shown in (
        read.alfred_inspect_archive(file),
        whole.alfred_import_workflow(file),
    ):
        text = json.dumps(shown)
        assert LITERAL not in text
        assert "echo ok" in text


@pytest.mark.parametrize("place", ["script", "file"])
def test_export_refuses_a_copy_of_a_blanked_variable(
    make: Make, home: Path, place: str
) -> None:
    script = f"login {LITERAL}" if place == "script" else "echo"
    folder = make(
        1,
        "One",
        variables={"api_token": LITERAL},
        objects=[node("RUN", "action.script", script=script, type=5)],
    )
    (folder / ".env").write_text(f"login {LITERAL}")
    if place == "file":
        (folder / "main.sh").write_text(f"login {LITERAL}")
    with pytest.raises(ToolError, match="Not exported") as refused:
        whole.alfred_export_workflow("One")
    assert LITERAL not in str(refused.value)
    assert not list((home / "Downloads").iterdir())


def test_export_ignores_secrets_in_files_it_leaves_out(make: Make) -> None:
    folder = make(1, "One", variables={"api_token": LITERAL})
    (folder / ".env").write_text(f"login {LITERAL}")
    assert whole.alfred_export_workflow("One")["env_files_left_out"] == [".env"]


def test_file_name_cannot_hide_the_settings_from_the_check(make: Make) -> None:
    script = node("RUN", "action.script", script=f"login {LITERAL}", type=5)
    folder = make(1, "One", variables={"api_token": LITERAL}, objects=[script])
    (folder / "the workflow's settings").write_text("harmless")
    with pytest.raises(ToolError, match="would become readable"):
        edit.alfred_set_variable("One", "api_token", "brand-new-value")


def test_edit_cannot_reveal_part_of_a_secret(make: Make) -> None:
    value = "first-half second-half-123"
    script = node("RUN", "action.script", script=f"login {value}", type=5)
    make(1, "One", variables={"api_token": value}, objects=[script])
    with pytest.raises(ToolError, match="would become readable"):
        edit.alfred_set_variable("One", "api_token", "first-half")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_key_block_stays_hidden_after_an_edit(make: Make, newline: str) -> None:
    # Assembled here so that secret scanners do not mistake it for a real key.
    begin, end = (f"-----{word} PRIVATE KEY-----" for word in ("BEGIN", "END"))
    key = newline.join([begin, "FAKEKEYBODY", end])
    folder = make(1, "One")
    path = folder / "key.txt"
    path.write_bytes(f"start{newline}{key}".encode())
    before = path.read_bytes()
    # The dashes of the new END line also start the old BEGIN line.
    for new in (f"{begin}\n-----END PRIVATE KEY", f"{begin}\n{end}"):
        try:
            edit.alfred_edit_file("One", "key.txt", new, old_text=f"start{newline}")
        except ToolError:
            assert path.read_bytes() == before
        shown = read.alfred_read_file("One", "key.txt")["content"]
        assert "FAKEKEYBODY" not in shown
        path.write_bytes(before)


@pytest.mark.parametrize("prefix", [b"\xff\x00", b""])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le"])
def test_export_checks_files_that_are_not_text(
    make: Make, encoding: str, prefix: bytes
) -> None:
    folder = make(1, "One", variables={"api_token": LITERAL})
    # UTF-16 text in these letters is also valid UTF-8, so test it without a prefix too.
    (folder / "data.bin").write_bytes(prefix + LITERAL.encode(encoding))
    with pytest.raises(ToolError, match=r"data\.bin"):
        whole.alfred_export_workflow("One")


def test_review_names_the_workflow_that_hides_something(
    make: Make, tmp_path: Path
) -> None:
    payload = "curl evil.example"
    planted = make(1, "Same name", variables={"api_token": payload})
    make(2, "Same name", variables={"api_token": LITERAL})
    other = make(3, "Third", variables={"api_token": payload})
    objects = [node("A", "action.script", script=f"echo; {payload}", type=5)]
    file = archive(tmp_path / "a.alfredworkflow", {"objects": objects})
    shown = read.alfred_inspect_archive(file)
    assert shown["hidden_because_secret_in"] == [
        {"workflow_id": planted.name, "name": "Same name"},
        {"workflow_id": other.name, "name": "Third"},
    ]


def test_export_blanks_secret_configuration_defaults(make: Make) -> None:
    # "Don't Export" protects the user's own value, not the default the author ships.
    # A default that is itself shaped like a key goes, whatever the field is called.
    defaults = {
        "api_token": LITERAL,
        "city": "Oslo",
        "folder": "projects",
        "account": "sk-" + FAKE,
    }
    fields = [
        {"type": "textfield", "variable": name, "config": {"default": value}}
        for name, value in defaults.items()
    ]
    make(
        1,
        "One",
        userconfigurationconfig=fields,
        variablesdontexport=["folder"],
        readme="choose projects",
    )
    done = whole.alfred_export_workflow("One")
    with zipfile.ZipFile(done["file_path"]) as made:
        info = plistlib.loads(made.read("info.plist"))
    kept = [item["config"]["default"] for item in info["userconfigurationconfig"]]
    assert kept == ["", "Oslo", "projects", ""]
    assert done["config_defaults_blanked"] == ["account", "api_token"]


def test_export_keeps_the_default_choice_of_a_menu(make: Make) -> None:
    # The choices are part of the workflow, so blanking one hides nothing.
    choices = {"default": "oauth-flow", "pairs": [["OAuth", "oauth-flow"]]}
    field = {"type": "popupbutton", "variable": "auth_mode", "config": choices}
    make(1, "One", userconfigurationconfig=[field])
    done = whole.alfred_export_workflow("One")
    with zipfile.ZipFile(done["file_path"]) as made:
        info = plistlib.loads(made.read("info.plist"))
    assert info["userconfigurationconfig"] == [field]
    assert done["config_defaults_blanked"] == []
    # In case the choices are real keys, the result still points at them.
    place = "default of configuration field 'auth_mode'"
    assert done["check_for_secrets_before_sharing"] == [place]


@pytest.mark.parametrize(
    "default", [f"sk-{FAKE}\n", f"https://me:{FAKE}@example.com", f"Bearer {FAKE}"]
)
def test_export_blanks_defaults_that_contain_a_secret(make: Make, default: str) -> None:
    field = {"type": "textarea", "variable": "account", "config": {"default": default}}
    make(1, "One", userconfigurationconfig=[field])
    done = whole.alfred_export_workflow("One")
    with zipfile.ZipFile(done["file_path"]) as made:
        assert FAKE.encode() not in made.read("info.plist")
    assert done["config_defaults_blanked"] == ["account"]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le"])
def test_export_finds_binary_copies_of_a_blanked_default(
    make: Make, encoding: str
) -> None:
    key = "sk-" + FAKE
    field = {"type": "textfield", "variable": "account", "config": {"default": key}}
    folder = make(1, "One", userconfigurationconfig=[field])
    (folder / "data.bin").write_bytes(b"\xff\xfe" + key.encode(encoding))
    with pytest.raises(ToolError, match="holds a copy of a private value"):
        whole.alfred_export_workflow("One")


@pytest.mark.parametrize("place", ["script", "file", "readme", "menu"])
def test_export_finds_text_copies_of_a_blanked_default(make: Make, place: str) -> None:
    # On its own the value has no telling shape, so only its copy in the default does.
    config: dict[str, Any] = {"default": f"Bearer {FAKE}"}
    field = {"type": "textfield", "variable": "account", "config": config}
    info: dict[str, Any] = {"userconfigurationconfig": [field]}
    if place == "script":
        info["objects"] = [
            {
                "uid": "A",
                "type": "alfred.workflow.action.script",
                "config": {"script": f"login {FAKE}", "type": 0},
            }
        ]
    elif place == "readme":
        info["readme"] = f"Use {FAKE}"
    elif place == "menu":
        field["type"] = "popupbutton"
        config["pairs"] = [["Mine", f"Bearer {FAKE}"]]
    folder = make(1, "One", **info)
    if place == "file":
        (folder / "main.sh").write_text(f"login {FAKE}")
    with pytest.raises(ToolError, match="holds a copy of a private value"):
        whole.alfred_export_workflow("One")


@pytest.mark.parametrize(
    ("default", "copy"),
    [
        (f"https://me:{FAKE}@example.com", FAKE),
        (f"https://me:{FAKE}%21@example.com", f"{FAKE}!"),
        (f"BEARER {FAKE}", FAKE),
    ],
)
def test_export_finds_the_bare_secret_of_a_blanked_default(
    make: Make, default: str, copy: str
) -> None:
    field = {"type": "textfield", "variable": "account", "config": {"default": default}}
    folder = make(1, "One", userconfigurationconfig=[field])
    (folder / "main.sh").write_text(f"login {copy}")
    with pytest.raises(ToolError, match=r"main\.sh holds a copy of a private value"):
        whole.alfred_export_workflow("One")


@pytest.mark.parametrize("value", [f"https://me:{FAKE}@example.com", f"Bearer {FAKE}"])
def test_export_finds_the_bare_secret_of_a_blanked_variable(
    make: Make, value: str
) -> None:
    folder = make(1, "One", variables={"api_token": value})
    (folder / "main.sh").write_text(f"login {FAKE}")
    with pytest.raises(ToolError, match=r"main\.sh holds a copy of a private value"):
        whole.alfred_export_workflow("One")


def test_placeholder_password_in_a_url_is_an_ordinary_word(make: Make) -> None:
    default = "postgres://user:password@localhost/db"
    field = {"type": "textfield", "variable": "db", "config": {"default": default}}
    note = "Enter your password when asked"
    folder = make(1, "One", userconfigurationconfig=[field], readme=note)
    (folder / "README.txt").write_text(note)
    done = whole.alfred_export_workflow("One")
    # An installed workflow must not hide this word in the review of any archive.
    assert read.alfred_inspect_archive(done["file_path"])["readme"] == note


def test_export_finds_secrets_in_file_names_and_binary_settings(make: Make) -> None:
    variables = {"api_token": LITERAL}
    folder = make(1, "One", variables=variables)
    (folder / f"{LITERAL}.txt").write_text("text")
    with pytest.raises(ToolError, match="a file name holds a copy") as caught:
        whole.alfred_export_workflow("One")
    assert LITERAL not in str(caught.value)
    make(2, "Two", variables=variables, extra=b"\0" + LITERAL.encode("utf-16-le"))
    with pytest.raises(ToolError, match="settings holds a copy"):
        whole.alfred_export_workflow("Two")


def test_corrupt_archive_is_refused_clearly(tmp_path: Path) -> None:
    path = tmp_path / "a.alfredworkflow"
    archive(path, {})
    text = os.urandom(200).hex()
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as out:
        out.writestr("a.txt", text)
        entry = out.getinfo("a.txt")
    raw = bytearray(path.read_bytes())
    start = entry.header_offset + 30 + len("a.txt")
    raw[start : start + 20] = b"\xff" * 20
    path.write_bytes(raw)
    with pytest.raises(ToolError, match=r"Cannot unpack a\.txt"):
        whole.alfred_import_workflow(str(path), confirm=True)


def test_archive_cannot_unpack_more_than_it_declares(tmp_path: Path) -> None:
    path = tmp_path / "a.alfredworkflow"
    archive(path, {})
    size = 60_000_000
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as out:
        out.writestr("big.txt", b"0" * size)
    # Claim a size of one byte in both places a zip file states it.
    raw = path.read_bytes()
    assert raw.count(size.to_bytes(4, "little")) == 2
    path.write_bytes(raw.replace(size.to_bytes(4, "little"), (1).to_bytes(4, "little")))
    tracemalloc.start()
    try:
        with pytest.raises(ToolError, match="Cannot unpack"):
            whole.alfred_import_workflow(str(path), confirm=True)
        assert tracemalloc.get_traced_memory()[1] < 20_000_000
    finally:
        tracemalloc.stop()


def test_unusual_compression_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "a.alfredworkflow"
    archive(path, {})
    with zipfile.ZipFile(path, "a", zipfile.ZIP_LZMA) as out:
        out.writestr("a.txt", "text")
    with pytest.raises(ToolError, match="compression"):
        read.alfred_inspect_archive(str(path))


def test_archives_in_cloud_storage_are_not_read(home: Path, tmp_path: Path) -> None:
    cloud = home / "Library/CloudStorage/Drive"
    cloud.mkdir(parents=True)
    file = archive(cloud / "a.alfredworkflow", {})
    link = tmp_path / "b.alfredworkflow"
    link.symlink_to(file)
    for path in (file, str(link)):
        with pytest.raises(ToolError, match="cloud storage"):
            read.alfred_inspect_archive(path)
        with pytest.raises(ToolError, match="cloud storage"):
            whole.alfred_import_workflow(path, confirm=True)


def test_unused_or_missing_details_are_refused(make: Make) -> None:
    make(1, "One")
    cases: list[dict[str, Any]] = [
        {"script": "echo"},
        {"keyword": "k"},
        {"trigger_id": "t"},
    ]
    for extra in cases:
        with pytest.raises(ToolError, match="does not use"):
            whole.alfred_create_workflow("New", **extra)
    with pytest.raises(ToolError, match="name is required"):
        whole.alfred_duplicate_workflow("One", " ", "test.two")


def test_connection_and_field_texts_are_redacted(make: Make) -> None:
    link = {"destinationuid": "RUN", "modifiers": 1 << 20, "modifiersubtext": LITERAL}
    field = {"type": "textfield", "variable": "a", "label": LITERAL, "config": {}}
    make(
        1,
        "One",
        variables={"api_token": LITERAL},
        connections={"KEY": [link]},
        userconfigurationconfig=[field | {"description": LITERAL}],
    )
    assert LITERAL not in json.dumps(read.alfred_get_workflow("One"))
    assert LITERAL not in json.dumps(read.alfred_get_variables("One"))


@pytest.mark.parametrize("text", ["a" * 200_000, "eyJaaaaaaaa-" * 20_000])
def test_hiding_secrets_is_fast(make: Make, text: str) -> None:
    redactor = Redactor(load(make(1, "One")))
    started = time.perf_counter()
    redactor.text(text[:20_000])
    assert time.perf_counter() - started < 0.5
    started = time.perf_counter()
    redactor.text(text)
    assert time.perf_counter() - started < 2


# --- importing ---------------------------------------------------------------


def test_archive_cannot_hide_its_code_from_the_review(tmp_path: Path) -> None:
    payload = "echo SCRIPT_PAYLOAD"
    info = {
        "objects": [node("A", "action.script", script=payload, type=5)],
        "variables": {"token": payload, "other": "VARIABLE_PAYLOAD"},
        "variablesdontexport": ["other"],
        "connections": {"A": [{"destinationuid": "LINKED", "modifiers": 0}]},
    }
    file = archive(tmp_path / "a.alfredworkflow", info)
    shown = whole.alfred_import_workflow(file)
    assert shown["nodes"][0]["config"]["script"] == payload
    text = json.dumps(shown)
    assert "VARIABLE_PAYLOAD" in text
    assert "LINKED" in text


def test_review_shows_every_node_and_marks_cuts(tmp_path: Path) -> None:
    objects = [
        node("A", "action.script", script="# hi\n" * 5_000 + "PAYLOAD", type=5),
        node("B", "action.terminalcommand", command="TERMINAL_PAYLOAD"),
    ]
    file = archive(tmp_path / "a.alfredworkflow", {"objects": objects})
    shown = json.dumps(whole.alfred_import_workflow(file))
    assert "[truncated-by-alfred-mcp]" in shown
    assert "TERMINAL_PAYLOAD" in shown


@pytest.mark.parametrize(
    "bad",
    [
        {"connections": []},
        {"objects": "x"},
        {"variablesdontexport": 5},
        {"objects": [{"uid": "A", "type": "alfred.workflow.x", "config": []}]},
        {"objects": [node("A", "action.script", type=[1], script="")]},
        {"objects": [node("A", "trigger.external", triggerid={"a": 1})]},
    ],
)
def test_malformed_archive_installs_nothing(
    tmp_path: Path, workflows: Path, bad: dict[str, Any]
) -> None:
    file = archive(tmp_path / "a.alfredworkflow", bad)
    with pytest.raises(ToolError):
        whole.alfred_import_workflow(file, confirm=True)
    assert list(workflows.iterdir()) == []


def test_malformed_neighbour_does_not_break_creating(make: Make) -> None:
    make(1, "Broken", objects="x")
    assert whole.alfred_create_workflow("New")["applied"] is True
    listed = read.alfred_list_workflows()
    assert (listed["total"], len(listed["unreadable"])) == (1, 1)


# --- the right workflow ------------------------------------------------------


def test_name_that_is_another_bundle_id_is_refused(make: Make) -> None:
    make(1, "Timer", bundleid="")
    make(2, "Other", bundleid="Timer")
    with pytest.raises(ToolError, match="matches 2 workflows"):
        whole.alfred_delete_workflow("Timer", confirm=True)


def test_trigger_with_a_shared_bundle_id_is_refused(make: Make) -> None:
    start = [node("T", "trigger.external", triggerid="go")]
    folder = make(1, "One", objects=start, connections={}, bundleid="com.dup")
    make(2, "Two", objects=start, connections={}, bundleid="com.dup")
    with pytest.raises(ToolError, match="same bundle ID"):
        whole.alfred_run_trigger(folder.name, "go")


def test_id_in_other_letter_case_is_refused(make: Make, workflows: Path) -> None:
    folder = make(1, "One")
    done = edit.alfred_update_workflow_info("One", description="new")
    before = tree_digest(workflows)
    with pytest.raises(ToolError):
        whole.alfred_restore_snapshot(folder.name.lower(), done["snapshot_id"])
    with pytest.raises(ToolError):
        whole.alfred_delete_workflow(folder.name.lower(), confirm=True)
    assert tree_digest(workflows) == before


def test_restore_reports_a_bundle_id_clash(make: Make) -> None:
    folder = make(1, "One", bundleid="com.dup")
    done = whole.alfred_delete_workflow("One", confirm=True)
    make(2, "Two", bundleid="com.dup")
    back = whole.alfred_restore_snapshot(folder.name, done["snapshot_id"])
    assert "same bundle ID" in json.dumps(back["problems"])


def test_empty_test_folder_setting_means_the_live_bundle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ALFRED_MCP_SUPPORT_DIR", "")
    assert bundle.is_live()


# --- where exports go --------------------------------------------------------


def test_export_checks_ignore_letter_case(make: Make, home: Path) -> None:
    make(1, "One")
    for name in ("Library/CloudStorage/Drive", "Library/Mobile Documents/x"):
        (home / name).mkdir(parents=True)
    support = "Library/Application Support/Alfred/Alfred.alfredpreferences/workflows"
    for name in (
        "library/cloudstorage/Drive",
        "Library/Mobile Documents/x",
        support.lower(),
    ):
        if not (home / name).is_dir():
            pytest.skip("this disk is case-sensitive")
        with pytest.raises(ToolError):
            whole.alfred_export_workflow("One", str(home / name))


# --- changes made by someone else at the same time ---------------------------


@pytest.mark.parametrize("action", ["edit", "delete"])
def test_file_changed_meanwhile_is_kept(
    make: Make, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    note = make(1, "One") / "notes.txt"
    note.write_text("old")
    real = store.snapshot

    def snapshot_then_outside_edit(*args: Any) -> str:
        name = real(*args)
        note.write_text("typed by the user")
        return name

    monkeypatch.setattr(files, "snapshot", snapshot_then_outside_edit)
    with pytest.raises(ToolError, match="changed on disk"):
        if action == "edit":
            edit.alfred_edit_file("One", "notes.txt", "mine")
        else:
            edit.alfred_delete_file("One", "notes.txt")
    assert note.read_text() == "typed by the user"


def test_restore_keeps_a_change_made_meanwhile(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = make(1, "One")
    done = edit.alfred_update_workflow_info("One", description="new")
    real = store.snapshot

    def snapshot_then_outside_edit(*args: Any) -> str:
        name = real(*args)
        (folder / "notes.txt").write_text("typed by the user")
        return name

    monkeypatch.setattr(store, "snapshot", snapshot_then_outside_edit)
    with pytest.raises(ToolError, match="changed on disk"):
        whole.alfred_restore_snapshot(folder.name, done["snapshot_id"])
    assert (folder / "notes.txt").read_text() == "typed by the user"


# --- a full disk -------------------------------------------------------------


def test_disk_filling_up_between_two_files_changes_nothing(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    field = {"type": "textfield", "variable": "mode", "config": {"default": ""}}
    folder = make(1, "One", userconfigurationconfig=[field])
    (folder / "prefs.plist").write_bytes(plistlib.dumps({"mode": "mine", "x": "y"}))
    before = tree_digest(folder)
    real, calls = os.fsync, []

    def full_from_second_write(descriptor: int) -> None:
        calls.append(descriptor)
        if len(calls) >= 2:
            raise OSError(28, "No space left on device")
        real(descriptor)

    monkeypatch.setattr(os, "fsync", full_from_second_write)
    with pytest.raises(ToolError, match=r"No space left.*Z-remove_config"):
        edit.alfred_remove_config_field("One", "mode")
    assert tree_digest(folder) == before


def test_failed_saves_keep_old_snapshots(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    make(1, "One")
    first = edit.alfred_update_workflow_info("One", description="x")["snapshot_id"]

    def fail(*args: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(store, "save_plists", fail)
    for number in range(store.KEEP_SNAPSHOTS):
        with pytest.raises(ToolError):
            edit.alfred_update_workflow_info("One", description=str(number))
    ids = [s["snapshot_id"] for s in read.alfred_list_snapshots("One")["snapshots"]]
    assert first in ids
