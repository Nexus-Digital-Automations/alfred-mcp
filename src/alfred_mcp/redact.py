"""Hide values that look like credentials in everything the server returns."""

import functools
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import unquote

from .bundle import Workflow
from .errors import AlfredError

HIDDEN = "[hidden-by-alfred-mcp]"
TRUNCATED = "[truncated-by-alfred-mcp]"

_NAME = re.compile(
    r"(?i:secret|passw|passphrase|passcode|token|credential|bearer|cookie|private"
    r"|licen[cs]e|api.?key|access.?key|auth(?!or)"
    r"|(?:^|[^a-z])(?:key|pwd|pass|pat)(?:[^a-z]|$))"
    r"|[a-z]Key(?![a-z])"
)
_VALUE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY(?=-----)|\Z)"
    r"|\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"
    r"|\bglpat-[A-Za-z0-9_-]{16,}|\bxox[a-z]-[A-Za-z0-9-]{10,}"
    r"|\bAKIA[0-9A-Z]{16}\b|\bAIza[A-Za-z0-9_-]{30,}"
    r"|(?<![\w-])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"
    r"|(?<=://)[^/\s:@{}]+:[^/\s@{}]+(?=@)"
    r"|(?<=(?i:bearer) )(?=\S*\d)[\w.~+/=-]{8,}|(?<=(?i:basic) )(?=\S*\d)[\w+/=-]{8,}",
    re.DOTALL,
)
# The left side of an assignment: name =, "name":, name =>. The lookbehind keeps this
# fast on long runs of letters, because a name is only tried from its first letter.
_ASSIGN = re.compile(
    r"(?<![\w-])(?P<name>[A-Za-z_][\w-]*)\\?[\"']?(?P<sep>[ \t]*(?:=>|[:=]=?)[ \t]*)"
)
_QUOTED = re.compile(r"(?P<q>\\?[\"'])(?P<value>(?:(?!(?P=q))[^\n]){8,})(?P=q)")
_BARE = re.compile(r"(?P<value>[^\s\"'`,;(){}\[\]$<>\\]{8,}+)(?![(\[{])")
# config.token_v2 is code, not a value
_ATTRIBUTE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")
# "{query}", "{var:token}", "$TOKEN" and "$(command)" are references, not secrets
_REFERENCE = re.compile(r"\$\w+|\$?\{[^{}]*\}|\$\(.*", re.DOTALL)


@functools.lru_cache(maxsize=10_000)
def secret_name(name: str) -> bool:
    return bool(_NAME.search(re.sub("keywords?", "", name, flags=re.IGNORECASE)))


class Redactor:
    """Hides the known secrets of one workflow, and anything shaped like one."""

    def __init__(self, *workflows: Workflow) -> None:
        self.names: set[str] = set()
        values: set[str] = set()
        for workflow in workflows:
            listed = workflow.info.get("variablesdontexport", [])
            self.names |= {str(name) for name in listed}
        for workflow in workflows:
            pairs = [*workflow.variables.items(), *workflow.prefs.items()]
            for item in workflow.config_fields:
                default = item.get("config", {}).get("default")
                pairs.append((str(item.get("variable", "")), default))
            values |= {
                value
                for name, value in pairs
                if isinstance(value, str) and self.is_secret(name)
            }
        self._seen: set[str] = set()
        self._remember(values)

    def _remember(self, values: set[str]) -> None:
        # Very short values would blank out ordinary text.
        self.values = sorted(
            (v for v in values if len(v) >= 6 and not _REFERENCE.fullmatch(v)),
            key=len,
            reverse=True,
        )

    def is_secret(self, name: str) -> bool:
        return name in self.names or secret_name(name)

    def text(self, text: str) -> str:
        out, position = [], 0
        for start, end, _ in self._spans(text):
            self._seen.add(text[start:end])
            if text[:start].endswith("://"):
                # The password of a login in a URL is a secret on its own too.
                password = text[start:end].partition(":")[2]
                self._seen |= {password, unquote(password)} - {""}
            if start >= position:
                out += [text[position:start], HIDDEN]
            position = max(position, end)
        return "".join([*out, text[position:]])

    def _spans(self, text: str) -> list[tuple[int, int, int]]:
        """Start and end of each secret, and where the name before it starts."""
        found = [(m.start(), m.end(), m.start()) for m in _VALUE.finditer(text)]
        found += self._assigned(text)
        for value in self.values:
            start = text.find(value)
            while start >= 0:
                found.append((start, start + len(value), start))
                start = text.find(value, start + len(value))
        return sorted(found)

    def _assigned(self, text: str) -> Iterator[tuple[int, int, int]]:
        for left in _ASSIGN.finditer(text):
            if not self.is_secret(left["name"]):
                continue
            right = _QUOTED.match(text, left.end())
            if right:
                if _REFERENCE.fullmatch(right["value"]):
                    continue
            else:
                right = _BARE.match(text, left.end())
                if not right or not _bare_secret(left, right, text):
                    continue
            yield right.start("value"), right.end("value"), left.start()

    def visible_places(self, text: str, wanted: str) -> list[int]:
        """Where `wanted` occurs without touching a secret or the name before it."""
        spans = self._spans(text)
        places = []
        start = text.find(wanted) if wanted else -1
        while start >= 0:
            end = start + len(wanted)
            if not any(name < end and start < stop for _, stop, name in spans):
                places.append(start)
            start = text.find(wanted, end)
        return places

    def learn(self, *contents: Any) -> None:
        """Remember what is hidden in these, to hide the same text anywhere else."""
        self._seen.clear()
        for content in contents:
            self.tree(content)
        self._remember({*self.values, *self._seen})

    def hides(self, content: Any) -> bool:
        """Whether showing this content would hide something."""
        self._seen.clear()
        self.tree(content)
        return bool(self._seen)

    def named(self, name: str, value: Any) -> Any:
        """A variable's value, hidden if its name says it is a secret."""
        if isinstance(value, bool) or value in ("", None):
            return value
        reference = isinstance(value, str) and _REFERENCE.fullmatch(value)
        if self.is_secret(name) and not reference:
            self._seen.add(str(value))
            return HIDDEN
        return self.tree(value)

    def tree(self, value: Any) -> Any:
        """A copy of nested plist content with every secret hidden."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, bytes):
            return f"<{len(value)} bytes>"
        if isinstance(value, list | tuple):
            return [self.tree(item) for item in value]
        if not isinstance(value, dict):
            return value
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in ("variables", "prefs") and isinstance(item, dict):
                out[key] = {k: self.named(str(k), v) for k, v in item.items()}
            elif key == "userconfigurationconfig" and isinstance(item, list):
                out[key] = [self.config_field(entry) for entry in item]
            else:
                out[key] = self.tree(item)
        return out

    def config_field(self, item: Any) -> Any:
        """A user configuration field; its default may be a secret."""
        out = self.tree(item)
        if isinstance(item, dict) and "default" in item.get("config", {}):
            name = str(item.get("variable", ""))
            out["config"]["default"] = self.named(name, item["config"]["default"])
        return out


def _bare_secret(left: re.Match[str], right: re.Match[str], text: str) -> bool:
    """Unquoted values are often code, so look for signs of a real value."""
    value = right["value"]
    if _ATTRIBUTE.fullmatch(value):
        return False
    whole_line = right.end() == len(text) or text[right.end()] in "\r\n"
    env_line = left["name"].isupper() and left["sep"] == "=" and whole_line
    return env_line or any(c.isdigit() for c in value)


def reject_placeholders(value: Any) -> None:
    """Stop hidden or shortened text from being saved over the real thing."""
    if isinstance(value, str):
        if HIDDEN in value or TRUNCATED in value:
            raise AlfredError(
                "The new content contains a placeholder this server put in its output "
                "for hidden or shortened text. Saving it would destroy the original. "
                "Leave that value out, or use old_text to replace only the part you "
                "want to change."
            )
    elif isinstance(value, dict):
        for key, item in value.items():
            reject_placeholders(key)
            reject_placeholders(item)
    elif isinstance(value, list | tuple):
        for item in value:
            reject_placeholders(item)


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n{TRUNCATED} {len(text) - limit} more characters"
