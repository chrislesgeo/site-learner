"""Skill parameters: binding, and `{name}` substitution in steps, URLs and assertions.

- `bind` checks the caller's values against the skill's `params` and turns
  them into strings.
- An optional parameter that was not given drops whatever uses it: a step
  whose value or target mentions it is skipped, a `fast_path` query pair
  `k={p}` is removed, an assertion that mentions it is not checked.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urlsplit, urlunsplit

from brain.skills.schema import Param

PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")


class ParamError(ValueError):
    pass


class Unbound(KeyError):
    """A placeholder names an optional parameter that was not given."""


def placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER.findall(text))


def placeholders_in(obj: Any) -> set[str]:
    """All placeholders in any string inside a JSON-like structure."""
    if isinstance(obj, str):
        return placeholders(obj)
    if isinstance(obj, Mapping):
        return set().union(*(placeholders_in(v) for v in obj.values())) if obj else set()
    if isinstance(obj, list | tuple):
        return set().union(*(placeholders_in(v) for v in obj)) if obj else set()
    return set()


def _as_string(name: str, p: Param, v: Any) -> str:
    if p.type == "boolean":
        if not isinstance(v, bool):
            raise ParamError(f"{name}: expected a boolean")
        return "true" if v else "false"
    if p.type == "integer":
        if isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and re.fullmatch(r"-?\d+", v))):
            raise ParamError(f"{name}: expected an integer")
        return str(int(v))
    if p.type == "number":
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise ParamError(f"{name}: expected a number") from None
        if isinstance(v, bool):
            raise ParamError(f"{name}: expected a number")
        return str(int(f)) if f.is_integer() else str(f)
    if not isinstance(v, str):
        raise ParamError(f"{name}: expected a string")
    if p.type == "enum" and v not in (p.values or []):
        raise ParamError(f"{name}: {v!r} is not one of {p.values}")
    return v


def bind(spec: Mapping[str, Param], given: Mapping[str, Any]) -> dict[str, str]:
    unknown = set(given) - set(spec)
    if unknown:
        raise ParamError(f"unknown params: {sorted(unknown)}")
    out: dict[str, str] = {}
    for name, p in spec.items():
        if name not in given or given[name] is None:
            if p.required:
                raise ParamError(f"missing required param {name!r}")
            continue
        out[name] = _as_string(name, p, given[name])
    return out


def fill(text: str, values: Mapping[str, str]) -> str:
    """Plain substitution. Raises Unbound for an unset placeholder."""

    def sub(m: re.Match[str]) -> str:
        if m.group(1) not in values:
            raise Unbound(m.group(1))
        return values[m.group(1)]

    return PLACEHOLDER.sub(sub, text)


def fill_obj(obj: Any, values: Mapping[str, str]) -> Any:
    if isinstance(obj, str):
        return fill(obj, values)
    if isinstance(obj, Mapping):
        return {k: fill_obj(v, values) for k, v in obj.items()}
    if isinstance(obj, list):
        return [fill_obj(v, values) for v in obj]
    return obj


def fill_url(template: str, values: Mapping[str, str]) -> str:
    """Substitute into a URL: path values are percent-encoded, query values form-encoded.

    Query pairs whose value is a single unset optional placeholder are dropped.
    """
    u = urlsplit(template)
    path = PLACEHOLDER.sub(lambda m: quote(_need(values, m.group(1)), safe=""), u.path)
    pairs = []
    for k, v in parse_qsl(u.query, keep_blank_values=True):
        names = placeholders(v)
        if names and not names <= values.keys():
            if PLACEHOLDER.fullmatch(v):
                continue
            raise Unbound(next(iter(names - values.keys())))
        pairs.append((k, fill(v, values)))
    query = urlencode(pairs, quote_via=quote_plus)
    return urlunsplit((u.scheme, u.netloc, path, query, u.fragment))


def fill_regex(pattern: str, values: Mapping[str, str]) -> str:
    """Substitute into a URL regex: values are form-encoded and escaped.

    A space may appear as `+` or `%20` (sites use both); a literal `+` is `%2B`,
    so every `+` in the encoded value stands for a space.
    """

    def sub(m: re.Match[str]) -> str:
        return re.escape(quote_plus(_need(values, m.group(1)))).replace(r"\+", r"(?:\+|%20)")

    return PLACEHOLDER.sub(sub, pattern)


def _need(values: Mapping[str, str], name: str) -> str:
    if name not in values:
        raise Unbound(name)
    return values[name]
