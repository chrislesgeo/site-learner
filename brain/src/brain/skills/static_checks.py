"""Static checks for skills (SPEC §10). A skill with any `error` fails, with reasons.

`warning`s (e.g. selectors with long digit runs) are reported but don't fail.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from brain.exec.params import placeholders, placeholders_in
from brain.skills.schema import Site, Skill, Target, dump
from brain.skills.scrub import Scrubber

MAX_STEPS = 12
MAX_AGENTIC = 2
MAX_AGENTIC_STEPS = 5
LONG_DIGITS = re.compile(r"\d{5,}")
PASSWORDISH = re.compile(r"passw|pwd|passcode|\botp\b|one.?time", re.IGNORECASE)
# A few multi-label public suffixes we meet on the sites we target. Not a full PSL.
TWO_LABEL_SUFFIXES = {"co.in", "net.in", "org.in", "firm.in", "gen.in", "ind.in", "co.uk", "org.uk", "com.au", "co.jp"}


@dataclass(frozen=True)
class Problem:
    check: str
    message: str
    severity: Literal["error", "warning"] = "error"

    def __str__(self) -> str:
        return f"[{self.severity}] {self.check}: {self.message}"


def registrable_domain(host: str) -> str:
    labels = host.lower().rstrip(".").split(".")
    n = 3 if ".".join(labels[-2:]) in TWO_LABEL_SUFFIXES else 2
    return ".".join(labels[-n:])


def _locators(t: Target) -> list[str]:
    out = [f"role={t.role}[name={t.name}]" if t.name else f"role={t.role}"] if t.role else []
    return out + list(t.alts)


def _targets(skill: Skill) -> list[tuple[str, str, Target]]:
    """(where, op, target) for every target in the skill."""
    out: list[tuple[str, str, Target]] = []
    for i, s in enumerate(skill.steps):
        t = getattr(s, "target", None)
        if isinstance(t, Target):
            out.append((f"steps[{i}]", s.op, t))
        wait_for = getattr(s, "for_", None)
        if wait_for is not None and wait_for.target is not None:
            out.append((f"steps[{i}].for", "wait", wait_for.target))
    if skill.final_target is not None:
        out.append(("final_target", "final", skill.final_target))
    for j, a in enumerate(skill.post.assert_):
        if a.exists is not None:
            out.append((f"post.assert[{j}]", "assert", a.exists))
    return out


def _urls(skill: Skill) -> list[tuple[str, str]]:
    urls = [("fast_path", skill.fast_path.goto)] if skill.fast_path else []
    urls += [(f"steps[{i}]", s.url) for i, s in enumerate(skill.steps) if s.op == "goto"]  # type: ignore[union-attr]
    return urls


def check_skill(skill: Skill, site: Site | None = None, scrubber: Scrubber | None = None) -> list[Problem]:
    p: list[Problem] = []
    doc = dump(skill)

    # params: readable names, all used, every placeholder declared
    for name, param in skill.params.items():
        if name.endswith("_id"):
            p.append(Problem("param_names", f"{name!r}: ids are not human-readable values"))
        if name.endswith("_url") and not any(str(e).startswith(("http", "/")) for e in param.examples or []):
            p.append(Problem("param_names", f"{name!r}: a *_url param must be a URL field (give URL examples)"))
    body = {k: doc.get(k) for k in ("fast_path", "steps", "post", "final_target")}
    used = placeholders_in(body)
    for name in sorted(set(skill.params) - used):
        p.append(Problem("params_used", f"param {name!r} is never used"))
    for name in sorted(used - set(skill.params)):
        p.append(Problem("params_used", f"placeholder {{{name}}} has no param"))

    # no personal data
    if scrubber is None:
        scrubber = Scrubber()
    for f in scrubber.scan({k: v for k, v in doc.items() if k not in ("stats", "usage_log")}):
        p.append(Problem("no_personal_data", str(f)))

    # targets: >= 2 locators, no password fill, digit runs
    for where, op, t in _targets(skill):
        locs = _locators(t)
        if op in ("click", "fill", "select") and len(locs) < 2:
            p.append(Problem("two_locators", f"{where} ({op}) has {len(locs)} locator(s), needs >= 2"))
        if op == "fill" and any(PASSWORDISH.search(loc) for loc in locs + [t.name or ""]):
            p.append(Problem("no_password_fill", f"{where} fill target looks like a password / OTP field"))
        for loc in locs:
            if LONG_DIGITS.search(re.sub(r"\{[a-z0-9_]+\}", "", loc)):
                p.append(Problem("unstable_selector", f"{where}: {loc!r} has a long digit run", "warning"))

    # URLs: relative, or on the site's registrable domain
    for where, url in _urls(skill):
        u = urlsplit(url)
        if not u.scheme and not u.netloc:
            if not url.startswith("/"):
                p.append(Problem("urls", f"{where}: relative URLs must start with '/': {url!r}"))
            continue
        if u.scheme not in ("http", "https"):
            p.append(Problem("urls", f"{where}: unsupported scheme {u.scheme!r}"))
            continue
        host = u.hostname or ""
        if registrable_domain(host) != registrable_domain(skill.site) or placeholders(u.netloc):
            p.append(Problem("urls", f"{where}: {host!r} is not on {registrable_domain(skill.site)!r}"))

    # size and agentic budget
    if len(skill.steps) > MAX_STEPS:
        p.append(Problem("size", f"{len(skill.steps)} steps (max {MAX_STEPS})"))
    agentic = [s for s in skill.steps if s.op == "agentic"]
    if len(agentic) > MAX_AGENTIC:
        p.append(Problem("agentic", f"{len(agentic)} agentic steps (max {MAX_AGENTIC})"))
    for s in agentic:
        if s.max_steps > MAX_AGENTIC_STEPS:  # type: ignore[union-attr]
            p.append(Problem("agentic", f"agentic max_steps {s.max_steps} > {MAX_AGENTIC_STEPS}"))  # type: ignore[union-attr]

    # final skills
    if skill.final:
        last = skill.steps[-1]
        if skill.final_target is None:
            p.append(Problem("final", "final skill without final_target"))
        elif last.op != "click" or dump(last.target) != dump(skill.final_target):  # type: ignore[union-attr]
            p.append(Problem("final", "the last step of a final skill must click final_target"))

    # post
    if not skill.post.page_type:
        p.append(Problem("post", "post has no page type"))
    if not skill.post.assert_:
        p.append(Problem("post", "post needs at least one assertion"))

    # hosts
    if "cloud" in skill.hosts and not (site and site.cloud_ok):
        p.append(Problem("hosts", "'cloud' host on a site that is not cloud_ok"))

    # against the site, when we have it
    if site is not None:
        if skill.site != site.domain:
            p.append(Problem("site", f"skill is for {skill.site!r}, site is {site.domain!r}"))
        if site.automation.status == "forbidden":
            p.append(Problem("site", "the site's terms forbid automation (hard rule 8)"))
        known = set(site.page_types)
        refs = [("pre", t) for t in skill.pre.page_types] + [("post", skill.post.page_type)]
        refs += [(f"steps[{i}]", s.for_.page_type) for i, s in enumerate(skill.steps)  # type: ignore[union-attr]
                 if s.op == "wait" and s.for_.page_type]  # type: ignore[union-attr]
        for where, pt in refs:
            if pt not in known:
                p.append(Problem("page_types", f"{where}: unknown page type {pt!r}"))
    return p


def errors(problems: list[Problem]) -> list[Problem]:
    return [x for x in problems if x.severity == "error"]
