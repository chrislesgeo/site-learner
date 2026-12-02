import json

import pytest

from brain.skills.scrub import Scrubber, load_account_values, luhn_ok, mask


@pytest.mark.parametrize("text,kind", [
    ("mail me at priya.s+shop@example.co.in", "email"),
    ("call +91 98765 43210", "phone"),
    ("call 9876543210 now", "phone"),
    ("(415) 555-0100", "phone"),
    ("deliver to PIN 560001", "pin"),
    ("card 4111 1111 1111 1111", "card"),
    ("card 4111-1111-1111-1111", "card"),
    ("5500005555555559", "card"),
])
def test_finds_pii(text, kind):
    kinds = [k for k, _ in Scrubber().find_in_text(text)]
    assert kind in kinds, kinds


@pytest.mark.parametrize("text", [
    "running shoes", "/search?q={query}&sort={sort}", "[data-testid=add-to-cart]", "Price: $129.00",
    "₹420.00", "max_pages_per_run 30", "4111 1111 1111 1112",  # fails Luhn
    "version 2026-12-02", "rec_01JD8Z4QX2", "Trail Runner X",
])
def test_ignores_ordinary_text(text):
    assert Scrubber().find_in_text(text) == []


def test_account_values(tmp_path):
    acc = tmp_path / "accounts"
    acc.mkdir()
    (acc / "tester.json").write_text(json.dumps({"name": "Asha Verma", "city": "Pune", "otp_hint": "abc"}))
    (acc / "more.yaml").write_text("address:\n  line1: 12 MG Road\n")
    (acc / "notes.txt").write_text("Flat 7B Lotus Towers\n")
    values = load_account_values(acc)
    assert {"Asha Verma", "Pune", "12 MG Road", "Flat 7B Lotus Towers"} <= values
    assert "abc" not in values  # too short to match safely
    s = Scrubber(values)
    found = s.scan({"steps": [{"value": "search for asha verma"}], "note": "ok"})
    assert [(f.path, f.kind) for f in found] == [("steps[0].value", "account")]
    assert "Asha" not in str(found[0])  # findings are masked


def test_scrub_replaces_and_scan_masks():
    s = Scrubber(["Asha Verma"])
    doc = {"a": "Asha Verma, 9876543210", "b": ["x@y.test"], "n": 3}
    assert s.scrub(doc) == {"a": "[redacted:account], [redacted:phone]", "b": ["[redacted:email]"], "n": 3}
    assert all("9876543210" not in str(f) for f in s.scan(doc))


def test_helpers():
    assert luhn_ok("4111111111111111") and not luhn_ok("4111111111111112")
    assert mask("9876543210") == "98******10"
    assert load_account_values(__import__("pathlib").Path("/no/such/dir")) == set()
