"""The Kaggle account switch in Settings and the sign-in pop-up in the chat."""

import asyncio

from sillytherin_agent.features.chat.rules import build_setting_switches
from sillytherin_agent.features.kaggle import service as switch
from sillytherin_agent.features.kaggle.models import CallbackResult, KaggleAccountStatus
from sillytherin_agent.features.kaggle.service import (
    CANCELLED_NOTICE,
    REFUSED_NOTICE,
    ChatSide,
    account_change,
    apply_account_change,
    kaggle_switch,
)
from tests.fakes.chat import FakeChatState, FakeToaster
from tests.fakes.kaggle import USERNAME, FakeKaggle, FakeListener, answer
from tests.features.kaggle.test_account import SAVED, Harness


def run(coro):
    return asyncio.run(coro)


class FakePopup:
    def __init__(self) -> None:
        self.shown: list[str] = []
        self.finished: list[tuple[str, str]] = []

    async def show(self, authorize_url: str) -> None:
        self.shown.append(authorize_url)

    async def finish(self, state: str, message: str) -> None:
        self.finished.append((state, message))


class FakeChat:
    """The acting chat: records what the browser, pop-up, toasts and Settings were asked to do."""

    def __init__(self) -> None:
        self.opened: list[str] = []
        self.popup = FakePopup()
        self.toasts: list[tuple[str, str]] = []
        self.settings_resent = 0

    def side(self) -> ChatSide:
        return ChatSide(
            open_browser=self._open,
            popup=self.popup,
            send_toast=self._toast,
            resend_settings=self._resend,
        )

    def _open(self, url: str) -> bool:
        self.opened.append(url)
        return True

    async def _toast(self, message: str, kind: str) -> None:
        self.toasts.append((message, kind))

    async def _resend(self) -> None:
        self.settings_resent += 1


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


# Baseline: Given a disconnected account, a fake browser opener, a fake toast and a fake chat · When Settings are confirmed with the Kaggle switch turned from off to on


def test_turning_on_opens_browser_and_shows_popup(tmp_path) -> None:
    # Changed: — · Then: one connect, the browser and a waiting sign-in pop-up get the same authorize URL, and the waiting toast shows · Demonstrates: connecting starts
    h, chat = Harness(tmp_path), FakeChat()

    async def scenario():
        await apply_account_change("connect", h.service, chat.side())
        await h.service.cancel_connect()
        await settle()

    run(scenario())
    assert len(chat.opened) == 1 and chat.popup.shown == chat.opened
    assert chat.opened[0].startswith("https://www.kaggle.com/api/v1/oauth2/authorize?")
    assert chat.toasts[0] == (switch.WAITING_TOAST, "info")
    assert len(FakeListener.created) == 1


def test_switch_shows_connected_username() -> None:
    # Changed: switch built for connected as ana · Then: on, with 'Connected as ana.' · Demonstrates: Settings shows who is connected
    widget = kaggle_switch(KaggleAccountStatus("connected", username="ana"))
    assert (widget.id, widget.label, widget.initial) == (
        "kaggle_account",
        "Kaggle account",
        True,
    )
    assert widget.description == "Connected as ana."


def test_switch_shows_not_connected() -> None:
    # Changed: switch built for disconnected · Then: off, with the Connect description and the private-datasets note · Demonstrates: the user knows how to connect
    widget = kaggle_switch(KaggleAccountStatus("disconnected"))
    assert widget.initial is False
    assert (
        widget.description
        == "Not connected. Connect to sign in with Kaggle in your browser. Public datasets work without an account. To use your private or own Kaggle datasets, connect first."
    )
    signed_out = kaggle_switch(
        KaggleAccountStatus(
            "disconnected", notice="Kaggle signed you out. Connect to sign in again."
        )
    )
    assert signed_out.description == (
        "Kaggle signed you out. Connect to sign in again."
        " Public datasets work without an account. To use your private or own Kaggle datasets, connect first."
    )


def test_account_change_resends_settings_to_every_chat() -> None:
    # Changed: two live chats; the account becomes connected · Then: both get Settings with the switch on, each with its own model widgets · Demonstrates: one account for every open chat
    from sillytherin_agent.api.pushes import ChatRegistry, SessionWorkspaceLink

    received: dict[str, list] = {}

    class RecordingSettings:
        def __init__(self, chat_id: str) -> None:
            self.chat_id = chat_id

        async def show_settings(self, switches) -> dict[str, bool]:
            received[self.chat_id] = list(switches)
            return {switch.id: switch.initial for switch in switches}

        async def show_pickers(self, pickers) -> None:
            pass

    def link(chat_id: str) -> SessionWorkspaceLink:
        return SessionWorkspaceLink(
            state=FakeChatState(session_id=chat_id),
            poster=None,
            settings=RecordingSettings(chat_id),
            toaster=FakeToaster(),
            panel=None,
            popup=None,
        )

    async def build_for(_chat, status: KaggleAccountStatus) -> list:
        return build_setting_switches({"reasoning"}, kaggle=status)

    registry = ChatRegistry(build_for)
    registry.register(link("chat-a"))
    registry.register(link("chat-b"))

    run(registry.refresh_settings(KaggleAccountStatus("connected", username=USERNAME)))
    assert sorted(received) == ["chat-a", "chat-b"]
    for widgets in received.values():
        assert [w.id for w in widgets] == [
            "show_thinking",
            "web_search",
            "notebook",
            "kaggle_account",
        ]
        assert widgets[-1].initial is True


def test_turning_off_disconnects(tmp_path) -> None:
    # Changed: connected; switch on to off · Then: disconnect, toast 'Kaggle disconnected.' · Demonstrates: disconnecting from Settings
    h, chat = Harness(tmp_path, saved=SAVED), FakeChat()
    run(apply_account_change("disconnect", h.service, chat.side()))
    assert not h.file.path.exists()
    assert chat.toasts == [(switch.DISCONNECTED_TOAST, "info")]


def test_turning_off_while_waiting_cancels(tmp_path) -> None:
    # Changed: connecting; switch on to off · Then: the sign-in is cancelled, toast 'Kaggle sign-in was cancelled.' · Demonstrates: the user can back out
    h, chat = Harness(tmp_path), FakeChat()

    async def scenario():
        await apply_account_change("connect", h.service, chat.side())
        await apply_account_change("disconnect", h.service, chat.side())
        await settle()

    run(scenario())
    assert h.listener.closed
    assert (CANCELLED_NOTICE, "warning") in chat.toasts
    assert chat.popup.finished == [("failed", CANCELLED_NOTICE)]
    assert not h.file.path.exists()


def test_settings_shown_for_model_without_tools() -> None:
    # Changed: a model with no reasoning or tools · Then: the Kaggle switch is the only row that can be changed · Demonstrates: connecting works whatever the model
    widgets = build_setting_switches(set(), kaggle=KaggleAccountStatus("disconnected"))
    assert [w.id for w in widgets if not w.disabled] == ["kaggle_account"]


def test_account_change_is_pure() -> None:
    # Changed: every pair of before and after values · Then: connect, disconnect or nothing · Demonstrates: the rule is one small function
    assert account_change(False, True) == "connect"
    assert account_change(True, False) == "disconnect"
    assert account_change(True, True) is None
    assert account_change(False, False) is None


def test_popup_updates_when_sign_in_ends(tmp_path) -> None:
    # Changed: the sign-in finishes, or fails · Then: the same pop-up turns connected with 'Kaggle connected as ana', or failed with the reason · Demonstrates: the dialog closes itself
    async def connect_then(
        result: CallbackResult, folder: str, kaggle: FakeKaggle | None = None
    ) -> FakeChat:
        h, chat = Harness(tmp_path / folder, kaggle=kaggle), FakeChat()
        await apply_account_change("connect", h.service, chat.side())
        h.listener.come_back(result)
        await h.service.wait_for_sign_in()
        await settle()
        return chat

    approved = run(connect_then(CallbackResult("code", "approval-code-1"), "approved"))
    assert approved.popup.finished == [("connected", f"Kaggle connected as {USERNAME}")]
    assert approved.toasts[-1] == (f"Kaggle connected as {USERNAME}", "success")
    refused = run(
        connect_then(
            CallbackResult("code", "approval-code-1"),
            "refused",
            kaggle=FakeKaggle(token=answer(400)),
        )
    )
    assert refused.popup.finished == [("failed", REFUSED_NOTICE)]


def test_unchanged_switch_does_nothing(monkeypatch, tmp_path, service_factory) -> None:
    # Changed: other settings change, the switch doesn't · Then: no account call, no toast · Demonstrates: changing thinking effort doesn't touch Kaggle
    from sillytherin_agent.api.handlers import datasets as dataset_handlers
    from sillytherin_agent.api.handlers.datasets import apply_kaggle_switch
    from sillytherin_agent.api.pushes import ChatRegistry, SessionWorkspaceLink
    from sillytherin_agent.features.datasets.service.downloads import DatasetService
    from tests.conftest import make_panel_actions

    applied: list[str] = []

    async def record(change, _account, _chat) -> None:
        applied.append(change)

    async def build_for(_chat, status: KaggleAccountStatus) -> list:
        return []

    monkeypatch.setattr(dataset_handlers, "apply_account_change", record)
    actions = make_panel_actions(
        service_factory(tmp_path),
        DatasetService(root=tmp_path),
        chats=ChatRegistry(build_for),
    )
    link = SessionWorkspaceLink(
        state=FakeChatState(),
        poster=None,
        settings=None,
        toaster=FakeToaster(),
        panel=None,
        popup=None,
    )
    for switch_value in (False, True):
        before = {"thinking_effort": "low", "kaggle_account": switch_value}
        after = {"thinking_effort": "high", "kaggle_account": switch_value}
        run(apply_kaggle_switch(actions, before, after, link))
    assert applied == []


def test_registration_failure_turns_switch_back_off(tmp_path) -> None:
    # Changed: connecting fails before the browser step · Then: no browser, no pop-up; Settings re-sent off; toast 'Couldn't connect to Kaggle. Try again.' · Demonstrates: a failed start is clear
    h, chat = Harness(tmp_path, kaggle=FakeKaggle(register=answer(500))), FakeChat()
    run(apply_account_change("connect", h.service, chat.side()))
    assert chat.opened == [] and chat.popup.shown == []
    assert chat.settings_resent == 1
    assert chat.toasts == [(REFUSED_NOTICE, "error")]
    assert h.service.status().state == "disconnected"


def test_only_kaggle_authorize_url_is_opened(tmp_path, monkeypatch) -> None:
    # Changed: the connect step returns a non-Kaggle URL · Then: nothing opened, no pop-up, the couldn't-connect toast · Demonstrates: the app opens only Kaggle's approval page
    h, chat = Harness(tmp_path), FakeChat()
    real_start = h.service.start_connect

    async def crafted_start() -> str:
        await real_start()
        return "https://evil.example/api/v1/oauth2/authorize?state=x"

    monkeypatch.setattr(h.service, "start_connect", crafted_start)
    run(apply_account_change("connect", h.service, chat.side()))
    assert chat.opened == [] and chat.popup.shown == []
    assert chat.toasts == [(REFUSED_NOTICE, "error")]
    assert h.listener.closed
