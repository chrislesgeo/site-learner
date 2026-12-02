"""Find and remove personal data in skills, recordings and notes (CLAUDE.md hard rule 9).

Two sources of "this must not be here":
- values from the builders' test accounts in `accounts/` (gitignored): every
  string value in any .json / .yaml / .yml / .txt file there;
- patterns: emails, phone numbers, Indian PIN codes, card-like numbers (Luhn).

`scan` reports findings (with the value masked, so a report never leaks it);
`scrub` returns a copy with each finding replaced by `[redacted:<kind>]`.
A skill build fails if `scan` finds anything (static_checks.py).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# +91 98765 43210, 098765-43210, 9876543210, +1 415 555 0100 ...
PHONE = re.compile(r"(?<![\w/])(?:\+\d{1,3}[\s-]?)?(?:0?[6-9]\d{4}[\s-]?\d{5}|\(?\d{3}\)?[\s-]\d{3}[\s-]\d{4})(?![\w/])")
PIN = re.compile(r"(?<![\w.$₹/-])[1-9]\d{2}\s?\d{3}(?![\w.%/-])")
CARDLIKE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")

MIN_ACCOUNT_VALUE_LEN = 4


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


@dataclass(frozen=True)
class Finding:
    path: str  # JSON path, e.g. steps[0].value
    kind: str  # account | email | phone | pin | card
    masked: str

    def __str__(self) -> str:
        return f"{self.path}: {self.kind} ({self.masked})"


def mask(value: str) -> str:
    v = value.strip()
    return "*" * len(v) if len(v) <= 4 else v[:2] + "*" * (len(v) - 4) + v[-2:]


def _strings(obj: Any) -> Iterator[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)
    elif isinstance(obj, int | float) and not isinstance(obj, bool):
        yield str(obj)


def load_account_values(accounts_dir: Path) -> set[str]:
    """Every string (and number) value in the builders' account files."""
    values: set[str] = set()
    if not accounts_dir.is_dir():
        return values
    for f in sorted(accounts_dir.rglob("*")):
        if not f.is_file():
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        if f.suffix == ".json":
            data: Any = json.loads(text)
        elif f.suffix in (".yaml", ".yml"):
            data = yaml.safe_load(text)
        elif f.suffix == ".txt":
            data = text.splitlines()
        else:
            continue
        values.update(s.strip() for s in _strings(data) if len(s.strip()) >= MIN_ACCOUNT_VALUE_LEN)
    return values


class Scrubber:
    def __init__(self, account_values: Iterable[str] = ()) -> None:
        # longest first, so a value that contains another is reported once
        self.account_values = sorted({v for v in account_values if len(v) >= MIN_ACCOUNT_VALUE_LEN},
                                     key=len, reverse=True)

    @classmethod
    def from_accounts(cls, accounts_dir: Path) -> Scrubber:
        return cls(load_account_values(accounts_dir))

    def find_in_text(self, text: str) -> list[tuple[str, str]]:
        """(kind, matched text) pairs."""
        out: list[tuple[str, str]] = []
        lowered = text.lower()
        for v in self.account_values:
            if v.lower() in lowered:
                out.append(("account", v))
        out += [("email", m.group(0)) for m in EMAIL.finditer(text)]
        for m in CARDLIKE.finditer(text):
            digits = re.sub(r"\D", "", m.group(0))
            if 13 <= len(digits) <= 19 and luhn_ok(digits):
                out.append(("card", m.group(0)))
        cards = {c for k, c in out if k == "card"}
        for m in PHONE.finditer(text):
            if not any(m.group(0) in c for c in cards):
                out.append(("phone", m.group(0)))
        taken = " ".join(v for _, v in out)
        out += [("pin", m.group(0)) for m in PIN.finditer(text) if m.group(0) not in taken]
        return out

    def scan(self, obj: Any, path: str = "") -> list[Finding]:
        found: list[Finding] = []
        if isinstance(obj, dict):
            for k, v in obj.items():
                found += self.scan(v, f"{path}.{k}" if path else str(k))
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                found += self.scan(v, f"{path}[{i}]")
        elif isinstance(obj, str) or (isinstance(obj, int | float) and not isinstance(obj, bool)):
            for kind, hit in self.find_in_text(str(obj)):
                found.append(Finding(path, kind, mask(hit)))
        return found

    def scrub(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: self.scrub(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.scrub(v) for v in obj]
        if isinstance(obj, str):
            out = obj
            for kind, hit in self.find_in_text(obj):
                out = re.sub(re.escape(hit), f"[redacted:{kind}]", out, flags=re.IGNORECASE)
            return out
        return obj
