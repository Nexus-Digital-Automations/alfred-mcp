"""Tools that change part of a workflow. Each takes a snapshot first."""

from typing import Any

from . import files, nodes, packaging, settings, store
from .app import DESTROY, WRITE, tool
from .bundle import Plist, Workflow
from .errors import AlfredError
from .redact import reject_placeholders


@tool(WRITE)
def alfred_update_workflow_info(
    identifier: str,
    name: str | None = None,
    description: str | None = None,
    bundleid: str | None = None,
    disabled: bool | None = None,
    readme: str | None = None,
    version: str | None = None,
    createdby: str | None = None,
    webaddress: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Change a workflow's details. Only the values you pass are changed."""
    given: Plist = {
        "name": name,
        "description": description,
        "bundleid": bundleid,
        "disabled": disabled,
        "readme": readme,
        "version": version,
        "createdby": createdby,
        "webaddress": webaddress,
    }
    updates = {key: value for key, value in given.items() if value is not None}
    reject_placeholders(updates)
    if name is not None and not name.strip():
        raise AlfredError("The name cannot be empty.")

    def edit(w: Workflow) -> None:
        if bundleid:
            packaging.check_bundleid(bundleid, ignore=w.id)
        w.info.update(updates)

    return store.change(identifier, "update_info", dry_run, edit)


# --- nodes -------------------------------------------------------------------


@tool(WRITE)
def alfred_add_node(
    identifier: str,
    node_type: str,
    config: dict[str, Any] | None = None,
    connect_from: str | None = None,
    connect_to: str | None = None,
    x: int | None = None,
    y: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Add a node. Settings you leave out get Alfred's defaults.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        node_type: For example "action.script". See alfred_list_node_types.
        config: Settings. For script nodes, "type" is a language name.
        connect_from: uid of a node to connect to the new one.
        connect_to: uid of a node the new one connects to.
        x: Canvas position. Placed to the right of the others if left out.
        y: Canvas position.
        dry_run: Show the diff without saving.
    """

    def edit(w: Workflow) -> dict[str, Any]:
        uid = nodes.add_node(w, node_type, config or {})
        nodes.place(w, uid, x, y, None)
        if connect_from:
            nodes.connect(w, connect_from, uid)
        if connect_to:
            nodes.connect(w, uid, connect_to)
        return {"node_uid": uid}

    return store.change(identifier, "add_node", dry_run, edit)


@tool(WRITE)
def alfred_edit_node(
    identifier: str,
    node_uid: str,
    config: dict[str, Any] | None = None,
    x: int | None = None,
    y: int | None = None,
    note: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Change a node's settings, position or note. Other settings stay as they are.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        node_uid: The node to change.
        config: Only the settings to change.
        x: New canvas position.
        y: New canvas position.
        note: Canvas note. Empty text removes it.
        dry_run: Show the diff without saving.
    """

    def edit(w: Workflow) -> None:
        nodes.update_node(w, node_uid, config or {})
        if (x, y, note) != (None, None, None):
            nodes.place(w, node_uid, x, y, note)

    return store.change(identifier, "edit_node", dry_run, edit)


@tool(WRITE)
def alfred_update_script_node(
    identifier: str,
    script: str,
    object_uid: str | None = None,
    old_text: str | None = None,
    language: str | None = None,
    keyword: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Change the inline script of a Run Script or Script Filter node.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        script: The new script, or the replacement for old_text.
        object_uid: The node. Required if the workflow has more than one script.
        old_text: Replace only this passage, which must appear exactly once.
        language: New language, if it changes.
        keyword: New keyword, for Script Filters only.
        dry_run: Show the diff without saving.
    """

    def edit(w: Workflow) -> dict[str, Any]:
        uid = nodes.update_script(w, object_uid, script, old_text, language, keyword)
        return {"node_uid": uid}

    return store.change(identifier, "edit_script", dry_run, edit)


@tool(DESTROY)
def alfred_remove_node(
    identifier: str, node_uid: str, dry_run: bool = False
) -> dict[str, Any]:
    """Remove a node and all its connections."""

    def edit(w: Workflow) -> dict[str, Any]:
        return {"connections_removed": nodes.remove_node(w, node_uid)}

    return store.change(identifier, "remove_node", dry_run, edit)


@tool(WRITE)
def alfred_connect_nodes(
    identifier: str,
    from_uid: str,
    to_uid: str,
    modifiers: list[str] | None = None,
    modifier_text: str = "",
    output: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Connect two nodes.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        from_uid: Where the connection starts.
        to_uid: Where it ends.
        modifiers: Keys to hold: cmd, alt, ctrl, shift, fn. None for a plain Return.
        modifier_text: Subtitle shown while the modifier is held.
        output: For a conditional, the outputlabel of the branch. Leave out for else.
        dry_run: Show the diff without saving.
    """
    reject_placeholders(modifier_text)

    def edit(w: Workflow) -> None:
        nodes.connect(w, from_uid, to_uid, modifiers or [], modifier_text, output)

    return store.change(identifier, "connect", dry_run, edit)


@tool(DESTROY)
def alfred_disconnect_nodes(
    identifier: str,
    from_uid: str,
    to_uid: str,
    modifiers: list[str] | None = None,
    output: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove the connection between two nodes.

    With no modifiers or output, every connection between them is removed. Pass an
    empty modifiers list to remove only the plain one.
    """

    def edit(w: Workflow) -> dict[str, Any]:
        count = nodes.disconnect(w, from_uid, to_uid, modifiers, output)
        return {"connections_removed": count}

    return store.change(identifier, "disconnect", dry_run, edit)


# --- variables and configuration ---------------------------------------------


@tool(WRITE)
def alfred_set_variable(
    identifier: str,
    name: str,
    value: str,
    export: bool | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Create or change a workflow variable.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        name: Variable name.
        value: New value.
        export: False marks it "Don't Export", for when the user shares the workflow
            from Alfred. New variables that look like secrets are marked by default.
        dry_run: Show the diff without saving.
    """

    def edit(w: Workflow) -> None:
        settings.set_variable(w, name, value, export)

    return store.change(identifier, "set_variable", dry_run, edit)


@tool(DESTROY)
def alfred_delete_variable(
    identifier: str, name: str, dry_run: bool = False
) -> dict[str, Any]:
    """Delete a workflow variable."""

    def edit(w: Workflow) -> None:
        settings.delete_variable(w, name)

    return store.change(identifier, "delete_variable", dry_run, edit)


@tool(WRITE)
def alfred_set_config(
    identifier: str,
    name: str,
    value: str | bool | int | None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Set the user's value for a configuration field; null restores the default."""

    def edit(w: Workflow) -> None:
        settings.set_config(w, name, value)

    return store.change(identifier, "set_config", dry_run, edit)


@tool(WRITE)
def alfred_define_config_field(
    identifier: str,
    name: str,
    field_type: str,
    label: str,
    description: str = "",
    config: dict[str, Any] | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Add a field to the workflow's configuration screen, or replace it by name.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        name: Variable name the scripts will see.
        field_type: textfield, textarea, checkbox, popupbutton, filepicker or slider.
        label: Text shown next to the field.
        description: Help text.
        config: Settings, listed by alfred_list_node_types. A popupbutton needs
            pairs, a list of [label, value].
        dry_run: Show the diff without saving.
    """

    def edit(w: Workflow) -> None:
        settings.define_field(w, name, field_type, label, description, config or {})

    return store.change(identifier, "define_config", dry_run, edit)


@tool(DESTROY)
def alfred_remove_config_field(
    identifier: str, name: str, dry_run: bool = False
) -> dict[str, Any]:
    """Remove a configuration field and the user's value for it."""

    def edit(w: Workflow) -> None:
        settings.remove_field(w, name)

    return store.change(identifier, "remove_config", dry_run, edit)


# --- files -------------------------------------------------------------------


@tool(DESTROY)
def alfred_edit_file(
    identifier: str,
    filename: str,
    content: str,
    old_text: str | None = None,
    executable: bool | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Create or change a text file inside a workflow folder.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        filename: Path inside the workflow, for example "scripts/main.py".
        content: The whole new text, or the replacement for old_text.
        old_text: Replace only this passage, which must appear exactly once.
        executable: External script files need true. Left as it is by default.
        dry_run: Show the diff without saving.
    """
    return files.edit(identifier, filename, content, old_text, executable, dry_run)


@tool(DESTROY)
def alfred_delete_file(
    identifier: str, filename: str, dry_run: bool = False
) -> dict[str, Any]:
    """Delete a file inside a workflow folder. The snapshot keeps a copy."""
    return files.delete(identifier, filename, dry_run)
