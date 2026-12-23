"""Workflow variables and user configuration fields, in memory only."""

import re
from typing import Any

from .bundle import Plist, Workflow
from .errors import AlfredError
from .redact import HIDDEN, Redactor, reject_placeholders, secret_name

NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")

CONFIG_FIELD_TYPES: dict[str, dict[str, Any]] = {
    "textfield": {"default": "", "placeholder": "", "required": False, "trim": True},
    "textarea": {"default": "", "required": False, "trim": True, "verticalsize": 3},
    "checkbox": {"default": False, "required": False, "text": ""},
    "popupbutton": {"default": "", "pairs": []},
    "filepicker": {
        "default": "",
        "filtermode": 0,
        "placeholder": "",
        "required": False,
    },
    "slider": {
        "defaultvalue": 0,
        "markercount": 2,
        "maxvalue": 100,
        "minvalue": 0,
        "onlystoponmarkers": False,
        "showmarkers": False,
    },
}


def describe(workflow: Workflow) -> dict[str, Any]:
    """Variables and configuration, with secrets hidden."""
    redactor = Redactor(workflow)
    not_exported = set(workflow.info.get("variablesdontexport", []))
    variables = [
        {
            "name": name,
            "value": redactor.named(name, value),
            "exported": name not in not_exported,
        }
        for name, value in workflow.variables.items()
    ]
    fields = []
    for item in workflow.config_fields:
        name = str(item.get("variable", ""))
        shown = redactor.config_field(item)
        changed = name in workflow.prefs
        default = item.get("config", {}).get(_default_key(item))
        fields.append(
            {
                "name": name,
                "type": item.get("type"),
                "label": shown.get("label", ""),
                "description": shown.get("description", ""),
                "settings": shown.get("config", {}),
                "set_by_user": changed,
                "value": redactor.named(name, workflow.prefs.get(name, default)),
            }
        )
    return {
        "workflow_id": workflow.id,
        "variables": variables,
        "configuration": fields,
        "hidden_marker": HIDDEN,
    }


def _default_key(item: Plist) -> str:
    return "defaultvalue" if item.get("type") == "slider" else "default"


def _check_name(name: str) -> None:
    if not NAME_RE.fullmatch(name):
        raise AlfredError(f"'{name}' is not a valid variable name.")


def _field(workflow: Workflow, name: str) -> Plist | None:
    return next((f for f in workflow.config_fields if f.get("variable") == name), None)


def set_variable(
    workflow: Workflow, name: str, value: str, export: bool | None
) -> None:
    _check_name(name)
    reject_placeholders(value)
    if _field(workflow, name):
        raise AlfredError(f"'{name}' is a configuration field; use alfred_set_config.")
    is_new = name not in workflow.variables
    workflow.info.setdefault("variables", {})[name] = value
    if export is None and is_new and secret_name(name):
        export = False
    if export is not None:
        private = [n for n in workflow.info.get("variablesdontexport", []) if n != name]
        workflow.info["variablesdontexport"] = private if export else [*private, name]


def delete_variable(workflow: Workflow, name: str) -> None:
    if name not in workflow.variables:
        raise AlfredError(f"No variable '{name}'.")
    del workflow.info["variables"][name]
    private = workflow.info.get("variablesdontexport", [])
    workflow.info["variablesdontexport"] = [n for n in private if n != name]


def set_config(workflow: Workflow, name: str, value: str | bool | int | None) -> None:
    """Set the user's value for a field; None goes back to the default."""
    item = _field(workflow, name)
    if not item:
        names = [f.get("variable") for f in workflow.config_fields]
        raise AlfredError(f"No configuration field '{name}'. Has: {names}.")
    if value is None:
        workflow.prefs.pop(name, None)
        return
    reject_placeholders(value)
    _check_value(item, value)
    workflow.prefs[name] = value


def _check_value(item: Plist, value: str | bool | int) -> None:
    kind, config = item.get("type"), item.get("config", {})
    if kind == "checkbox":
        if not isinstance(value, bool):
            raise AlfredError("A checkbox needs true or false.")
    elif kind == "slider":
        low, high = config.get("minvalue", 0), config.get("maxvalue", 0)
        if isinstance(value, bool) or not isinstance(value, int):
            raise AlfredError("A slider needs a whole number.")
        if not low <= value <= high:
            raise AlfredError(f"The slider goes from {low} to {high}.")
    elif not isinstance(value, str):
        raise AlfredError(f"A {kind} needs text.")
    elif kind == "popupbutton":
        choices = [pair[1] for pair in config.get("pairs", [])]
        if value not in choices:
            raise AlfredError(f"Choose one of: {choices}.")


def define_field(
    workflow: Workflow,
    name: str,
    kind: str,
    label: str,
    description: str,
    given: Plist,
) -> None:
    """Add a configuration field, or replace the one with the same name."""
    _check_name(name)
    reject_placeholders([label, description, given])
    if kind not in CONFIG_FIELD_TYPES:
        raise AlfredError(f"Unknown field type. Use: {', '.join(CONFIG_FIELD_TYPES)}.")
    if name in workflow.variables:
        raise AlfredError(f"'{name}' already exists as a workflow variable.")
    defaults = CONFIG_FIELD_TYPES[kind]
    unknown = sorted(given.keys() - defaults.keys())
    if unknown:
        raise AlfredError(f"{kind} has no setting {unknown}. Has: {sorted(defaults)}.")
    for key, value in given.items():
        if type(value) is not type(defaults[key]):
            raise AlfredError(f"'{key}' must be {type(defaults[key]).__name__}.")
    config = {**defaults, **given}
    if kind == "popupbutton":
        _check_pairs(config)
    item = {
        "type": kind,
        "variable": name,
        "label": label,
        "description": description,
        "config": config,
    }
    fields = workflow.info.setdefault("userconfigurationconfig", [])
    old = _field(workflow, name)
    if old:
        fields[fields.index(old)] = item
        if old.get("type") != kind:
            workflow.prefs.pop(name, None)
    else:
        fields.append(item)


def _check_pairs(config: Plist) -> None:
    pairs = config["pairs"]
    valid = pairs and all(
        isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p)
        for p in pairs
    )
    if not valid:
        raise AlfredError("pairs must be a list of [label, value] text pairs.")
    values = [pair[1] for pair in pairs]
    config["default"] = config["default"] or values[0]
    if config["default"] not in values:
        raise AlfredError(f"The default must be one of: {values}.")


def remove_field(workflow: Workflow, name: str) -> None:
    item = _field(workflow, name)
    if not item:
        raise AlfredError(f"No configuration field '{name}'.")
    workflow.config_fields.remove(item)
    workflow.prefs.pop(name, None)
