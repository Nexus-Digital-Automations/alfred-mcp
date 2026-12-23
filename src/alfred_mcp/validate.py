"""Find mistakes that stop a workflow from working in Alfred."""

import os
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .bundle import Plist, Workflow
from .languages import EXTERNAL, LANGUAGE_NAMES
from .nodes import SCRIPT_TYPES, short_type
from .redact import Redactor

Problem = dict[str, Any]


def _problem(level: str, message: str, node: Plist | None = None) -> Problem:
    found: Problem = {"level": level, "message": message}
    if node:
        found["node"] = f"{node.get('uid')} ({short_type(node)})"
    return found


def config_values(workflow: Workflow) -> Plist:
    """Variables as Alfred sees them: defaults, then the user's own settings."""
    defaults = {
        str(f.get("variable")): f.get("config", {}).get("default")
        for f in workflow.config_fields
    }
    return {**workflow.variables, **defaults, **workflow.prefs}


def keywords(workflow: Workflow) -> list[str]:
    """Every input keyword, with {var:name} replaced and || lists split.

    Keywords end up in messages, so secret variables are left as they are.
    """
    redactor = Redactor(workflow)
    values = {
        name: value
        for name, value in config_values(workflow).items()
        if not redactor.is_secret(name)
    }
    out = []
    for node in workflow.objects:
        text = node.get("config", {}).get("keyword")
        if not text or not short_type(node).startswith("input."):
            continue
        text = re.sub(
            r"\{var:([\w-]+)\}", lambda m: str(values.get(m[1]) or m[0]), str(text)
        )
        text = redactor.text(text)
        out += [part.strip() for part in text.split("||") if part.strip()]
    return out


def _structure(workflow: Workflow) -> Iterator[Problem]:
    uids = Counter(o.get("uid") for o in workflow.objects)
    for uid, count in uids.items():
        if count > 1:
            yield _problem("error", f"{count} nodes share the uid {uid}.")
    outputs = {
        o.get("uid"): {c.get("uid") for c in o.get("config", {}).get("conditions", [])}
        for o in workflow.objects
        if short_type(o) == "utility.conditional"
    }
    reached = set()
    for source, links in workflow.connections.items():
        if source not in uids:
            yield _problem("error", f"Connections start at missing node {source}.")
        for link in links:
            target, branch = link.get("destinationuid"), link.get("sourceoutputuid")
            reached.add(target)
            if target not in uids:
                yield _problem("error", f"{source} connects to missing node {target}.")
            if branch and source in outputs and branch not in outputs[source]:
                yield _problem("error", f"{source} uses missing branch {branch}.")
    for node in workflow.objects:
        starts = short_type(node).startswith(("input.", "trigger."))
        if not starts and node.get("uid") not in reached:
            yield _problem("warning", "Nothing connects to this node.", node)


def _scripts(workflow: Workflow) -> Iterator[Problem]:
    for node in workflow.objects:
        if short_type(node) not in SCRIPT_TYPES:
            continue
        config = node.get("config", {})
        if config.get("type") not in LANGUAGE_NAMES:
            yield _problem("error", f"Unknown language {config.get('type')}.", node)
        elif config["type"] != EXTERNAL:
            if not str(config.get("script", "")).strip():
                yield _problem("warning", "The script is empty.", node)
        elif not config.get("scriptfile"):
            yield _problem("error", "No external script file is set.", node)
        elif "{" not in config["scriptfile"]:
            path = workflow.path / Path(config["scriptfile"]).expanduser()
            if not path.is_file():
                yield _problem("error", f"{config['scriptfile']} is missing.", node)
            elif not os.access(path, os.X_OK):
                name = config["scriptfile"]
                yield _problem("error", f"{name} is not executable.", node)


def _triggers(workflow: Workflow) -> Iterator[Problem]:
    triggers = [o for o in workflow.objects if short_type(o) == "trigger.external"]
    if triggers and not workflow.bundleid:
        yield _problem(
            "warning", "Without a bundle ID, only this workflow can call its triggers."
        )
    ids = Counter(o.get("config", {}).get("triggerid") for o in triggers)
    for trigger_id, count in ids.items():
        if not trigger_id:
            yield _problem("error", "An external trigger has no ID.")
        elif count > 1:
            yield _problem("error", f"{count} external triggers use '{trigger_id}'.")
    for keyword, count in Counter(k.casefold() for k in keywords(workflow)).items():
        if count > 1:
            yield _problem("warning", f"Keyword '{keyword}' is used {count} times.")


def problems(workflow: Workflow) -> list[Problem]:
    found = [*_structure(workflow), *_scripts(workflow), *_triggers(workflow)]
    return _redacted(found, Redactor(workflow))


def _redacted(found: list[Problem], redactor: Redactor) -> list[Problem]:
    return [p | {"message": redactor.text(p["message"])} for p in found]


def new_problems(before: Workflow, after: Workflow) -> list[Problem]:
    known = problems(before)
    return [p for p in problems(after) if p not in known]


def clashes(workflow: Workflow, everything: list[Workflow]) -> list[Problem]:
    """Problems that only show when comparing with the other workflows."""
    others = [w for w in everything if w.id != workflow.id]
    found = []
    mine = {k.casefold() for k in keywords(workflow)}
    for other in others:
        same_id = workflow.bundleid and other.bundleid == workflow.bundleid
        if same_id:
            found.append(
                _problem("error", f"'{other.name}' has the same bundle ID ({other.id})")
            )
        if other.info.get("disabled") or workflow.info.get("disabled"):
            continue
        for keyword in sorted(mine & {k.casefold() for k in keywords(other)}):
            found.append(
                _problem("warning", f"'{other.name}' also uses keyword '{keyword}'.")
            )
    by_id = {w.bundleid: w for w in everything if w.bundleid}
    for node in workflow.objects:
        if short_type(node) != "output.callexternaltrigger":
            continue
        config = node.get("config", {})
        # Alfred writes "self" for a call within the same workflow.
        called = config.get("workflowbundleid")
        target = workflow if called == "self" else by_id.get(called)
        wanted = config.get("externaltriggerid")
        if not target or wanted not in trigger_ids(target):
            found.append(
                _problem("error", f"Calls trigger '{wanted}', which is missing.", node)
            )
    return _redacted(found, Redactor(workflow))


def trigger_ids(workflow: Workflow) -> list[str]:
    """IDs of external trigger nodes, and of input nodes that can be called."""
    ids = [
        o.get("config", {}).get("triggerid")
        for o in workflow.objects
        if short_type(o) == "trigger.external"
    ]
    ids += [o.get("inboundconfig", {}).get("externalid") for o in workflow.objects]
    return [str(trigger_id) for trigger_id in ids if trigger_id]
