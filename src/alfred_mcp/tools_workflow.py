"""Tools that act on whole workflows, or ask Alfred to do something."""

from pathlib import Path
from typing import Any, Literal

from . import alfred, archives, nodes, packaging, store, validate
from .app import DESTROY, RUN, WRITE, tool
from .bundle import Plist, Workflow, load_all, resolve
from .errors import AlfredError
from .languages import EXTERNAL
from .redact import reject_placeholders

Template = Literal[
    "empty", "keyword_script", "script_filter", "hotkey_script", "external_trigger"
]
# Arguments a template cannot work without.
NEEDS: dict[str, tuple[str, ...]] = {
    "keyword_script": ("keyword",),
    "script_filter": ("keyword",),
    "external_trigger": ("trigger_id", "bundleid"),
}


@tool(WRITE)
def alfred_create_workflow(
    name: str,
    template: Template = "empty",
    bundleid: str = "",
    description: str = "",
    createdby: str = "",
    keyword: str = "",
    script: str = "",
    language: str = "zsh-no-rcs",
    trigger_id: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Create a workflow. Returns the new ID and the node uids.

    Args:
        name: Workflow name.
        template: "empty", or a start node connected to a script and a notification
            of its output (keyword_script, hotkey_script, external_trigger), or a
            single script_filter.
        bundleid: Reverse-domain ID such as com.example.thing. Must be unique, and is
            required for external_trigger.
        description: Short description.
        createdby: Author name.
        keyword: Needed by keyword_script and script_filter.
        script: Script text. The argument arrives as $1 (argv).
        language: bash, zsh, zsh-no-rcs, python3, ruby, perl, php, swift, applescript
            or javascript.
        trigger_id: Needed by external_trigger.
        dry_run: Return the property list without creating anything.
    """
    given = {"keyword": keyword, "trigger_id": trigger_id, "bundleid": bundleid}
    reject_placeholders([name, description, createdby, script, *given.values()])
    if not name.strip():
        raise AlfredError("A name is required.")
    missing = [need for need in NEEDS.get(template, ()) if not given[need]]
    if missing:
        raise AlfredError(f"The {template} template needs {' and '.join(missing)}.")
    unused = [
        arg
        for arg in ("keyword", "trigger_id")
        if given[arg] and arg not in NEEDS.get(template, ())
    ]
    if script and template == "empty":
        unused.append("script")
    if unused:
        raise AlfredError(f"The {template} template does not use {', '.join(unused)}.")
    if bundleid:
        packaging.check_bundleid(bundleid)
    if nodes.language_number(language) == EXTERNAL:
        raise AlfredError("Templates use an inline script. Start with 'empty'.")
    info: Plist = {
        "bundleid": bundleid,
        "connections": {},
        "createdby": createdby,
        "description": description,
        "disabled": False,
        "name": name,
        "objects": [],
        "readme": "",
        "uidata": {},
        "userconfigurationconfig": [],
        "variablesdontexport": [],
        "version": "1.0.0",
        "webaddress": "",
    }
    draft = Workflow(Path("/nonexistent"), info, {})
    code: Plist = {"script": script, "type": language}
    uids = _fill(draft, template, code, keyword, trigger_id)
    return packaging.create(info, dry_run) | {"nodes": uids}


def _fill(
    draft: Workflow, template: str, code: Plist, keyword: str, trigger_id: str
) -> dict[str, str]:
    """Add a template's nodes and connections; return their uids by role."""
    if template == "empty":
        return {}
    if template == "script_filter":
        config = {**code, "keyword": keyword, "title": draft.name}
        return {"script": nodes.add_node(draft, "input.scriptfilter", config)}
    typed = {
        "keyword": keyword,
        "text": draft.name,
        "argumenttype": 1,
        "withspace": True,
    }
    starts: dict[str, tuple[str, Plist]] = {
        "keyword_script": ("input.keyword", typed),
        "hotkey_script": ("trigger.hotkey", {}),
        "external_trigger": ("trigger.external", {"triggerid": trigger_id}),
    }
    kind, config = starts[template]
    shown = {"title": draft.name, "onlyshowifquerypopulated": True}
    start = nodes.add_node(draft, kind, config)
    script = nodes.add_node(draft, "action.script", code)
    notification = nodes.add_node(draft, "output.notification", shown)
    nodes.connect(draft, start, script)
    nodes.connect(draft, script, notification)
    return {"start": start, "script": script, "notification": notification}


@tool(WRITE)
def alfred_duplicate_workflow(
    identifier: str,
    name: str,
    bundleid: str = "",
    enabled: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy a workflow. The copy starts disabled and without recorded hotkeys.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        name: Name for the copy.
        bundleid: New bundle ID, required if the original has one.
        enabled: True to enable the copy at once.
        dry_run: Only report what would be copied.
    """
    reject_placeholders(name)
    if not name.strip():
        raise AlfredError("A name is required.")
    return packaging.duplicate(identifier, name, bundleid, enabled, dry_run)


@tool(DESTROY)
def alfred_import_workflow(
    file_path: str,
    bundleid: str | None = None,
    enable: bool = False,
    confirm: bool = False,
) -> dict[str, Any]:
    """Install an .alfredworkflow file as a new, disabled workflow.

    Args:
        file_path: The .alfredworkflow file.
        bundleid: Use this bundle ID instead of the archive's.
        enable: Enable it at once.
        confirm: Without true, only shows what the file contains.
    """
    return archives.import_file(file_path, bundleid, enable, confirm)


@tool(WRITE)
def alfred_export_workflow(
    identifier: str, output_dir: str | None = None
) -> dict[str, Any]:
    """Save a workflow as an .alfredworkflow file. Never replaces a file.

    The user's settings are left out. Secret variables, and configuration defaults
    with a secret-looking name (except in menus) or value, are blanked. Refused if a
    script or file holds a readable copy of one. Check
    check_for_secrets_before_sharing in the result before giving the file to anyone.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        output_dir: An existing folder in the home folder. Downloads by default.
    """
    return packaging.export(identifier, output_dir)


@tool(DESTROY)
def alfred_delete_workflow(identifier: str, confirm: bool = False) -> dict[str, Any]:
    """Move a workflow to the Trash. Without confirm=true, only shows which one."""
    return packaging.delete(identifier, confirm)


@tool(DESTROY)
def alfred_restore_snapshot(
    workflow_id: str, snapshot_id: str, dry_run: bool = False
) -> dict[str, Any]:
    """Put a workflow back as it was. The current state is snapshotted first."""
    return store.restore(workflow_id, snapshot_id, dry_run)


# --- talking to Alfred -------------------------------------------------------


@tool(RUN)
def alfred_run_trigger(
    identifier: str, trigger_id: str, argument: str = ""
) -> dict[str, Any]:
    """Start a workflow through one of its external triggers.

    Alfred does not report what the workflow did, only that it was started.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        trigger_id: ID of an external trigger in that workflow.
        argument: Text passed to the trigger.
    """
    w = resolve(identifier)
    if w.info.get("disabled"):
        raise AlfredError(f"'{w.name}' is disabled.")
    if not w.bundleid:
        raise AlfredError(f"'{w.name}' has no bundle ID, so Alfred cannot start it.")
    twins = [
        o.id
        for o in load_all()[0]
        if o.id != w.id and o.bundleid.casefold() == w.bundleid.casefold()
    ]
    if twins:
        # Alfred is told the bundle ID only, so it could start the other one.
        raise AlfredError(f"Another workflow has the same bundle ID: {twins}.")
    known = validate.trigger_ids(w)
    if trigger_id not in known:
        raise AlfredError(f"No external trigger '{trigger_id}'. Has: {known}.")
    alfred.osascript(alfred.TRIGGER, trigger_id, w.bundleid, argument)
    return {"started": True, "workflow_id": w.id, "trigger_id": trigger_id}


@tool(WRITE)
def alfred_reload_workflow(identifier: str) -> dict[str, Any]:
    """Make Alfred re-read a workflow from disk."""
    w = resolve(identifier)
    alfred.osascript(alfred.RELOAD, w.id)
    return {"reloaded": True, "workflow_id": w.id}


@tool(WRITE)
def alfred_reveal_workflow(identifier: str) -> dict[str, Any]:
    """Show a workflow in Alfred Preferences."""
    w = resolve(identifier)
    alfred.osascript(alfred.REVEAL, w.id)
    return {"revealed": True, "workflow_id": w.id}
