"""Chrome DevTools Recorder export -> Recording (SPEC §6.4 A step 1).

Selector mapping (each Recorder selector is a list - a chain through frames or
shadow roots; we take its last part, since our helpers pierce open shadow roots):
    aria/Name[role="button"]  -> role + name
    aria/Name                 -> name as label/text
    text/Foo                  -> text
    pierce/<css>, <css>       -> CSS (a [data-testid=...] CSS also gives the test id)
    xpath/...                 -> dropped (we don't use XPath)

No snapshots, so validation fills the gaps. The Recorder stores typed values in
plain text, including passwords: an export that typed into a password-looking
field is refused (hard rule 5), and every value is scrubbed before use.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from brain.skills.schema import Recording

ARIA_ROLE = re.compile(r'^(?P<name>.*?)\[role="(?P<role>[a-z]+)"\]$')
TESTID = re.compile(r'\[data-testid=["\']?([^"\'\]]+)["\']?\]')
SECRETISH = re.compile(r"passw|pwd|otp|one.?time|cvv|cvc|card.?num|cc-", re.IGNORECASE)


class ImportError_(ValueError):
    pass


def _target(selectors: list[list[str]] | list[str]) -> dict[str, Any]:
    t: dict[str, Any] = {"role": None, "name": None, "testid": None, "label": None, "text": None, "css": None}
    for chain in selectors:
        sel = chain[-1] if isinstance(chain, list) else chain
        if not isinstance(sel, str):
            continue
        if sel.startswith("aria/"):
            body = sel[5:]
            m = ARIA_ROLE.match(body)
            if m:
                t["role"] = t["role"] or m["role"]
                t["name"] = t["name"] or m["name"]
            else:
                t["name"] = t["name"] or body
                t["label"] = t["label"] or body
        elif sel.startswith("text/"):
            t["text"] = t["text"] or sel[5:]
        elif sel.startswith("xpath/"):
            continue
        else:
            css = sel[7:] if sel.startswith("pierce/") else sel
            t["css"] = t["css"] or css
            m = TESTID.search(css)
            if m:
                t["testid"] = t["testid"] or m.group(1)
    if not any(t.values()):
        raise ImportError_("a step has no usable selector")
    return t


def _secretish(step: dict[str, Any]) -> bool:
    flat = json.dumps(step.get("selectors", []))
    return bool(SECRETISH.search(flat))


def from_devtools(export: dict[str, Any], *, site: str, name: str, goal: str | None = None,
                  params: dict[str, str] | None = None) -> Recording:
    """`params` maps a typed value to a param name (e.g. {"running shoes": "query"})."""
    params = params or {}
    events: list[dict[str, Any]] = []
    t = 0
    for step in export.get("steps", []):
        kind = step.get("type")
        t += 1000
        if kind == "navigate":
            events.append({"t": t, "type": "navigate", "url": step["url"]})
        elif kind in ("click", "doubleClick"):
            events.append({"t": t, "type": "click", "target": _target(step["selectors"])})
        elif kind == "change":
            if _secretish(step):
                raise ImportError_("the export typed into a password/OTP/card field; DevTools stores that value in "
                                   "plain text. Delete the export and record after signing in.")
            value = str(step.get("value", ""))
            target = _target(step["selectors"])
            is_select = bool(target["css"] and re.match(r"^select\b|\bselect\[", target["css"])) or \
                target["role"] in ("combobox", "listbox")
            events.append({"t": t, "type": "select" if is_select else "input", "target": target, "value": value,
                           "value_kind": f"param:{params[value]}" if value in params else "literal"})
        elif kind == "keyDown" and step.get("key") in ("Enter", "Escape", "Tab"):
            events.append({"t": t, "type": "key", "key": step["key"]})
        else:
            continue  # setViewport, keyUp, scroll, hover, waitFor...: nothing a skill needs
        for asserted in step.get("assertedEvents", []) or []:
            if asserted.get("type") == "navigation" and asserted.get("url") and kind != "navigate":
                t += 500
                events.append({"t": t, "type": "navigate", "url": asserted["url"]})
    if not any(e["type"] == "navigate" for e in events):
        raise ImportError_("the export has no navigate step")
    rid = "rec" + "_dt" + hashlib.sha256(json.dumps(export, sort_keys=True).encode()).hexdigest()[:12]
    return Recording.model_validate({
        "recording_id": rid, "site": site, "name": name, "goal": goal or export.get("title") or name,
        "events": events, "snapshots": [], "final_target": None,
    })
