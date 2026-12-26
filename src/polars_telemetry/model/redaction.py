"""Masking what a query reveals about your data.

A `Redaction` says what to mask. `redact_query` applies it to a whole `Query`
before a receiver that asked for it sees anything, so no exporter, including
one an application wrote, has to remember to.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from polars_telemetry.model.types import PlanNode, Query


@dataclass(frozen=True)
class Redaction:
    """What to mask before a query reaches an exporter.

    The default masks literal values: text, numbers, and dates and times.
    Column names, operators and the plan's shape are always kept, so a masked
    query still shows which filter was slow.

    Examples:
        >>> Redaction()  # literal values
        >>> Redaction(numbers=False)  # keep numbers, mask the rest
        >>> Redaction(paths=True, call_site=True, labels=True)  # as little as possible
    """

    strings: bool = True
    """Quoted text such as `"Brand#12"` becomes `"<str>"`. Column and alias
    names are kept."""

    numbers: bool = True
    """Numbers such as `60.0` or `1.0000e-9` become `<num>`."""

    temporal: bool = True
    """Dates, datetimes, times and durations become `<date>`, `<datetime>`,
    `<time>` and `<duration>`."""

    paths: bool = False
    """File paths that are scanned or written become `<path>`, and so do a
    plugin's library path in an expression and any path or URL in an error
    message."""

    call_site: bool = False
    """Drop the file, line and function that ran the query."""

    labels: bool = False
    """Drop labels set with `label()`."""

    custom: Callable[[str], str] | None = None
    """Your own rule, applied to every expression and error message after the
    masks above."""

    url_queries: bool = True
    """A URL's query string becomes `?<query>`: in a presigned or SAS URL it is a
    credential. So does a user and password before its host, which becomes
    `<userinfo>`. On for every receiver, with or without a redaction, unless a
    redaction turns it off."""

    @property
    def masks(self) -> tuple[str, ...]:
        """What this masks, by field name, for a reader to show."""
        chosen = tuple(name for name in _SWITCHES if getattr(self, name))
        return (*chosen, "custom") if self.custom is not None else chosen


LITERALS = Redaction()
URL_QUERIES = Redaction(strings=False, numbers=False, temporal=False)
"""What a receiver without a redaction of its own still gets masked."""

_SWITCHES = ("strings", "numbers", "temporal", "paths", "call_site", "labels")


def strictest(*redactions: Redaction | None) -> Redaction | None:
    """A redaction masking everything any of `redactions` masks."""
    given = [r for r in redactions if r is not None]
    if len(set(given)) <= 1:
        return given[0] if given else None
    rules = [r.custom for r in given if r.custom is not None]

    def every_rule(text: str) -> str:
        for rule in rules:
            text = rule(text)
        return text

    return Redaction(
        **{switch: any(getattr(r, switch) for r in given) for switch in _SWITCHES},
        custom=every_rule if rules else None,
        url_queries=any(r.url_queries for r in given),
    )


# Where a literal may end: not inside a word, and not before more digits. A
# dot before a letter is a method call on the literal, as in `1.5.alias("x")`.
_END = r"(?!\w)(?!\.\d)"
_START = r"(?<![\w.])"

# polars prints string literals raw, without escaping quotes or backslashes,
# so a literal ends only at a quote that something a literal can precede
# follows. A literal with no such end runs to the end of the text. A quote
# inside a literal makes that reading ambiguous; `_consistent` notices, and
# everything from the first literal on is masked rather than guessed at.
_STRING_END = re.compile(r'"(?=$|[)\],.]| [&|=!<>+\-*/%])')

# Longest form first, so a date is never read as three numbers.
_TOKEN = re.compile(
    rf"(?P<datetime>{_START}\d{{4}}-\d{{2}}-\d{{2}}[ T]\d{{2}}:\d{{2}}(?::\d{{2}}(?:\.\d+)?)?"
    rf"(?:Z|[+-]\d{{2}}:?\d{{2}})?{_END})"
    rf"|(?P<date>{_START}\d{{4}}-\d{{2}}-\d{{2}}{_END})"
    rf"|(?P<time>(?<![\w.:])\d{{2}}:\d{{2}}:\d{{2}}(?:\.\d+)?{_END})"
    rf"|(?P<duration>{_START}(?:\d+(?:ns|us|µs|ms|mo|s|m|h|d|w|q|y))+{_END})"
    rf"|(?P<num>{_START}\d+(?:\.\d+)?(?:[eE][+-]?\d+)?{_END})"
)

# Quoted text directly after these is a column or alias name, not user data.
_NAME_CONTEXT = re.compile(
    r"(?:(?<![\w.])(?:col|nth|field)|\.(?:alias|name|field|prefix|suffix))\($"
)

# What may follow a closed literal or name in polars' text: more closing
# brackets, then nothing, a separator with its space, a method's dot, a line
# break, or an operator or keyword with a space on each side.
_AFTER_CLOSE = re.compile(r"[)\]]*(?:$|, |\.|\n| (?:[&|=!<>+\-*/%]+|[A-Za-z]+) )")

# A plugin function in expression text: a method dot, its shared library's path,
# absolute or relative to the environment, then `:name(`.
PLUGIN_PATH = re.compile(
    r'(?<=\.)(?:[A-Za-z]:)?(?:[^\s"():\\/]*[\\/])+(?P<library>[^\s"():\\/.]+)'
    r'[^\s"():\\/]*\.(?:so|dylib|dll|pyd)(?=:(?P<symbol>[A-Za-z_]\w*))'
)


def plugin_libraries(text: str) -> str:
    """Expression text with each plugin's library path reduced to the library's name."""
    return PLUGIN_PATH.sub(lambda match: match["library"], text)


_URL_QUERY = re.compile(r"(\b[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'?#]*)\?[^\s\"'#),\]]*")
_URL_USERINFO = re.compile(r"(\b[A-Za-z][A-Za-z0-9+.\-]*://)[^\s\"'/?#@]+@")


def url_queries(text: str) -> str:
    """Text with each URL's query string as `?<query>` and its `user:password@` as `<userinfo>@`."""
    return _URL_QUERY.sub(r"\1?<query>", _URL_USERINFO.sub(r"\1<userinfo>@", text))


# A path or URL inside an error message: a scheme, a drive, or slashes
# without spaces, as polars and the object store write them.
_MESSAGE_PATH = re.compile(
    r"\b[A-Za-z][A-Za-z0-9+.\-]*://[^\s\"'<>)]+"
    r"|\b[A-Za-z]:\\[^\s\"'<>)]+"
    r"|(?<![\w<])(?:\.{1,3}/|~/|/)[^\s\"'<>)]+"
    r"|(?<![\w<./])[\w.\-]+(?:/[\w.\-]+)+"
)


def message_paths(text: str) -> str:
    """An error message with every path or URL in it replaced by `<path>`."""
    return _MESSAGE_PATH.sub("<path>", text)


# Plan properties holding a file path rather than an expression.
_PATH_KEYS = frozenset({"first_source", "dest", "target", "path", "paths", "sources"})


def redact(text: str, redaction: Redaction = LITERALS) -> str:
    """Mask literal values in one plan expression or error message.

    Works on polars' text form of expressions, so it is a precaution rather
    than a guarantee. Idempotent unless `custom` is not.
    """
    if redaction.url_queries:
        text = url_queries(text)
    if not (redaction.strings or redaction.numbers or redaction.temporal or redaction.paths):
        return redaction.custom(text) if redaction.custom is not None else text

    def mask(match: re.Match[str]) -> str:
        kind, value = match.lastgroup, match.group(0)
        if kind == "num":
            return "<num>" if redaction.numbers else value
        return f"<{kind}>" if redaction.temporal else value

    def unquoted(segment: str) -> str:
        if redaction.paths:
            segment = PLUGIN_PATH.sub("<path>", segment)
        return _TOKEN.sub(mask, segment)

    spans = _quoted(text)
    if redaction.strings and not _consistent(text, spans):
        first = next((start for start, _, named in spans if not named), len(text))
        spans = [span for span in spans if span[0] < first] + [(first, len(text), False)]
    parts, last = [], 0
    for start, end, named in spans:
        parts.append(unquoted(text[last:start]))
        parts.append('"<str>"' if redaction.strings and not named else text[start:end])
        last = end
    parts.append(unquoted(text[last:]))
    masked = "".join(parts)
    return redaction.custom(masked) if redaction.custom is not None else masked


def _quoted(text: str) -> list[tuple[int, int, bool]]:
    """Each quoted span, and whether it is a column or alias name."""
    spans, position = [], 0
    while (start := text.find('"', position)) != -1:
        end = _STRING_END.search(text, start + 1)
        stop = end.end() if end else len(text)
        named = _NAME_CONTEXT.search(text[max(0, start - 8) : start]) is not None
        spans.append((start, stop, named))
        position = stop
    return spans


def _consistent(text: str, spans: list[tuple[int, int, bool]]) -> bool:
    """Every span closes, holds no quote, and a name is followed by its `)`."""
    for start, stop, named in spans:
        if stop - start < 2 or text[stop - 1] != '"' or '"' in text[start + 1 : stop - 1]:
            return False
        if named and not text.startswith(")", stop):
            return False
        if not _AFTER_CLOSE.match(text, stop):
            return False
    return True


def _path_text(value: str, redaction: Redaction) -> str:
    # "Memory" is a sink's destination too, and is no path.
    if redaction.paths and any(c in value for c in "/\\."):
        return "<path>"
    return url_queries(value) if redaction.url_queries else value


def _path(value: object, redaction: Redaction) -> object:
    if isinstance(value, list):
        return [_path(item, redaction) for item in value]
    if isinstance(value, dict):
        return {key: _path(item, redaction) for key, item in value.items()}
    return _path_text(value, redaction) if isinstance(value, str) else value


def _walk(value: object, redaction: Redaction) -> object:
    if isinstance(value, str):
        return redact(value, redaction)
    if isinstance(value, list):
        return [_walk(item, redaction) for item in value]
    if isinstance(value, dict):
        return {key: _walk(item, redaction) for key, item in value.items()}
    return value


def _strings(values: tuple[str, ...], redaction: Redaction) -> tuple[str, ...]:
    return tuple(redact(value, redaction) for value in values)


def _node(node: PlanNode, redaction: Redaction) -> PlanNode:
    properties = {
        key: _path(value, redaction) if key in _PATH_KEYS else _walk(value, redaction)
        for key, value in node.properties.items()
    }
    changes: dict[str, object] = {"properties": properties}
    if node.scan is not None:
        source = node.scan.source
        changes["scan"] = replace(
            node.scan,
            source=_path_text(source, redaction) if source is not None else None,
            predicates=_strings(node.scan.predicates, redaction),
        )
    if node.join is not None:
        changes["join"] = replace(node.join, left_keys=_strings(node.join.left_keys, redaction))
    if node.sort is not None:
        changes["sort"] = replace(node.sort, columns=_strings(node.sort.columns, redaction))
    if node.aggregation is not None:
        changes["aggregation"] = replace(
            node.aggregation, keys=_strings(node.aggregation.keys, redaction)
        )
    return replace(node, **changes)  # type: ignore[arg-type]


_SINGLE_QUOTED = re.compile(r"(?<![\w'])(?<!column )'[^'\n]*'(?![\w'])")


def _message(text: str, redaction: Redaction) -> str:
    if redaction.paths:
        text = message_paths(text)
    if redaction.strings:
        text = _SINGLE_QUOTED.sub("'<str>'", text)
    return redact(text, redaction)


def redact_query(query: Query, redaction: Redaction = LITERALS) -> Query:
    """The same query with what `redaction` names masked or dropped.

    A query already masked by the same redaction comes back as it is.
    """
    if query.redaction == redaction:
        return query
    return replace(
        query,
        plan={node_id: _node(node, redaction) for node_id, node in query.plan.items()},
        logical={node_id: _node(node, redaction) for node_id, node in query.logical.items()},
        failed=_message(query.failed, redaction) if query.failed is not None else None,
        call_site=None if redaction.call_site else query.call_site,
        label=None if redaction.labels else query.label,
        redaction=redaction,
    )
