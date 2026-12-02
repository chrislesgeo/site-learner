"""Single entry point for model calls, with a token + dollar meter.

Every call names a `role` (builder/runner/judge, resolved to a model id through
config/models.yaml) and a `phase` (build, validate, runtime, repair, mine, ...). The
meter aggregates usage per model and per phase so runs and builds can print a cost
report. `FakeClient` has the same interface and is used by the offline tests.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from brain.config import ModelsConfig, Role

# ---- usage + meter ---------------------------------------------------------


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    calls: int = 0

    def __iadd__(self, other: Usage) -> Usage:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_write_tokens += other.cache_write_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.calls += other.calls
        return self

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_write_tokens
            + self.cache_read_tokens
        )


class CostMeter:
    """Accumulates usage per (model, phase) and prices it from models.yaml."""

    def __init__(self, models: ModelsConfig) -> None:
        self._models = models
        self._by_key: dict[tuple[str, str], Usage] = defaultdict(Usage)

    def record(self, model: str, phase: str, usage: Usage) -> None:
        self._models.price_for(model)  # fail fast on unpriced models
        self._by_key[(model, phase)] += usage

    def cost(self, model: str, usage: Usage) -> float:
        p = self._models.price_for(model)
        return (
            usage.input_tokens * p.input
            + usage.output_tokens * p.output
            + usage.cache_write_tokens * p.cache_write
            + usage.cache_read_tokens * p.cache_read
        ) / 1_000_000

    def by_model(self) -> dict[str, Usage]:
        out: dict[str, Usage] = defaultdict(Usage)
        for (model, _), u in self._by_key.items():
            out[model] += u
        return dict(out)

    def by_phase(self) -> dict[str, Usage]:
        out: dict[str, Usage] = defaultdict(Usage)
        for (_, phase), u in self._by_key.items():
            out[phase] += u
        return dict(out)

    def total_usage(self) -> Usage:
        out = Usage()
        for u in self._by_key.values():
            out += u
        return out

    def total_cost(self) -> float:
        return sum(self.cost(m, u) for (m, _), u in self._by_key.items())

    def phase_cost(self, phase: str) -> float:
        return sum(self.cost(m, u) for (m, p), u in self._by_key.items() if p == phase)

    def report(self) -> dict[str, Any]:
        """JSON-friendly summary for runs/<id>/cost.json."""

        def row(u: Usage, usd: float) -> dict[str, Any]:
            return {
                "calls": u.calls,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cache_write_tokens": u.cache_write_tokens,
                "cache_read_tokens": u.cache_read_tokens,
                "usd": round(usd, 6),
            }

        models = {
            m: row(u, self.cost(m, u)) for m, u in sorted(self.by_model().items())
        }
        phases = {
            ph: row(u, self.phase_cost(ph)) for ph, u in sorted(self.by_phase().items())
        }
        return {
            "by_model": models,
            "by_phase": phases,
            "total": row(self.total_usage(), self.total_cost()),
        }


# ---- client interface ------------------------------------------------------


@dataclass
class LLMResponse:
    text: str
    model: str
    stop_reason: str | None
    usage: Usage
    content: list[Any] = field(default_factory=list)  # raw content blocks

    def json(self) -> Any:
        """Parse the text as JSON (tolerates a ```json fence)."""
        t = self.text.strip()
        if t.startswith("```"):
            t = t.split("\n", 1)[1] if "\n" in t else ""
            t = t.rsplit("```", 1)[0]
        return json.loads(t)


class RefusalError(RuntimeError):
    pass


class LLMClient(Protocol):
    meter: CostMeter

    async def complete(
        self,
        *,
        role: Role,
        phase: str,
        messages: Sequence[dict[str, Any]],
        system: str | None = None,
        max_tokens: int = 16_000,
        tools: Sequence[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...


# ---- real client -----------------------------------------------------------

_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicClient:
    """Wraps anthropic.AsyncAnthropic. Reads the key from the environment / .env."""

    def __init__(self, models: ModelsConfig, meter: CostMeter | None = None) -> None:
        import anthropic

        self._anthropic = anthropic
        self._client = anthropic.AsyncAnthropic()
        self.models = models
        self.meter = meter or CostMeter(models)

    async def complete(
        self,
        *,
        role: Role,
        phase: str,
        messages: Sequence[dict[str, Any]],
        system: str | None = None,
        max_tokens: int = 16_000,
        tools: Sequence[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        rc = self.models.roles[role]
        kwargs: dict[str, Any] = {
            "model": rc.model,
            "max_tokens": max_tokens,
            "messages": list(messages),
        }
        if system:
            kwargs["system"] = system
        if tools:
            kwargs["tools"] = list(tools)
        if rc.effort:
            kwargs["output_config"] = {"effort": rc.effort}

        if rc.fallbacks:
            resp = await self._client.beta.messages.create(
                betas=[_FALLBACK_BETA], fallbacks=rc.fallbacks, **kwargs
            )
        else:
            resp = await self._client.messages.create(**kwargs)

        u = resp.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", None) or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", None) or 0,
            calls=1,
        )
        # A fallback may have served the turn on another model: bill that one.
        self.meter.record(resp.model, phase, usage)

        if resp.stop_reason == "refusal":
            raise RefusalError(f"{rc.model} refused ({role}/{phase})")

        text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
        return LLMResponse(
            text=text,
            model=resp.model,
            stop_reason=resp.stop_reason,
            usage=usage,
            content=list(resp.content),
        )


# ---- fake client for tests -------------------------------------------------

Responder = Callable[[Role, str, Sequence[dict[str, Any]]], str]


def _approx_tokens(obj: Any) -> int:
    s = obj if isinstance(obj, str) else json.dumps(obj, default=str)
    return max(1, len(s) // 4)


class FakeClient:
    """Scripted stand-in for AnthropicClient.

    Give it a list of replies (returned in order) or a responder function
    `(role, phase, messages) -> text`. Usage is estimated at ~4 chars/token so
    the meter has realistic-looking numbers. Every call is kept in `.calls`.
    """

    def __init__(
        self,
        models: ModelsConfig,
        replies: Sequence[str] | Responder = (),
        meter: CostMeter | None = None,
    ) -> None:
        self.models = models
        self.meter = meter or CostMeter(models)
        self.calls: list[dict[str, Any]] = []
        self._responder: Responder | None = replies if callable(replies) else None
        self._queue: list[str] = [] if callable(replies) else list(replies)

    async def complete(
        self,
        *,
        role: Role,
        phase: str,
        messages: Sequence[dict[str, Any]],
        system: str | None = None,
        max_tokens: int = 16_000,
        tools: Sequence[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        model = self.models.model_for(role)
        self.calls.append(
            {"role": role, "phase": phase, "model": model, "system": system,
             "messages": list(messages), "tools": tools}
        )
        if self._responder is not None:
            text = self._responder(role, phase, messages)
        elif self._queue:
            text = self._queue.pop(0)
        else:
            raise AssertionError("FakeClient ran out of scripted replies")

        usage = Usage(
            input_tokens=_approx_tokens(system or "") + _approx_tokens(list(messages)),
            output_tokens=_approx_tokens(text),
            calls=1,
        )
        self.meter.record(model, phase, usage)
        return LLMResponse(text=text, model=model, stop_reason="end_turn", usage=usage)
