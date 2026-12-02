"""Server-side final-action guard (exec/guard.py)."""

import re
from pathlib import Path

import pytest

from brain.exec.guard import FINAL_RE, Fingerprint, FinalActionStopped, ServerGuard, classify, refuses_typing

ROOT = Path(__file__).resolve().parents[2]
FP = Fingerprint("r1", "http://127.0.0.1:1", "/cart", "button", "Place order")


def el(name="", text="", **kw):
    return {"found": True, "name": name, "text": text or name, **kw}


def test_regex_is_exactly_the_spec_list():
    spec = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
    words = re.search(r"`(pay\|buy\|[^`]+)`", spec).group(1)
    assert FINAL_RE.pattern == rf"\b({words})\b"
    assert FINAL_RE.flags & re.IGNORECASE


@pytest.mark.parametrize("name", ["Place order", "Pay now", "BUY NOW", "Confirm", "Delete", "Send message",
                                  "Submit", "Book now", "Reserve a table", "Post", "Transfer", "Checkout"])
def test_final_labels(name):
    assert classify(el(name)).final


@pytest.mark.parametrize("name", ["Add to cart", "Search", "Apply", "Reject all", "Proceed to payment",
                                  "Cart (2)", "Postcode", "Bookmarks"])
def test_ordinary_labels(name):
    assert not classify(el(name)).final


def test_form_and_hazard_rules():
    assert classify(el("Go", is_submit=True, form={"has_password": True})).reasons == [
        "submits a form with a password field"]
    assert classify(el("Continue", is_submit=True, form={"has_payment": True})).final
    assert not classify(el("Continue", is_submit=False, form={"has_payment": True})).final
    assert classify(el("Complete purchase", hazard=True)).reasons == ["site final_button hazard"]
    assert not classify(None).final
    assert not classify({"found": False}).final


def test_refuses_typing_into_secrets():
    assert refuses_typing({"is_password": True}) == "password field"
    assert refuses_typing({"is_payment": True}) == "payment field"
    assert refuses_typing({"is_password": False, "is_payment": False}) is None


async def test_validate_mode_always_stops():
    g = ServerGuard("validate", approver=lambda d, fp: True)
    with pytest.raises(FinalActionStopped):
        await g.check(el("Place order"), FP)
    assert g.events[0].outcome == "stopped_at_final"
    await g.check(el("Add to cart"), FP)  # not final: passes


async def test_run_mode_needs_approval():
    with pytest.raises(FinalActionStopped):
        await ServerGuard("run").check(el("Place order"), FP)  # no approver: denied

    asked = []

    async def approve(decision, fp):
        asked.append((decision.label, fp))
        return True

    g = ServerGuard("run", approver=approve)
    await g.check(el("Place order"), FP)
    assert asked == [("Place order", FP)]
    assert g.events[0].outcome == "approved"
    with pytest.raises(FinalActionStopped):
        await ServerGuard("run", approver=lambda d, fp: False).check(el("Pay now"), FP)


async def test_also_final_marks_any_element_final():
    with pytest.raises(FinalActionStopped) as e:
        await ServerGuard("validate").check(el("Continue"), FP, also_final="final_target of a final skill")
    assert "final_target of a final skill" in e.value.decision.reasons


def test_fingerprint_from_element():
    fp = Fingerprint.for_element("r9", "http://shop.test:8080/cart?x=1", {"role": "button", "name": "Place order"})
    assert fp == Fingerprint("r9", "http://shop.test:8080", "/cart", "button", "Place order")


def test_container_small_print_is_not_a_label():
    small_print = "Log in for the best experience. By continuing, you confirm that you are above 18 years of age"
    assert not classify({"found": True, "name": "", "text": small_print, "actionable": False,
                         "text_length": len(small_print)}).final
    assert classify({"found": True, "name": "", "text": "Place order", "actionable": False, "text_length": 11}).final
    assert classify({"found": True, "name": small_print, "text": small_print, "actionable": True,
                     "text_length": len(small_print)}).final
    # hazards and form rules don't depend on it
    assert classify({"found": True, "text": small_print, "actionable": False, "text_length": 99, "hazard": True}).final
