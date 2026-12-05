"""S3 — the OpenRouter key a reply is sent with is in no reply trace (AC8)."""

import json
from dataclasses import asdict

from sillytherin_observability.reply_trace import TraceClock
from sillytherin_observability.turn_runner import ObservedTurnRunner
from tests.conftest import FAKE_OPENROUTER_KEY
from tests.fakes.scripted_chat_model import ScriptedChatModel
from tests.observability.test_reply_tracing import TimingHarness

# Baseline: tracing on, a key saved, one full reply


def test_s3_key_is_in_no_reply_trace(
    run_one_turn, turn_runner, scripted: ScriptedChatModel
) -> None:
    # Changed: nothing (✅ baseline)
    # Then: the trace handed to the exporter does not contain the key
    timing = TimingHarness()
    runner = ObservedTurnRunner(
        turn_runner, timing, TraceClock(lambda: 1000, timing.monotonic_ns)
    )

    assert run_one_turn(run_reply=runner).answer.final == "ok"

    (trace,) = timing.traces
    exported = json.dumps(asdict(trace), default=str)
    assert trace.children
    assert FAKE_OPENROUTER_KEY not in exported
