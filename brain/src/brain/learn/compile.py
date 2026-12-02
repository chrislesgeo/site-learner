"""Recording -> draft skill, deterministically (SPEC §6.4 A, pass 1 without the model).

The builder model refines what this produces (generate.py), but the draft is a
complete, valid skill on its own:

- noise out: focus clicks before typing into the same field, repeated clicks,
  intermediate input values, Tab presses
- every recorded locator kept, in preference order: role+name, test id, label,
  text, CSS
- marked values become params (`{name}`); a recorded <select> with options
  becomes an enum param
- a navigation that follows an action becomes a `wait` for the new page type;
  a navigation nothing caused (the builder typed a URL) becomes a `goto`
- `pre` is the page type the demo started on, `post` the one it ended on, with
  the page type's landmark and URL checks for params the URL carries
- a recording that stopped at a final button becomes a final skill

Recordings with secret fields (password, card) are refused: skills never type
secrets (hard rule 5). Record after signing in instead.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, quote_plus, urlsplit

from brain.skills.schema import (
    ClickEvent, FastPath, InputEvent, KeyEvent, NavigateEvent, RecordedTarget, Recording, Site, Skill,
)

MAX_TEXT_LOCATOR = 60
REPEAT_CLICK_MS = 600


class CompileError(ValueError):
    pass


def page_type_of(site: Site, url: str) -> str | None:
    """Page type by URL pattern only (a recording has no live page to check landmarks on)."""
    path = urlsplit(url).path or "/"
    for name, pt in site.page_types.items():
        if re.search(pt.url_pattern, path):
            return name
    return None


def relative(url: str) -> str:
    u = urlsplit(url)
    return (u.path or "/") + (f"?{u.query}" if u.query else "")


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def target_from(rt: RecordedTarget, name_param: str | None = None) -> dict[str, Any]:
    """Recorded locator bundle -> skill Target (role+name first, then alternates)."""
    t: dict[str, Any] = {}
    name = f"{{{name_param}}}" if name_param else rt.name
    if rt.role and name:
        t["role"], t["name"] = rt.role, name
    alts: list[str] = []
    if rt.testid:
        alts.append(f"[data-testid={_quote(rt.testid)}]")
    if rt.label and rt.role in ("textbox", "searchbox", "combobox", "spinbutton", "checkbox", "radio", "listbox", None):
        alts.append(f"label={rt.label}")
    text = f"{{{name_param}}}" if name_param else rt.text
    if text and len(text) <= MAX_TEXT_LOCATOR and rt.role not in ("textbox", "searchbox", "spinbutton", "combobox"):
        alts.append(f"text={text}")
    if rt.css:
        alts.append(rt.css if not rt.css.startswith(("role=", "text=", "label=", "testid=")) else f"css={rt.css}")
    t["alts"] = list(dict.fromkeys(alts))
    if "role" not in t and not t["alts"]:
        raise CompileError("a recorded element has no usable locator")
    return t


def _same(a: RecordedTarget | None, b: RecordedTarget | None) -> bool:
    if a is None or b is None:
        return False
    if a.css and b.css:
        return a.css == b.css
    return (a.role, a.name, a.testid) == (b.role, b.name, b.testid)


def _param_type(ev: InputEvent) -> dict[str, Any]:
    v = ev.value or ""
    if ev.type == "select":
        values = [o.value for o in ev.options or [] if o.value != ""]
        if values and v in values:
            return {"type": "enum", "values": list(dict.fromkeys(values))}
        return {"type": "string"}
    if ev.target.role == "spinbutton" and re.fullmatch(r"-?\d+", v):
        return {"type": "integer"}
    if ev.target.role == "spinbutton" and re.fullmatch(r"-?\d+(\.\d+)?", v):
        return {"type": "number"}
    return {"type": "string"}


def _banner_targets(site: Site) -> list[set[str]]:
    """Locators of the site's cookie-banner dismiss buttons."""
    out = []
    for h in site.hazards:
        if h.kind == "cookie_banner":
            t = h.dismiss.target  # type: ignore[union-attr]
            out.append({*(t.alts or []), *([t.name] if t.name else [])})
    return out


def _is_banner_click(ev: Any, banners: list[set[str]]) -> bool:
    if not isinstance(ev, ClickEvent):
        return False
    rt = ev.target
    seen = {x for x in (rt.name, rt.text, rt.css, f"#{rt.testid}" if rt.testid else None) if x}
    return any(seen & b for b in banners)


def _clean(events: list[Any], site: Site | None = None) -> list[Any]:
    """Drop noise; keep the last value typed into a field."""
    banners = _banner_targets(site) if site else []
    out: list[Any] = []
    skip_nav = False
    for i, ev in enumerate(events):
        # the site's cookie banner: the executor handles it on every run, so not part of the skill
        if _is_banner_click(ev, banners):
            skip_nav = True
            continue
        if skip_nav and isinstance(ev, NavigateEvent):
            skip_nav = False
            continue
        nxt = events[i + 1] if i + 1 < len(events) else None
        if isinstance(ev, KeyEvent) and ev.key == "Tab":
            continue
        if isinstance(ev, ClickEvent):
            # a click that only focuses the field typed into next
            if isinstance(nxt, InputEvent) and _same(ev.target, nxt.target):
                continue
            prev = out[-1] if out else None
            if isinstance(prev, ClickEvent) and _same(prev.target, ev.target) and ev.t - prev.t < REPEAT_CLICK_MS:
                continue
        if isinstance(ev, InputEvent) and out and isinstance(out[-1], InputEvent) and _same(out[-1].target, ev.target) \
                and out[-1].type == ev.type:
            out[-1] = ev  # intermediate value
            continue
        if isinstance(ev, NavigateEvent) and out and isinstance(out[-1], NavigateEvent) and out[-1].url == ev.url:
            continue  # same page reported twice
        out.append(ev)
    return out


def compile_recording(rec: Recording, site: Site) -> Skill:
    if rec.site != site.domain:
        raise CompileError(f"recording is for {rec.site}, site is {site.domain}")
    events = sorted(rec.events, key=lambda e: e.t)
    for ev in events:
        if isinstance(ev, InputEvent) and ev.value_kind == "secret":
            raise CompileError("the demonstration typed into a password or payment field: skills never type "
                               "secrets (hard rule 5). Sign in first, then record the task.")
    events = _clean(events, site)
    navs = [e for e in events if isinstance(e, NavigateEvent)]
    if not navs:
        raise CompileError("the recording has no page load: start recording on the site's page")
    start = navs[0]
    start_type = start.page_type or page_type_of(site, start.url)
    body = events[events.index(start) + 1:]

    params: dict[str, dict[str, Any]] = {}
    values: dict[str, str] = {}
    steps: list[dict[str, Any]] = []
    acted = False  # an action happened since the last page load
    for ev in body:
        if isinstance(ev, InputEvent):
            kind = ev.value_kind
            value = ev.value or ""
            if kind.startswith("param:"):
                pname = kind.split(":", 1)[1]
                params[pname] = {**_param_type(ev), "required": True, "examples": [value]}
                values[pname] = value
                value = f"{{{pname}}}"
            op = "select" if ev.type == "select" else "fill"
            steps.append({"op": op, "target": target_from(ev.target), "value": value})
            acted = acted or ev.type == "select"
        elif isinstance(ev, ClickEvent):
            steps.append({"op": "click", "target": target_from(ev.target)})
            acted = True
        elif isinstance(ev, KeyEvent):
            if ev.key in ("Enter", "Escape"):
                steps.append({"op": "press", "key": ev.key})
                acted = acted or ev.key == "Enter"
        elif isinstance(ev, NavigateEvent):
            pt = ev.page_type or page_type_of(site, ev.url)
            if acted:
                cond = {"page_type": pt} if pt else {"url_pattern": "^" + re.escape(urlsplit(ev.url).path) + "$"}
                steps.append({"op": "wait", "for": cond})
            else:
                steps.append({"op": "goto", "url": relative(ev.url)})
            acted = False

    final = rec.final_target is not None
    final_target = target_from(rec.final_target) if rec.final_target else None
    if final:
        steps.append({"op": "click", "target": final_target})
    if not steps:
        raise CompileError("the recording has no actions")

    end = navs[-1]
    end_type = end.page_type or page_type_of(site, end.url)
    if end_type is None:
        raise CompileError(f"the demo ended on {relative(end.url)!r}, which matches no page type in site.json")
    asserts: list[dict[str, Any]] = []
    landmarks = site.page_types[end_type].landmarks
    if landmarks:
        asserts.append({"min_count": {"selector": landmarks[0], "n": 1}})
    query = dict(parse_qsl(urlsplit(end.url).query, keep_blank_values=True))
    for pname, v in values.items():
        for k, qv in query.items():
            if qv == v:
                asserts.append({"url_matches": f"[?&]{re.escape(k)}={{{pname}}}(&|$)"})
                break
    if not asserts:
        asserts.append({"url_matches": "^" + re.escape(urlsplit(end.url).path)})

    kind = "act" if final else ("discover" if any(s["op"] == "fill" for s in steps) and params else "navigate")
    doc: dict[str, Any] = {
        "id": rec.name, "site": rec.site, "version": 1, "status": "candidate", "kind": kind,
        "description": rec.goal or rec.name.replace("_", " "),
        "params": params,
        "pre": {"page_types": [start_type] if start_type else []},
        "steps": steps,
        "post": {"page_type": end_type, "assert": asserts},
        "final": final,
        "hosts": ["extension"],
        "source": {"kind": "demonstration", "recording_id": rec.recording_id},
        "stats": {"runs": 0, "fails": 0, "steps_total": 0, "agentic_steps": 0, "last_ok": None},
        "usage_log": [],
    }
    if final_target:
        doc["final_target"] = final_target
    return Skill.model_validate(doc)


def promote_url(skill: Skill, rec: Recording) -> Skill:
    """URL promotion (pass 2): if the end URL carries every param, add a fast_path template.

    Validation then checks that the fast path really works; if not, it is dropped.
    """
    if not skill.params or skill.final:
        return skill
    navs = [e for e in rec.events if isinstance(e, NavigateEvent)]
    end = urlsplit(navs[-1].url)
    pairs = parse_qsl(end.query, keep_blank_values=True)
    examples = {p: str((spec.examples or [""])[0]) for p, spec in skill.params.items()}
    used: set[str] = set()
    out: list[str] = []
    for k, v in pairs:
        hit = next((p for p, ex in examples.items() if ex != "" and ex == v and p not in used), None)
        if hit:
            used.add(hit)
            out.append(f"{quote_plus(k)}={{{hit}}}")
        else:
            out.append(f"{quote_plus(k)}={quote_plus(v)}")
    if used != set(skill.params):
        return skill  # some input isn't in the URL: steps only
    template = (end.path or "/") + "?" + "&".join(out)
    return skill.model_copy(update={"fast_path": FastPath(goto=template)})
