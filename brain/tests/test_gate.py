"""Relay gate (drivers/gate.py) against a fake page: the allowlist and every check."""

import json

import pytest

from brain.config import PolitenessRules
from brain.drivers.gate import (
    CHECKS, FinalActionBlocked, NotAllowed, OriginNotGranted, OutsideViewport, PacingRefused, PasswordField, PaymentField,
    RelayGate, RunGuardState,
)
from brain.exec.guard import Fingerprint
from brain.exec.pacing import FakeClock, Pacer

ORIGIN = "http://127.0.0.1:8700"


class FakePage:
    def __init__(self) -> None:
        self.url = ORIGIN + "/cart"
        self.hit: dict = {"found": True, "role": "button", "name": "Add to cart", "final": False}
        self.focus: dict = {"found": True, "is_password": False, "enter_target": None, "space_target": None}
        self.history = {1: ORIGIN + "/", 2: "https://elsewhere.test/"}

    async def current_url(self):
        return self.url

    async def history_url(self, entry_id):
        return self.history.get(entry_id)

    async def viewport(self):
        return {"width": 1280, "height": 800}

    async def hit_test(self, x, y):
        return self.hit

    async def focus_info(self):
        return self.focus


FINAL_HIT = {"found": True, "role": "button", "name": "Place order", "final": True, "final_reasons": ["name"]}


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def run(clock):
    pacer = Pacer(PolitenessRules(min_interval_s=2.0), clock=clock, sleep=clock.sleep)
    return RunGuardState("r1", "validate", {ORIGIN}, pacer)


@pytest.fixture
def gate(settings, run):
    return RelayGate.load(settings.relay_allowlist, run)


@pytest.fixture
def page():
    return FakePage()


def test_every_allowlist_check_is_implemented(load_shared):
    used = {c for cmd in load_shared("relay-allowlist.json")["commands"].values() for c in cmd["checks"]}
    assert used <= set(CHECKS)


def test_unknown_check_fails_closed(load_shared, run):
    allow = load_shared("relay-allowlist.json")
    allow["commands"]["Page.enable"]["checks"] = ["something_new"]
    with pytest.raises(ValueError, match="something_new"):
        RelayGate(allow, run)


@pytest.mark.parametrize("method", [
    "Runtime.evaluate", "Runtime.callFunctionOn", "Network.getCookies", "Storage.getCookies",
    "Fetch.enable", "Emulation.setUserAgentOverride", "Debugger.enable", "Browser.close", "Target.createTarget",
    "Page.captureScreenshot", "Page.printToPDF", "DOM.setFileInputFiles", "Page.handleJavaScriptDialog",
    "DOM.querySelector", "Page.addScriptToEvaluateOnNewDocument", "Page.createIsolatedWorld", "Made.up",
])
async def test_rejects_methods_off_the_allowlist(gate, page, run, method):
    with pytest.raises(NotAllowed):
        await gate.check(method, {}, page)
    assert run.blocked[-1]["method"] == method


async def test_navigation_needs_a_granted_origin(gate, page, clock):
    await gate.check("Page.navigate", {"url": ORIGIN + "/search?q=x"}, page)
    clock.now += 2
    with pytest.raises(OriginNotGranted):
        await gate.check("Page.navigate", {"url": "https://elsewhere.test/"}, page)
    with pytest.raises(OriginNotGranted):
        await gate.check("Page.navigateToHistoryEntry", {"entryId": 2}, page)
    await gate.check("Page.navigateToHistoryEntry", {"entryId": 1}, page)


async def test_navigation_pacing(gate, page, clock):
    await gate.check("Page.navigate", {"url": ORIGIN + "/"}, page)
    with pytest.raises(PacingRefused):
        await gate.check("Page.reload", {}, page)
    clock.now += 2.0
    await gate.check("Page.reload", {}, page)


async def test_mouse_point_must_be_in_viewport(gate, page):
    await gate.check("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 10, "y": 10}, page)
    for x, y in [(-1, 10), (1280, 10), (10, 800), (10, 5000)]:
        with pytest.raises(OutsideViewport):
            await gate.check("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y}, page)


async def test_final_click_blocked_in_validate_mode(gate, page, run):
    page.hit = FINAL_HIT
    press = {"type": "mousePressed", "x": 10, "y": 10, "button": "left", "clickCount": 1}
    with pytest.raises(FinalActionBlocked):
        await gate.check("Input.dispatchMouseEvent", press, page)
    # granting a token does not help in validate mode
    run.approvals.grant(Fingerprint("r1", ORIGIN, "/cart", "button", "Place order"))
    with pytest.raises(FinalActionBlocked):
        await gate.check("Input.dispatchMouseEvent", press, page)
    # only presses are guarded
    await gate.check("Input.dispatchMouseEvent", {**press, "type": "mouseMoved"}, page)
    await gate.check("Input.dispatchMouseEvent", {**press, "type": "mousePressed", "button": "right"}, page)


async def test_run_mode_needs_a_matching_one_use_token(gate, page, run):
    run.mode = "run"
    page.hit = FINAL_HIT
    press = {"type": "mousePressed", "x": 10, "y": 10, "button": "left", "clickCount": 1}
    with pytest.raises(FinalActionBlocked, match="approval"):
        await gate.check("Input.dispatchMouseEvent", press, page)
    # a token for another element or page does not match
    run.approvals.grant(Fingerprint("r1", ORIGIN, "/cart", "button", "Pay now"))
    run.approvals.grant(Fingerprint("r1", ORIGIN, "/other", "button", "Place order"))
    run.approvals.grant(Fingerprint("r2", ORIGIN, "/cart", "button", "Place order"))
    with pytest.raises(FinalActionBlocked):
        await gate.check("Input.dispatchMouseEvent", press, page)
    run.approvals.grant(Fingerprint("r1", ORIGIN, "/cart", "button", "Place order"))
    await gate.check("Input.dispatchMouseEvent", press, page)
    with pytest.raises(FinalActionBlocked):  # used up
        await gate.check("Input.dispatchMouseEvent", press, page)


@pytest.mark.parametrize("key", [
    {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"},
    {"key": "Enter"}, {"code": "NumpadEnter"}, {"windowsVirtualKeyCode": 13}, {"text": "\r"},
    {"key": " ", "code": "Space"}, {"windowsVirtualKeyCode": 32},
])
async def test_enter_and_space_go_through_the_guard(gate, page, key):
    page.focus = {"found": True, "is_password": False, "enter_target": FINAL_HIT, "space_target": FINAL_HIT}
    for t in ("keyDown", "rawKeyDown", "char"):
        with pytest.raises(FinalActionBlocked):
            await gate.check("Input.dispatchKeyEvent", {"type": t, **key}, page)
    await gate.check("Input.dispatchKeyEvent", {"type": "keyUp", **key}, page)


async def test_other_keys_pass(gate, page):
    page.focus = {"found": True, "enter_target": FINAL_HIT, "space_target": FINAL_HIT}
    await gate.check("Input.dispatchKeyEvent", {"type": "keyDown", "key": "a", "text": "a"}, page)


async def test_insert_text_refused_in_password_and_payment_fields(gate, page):
    await gate.check("Input.insertText", {"text": "shoes"}, page)
    page.focus = {"found": True, "is_password": True}
    with pytest.raises(PasswordField):
        await gate.check("Input.insertText", {"text": "hunter2"}, page)
    page.focus = {"found": True, "is_password": False, "is_payment": True}
    with pytest.raises(PaymentField):
        await gate.check("Input.insertText", {"text": "4111111111111111"}, page)


async def test_get_document_depth(gate, page):
    await gate.check("DOM.getDocument", {}, page)
    await gate.check("DOM.getDocument", {"depth": 1}, page)
    for depth in (-1, 2, "1"):
        with pytest.raises(NotAllowed):
            await gate.check("DOM.getDocument", {"depth": depth}, page)


def test_forwards_only_listed_events(gate):
    assert gate.forwards_event("Page.javascriptDialogOpening")
    assert not gate.forwards_event("Network.requestWillBeSent")
    assert not gate.forwards_event("Runtime.consoleAPICalled")


def test_blocked_log_is_json(gate, run):
    assert json.dumps(run.blocked) == "[]"
