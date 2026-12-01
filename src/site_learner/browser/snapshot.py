"""Refs-style snapshot: interactive elements only, short stable refs, capped text.

Each element gets a `data-sl-ref` attribute the first time it is seen, so its
ref stays the same across snapshots of the same document. Password and
payment field values are never read.
"""

from __future__ import annotations

from playwright.async_api import Page
from pydantic import BaseModel, Field

from site_learner.browser.dom_js import SNAPSHOT_JS


class Option(BaseModel):
    value: str
    label: str


class Element(BaseModel):
    ref: str
    role: str
    name: str
    tag: str
    type: str = ""
    testid: str = ""
    href: str = ""
    css: str = ""
    name_attr: str = ""
    visible: bool = True
    disabled: bool = False
    sensitive: bool = False
    value: str | None = None
    checked: bool | None = None
    options: list[Option] | None = None

    def locators(self) -> list[str]:
        """Every locator for this element, in preference order (for traces)."""
        out: list[str] = []
        if self.role != "generic" and self.name:
            out.append(f'role={self.role}[name="{self.name}"]')
        if self.testid:
            out.append(f'[data-testid="{self.testid}"]')
        if self.name and self.tag in ("a", "button"):
            out.append(f'text="{self.name}"')
        if self.css and self.css not in out:
            out.append(self.css)
        return out

    def render(self) -> str:
        parts = [f"[{self.ref}] {self.role}", f'"{self.name}"' if self.name else '""']
        if self.type and self.tag == "input" and self.type not in ("text", "search", "submit"):
            parts.append(f"type={self.type}")
        if self.testid:
            parts.append(f"testid={self.testid}")
        if self.href:
            parts.append(f"href={self.href}")
        if self.sensitive:
            parts.append("value=<hidden>")
        elif self.value not in (None, ""):
            parts.append(f'value="{self.value}"')
        if self.checked is not None:
            parts.append("checked" if self.checked else "unchecked")
        if self.options:
            opts = ", ".join(o.value or o.label for o in self.options[:12])
            parts.append(f"options=[{opts}{', …' if len(self.options) > 12 else ''}]")
        if self.disabled:
            parts.append("disabled")
        if not self.visible:
            parts.append("hidden")
        return " ".join(parts)


class Snapshot(BaseModel):
    url: str
    title: str
    elements: list[Element] = Field(default_factory=list)
    text: str = ""
    truncated: bool = False
    skipped_elements: int = 0
    has_password_field: bool = False
    has_payment_field: bool = False

    def by_ref(self, ref: str) -> Element | None:
        return next((e for e in self.elements if e.ref == ref), None)

    def find(self, *, role: str | None = None, name: str | None = None, testid: str | None = None) -> list[Element]:
        return [
            e for e in self.elements
            if (role is None or e.role == role)
            and (name is None or e.name == name)
            and (testid is None or e.testid == testid)
        ]

    def render(self, *, with_text: bool = True) -> str:
        """Compact text for a model prompt."""
        lines = [f"URL: {self.url}", f"Title: {self.title}", "Elements:"]
        lines += ["  " + e.render() for e in self.elements]
        if self.skipped_elements:
            lines.append(f"  … {self.skipped_elements} more elements not shown")
        if with_text and self.text:
            lines += ["Text:", self.text + (" …[truncated]" if self.truncated else "")]
        return "\n".join(lines)


async def take_snapshot(
    page: Page,
    *,
    max_text: int = 2000,
    max_elements: int = 250,
    include_hidden: bool = False,
) -> Snapshot:
    raw = await page.evaluate(
        SNAPSHOT_JS,
        {"maxText": max_text, "maxElements": max_elements, "includeHidden": include_hidden},
    )
    return Snapshot.model_validate(raw)
