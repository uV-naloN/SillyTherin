"""Reply timing and outcome contracts for the optional app layer."""

import asyncio
import inspect
import json
from dataclasses import dataclass, field, replace
from uuid import UUID, uuid4

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, LLMResult

from sillytherin_agent.agent import stream
from sillytherin_agent.agent.ports import ChatState
from sillytherin_agent.agent.tool_kit import RUN_OR_SKIP
from sillytherin_agent.api.browser_views import OpenPrompts, WebSocketPromptAdapter
from sillytherin_agent.api.frames import AskOpened, ServerEvent
from sillytherin_agent.features.chat.schemas import UserMessage
from sillytherin_agent.features.chat.service import turn
from sillytherin_agent.features.chat.service.session_init import HISTORY_KEY, PICKS_KEY
from sillytherin_agent.features.chat.service.turn import TurnHooks, TurnViews
from sillytherin_agent.features.web.tools import web_search
from sillytherin_observability.agent_observer import NativeStageObserver
from sillytherin_observability.answer_capture import AnswerCapture
from sillytherin_observability.dtos.reply_trace import (
    ModelExchange,
    ModelOutputState,
    RecordingLoss,
    ReplyContent,
    ReplySpan,
    ReplyState,
    ReplyTrace,
    SpanKind,
    SpanOutcome,
)
from sillytherin_observability.model_capture import (
    MAX_MODEL_CAPTURE_BYTES,
    encode_model_input,
)
from sillytherin_observability.reply_trace import (
    MAX_CHILD_SPANS,
    ApprovalWait,
    ReplyRecorder,
    TraceClock,
)
from sillytherin_observability.tool_wait import observe_answer_wait
from sillytherin_observability.turn_runner import HookedTurnRunner, ObservedTurnRunner
from tests.fakes.agent import ready_chat
from tests.fakes.chat import FakeAnswerView, FakeAsker, FakeProgressView, in_chat
from tests.fakes.scripted_chat_model import (
    HANG,
    ScriptedChatModel,
    text_chunk,
    tool_call_chunk,
)
from tests.features.chat.test_turn_engine import long_chat


@dataclass
class TimingHarness:
    traces: list[ReplyTrace] = field(default_factory=list)
    losses: list[RecordingLoss] = field(default_factory=list)
    tick: int = 0

    def monotonic_ns(self) -> int:
        self.tick += 1
        return self.tick

    def offer(self, trace: ReplyTrace) -> None:
        self.traces.append(trace)

    def runner(
        self, turn_runner: HookedTurnRunner, *, manual: bool = False
    ) -> ObservedTurnRunner:
        clock = TraceClock(
            lambda: 1000, (lambda: self.tick) if manual else self.monotonic_ns
        )
        return ObservedTurnRunner(turn_runner, self, clock, on_loss=self.losses.append)

    def recorder(self) -> ReplyRecorder:
        recorder = ReplyRecorder(TraceClock(lambda: 1000, lambda: self.tick))
        recorder.start_reply()
        return recorder


def duration(span: ReplySpan) -> int:
    return span.end_time_unix_nano - span.start_time_unix_nano


def test_reply_trace_groups_model_and_tool_durations(
    run_one_turn,
    turn_runner,
    scripted: ScriptedChatModel,
    searches: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-only")
    timing = TimingHarness()
    runner = ObservedTurnRunner(
        turn_runner, timing, TraceClock(lambda: 1000, timing.monotonic_ns)
    )
    scripted.scripts = [
        [
            tool_call_chunk("web_search", {"query": "one"}, call_id="first"),
            tool_call_chunk("web_search", {"query": "two"}, call_id="second", index=1),
        ],
        [text_chunk("done")],
    ]
    assert run_one_turn(run_reply=runner).answer.final == "done"
    assert len(searches) == 2
    assert scripted.tracing_seen == [False, False]
    (trace,) = timing.traces
    assert trace.root.start_time_unix_nano == 1000
    assert (
        sorted(span.kind for span in trace.children)
        == [SpanKind.MODEL] * 2 + [SpanKind.TOOL] * 2
    )
    assert all(
        1000
        < span.start_time_unix_nano
        < span.end_time_unix_nano
        < trace.root.end_time_unix_nano
        for span in trace.children
    )


def test_reply_without_tools_keeps_its_model_span(
    run_one_turn, turn_runner, scripted: ScriptedChatModel
) -> None:
    timing = TimingHarness()
    assert run_one_turn(run_reply=timing.runner(turn_runner)).answer.final == "ok"
    assert [span.kind for span in timing.traces[0].children] == [SpanKind.MODEL]


def test_reply_timing_survives_wall_clock_change() -> None:
    clock = {"epoch": 1000, "tick": 10}
    recorder = ReplyRecorder(TraceClock(lambda: clock["epoch"], lambda: clock["tick"]))
    recorder.start_reply()
    clock.update(epoch=300, tick=25)
    trace = recorder.finish_reply(SpanOutcome.SUCCEEDED)
    assert trace is not None and trace.root.end_time_unix_nano == 1015


def test_concurrent_chats_keep_separate_reply_traces() -> None:
    timing = TimingHarness()

    async def exercise() -> None:
        arrivals: asyncio.Queue[None] = asyncio.Queue()
        release = asyncio.Event()

        async def model_turn(
            chat: ChatState, message: UserMessage, views: TurnViews, *, hooks: TurnHooks
        ) -> None:
            (callback,) = hooks.callbacks
            assert isinstance(callback, NativeStageObserver)
            run_id = uuid4()
            await callback.on_chat_model_start({}, [], run_id=run_id)
            arrivals.put_nowait(None)
            await release.wait()
            await callback.on_llm_end(None, run_id=run_id)
            hooks.on_completion(turn.TurnOutcome.SUCCEEDED)

        runner = ObservedTurnRunner(
            model_turn, timing, TraceClock(lambda: 1000, timing.monotonic_ns)
        )
        views = TurnViews(FakeAnswerView(), FakeProgressView(), FakeAsker(None), None)
        tasks = [
            asyncio.create_task(runner(ready_chat(), UserMessage(text, "", ""), views))
            for text in ("private-a", "private-b")
        ]
        for _ in tasks:
            await asyncio.wait_for(arrivals.get(), timeout=2)
        release.set()
        await asyncio.gather(*tasks)

    asyncio.run(exercise())
    assert len(timing.traces) == 2
    assert all(len(trace.children) == 1 for trace in timing.traces)
    assert "private-" not in repr(timing.traces)


class ApprovingSender:
    def __init__(self, timing: TimingHarness, prompts: OpenPrompts) -> None:
        self.timing = timing
        self.prompts = prompts

    async def send(self, event: ServerEvent) -> None:
        if isinstance(event, AskOpened):
            asyncio.get_running_loop().call_soon(self.approve, event.ask_id)

    def approve(self, ask_id: str) -> None:
        self.timing.tick += 10
        assert self.prompts.answer(ask_id, "run") == "accepted"


def test_approval_wait_counts_toward_reply_but_not_tool_duration(
    run_one_turn,
    turn_runner,
    scripted: ScriptedChatModel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timing, prompts = TimingHarness(), OpenPrompts()
    asker = WebSocketPromptAdapter(
        ApprovingSender(timing, prompts), prompts, answer_wait=observe_answer_wait
    )

    async def tool(query: str, runtime: object) -> tuple[str, str]:
        timing.tick += 1
        assert await asker.ask_choice("private", RUN_OR_SKIP, 1) == "run"
        timing.tick += 1
        return query, "done"

    monkeypatch.setattr(web_search.web_search, "coroutine", tool)
    scripted.scripts = [
        [tool_call_chunk("web_search", {"query": "query"})],
        [text_chunk("done")],
    ]
    assert (
        run_one_turn(run_reply=timing.runner(turn_runner, manual=True)).answer.final
        == "done"
    )
    (trace,) = timing.traces
    (tool_span,) = (span for span in trace.children if span.kind is SpanKind.TOOL)
    assert duration(trace.root) == 12
    assert duration(tool_span) == 2


def test_parallel_tool_approval_wait_only_affects_its_own_duration() -> None:
    timing = TimingHarness()
    recorder = timing.recorder()
    waiting, parallel = uuid4(), uuid4()
    approval = ApprovalWait(recorder)
    recorder.start_stage(
        waiting, SpanKind.TOOL, "tool.notebook_run", approval_wait=approval
    )
    with approval.observe():
        recorder.start_stage(parallel, SpanKind.TOOL, "tool.web_search")
        timing.tick = 10
        recorder.finish_stage(parallel, SpanOutcome.SUCCEEDED)
    timing.tick = 12
    recorder.finish_stage(waiting, SpanOutcome.SUCCEEDED)
    trace = recorder.finish_reply(SpanOutcome.SUCCEEDED)
    assert trace is not None
    assert {span.name: duration(span) for span in trace.children} == {
        "tool.web_search": 10,
        "tool.notebook_run": 2,
    }


def test_multiple_approval_waits_are_excluded_from_one_tool_duration() -> None:
    timing = TimingHarness()
    recorder = timing.recorder()
    run_id, approval = uuid4(), ApprovalWait(recorder)
    recorder.start_stage(
        run_id, SpanKind.TOOL, "tool.dataset_download", approval_wait=approval
    )
    for _ in range(2):
        timing.tick += 2
        with approval.observe():
            timing.tick += 10
    recorder.finish_stage(run_id, SpanOutcome.SUCCEEDED)
    trace = recorder.finish_reply(SpanOutcome.SUCCEEDED)
    assert trace is not None and duration(trace.root) == 24
    assert [duration(span) for span in trace.children] == [4]


def test_unavailable_tool_does_not_create_execution_span(
    run_one_turn, turn_runner, scripted: ScriptedChatModel
) -> None:
    timing = TimingHarness()
    scripted.scripts = [[tool_call_chunk("unknown_tool", {})], [text_chunk("done")]]
    assert run_one_turn(run_reply=timing.runner(turn_runner)).answer.final == "done"
    assert len(timing.traces[0].children) == 2
    assert all(span.kind is SpanKind.MODEL for span in timing.traces[0].children)


def test_reply_over_stage_limit_drops_trace_without_changing_reply(
    run_one_turn,
) -> None:
    timing = TimingHarness()

    async def many_stages(
        chat: ChatState, message: UserMessage, views: TurnViews, *, hooks: TurnHooks
    ) -> None:
        (callback,) = hooks.callbacks
        assert isinstance(callback, NativeStageObserver)
        for _ in range(MAX_CHILD_SPANS + 1):
            run_id = uuid4()
            await callback.on_chat_model_start({}, [], run_id=run_id)
            await callback.on_llm_end(None, run_id=run_id)
        await views.answer.finish("still done")
        hooks.on_completion(turn.TurnOutcome.SUCCEEDED)

    runner = ObservedTurnRunner(
        many_stages,
        timing,
        TraceClock(lambda: 1000, timing.monotonic_ns),
        on_loss=timing.losses.append,
    )
    assert run_one_turn(run_reply=runner).answer.final == "still done"
    assert not timing.traces and timing.losses == [RecordingLoss.STAGE_LIMIT]


def test_trace_observer_failure_does_not_interrupt_the_reply(
    run_one_turn,
    turn_runner,
    scripted: ScriptedChatModel,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    timing = TimingHarness()

    def fail_timing(*args: object, **kwargs: object) -> None:
        raise RuntimeError("private-timing-error")

    monkeypatch.setattr(ReplyRecorder, "start_stage", fail_timing)
    assert run_one_turn(run_reply=timing.runner(turn_runner)).answer.final == "ok"
    assert not timing.traces and timing.losses == [RecordingLoss.OBSERVER_FAILED]
    assert "private-timing-error" not in caplog.text


def test_completed_reply_records_success(
    run_one_turn, turn_runner, scripted: ScriptedChatModel
) -> None:
    timing = TimingHarness()
    assert run_one_turn(run_reply=timing.runner(turn_runner)).answer.final == "ok"
    assert timing.traces[0].root.outcome is SpanOutcome.SUCCEEDED


def test_model_failure_preserves_chat_error_and_marks_trace_failed(
    run_one_turn, turn_runner, scripted: ScriptedChatModel
) -> None:
    timing = TimingHarness()
    scripted.scripts = [
        [None]
    ]  # The invalid chunk fails inside the scripted model's stream.
    result = run_one_turn(run_reply=timing.runner(turn_runner))
    assert result.answer.final.startswith("Error:")
    assert [message["role"] for message in result.chat.get(HISTORY_KEY)] == [
        "system",
        "user",
        "assistant",
    ]
    (trace,) = timing.traces
    assert trace.root.outcome is trace.children[0].outcome is SpanOutcome.FAILED
    assert "NoneType" not in repr(trace)


def test_setup_failure_preserves_exception_and_marks_trace_failed(
    run_one_turn,
    turn_runner,
    catalog: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timing, chat = TimingHarness(), ready_chat()

    async def fail_setup(*args: object) -> None:
        raise RuntimeError("setup marker")

    monkeypatch.setattr(turn, "model_request", fail_setup)
    with pytest.raises(RuntimeError, match="setup marker"):
        run_one_turn(chat, run_reply=timing.runner(turn_runner))
    assert [message["role"] for message in chat.get(HISTORY_KEY)] == ["system", "user"]
    assert not timing.traces[0].children
    assert timing.traces[0].root.outcome is SpanOutcome.FAILED


def test_answer_publish_failure_marks_trace_failed(
    run_one_turn,
    turn_runner,
    scripted: ScriptedChatModel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timing, chat = TimingHarness(), ready_chat()

    async def fail_finish(*args: object) -> None:
        raise RuntimeError("view marker")

    monkeypatch.setattr(FakeAnswerView, "finish", fail_finish)
    with pytest.raises(RuntimeError, match="view marker"):
        run_one_turn(chat, run_reply=timing.runner(turn_runner))
    assert chat.get(HISTORY_KEY)[-1]["role"] == "user"
    assert timing.traces[0].root.outcome is SpanOutcome.FAILED


def test_stop_preserves_partial_reply_and_closes_pending_spans(
    turn_runner, scripted: ScriptedChatModel
) -> None:
    timing = TimingHarness()
    scripted.scripts = [[text_chunk("partial"), HANG]]

    async def stop() -> FakeAnswerView:
        started = asyncio.Event()

        class SignallingAnswer(FakeAnswerView):
            async def stream(self, text: str) -> None:
                await super().stream(text)
                started.set()

        chat, answer = ready_chat(), SignallingAnswer()
        picks = chat.get(PICKS_KEY)
        views = TurnViews(answer, FakeProgressView(), FakeAsker(None), None)
        with in_chat(chat):
            task = asyncio.create_task(
                timing.runner(turn_runner)(
                    chat, UserMessage("hi", picks.model, picks.effort), views
                )
            )
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            await asyncio.wait_for(task, timeout=2)
        return answer

    assert asyncio.run(stop()).final == "partial"
    (trace,) = timing.traces
    (child,) = trace.children
    assert child.outcome is trace.root.outcome is SpanOutcome.CANCELLED


def test_recovered_tool_failure_does_not_fail_reply_trace(
    run_one_turn,
    turn_runner,
    scripted: ScriptedChatModel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timing = TimingHarness()

    async def fail_tool(query: str, runtime: object) -> tuple[str, str]:
        raise RuntimeError("tool secret")

    monkeypatch.setattr(web_search.web_search, "coroutine", fail_tool)
    scripted.scripts = [
        [tool_call_chunk("web_search", {"query": "query"})],
        [text_chunk("recovered")],
    ]
    assert (
        run_one_turn(run_reply=timing.runner(turn_runner)).answer.final == "recovered"
    )
    (trace,) = timing.traces
    assert trace.root.outcome is SpanOutcome.SUCCEEDED
    assert [span.outcome for span in trace.children if span.kind is SpanKind.TOOL] == [
        SpanOutcome.FAILED
    ]


def test_missing_terminal_callback_closes_child_as_interrupted() -> None:
    timing = TimingHarness()
    recorder = timing.recorder()
    run_id = uuid4()
    recorder.start_stage(run_id, SpanKind.MODEL, "model.call")
    timing.tick = 8
    trace = recorder.finish_reply(SpanOutcome.SUCCEEDED)
    recorder.finish_stage(run_id, SpanOutcome.SUCCEEDED)
    assert trace is not None and trace.root.outcome is SpanOutcome.SUCCEEDED
    assert trace.children[0].outcome is SpanOutcome.INTERRUPTED
    assert recorder.finish_reply(SpanOutcome.SUCCEEDED) is None


def test_stop_during_approval_excludes_partial_wait_from_tool() -> None:
    timing = TimingHarness()
    recorder = timing.recorder()
    run_id, approval = uuid4(), ApprovalWait(recorder)
    recorder.start_stage(
        run_id, SpanKind.TOOL, "tool.notebook_run", approval_wait=approval
    )
    timing.tick = 2
    with pytest.raises(asyncio.CancelledError), approval.observe():
        timing.tick = 12
        raise asyncio.CancelledError
    trace = recorder.finish_reply(SpanOutcome.CANCELLED)
    assert trace is not None and duration(trace.root) == 12
    assert duration(trace.children[0]) == 2
    assert trace.children[0].outcome is SpanOutcome.CANCELLED


def test_core_turn_and_stream_have_no_observability_dependency(
    run_one_turn, scripted: ScriptedChatModel
) -> None:
    for module in (turn, stream):
        assert "sillytherin_observability" not in inspect.getsource(module)
    assert run_one_turn().answer.final == "ok"


def test_core_turn_does_not_enable_export_from_environment(
    run_one_turn,
    scripted: ScriptedChatModel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in {
        "SILLYTHERIN_LANGFUSE_ENABLED": "true",
        "SILLYTHERIN_LANGFUSE_REGION": "eu",
        "LANGFUSE_PUBLIC_KEY": "public-test",
        "LANGFUSE_SECRET_KEY": "secret-test",
    }.items():
        monkeypatch.setenv(name, value)

    def forbid_observer(*args: object, **kwargs: object) -> None:
        pytest.fail("A direct core turn must not construct an observer")

    monkeypatch.setattr(NativeStageObserver, "__init__", forbid_observer)
    assert run_one_turn().answer.final == "ok"


class ReceiptAnswer:
    def __init__(self, receipts: tuple[bool, ...] = ()) -> None:
        self.receipts = iter(receipts)
        self.delivered: list[str] = []

    async def stream(self, text: str) -> bool:
        accepted = next(self.receipts, True)
        if accepted:
            self.delivered.append(text)
        return accepted

    async def finish(self, text: str) -> bool:
        return await self.stream(text)


def capture_reply(
    chunks: tuple[str, ...] = ("prefix",),
    final: str = "final",
    outcome: SpanOutcome = SpanOutcome.SUCCEEDED,
    message: str = "question",
    receipts: tuple[bool, ...] = (),
) -> tuple[ReplyContent | None, list[RecordingLoss], ReceiptAnswer]:
    answer = ReceiptAnswer(receipts)
    losses: list[RecordingLoss] = []
    capture = AnswerCapture(answer, losses.append)

    async def deliver() -> None:
        for chunk in chunks:
            await capture.stream(chunk)
        await capture.finish(final)

    asyncio.run(deliver())
    return capture.seal(message, outcome), losses, answer


def test_restart_trace_uses_delivered_restart_reply() -> None:
    from sillytherin_agent.features.notebook.tools.write_rules import RESTART_REPLY

    content, losses, _ = capture_reply(final=RESTART_REPLY)
    assert content.reply == RESTART_REPLY and not losses


def test_empty_model_trace_matches_displayed_fallback() -> None:
    from sillytherin_agent.features.chat.service.turn import EMPTY_ANSWER

    content, _, _ = capture_reply(chunks=(), final=EMPTY_ANSWER)
    assert content.reply == EMPTY_ANSWER and content.reply_state is ReplyState.COMPLETE


def test_setup_failure_exports_input_without_output() -> None:
    content, _, _ = capture_reply(chunks=(), outcome=SpanOutcome.FAILED)
    assert content.message == "question" and content.reply is None
    assert content.reply_state is ReplyState.MISSING


def test_interrupted_delta_is_not_part_of_partial_output() -> None:
    capture = AnswerCapture(
        ReceiptAnswer((True, False, True)), lambda loss: pytest.fail(str(loss))
    )

    async def deliver() -> None:
        await capture.stream("one")
        await capture.stream("dropped")
        await capture.stream("later")

    asyncio.run(deliver())
    assert capture.seal("input", SpanOutcome.CANCELLED).reply == "one"


def test_failed_final_publication_keeps_only_delivered_prefix() -> None:
    class BrokenAnswer(ReceiptAnswer):
        async def finish(self, text: str) -> bool:
            raise RuntimeError("send failed")

    capture = AnswerCapture(BrokenAnswer(), lambda loss: pytest.fail(str(loss)))

    async def deliver() -> None:
        await capture.stream("prefix")
        with pytest.raises(RuntimeError, match="send failed"):
            await capture.finish("unsent")

    asyncio.run(deliver())
    assert capture.seal("input", SpanOutcome.FAILED).reply == "prefix"


def test_answer_capture_failure_does_not_change_delivery() -> None:
    content, losses, answer = capture_reply(chunks=("\ud800",))
    assert content is None and losses == [RecordingLoss.OBSERVER_FAILED]
    assert answer.delivered == ["\ud800", "final"]


def test_model_children_pair_round_messages_and_responses(
    run_one_turn,
    turn_runner,
    scripted: ScriptedChatModel,
    searches: list[dict],
) -> None:
    timing = TimingHarness()
    scripted.scripts = [
        [tool_call_chunk("web_search", {"query": "Find the source"})],
        [text_chunk("The source says hello.")],
    ]

    reply = run_one_turn(text="hello", run_reply=timing.runner(turn_runner))

    assert reply.answer.final == "The source says hello."
    assert searches == [{"query": "Find the source"}]
    (trace,) = timing.traces
    model_spans = [span for span in trace.children if span.kind is SpanKind.MODEL]
    assert len(model_spans) == 2
    first_exchange, second_exchange = [span.model_exchange for span in model_spans]
    assert first_exchange is not None and second_exchange is not None
    first_input = json.loads(first_exchange.input_json)
    second_input = json.loads(second_exchange.input_json)
    assert first_input[-1] == {"role": "user", "content": "hello"}
    assert second_input[-1]["role"] == "tool"
    assert (
        json.loads(first_exchange.output_json or "{}")["messages"][0]["tool_calls"][0][
            "name"
        ]
        == "web_search"
    )
    assert (
        json.loads(second_exchange.output_json or "{}")["messages"][0]["content"]
        == "The source says hello."
    )


def new_observer() -> tuple[NativeStageObserver, ReplyRecorder]:
    recorder = TimingHarness().recorder()
    return NativeStageObserver(recorder), recorder


def llm_result(*messages: BaseMessage) -> LLMResult:
    return LLMResult(
        generations=[[ChatGeneration(message=message) for message in messages]]
    )


def stream_chunk(message: AIMessageChunk) -> ChatGenerationChunk:
    return ChatGenerationChunk(message=message)


def only_exchange(trace: ReplyTrace | None) -> ModelExchange:
    assert trace is not None
    (child,) = trace.children
    assert child.model_exchange is not None
    return child.model_exchange


def output_of(exchange: ModelExchange) -> dict:
    assert exchange.output_json is not None
    return json.loads(exchange.output_json)


def observe_model_run(
    observer: NativeStageObserver,
    run_id: UUID,
    prompt: str,
    *,
    tokens: tuple[AIMessageChunk, ...] = (),
    end: LLMResult | None = None,
    error: BaseException | None = None,
    error_response: LLMResult | None = None,
) -> None:
    async def callbacks() -> None:
        await observer.on_chat_model_start(
            {}, [[HumanMessage(content=prompt)]], run_id=run_id
        )
        for token in tokens:
            await observer.on_llm_new_token(
                "", chunk=stream_chunk(token), run_id=run_id
            )
        if end is not None:
            await observer.on_llm_end(end, run_id=run_id)
        if error is not None:
            await observer.on_llm_error(error, run_id=run_id, response=error_response)

    asyncio.run(callbacks())


def run_observed_turn(
    run_one_turn, turn_body
) -> tuple[list[ReplyTrace], list[RecordingLoss], str | None]:
    timing = TimingHarness()
    runner = ObservedTurnRunner(
        turn_body,
        timing,
        TraceClock(lambda: 1000, timing.monotonic_ns),
        on_loss=timing.losses.append,
    )
    reply = run_one_turn(run_reply=runner)
    return timing.traces, timing.losses, reply.answer.final


def bytes_in(text: str) -> int:
    return len(text.encode("utf-8"))


def prompt_filling_the_capture_limit(extra_bytes: int = 0) -> str:
    overhead = bytes_in(encode_model_input([HumanMessage(content="")]))
    room = MAX_MODEL_CAPTURE_BYTES - overhead + extra_bytes
    return "é" * (room // 2) + "a" * (room % 2)


def test_model_exchange_preserves_structured_content_and_returned_reasoning() -> None:
    observer, recorder = new_observer()
    prompt_blocks = [
        {"type": "text", "text": "look"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
    ]
    answer_blocks = [
        {"type": "text", "text": "first"},
        {"type": "text", "text": "second"},
    ]
    reasoning = [{"type": "reasoning.text", "text": "step"}]
    reply = AIMessage(
        content=answer_blocks,
        additional_kwargs={
            "reasoning_content": "because",
            "reasoning_details": reasoning,
        },
    )
    run_id = uuid4()

    async def callbacks() -> None:
        await observer.on_chat_model_start(
            {}, [[HumanMessage(content=prompt_blocks)]], run_id=run_id
        )
        await observer.on_llm_end(llm_result(reply), run_id=run_id)

    asyncio.run(callbacks())
    exchange = only_exchange(recorder.finish_reply(SpanOutcome.SUCCEEDED))
    assert json.loads(exchange.input_json) == [
        {"role": "user", "content": prompt_blocks}
    ]
    (message,) = output_of(exchange)["messages"]
    assert message["content"] == answer_blocks
    assert (
        message["reasoning_content"] == "because"
        and message["reasoning_details"] == reasoning
    )
    assert exchange.output_state is ModelOutputState.COMPLETE


def test_model_exchange_preserves_empty_completed_message() -> None:
    observer, recorder = new_observer()
    observe_model_run(
        observer, uuid4(), "prompt", end=llm_result(AIMessage(content=""))
    )
    exchange = only_exchange(recorder.finish_reply(SpanOutcome.SUCCEEDED))
    assert output_of(exchange) == {"messages": [{"role": "assistant", "content": ""}]}
    assert exchange.output_state is ModelOutputState.COMPLETE


def test_overlapping_model_runs_keep_each_runs_content() -> None:
    first_observer, first_recorder = new_observer()
    second_observer, second_recorder = new_observer()
    shared_run, other_run = uuid4(), uuid4()

    async def callbacks() -> None:
        await first_observer.on_chat_model_start(
            {}, [[HumanMessage(content="turn one, call a")]], run_id=shared_run
        )
        await first_observer.on_chat_model_start(
            {}, [[HumanMessage(content="turn one, call b")]], run_id=other_run
        )
        await second_observer.on_chat_model_start(
            {}, [[HumanMessage(content="turn two")]], run_id=shared_run
        )
        await first_observer.on_llm_end(
            llm_result(AIMessage(content="answer b")), run_id=other_run
        )
        await second_observer.on_llm_end(
            llm_result(AIMessage(content="answer two")), run_id=shared_run
        )
        await first_observer.on_llm_end(
            llm_result(AIMessage(content="answer a")), run_id=shared_run
        )

    asyncio.run(callbacks())
    first_trace = first_recorder.finish_reply(SpanOutcome.SUCCEEDED)
    second_exchange = only_exchange(second_recorder.finish_reply(SpanOutcome.SUCCEEDED))
    assert first_trace is not None
    pairs = sorted(
        (
            json.loads(span.model_exchange.input_json)[0]["content"],
            output_of(span.model_exchange)["messages"][0]["content"],
        )
        for span in first_trace.children
    )
    assert pairs == [("turn one, call a", "answer a"), ("turn one, call b", "answer b")]
    assert json.loads(second_exchange.input_json)[0]["content"] == "turn two"
    assert output_of(second_exchange)["messages"][0]["content"] == "answer two"


def test_model_exchange_preserves_raw_tool_fragments_after_argument_recovery() -> None:
    observer, recorder = new_observer()
    fragments = (
        AIMessageChunk(
            content="",
            tool_call_chunks=[
                {"name": "web_search", "args": '{"quer', "id": "call-1", "index": 0}
            ],
        ),
        AIMessageChunk(
            content="",
            tool_call_chunks=[{"name": None, "args": 'y": ', "id": None, "index": 0}],
        ),
    )
    recovered = AIMessage(
        content="",
        tool_calls=[{"id": "call-1", "name": "web_search", "args": {"query": ""}}],
    )
    observe_model_run(
        observer, uuid4(), "prompt", tokens=fragments, end=llm_result(recovered)
    )
    exchange = only_exchange(recorder.finish_reply(SpanOutcome.SUCCEEDED))
    output = output_of(exchange)
    assert [fragment["args"] for fragment in output["tool_call_fragments"]] == [
        '{"quer',
        'y": ',
    ]
    assert output["messages"][0]["tool_calls"][0]["args"] == {"query": ""}


def test_model_callbacks_for_unknown_run_are_ignored() -> None:
    observer, recorder = new_observer()
    known_run, unknown_run = uuid4(), uuid4()

    async def callbacks() -> None:
        await observer.on_chat_model_start(
            {}, [[HumanMessage(content="prompt")]], run_id=known_run
        )
        await observer.on_llm_new_token(
            "", chunk=stream_chunk(AIMessageChunk(content="stray")), run_id=unknown_run
        )
        await observer.on_llm_end(
            llm_result(AIMessage(content="stray")), run_id=unknown_run
        )
        await observer.on_llm_error(RuntimeError("stray"), run_id=unknown_run)
        await observer.on_llm_end(
            llm_result(AIMessage(content="real")), run_id=known_run
        )

    asyncio.run(callbacks())
    trace = recorder.finish_reply(SpanOutcome.SUCCEEDED)
    assert trace is not None and recorder.loss is None
    assert output_of(only_exchange(trace))["messages"][0]["content"] == "real"


def test_duplicate_and_late_model_callbacks_preserve_sealed_content() -> None:
    observer, recorder = new_observer()
    run_id = uuid4()

    async def callbacks() -> ReplyTrace | None:
        await observer.on_chat_model_start(
            {}, [[HumanMessage(content="first prompt")]], run_id=run_id
        )
        await observer.on_chat_model_start(
            {}, [[HumanMessage(content="second prompt")]], run_id=run_id
        )
        await observer.on_llm_end(
            llm_result(AIMessage(content="first answer")), run_id=run_id
        )
        await observer.on_llm_end(
            llm_result(AIMessage(content="second answer")), run_id=run_id
        )
        sealed = recorder.finish_reply(SpanOutcome.SUCCEEDED)
        await observer.on_llm_new_token(
            "", chunk=stream_chunk(AIMessageChunk(content="late")), run_id=run_id
        )
        await observer.on_llm_end(
            llm_result(AIMessage(content="late answer")), run_id=run_id
        )
        return sealed

    sealed = asyncio.run(callbacks())
    exchange = only_exchange(sealed)
    assert json.loads(exchange.input_json)[0]["content"] == "first prompt"
    assert output_of(exchange)["messages"][0]["content"] == "first answer"
    assert recorder.finish_reply(SpanOutcome.SUCCEEDED) is None
    assert len(sealed.children) == 1


def test_provider_failure_exports_only_received_model_fragments(run_one_turn) -> None:
    timing = TimingHarness()

    async def interrupted_turn(
        chat: ChatState,
        message: UserMessage,
        views: TurnViews,
        *,
        hooks: TurnHooks,
    ) -> None:
        (observer,) = hooks.callbacks
        run_id = uuid4()
        await observer.on_chat_model_start(
            {}, [[HumanMessage(content="prompt")]], run_id=run_id
        )
        chunks = (
            AIMessageChunk(
                content="", additional_kwargs={"reasoning_content": "a thought"}
            ),
            text_chunk("partial"),
            tool_call_chunk("web_search", "{"),
        )
        for chunk in chunks:
            await observer.on_llm_new_token(
                "", chunk=ChatGenerationChunk(message=chunk), run_id=run_id
            )
        await observer.on_llm_error(RuntimeError("private exception"), run_id=run_id)
        await views.answer.finish("The request failed")
        hooks.on_completion(turn.TurnOutcome.FAILED)

    runner = ObservedTurnRunner(
        interrupted_turn, timing, TraceClock(lambda: 1000, timing.monotonic_ns)
    )
    assert run_one_turn(run_reply=runner).answer.final == "The request failed"
    (trace,) = timing.traces
    (child,) = trace.children
    assert child.outcome is SpanOutcome.FAILED
    exchange = child.model_exchange
    assert exchange is not None
    assert json.loads(exchange.input_json) == [{"role": "user", "content": "prompt"}]
    assert exchange.output_json is not None
    reasoning, text, tool = json.loads(exchange.output_json)["chunks"]
    assert reasoning["reasoning_content"] == "a thought"
    assert text["content"] == "partial"
    assert tool["tool_call_fragments"][0]["args"] == "{"
    assert "private exception" not in exchange.output_json


def test_stopping_model_stream_keeps_cancelled_partial_exchange() -> None:
    observer, recorder = new_observer()
    observe_model_run(
        observer,
        uuid4(),
        "prompt",
        tokens=(AIMessageChunk(content="par"),),
        error=asyncio.CancelledError(),
    )
    trace = recorder.finish_reply(SpanOutcome.CANCELLED)
    assert trace is not None and trace.children[0].outcome is SpanOutcome.CANCELLED
    exchange = only_exchange(trace)
    assert exchange.output_state is ModelOutputState.PARTIAL
    assert output_of(exchange)["chunks"][0]["content"] == "par"


def test_unfinished_model_callback_is_interrupted_at_turn_seal() -> None:
    observer, recorder = new_observer()
    observe_model_run(
        observer,
        uuid4(),
        "prompt",
        tokens=(AIMessageChunk(content="half "), AIMessageChunk(content="done")),
    )
    trace = recorder.finish_reply(SpanOutcome.SUCCEEDED)
    assert trace is not None and trace.children[0].outcome is SpanOutcome.INTERRUPTED
    exchange = only_exchange(trace)
    assert exchange.output_state is ModelOutputState.PARTIAL
    assert [chunk["content"] for chunk in output_of(exchange)["chunks"]] == [
        "half ",
        "done",
    ]


def test_error_response_content_is_used_when_no_stream_chunks_arrived() -> None:
    observer, recorder = new_observer()
    observe_model_run(
        observer,
        uuid4(),
        "prompt",
        error=RuntimeError("private exception"),
        error_response=llm_result(AIMessage(content="body from the error")),
    )
    exchange = only_exchange(recorder.finish_reply(SpanOutcome.SUCCEEDED))
    assert exchange.output_state is ModelOutputState.PARTIAL
    assert output_of(exchange) == {
        "chunks": [{"role": "assistant", "content": "body from the error"}]
    }


def test_failure_before_output_omits_model_output() -> None:
    observer, recorder = new_observer()
    observe_model_run(observer, uuid4(), "prompt", error=RuntimeError("down"))
    exchange = only_exchange(recorder.finish_reply(SpanOutcome.SUCCEEDED))
    assert json.loads(exchange.input_json) == [{"role": "user", "content": "prompt"}]
    assert (
        exchange.output_json is None
        and exchange.output_state is ModelOutputState.MISSING
    )


def test_error_metadata_does_not_become_model_output() -> None:
    observer, recorder = new_observer()
    http_error = AIMessage(
        content="",
        response_metadata={"error_body": "BODY-MARKER", "headers": "HEADER-MARKER"},
    )
    observe_model_run(
        observer,
        uuid4(),
        "prompt",
        error=RuntimeError("EXCEPTION-MARKER"),
        error_response=llm_result(http_error),
    )
    exchange = only_exchange(recorder.finish_reply(SpanOutcome.SUCCEEDED))
    assert (
        exchange.output_json is None
        and exchange.output_state is ModelOutputState.MISSING
    )
    assert not any(
        marker in exchange.input_json
        for marker in ("BODY-MARKER", "HEADER-MARKER", "EXCEPTION-MARKER")
    )


def test_model_capture_accepts_exact_utf8_budget() -> None:
    observer, recorder = new_observer()
    prompt = prompt_filling_the_capture_limit()
    observe_model_run(
        observer, uuid4(), prompt, end=llm_result(AIMessage(content="ok"))
    )
    exchange = only_exchange(recorder.finish_reply(SpanOutcome.SUCCEEDED))
    assert bytes_in(exchange.input_json) == MAX_MODEL_CAPTURE_BYTES
    assert json.loads(exchange.input_json)[0]["content"] == prompt
    assert recorder.loss is None

    over_observer, over_recorder = new_observer()
    observe_model_run(
        over_observer,
        uuid4(),
        prompt_filling_the_capture_limit(extra_bytes=1),
        end=llm_result(AIMessage(content="ok")),
    )
    assert over_recorder.loss is RecordingLoss.OBSERVER_FAILED
    assert over_recorder.finish_reply(SpanOutcome.SUCCEEDED) is None


def test_small_model_result_replaces_oversized_pending_text() -> None:
    observer, recorder = new_observer()
    speculative = AIMessageChunk(content="x" * (MAX_MODEL_CAPTURE_BYTES + 1))
    observe_model_run(
        observer,
        uuid4(),
        "prompt",
        tokens=(speculative,),
        end=llm_result(AIMessage(content="small answer")),
    )
    exchange = only_exchange(recorder.finish_reply(SpanOutcome.SUCCEEDED))
    assert recorder.loss is None and exchange.output_state is ModelOutputState.COMPLETE
    assert output_of(exchange) == {
        "messages": [{"role": "assistant", "content": "small answer"}]
    }


def test_interrupted_model_capture_drops_overflowing_prefix(run_one_turn) -> None:
    async def stopped_turn(
        chat: ChatState, message: UserMessage, views: TurnViews, *, hooks: TurnHooks
    ) -> None:
        (observer,) = hooks.callbacks
        run_id = uuid4()
        await observer.on_chat_model_start(
            {}, [[HumanMessage(content="prompt")]], run_id=run_id
        )
        await observer.on_llm_new_token(
            "",
            chunk=stream_chunk(
                AIMessageChunk(content="x" * (MAX_MODEL_CAPTURE_BYTES + 1))
            ),
            run_id=run_id,
        )
        await views.answer.finish("Stopped")
        hooks.on_completion(turn.TurnOutcome.CANCELLED)

    traces, losses, delivered = run_observed_turn(run_one_turn, stopped_turn)
    assert delivered == "Stopped"
    assert traces == [] and losses == [RecordingLoss.OBSERVER_FAILED]


def test_model_capture_drops_trace_when_required_tool_fragments_overflow(
    run_one_turn,
) -> None:
    async def oversized_tool_turn(
        chat: ChatState, message: UserMessage, views: TurnViews, *, hooks: TurnHooks
    ) -> None:
        (observer,) = hooks.callbacks
        run_id = uuid4()
        await observer.on_chat_model_start(
            {}, [[HumanMessage(content="prompt")]], run_id=run_id
        )
        fragment = tool_call_chunk("web_search", "x" * (MAX_MODEL_CAPTURE_BYTES + 1))
        await observer.on_llm_new_token("", chunk=stream_chunk(fragment), run_id=run_id)
        await observer.on_llm_end(
            llm_result(AIMessage(content="short result")), run_id=run_id
        )
        await views.answer.finish("short result")
        hooks.on_completion(turn.TurnOutcome.SUCCEEDED)

    traces, losses, delivered = run_observed_turn(run_one_turn, oversized_tool_turn)
    assert delivered == "short result"
    assert traces == [] and losses == [RecordingLoss.OBSERVER_FAILED]


# ---- The tracer receives how many messages a reply sends · unit
# Baseline: Given the chat of 12 entries run through timing.runner(turn_runner) with TimingHarness


def test_a_traced_reply_records_the_message_count(
    run_one_turn, turn_runner, scripted: ScriptedChatModel
) -> None:
    # Changed: nothing
    # Then: the finished trace holds the 12 entries the model was given
    timing = TimingHarness()
    assert (
        run_one_turn(long_chat(), run_reply=timing.runner(turn_runner)).answer.final
        == "ok"
    )
    assert timing.traces[0].chat_messages == 12


def test_a_reply_that_never_reported_a_count_has_none() -> None:
    # Changed: no count is reported
    # Then: the trace has no count
    recorder = TimingHarness().recorder()
    assert recorder.finish_reply(SpanOutcome.SUCCEEDED).chat_messages is None


def test_a_second_report_is_ignored() -> None:
    # Changed: the count is reported twice
    # Then: the first count is the one kept
    recorder = TimingHarness().recorder()
    recorder.record_chat_length(3)
    recorder.record_chat_length(9)
    assert recorder.finish_reply(SpanOutcome.SUCCEEDED).chat_messages == 3


def test_a_negative_count_drops_the_trace_not_the_reply(
    run_one_turn, turn_runner, scripted: ScriptedChatModel
) -> None:
    # Changed: the count reported to the tracer is -1
    # Then: no trace is offered, the loss is an invalid trace, and the reply is still written
    timing = TimingHarness()

    async def reports_negative_count(
        chat: ChatState, message: UserMessage, views: TurnViews, /, *, hooks: TurnHooks
    ) -> None:
        wrong = replace(
            hooks, on_chat_length=lambda _messages: hooks.on_chat_length(-1)
        )
        await turn_runner(chat, message, views, hooks=wrong)

    assert (
        run_one_turn(
            long_chat(), run_reply=timing.runner(reports_negative_count)
        ).answer.final
        == "ok"
    )
    assert timing.traces == [] and timing.losses == [RecordingLoss.INVALID_TRACE]


def test_a_failing_hook_does_not_change_the_reply(
    run_one_turn,
    turn_runner,
    scripted: ScriptedChatModel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Changed: the recorder's limit cannot be compared, so recording the count raises inside the recorder
    # Then: the reply is still written and the trace is dropped as an observer failure
    timing = TimingHarness()
    monkeypatch.setattr(
        "sillytherin_observability.reply_trace.MAX_CHAT_MESSAGES", "not a number"
    )
    assert (
        run_one_turn(long_chat(), run_reply=timing.runner(turn_runner)).answer.final
        == "ok"
    )
    assert timing.traces == [] and timing.losses == [RecordingLoss.OBSERVER_FAILED]


def test_a_count_reported_after_the_reply_ended_is_ignored() -> None:
    # Changed: the count arrives after finish_reply
    # Then: nothing is raised and the finished trace is unchanged
    recorder = TimingHarness().recorder()
    trace = recorder.finish_reply(SpanOutcome.SUCCEEDED)
    recorder.record_chat_length(1)
    assert trace.chat_messages is None and recorder.loss is None
