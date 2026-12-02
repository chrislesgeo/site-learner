import pytest

from brain.config import PolitenessRules
from brain.exec.pacing import FakeClock, PageBudgetExceeded, Pacer, TooFast


def pacer(**rules) -> tuple[Pacer, FakeClock]:
    clock = FakeClock()
    return Pacer(PolitenessRules(**rules), clock=clock, sleep=clock.sleep, margin_s=0.0), clock


async def test_waits_min_interval_between_navigations():
    p, clock = pacer(min_interval_s=2.0)
    await p.wait_slot()  # first navigation: no wait
    p.note_navigation()
    clock.now += 0.5
    await p.wait_slot()
    assert clock.sleeps == [pytest.approx(1.5)]
    p.note_navigation()
    clock.now += 5
    await p.wait_slot()
    assert clock.sleeps == [pytest.approx(1.5)]


async def test_relay_check_refuses_instead_of_waiting():
    p, clock = pacer(min_interval_s=2.0)
    p.check_navigation()
    p.note_navigation_command()
    with pytest.raises(TooFast):
        p.check_navigation()
    clock.now += 2.0
    p.check_navigation()


async def test_page_budget():
    p, _ = pacer(min_interval_s=0, max_pages_per_run=2)
    for _ in range(2):
        await p.wait_slot()
        p.note_navigation()
    with pytest.raises(PageBudgetExceeded):
        await p.wait_slot()
    with pytest.raises(PageBudgetExceeded):
        p.check_navigation()


async def test_waits_a_margin_past_the_interval():
    clock = FakeClock()
    p = Pacer(PolitenessRules(min_interval_s=2.0), clock=clock, sleep=clock.sleep)
    p.note_navigation()
    await p.wait_slot()
    assert clock.sleeps == [pytest.approx(2.1)]
    p.check_navigation()  # the relay's check passes after the wait


async def test_backoff_doubles_up_to_the_cap_then_gives_up():
    p, clock = pacer(backoff_initial_s=5, backoff_max_s=12, max_retries=3)
    assert [await p.backoff(i) for i in range(4)] == [True, True, True, False]
    assert clock.sleeps == [5, 10, 12]


def test_default_rules_are_human_pace(settings):
    rules = settings.politeness.for_site({})
    assert rules.min_interval_s >= 2.0  # CLAUDE.md hard rule 7
