"""Exceptions raised by the browser layer."""

from __future__ import annotations


class BrowserLayerError(Exception):
    """Base class."""


class NotAllowedError(BrowserLayerError):
    """URL is not on the allowlist (CLAUDE.md hard rule 2)."""


class RobotsDisallowedError(BrowserLayerError):
    """robots.txt disallows this path."""


class BudgetExceededError(BrowserLayerError):
    """The page budget for this run is used up."""


class BlockedError(BrowserLayerError):
    """A CAPTCHA, challenge or block page was detected. The run must stop."""


class RunStoppedError(BrowserLayerError):
    """A previous block stopped the run; no further navigation is allowed."""


class TooManyRetriesError(BrowserLayerError):
    """429/503 persisted after the configured number of retries."""


class NavigationBlockedError(BrowserLayerError):
    """A click or key press tried to navigate somewhere it may not go."""


class LocatorNotFoundError(BrowserLayerError):
    """None of a target's locators matched an element."""


class FinalActionBlocked(BrowserLayerError):
    """The final-action guard refused an irreversible action."""

    def __init__(self, reason: str, label: str = "") -> None:
        super().__init__(f"stopped_at_final: {reason}" + (f" ({label!r})" if label else ""))
        self.reason = reason
        self.label = label
