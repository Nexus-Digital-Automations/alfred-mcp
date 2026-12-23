"""Edits to a workflow's nodes and connections, in memory only."""

import copy
import uuid
from typing import Any

from .bundle import Plist, Workflow
from .catalogue import CONDITION, NODE_TYPES, PREFIX
from .errors import AlfredError
from .languages import EXTERNAL, LANGUAGES, MODIFIERS
from .redact import Redactor, reject_placeholders

SCRIPT_TYPES = {"action.script", "input.scriptfilter"}


def new_uid() -> str:
    return str(uuid.uuid4()).upper()


def short_type(node: Plist) -> str:
    return str(node.get("type", "")).removeprefix(PREFIX)


def language_number(name: str) -> int:
    key = name.strip().lower()
    if key not in LANGUAGES:
        raise AlfredError(
            f"Unknown language '{name}'. Use one of: {', '.join(LANGUAGES)}."
        )
    return LANGUAGES[key]


def modifier_mask(names: list[str]) -> int:
    unknown = [n for n in names if n not in MODIFIERS]
    if unknown:
        raise AlfredError(
            f"Unknown modifier {unknown}. Use any of: {', '.join(MODIFIERS)}."
        )
    return sum(MODIFIERS[n] for n in set(names))


def modifier_names(mask: int) -> list[str]:
    return [name for name, bit in MODIFIERS.items() if mask & bit]


def merged_config(kind: str, current: Plist, given: Plist) -> Plist:
    """Apply settings to a node's config, refusing misspelt or mistyped ones."""
    reject_placeholders(given)
    spec = NODE_TYPES.get(kind)
    known = {**spec.defaults, **spec.optional} if spec else {}
    known = {**current, **known}
    given = copy.deepcopy(given)
    if kind in SCRIPT_TYPES and isinstance(given.get("type"), str):
        given["type"] = language_number(given["type"])
    unknown = sorted(given.keys() - known.keys())
    if unknown:
        raise AlfredError(
            f"{kind} has no setting {unknown}. It has: {', '.join(sorted(known))}."
        )
    for key, value in given.items():
        if type(value) is not type(known[key]):
            raise AlfredError(
                f"{kind} setting '{key}' must be {type(known[key]).__name__}, "
                f"not {type(value).__name__}."
            )
    if kind == "utility.conditional" and "conditions" in given:
        given["conditions"] = [_condition(c) for c in given["conditions"]]
    return {**current, **given}


def _condition(given: Any) -> Plist:
    if not isinstance(given, dict) or given.keys() - CONDITION.keys() - {"uid"}:
        raise AlfredError(f"Each condition may only have: {', '.join(CONDITION)}.")
    return {**CONDITION, "uid": new_uid(), **given}


def add_node(
    workflow: Workflow,
    node_type: str,
    config: Plist,
) -> str:
    kind = node_type.removeprefix(PREFIX)
    spec = NODE_TYPES.get(kind)
    if not spec:
        raise AlfredError(
            f"Unknown node type '{node_type}'. See alfred_list_node_types."
        )
    uid = new_uid()
    settings = merged_config(kind, copy.deepcopy(spec.defaults), config)
    node: Plist = {"type": PREFIX + kind, "uid": uid, "version": spec.version}
    if spec.defaults:
        node["config"] = settings
    workflow.objects.append(node)
    x, y = _free_position(workflow)
    _layout(workflow)[uid] = {"xpos": x, "ypos": y}
    return uid


def _layout(workflow: Workflow) -> dict[str, Plist]:
    layout: dict[str, Plist] = workflow.info.setdefault("uidata", {})
    return layout


def _free_position(workflow: Workflow) -> tuple[float, float]:
    """To the right of the right-most node, on the same row."""
    placed = [(p.get("xpos", 0), p.get("ypos", 0)) for p in _layout(workflow).values()]
    if not placed:
        return 50, 50
    x, y = max(placed)
    return x + 200, y


def place(
    workflow: Workflow,
    uid: str,
    x: float | None,
    y: float | None,
    note: str | None,
) -> None:
    workflow.node(uid)
    spot = _layout(workflow).setdefault(uid, {"xpos": 50, "ypos": 50})
    if x is not None:
        spot["xpos"] = x
    if y is not None:
        spot["ypos"] = y
    if note is not None:
        reject_placeholders(note)
        spot["note"] = note
        if not note:
            del spot["note"]


def update_node(workflow: Workflow, uid: str, config: Plist) -> None:
    node = workflow.node(uid)
    if config:
        node["config"] = merged_config(short_type(node), node.get("config", {}), config)


def remove_node(workflow: Workflow, uid: str) -> int:
    """Remove a node and every connection to or from it."""
    workflow.objects.remove(workflow.node(uid))
    links = workflow.connections
    removed = len(links.pop(uid, []))
    for source in list(links):
        kept = [c for c in links[source] if c.get("destinationuid") != uid]
        removed += len(links[source]) - len(kept)
        links[source] = kept
        if not kept:
            del links[source]
    _layout(workflow).pop(uid, None)
    return removed


def _output_uid(node: Plist, output: str | None) -> str | None:
    """The branch of a conditional, given its label or uid. None is 'else'."""
    if output is None:
        return None
    conditions = node.get("config", {}).get("conditions", [])
    hits = [
        str(c["uid"]) for c in conditions if output in (c["uid"], c.get("outputlabel"))
    ]
    if len(hits) != 1:
        labels = [c.get("outputlabel") or c["uid"] for c in conditions]
        raise AlfredError(f"No single output '{output}' on that node. Has: {labels}.")
    return hits[0]


def _matches(link: Plist, target: str, mask: int, output: str | None) -> bool:
    return (
        link.get("destinationuid") == target
        and link.get("modifiers", 0) == mask
        and link.get("sourceoutputuid") == output
    )


def connect(
    workflow: Workflow,
    source: str,
    target: str,
    modifiers: list[str] | None = None,
    modifier_text: str = "",
    output: str | None = None,
) -> None:
    node = workflow.node(source)
    workflow.node(target)
    if source == target:
        raise AlfredError("A node cannot connect to itself.")
    mask, branch = modifier_mask(modifiers or []), _output_uid(node, output)
    links = workflow.connections.setdefault(source, [])
    if any(_matches(c, target, mask, branch) for c in links):
        raise AlfredError("Those nodes are already connected that way.")
    link: Plist = {
        "destinationuid": target,
        "modifiers": mask,
        "modifiersubtext": modifier_text,
        "vitoclose": False,
    }
    if branch:
        link["sourceoutputuid"] = branch
    links.append(link)


def disconnect(
    workflow: Workflow,
    source: str,
    target: str,
    modifiers: list[str] | None,
    output: str | None,
) -> int:
    """Remove matching connections; with no modifiers or output, all of them."""
    links = workflow.connections.get(source, [])
    if modifiers is None and output is None:
        kept = [c for c in links if c.get("destinationuid") != target]
    else:
        mask = modifier_mask(modifiers or [])
        branch = _output_uid(workflow.node(source), output)
        kept = [c for c in links if not _matches(c, target, mask, branch)]
    removed = len(links) - len(kept)
    if not removed:
        raise AlfredError("No such connection.")
    if kept:
        workflow.connections[source] = kept
    else:
        del workflow.connections[source]
    return removed


def replace_once(
    current: str, old_text: str | None, new_text: str, redactor: Redactor
) -> str:
    """The whole new text, or the current text with one passage replaced.

    Text that overlaps a hidden value counts as absent. Otherwise the answer would
    confirm a guess, and renaming what stands beside a secret would reveal it.
    """
    reject_placeholders(new_text)
    if old_text is None:
        return new_text
    reject_placeholders(old_text)
    places = redactor.visible_places(current, old_text)
    if len(places) != 1:
        raise AlfredError(
            f"old_text must appear exactly once; it appears {len(places)}x, not "
            "counting hidden values and the names assigned to them."
        )
    start = places[0]
    return current[:start] + new_text + current[start + len(old_text) :]


def update_script(
    workflow: Workflow,
    uid: str | None,
    script: str,
    old_text: str | None,
    language: str | None,
    keyword: str | None,
) -> str:
    scripts = [o for o in workflow.objects if short_type(o) in SCRIPT_TYPES]
    if uid:
        node = workflow.node(uid)
        if node not in scripts:
            raise AlfredError(f"{uid} is a {short_type(node)} node, not a script.")
    elif len(scripts) == 1:
        node = scripts[0]
    else:
        uids = ", ".join(f"{o['uid']} ({short_type(o)})" for o in scripts) or "none"
        raise AlfredError(f"Say which script node to change with object_uid: {uids}.")
    config: Plist = node["config"]
    number = language_number(language) if language else config["type"]
    if number == EXTERNAL:
        raise AlfredError(
            f"This node runs the file '{config.get('scriptfile')}'. Change it with "
            "alfred_edit_file, or pass a language to switch to an inline script."
        )
    settings: Plist = {
        "script": replace_once(
            config.get("script", ""), old_text, script, Redactor(workflow)
        ),
        "type": number,
    }
    if keyword is not None:
        if short_type(node) != "input.scriptfilter":
            raise AlfredError("Run Script nodes have no keyword; use alfred_edit_node.")
        settings["keyword"] = keyword
    update_node(workflow, node["uid"], settings)
    return str(node["uid"])


def strip_hotkeys(info: Plist) -> int:
    """Clear recorded shortcuts, so a copy cannot take over existing ones."""
    cleared = 0
    for node in info.get("objects", []):
        config = node.get("config", {})
        if short_type(node) == "trigger.hotkey" and config.get("hotkey"):
            for key in ("hotkey", "hotmod", "hotstring"):
                config.pop(key, None)
            cleared += 1
    return cleared


def renew_uids(info: Plist) -> None:
    """Give every node a new uid, keeping connections and layout intact."""
    fresh = {o["uid"]: new_uid() for o in info.get("objects", [])}
    for node in info.get("objects", []):
        node["uid"] = fresh[node["uid"]]
    links = info.get("connections", {})
    for targets in links.values():
        for link in targets:
            old = link.get("destinationuid")
            link["destinationuid"] = fresh.get(old, old)
    info["connections"] = {fresh.get(k, k): v for k, v in links.items()}
    info["uidata"] = {fresh.get(k, k): v for k, v in info.get("uidata", {}).items()}
