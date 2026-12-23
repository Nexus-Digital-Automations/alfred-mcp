"""Tools that only read."""

from typing import Any

from . import files, nodes, packaging, settings, store, validate
from .app import READ, tool
from .bundle import Plist, Workflow, list_files, load_all, resolve
from .catalogue import NODE_TYPES
from .errors import AlfredError
from .languages import LANGUAGE_NAMES, LANGUAGES, MODIFIERS
from .redact import Redactor, shorten
from .settings import CONFIG_FIELD_TYPES

MAX_SETTING = 4_000
MAX_SINGLE = 100_000


@tool(READ)
def alfred_list_workflows(query: str = "") -> dict[str, Any]:
    """List installed workflows.

    Args:
        query: Only show workflows whose name, bundle ID, description or keywords
            contain this text.
    """
    found, broken = load_all()
    wanted = query.strip().casefold()
    out = []
    for w in found:
        redactor = Redactor(w)
        words = [redactor.text(k) for k in validate.keywords(w)]
        description = redactor.text(str(w.info.get("description", "")))
        text = "\n".join([w.id, w.name, w.bundleid, description, *words])
        if wanted not in text.casefold():
            continue
        out.append(
            {
                "id": w.id,
                "name": w.name,
                "bundleid": w.bundleid,
                "description": description,
                "keywords": words,
                "version": str(w.info.get("version", "")),
                "disabled": bool(w.info.get("disabled")),
                "nodes": len(w.objects),
            }
        )
    out.sort(key=lambda w: str(w["name"]).casefold())
    result: dict[str, Any] = {"total": len(out), "workflows": out}
    if broken:
        result["unreadable"] = broken
    return result


@tool(READ)
def alfred_get_workflow(
    identifier: str, node_uid: str | None = None, include_scripts: bool = True
) -> dict[str, Any]:
    """Show a workflow's details, nodes, connections and files.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        node_uid: Show only this node, with long settings in full.
        include_scripts: Set false for a shorter overview.
    """
    w = resolve(identifier)
    redactor = Redactor(w)
    layout = w.info.get("uidata", {})
    if node_uid:
        node = _describe(w.node(node_uid), layout, redactor, MAX_SINGLE)
        return {"workflow_id": w.id, "name": w.name, "node": node}
    info = {
        key: redactor.tree(w.info.get(key, ""))
        for key in ("description", "createdby", "version", "webaddress", "readme")
    }
    details = [_describe(o, layout, redactor) for o in w.objects]
    if not include_scripts:
        for item in details:
            item["config"].pop("script", None)
    return {
        "workflow_id": w.id,
        "name": w.name,
        "bundleid": w.bundleid,
        "disabled": bool(w.info.get("disabled")),
        **info,
        "nodes": details,
        "connections": [
            _describe_link(w, source, link, redactor)
            for source, links in w.connections.items()
            for link in links
        ],
        "variables": [*w.variables],
        "configuration": [f.get("variable") for f in w.config_fields],
        "files": [str(p.relative_to(w.path)) for p in list_files(w.path)][:500],
    }


def _describe(
    node: Plist, layout: Plist, redactor: Redactor, limit: int = MAX_SETTING
) -> dict[str, Any]:
    config: Plist = {
        key: shorten(value, limit) if isinstance(value, str) else value
        for key, value in redactor.tree(node.get("config", {})).items()
    }
    if nodes.short_type(node) in nodes.SCRIPT_TYPES and "type" in config:
        number = config["type"]
        config["type"] = LANGUAGE_NAMES.get(number, number)
    spot = layout.get(str(node.get("uid")), {})
    out = {
        "uid": node.get("uid"),
        "type": nodes.short_type(node),
        "config": config,
        "x": spot.get("xpos"),
        "y": spot.get("ypos"),
    }
    if node.get("inboundconfig"):
        out["inbound"] = redactor.tree(node["inboundconfig"])
    if spot.get("note"):
        out["note"] = redactor.text(str(spot["note"]))
    return out


def _describe_link(
    w: Workflow, source: str, link: Plist, redactor: Redactor
) -> dict[str, Any]:
    out = {"from": source, "to": link.get("destinationuid")}
    if link.get("modifiers"):
        out["modifiers"] = nodes.modifier_names(link["modifiers"])
        out["modifier_text"] = redactor.text(str(link.get("modifiersubtext", "")))
    branch = link.get("sourceoutputuid")
    if branch:
        start = next((o for o in w.objects if o.get("uid") == source), {})
        conditions = start.get("config", {}).get("conditions", [])
        labels = {c.get("uid"): c.get("outputlabel") for c in conditions}
        out["output"] = redactor.text(str(labels.get(branch) or branch))
    return out


@tool(READ)
def alfred_list_node_types(node_type: str | None = None) -> dict[str, Any]:
    """List the node types that can be added, or one type's settings and defaults.

    Args:
        node_type: For example "action.script". Leave out for the overview.
    """
    if node_type is None:
        return {
            "node_types": {name: t.about for name, t in NODE_TYPES.items()},
            "script_languages": [*LANGUAGES],
            "connection_modifiers": MODIFIERS,
            "configuration_field_types": CONFIG_FIELD_TYPES,
        }
    kind = node_type.removeprefix("alfred.workflow.")
    if kind not in NODE_TYPES:
        raise AlfredError(f"Unknown node type '{node_type}'.")
    spec = NODE_TYPES[kind]
    return {
        "type": kind,
        "about": spec.about,
        "settings": spec.defaults,
        "optional_settings": spec.optional,
    }


@tool(READ)
def alfred_get_variables(identifier: str) -> dict[str, Any]:
    """Show workflow variables and user configuration, with secrets hidden."""
    return settings.describe(resolve(identifier))


@tool(READ)
def alfred_read_file(
    identifier: str, filename: str, start_line: int = 1, max_lines: int = 500
) -> dict[str, Any]:
    """Read a text file inside a workflow folder, with secrets hidden.

    Args:
        identifier: Workflow ID, bundle ID or exact name.
        filename: Path inside the workflow, for example "scripts/main.py".
        start_line: First line to show.
        max_lines: How many lines to show.
    """
    return files.read(identifier, filename, start_line, max_lines)


@tool(READ)
def alfred_validate_workflow(identifier: str | None = None) -> dict[str, Any]:
    """Find broken connections, missing scripts, duplicate keywords and similar.

    Args:
        identifier: Workflow ID, bundle ID or exact name. Leave out to check all.
    """
    everything, broken = load_all()
    chosen = [resolve(identifier)] if identifier else everything
    report = []
    for w in chosen:
        found = validate.problems(w) + validate.clashes(w, everything)
        if found:
            report.append({"workflow_id": w.id, "name": w.name, "problems": found})
    return {"checked": len(chosen), "with_problems": report, "unreadable": broken}


@tool(READ)
def alfred_inspect_archive(file_path: str) -> dict[str, Any]:
    """Show what is in an .alfredworkflow file without importing it.

    Values that are secret in an installed workflow are hidden; nothing else is.
    """
    return packaging.inspect(file_path)


@tool(READ)
def alfred_list_snapshots(identifier: str | None = None) -> dict[str, Any]:
    """List snapshots, newest first. Deleted workflows are included.

    Args:
        identifier: Workflow ID, bundle ID or exact name. Use the ID for a deleted
            workflow. Leave out to list all.
    """
    folder_id = identifier
    if identifier and not identifier.startswith("user.workflow."):
        folder_id = resolve(identifier).id
    return {"snapshots": store.list_snapshots(folder_id)}
