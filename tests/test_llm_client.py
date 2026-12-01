import pytest

from site_learner.config import Settings
from site_learner.llm.client import CostMeter, FakeClient, LLMResponse, Usage


def test_meter_cost_arithmetic(settings: Settings) -> None:
    meter = CostMeter(settings.models)
    meter.record("claude-sonnet-5-5", "propose", Usage(input_tokens=1_000_000, output_tokens=100_000, calls=1))
    meter.record("claude-haiku-5-5", "demonstrate", Usage(input_tokens=2_000_000, output_tokens=200_000, calls=3))
    meter.record("claude-haiku-5-5", "demonstrate", Usage(cache_read_tokens=1_000_000, calls=1))

    # sonnet: 1M*$2 + 0.1M*$10 = $3 ; haiku: 2M*$0.10 + 0.2M*$0.50 + 1M*$0.01 = $0.31
    assert meter.phase_cost("propose") == pytest.approx(3.0)
    assert meter.phase_cost("demonstrate") == pytest.approx(0.31)
    assert meter.total_cost() == pytest.approx(3.31)
    assert meter.total_usage().calls == 5
    assert meter.by_model()["claude-haiku-5-5"].calls == 4

    rep = meter.report()
    assert rep["total"]["usd"] == pytest.approx(3.31)
    assert set(rep["by_phase"]) == {"propose", "demonstrate"}


def test_meter_rejects_unpriced_model(settings: Settings) -> None:
    with pytest.raises(KeyError):
        CostMeter(settings.models).record("gpt-x", "propose", Usage(calls=1))


async def test_fake_client_scripted(settings: Settings) -> None:
    fake = FakeClient(settings.models, replies=["first", '```json\n{"ok": true}\n```'])
    r1 = await fake.complete(role="runner", phase="demonstrate", messages=[{"role": "user", "content": "hi"}])
    r2 = await fake.complete(role="builder", phase="generate", system="sys",
                             messages=[{"role": "user", "content": "make a skill"}])
    assert r1.text == "first" and r1.model == "claude-haiku-5-5"
    assert r2.json() == {"ok": True} and r2.model == "claude-sonnet-5-5"
    assert [c["phase"] for c in fake.calls] == ["demonstrate", "generate"]
    assert fake.meter.total_usage().calls == 2
    assert fake.meter.total_cost() > 0

    with pytest.raises(AssertionError):
        await fake.complete(role="runner", phase="x", messages=[])


async def test_fake_client_responder(settings: Settings) -> None:
    fake = FakeClient(settings.models, replies=lambda role, phase, msgs: f"{role}:{phase}")
    r = await fake.complete(role="judge", phase="verify", messages=[])
    assert r.text == "judge:verify"


def test_response_json_plain() -> None:
    r = LLMResponse(text='{"a": 1}', model="m", stop_reason="end_turn", usage=Usage())
    assert r.json() == {"a": 1}
