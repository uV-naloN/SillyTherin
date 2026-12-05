"""The user's Kaggle account: connect, disconnect, and short-lived access tokens for downloads.

One account for the whole app, so every project uses the same sign-in.
"""

import asyncio
import contextlib
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, Protocol

import httpx

from sillytherin_agent.features.kaggle.clients import oauth
from sillytherin_agent.features.kaggle.clients.callback import CallbackListener
from sillytherin_agent.features.kaggle.models import (
    CachedAccessToken,
    CallbackResult,
    KaggleAccountStatus,
    OAuthClient,
    PkcePair,
    SavedSignIn,
    TokenGrant,
)
from sillytherin_agent.features.kaggle.repository import TokenFile
from sillytherin_agent.shared.clock import utc_now
from sillytherin_agent.shared.errors import ErrorCode, WorkspaceError
from sillytherin_agent.shared.ui import SettingSwitch

CANCELLED_NOTICE = "Kaggle sign-in was cancelled."
TIMED_OUT_NOTICE = "Kaggle sign-in timed out. Try again."
REFUSED_NOTICE = "Couldn't connect to Kaggle. Try again."
SIGNED_OUT_NOTICE = "Kaggle signed you out. Connect to sign in again."
REVOKE_UNREACHABLE_NOTICE = (
    "Disconnected here. Kaggle couldn't be reached to cancel the sign-in; "
    "you can remove SillyTherin under kaggle.com → Settings."
)
NOTICE_FOR_FAILURE: dict[oauth.SignInFailure, str] = {
    "cancelled": CANCELLED_NOTICE,
    "timed_out": TIMED_OUT_NOTICE,
    "refused": REFUSED_NOTICE,
    "signed_out": SIGNED_OUT_NOTICE,
    "revoke_unreachable": REVOKE_UNREACHABLE_NOTICE,
}
STATE_BYTES = 32
EXPIRY_MARGIN_SECONDS = 300  # refresh a little early so a download never starts with a token about to expire


AccountChanged = Callable[[KaggleAccountStatus], Awaitable[None]]
HttpFactory = Callable[[], httpx.AsyncClient]
ListenerFactory = Callable[
    [str, float], CallbackListener
]  # (expected state, timeout seconds) -> listener
Now = Callable[[], float]  # monotonic seconds, to know when the access token runs out


@dataclass
class PendingSignIn:
    listener: CallbackListener
    finished: asyncio.Task | None = None


class KaggleAccountService:
    """Coordinates the sign-in steps; callers get a status, never a token, except through access_token()."""

    def __init__(
        self,
        token_file: TokenFile,
        http_factory: HttpFactory,
        listener_factory: ListenerFactory,
        signin_timeout_seconds: float,
        now: Now,
        on_change: AccountChanged,
    ):
        self.token_file = token_file
        self.http_factory = http_factory
        self.listener_factory = listener_factory
        self.signin_timeout_seconds = signin_timeout_seconds
        self.now = now
        self.on_change = on_change
        self._pending: PendingSignIn | None = None
        self._cached: CachedAccessToken | None = None
        self._notice: str | None = None
        self._refresh_lock = asyncio.Lock()
        self._connection_generation = 0
        self._disconnecting = False

    def status(self) -> KaggleAccountStatus:
        if self._pending is not None:
            return KaggleAccountStatus("connecting")
        saved = self.token_file.load()
        if saved is not None:
            return KaggleAccountStatus("connected", username=saved.username)
        return KaggleAccountStatus("disconnected", notice=self._notice)

    async def start_connect(self) -> str | None:
        """Start a sign-in and return Kaggle's approval page URL; None when already connected."""
        if self._disconnecting or self.token_file.load() is not None:
            return None
        await self.cancel_connect()
        self._notice = None
        state = secrets.token_urlsafe(STATE_BYTES)
        listener = self.listener_factory(state, self.signin_timeout_seconds)
        redirect_uri = await listener.start()
        try:
            async with self.http_factory() as http:
                client = await oauth.register_client(http, redirect_uri)
        except oauth.KaggleSignInError:
            await listener.close()
            raise WorkspaceError(ErrorCode.KAGGLE_SIGNIN, REFUSED_NOTICE) from None
        pkce = oauth.make_pkce_pair()
        pending = PendingSignIn(listener)
        pending.finished = asyncio.create_task(
            self._finish_sign_in(pending, client, pkce)
        )
        self._pending = pending
        return oauth.build_authorize_url(client, state, pkce)

    async def wait_for_sign_in(self) -> KaggleAccountStatus:
        """Wait until a started sign-in ends, then return the new status."""
        pending = self._pending
        if pending is not None and pending.finished is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(pending.finished)
        return self.status()

    async def cancel_connect(self) -> None:
        pending = self._pending
        if pending is None:
            return
        await pending.listener.close()
        if pending.finished is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await pending.finished

    async def disconnect(self) -> None:
        if self._disconnecting:
            return
        if self._pending is not None:
            await self.cancel_connect()
            return
        saved = self.token_file.load()
        self._notice = None
        self._connection_generation += 1
        self._disconnecting = True
        try:
            if saved is not None:
                self._notice = await self._revoke_on_kaggle(saved)
        finally:
            self.token_file.delete()
            self._cached = None
            self._disconnecting = False
        await self.on_change(self.status())

    @property
    def connection_generation(self) -> int:
        return self._connection_generation

    async def access_token_for_generation(self, generation: int) -> str | None:
        if not self._can_use_generation(generation):
            return None
        if self._cached_is_fresh():
            return self._cached.token
        async with self._refresh_lock:
            if not self._can_use_generation(generation):
                return None
            if self._cached_is_fresh():
                return self._cached.token
            saved = self.token_file.load()
            return await self._refresh(saved, generation) if saved is not None else None

    def _can_use_generation(self, generation: int) -> bool:
        return (
            not self._disconnecting
            and generation == self.connection_generation
            and self.token_file.load() is not None
        )

    async def forget_if_generation(self, generation: int) -> None:
        if self._can_use_generation(generation):
            await self._forget_signed_out_account()

    async def access_token(self) -> str | None:
        return await self.access_token_for_generation(self.connection_generation)

    # ---- steps ----

    async def _finish_sign_in(
        self, pending: PendingSignIn, client: OAuthClient, pkce: PkcePair
    ) -> None:
        result = await pending.listener.wait()
        try:
            if self._pending is pending:
                self._notice = await self._save_sign_in(result, client, pkce)
        finally:
            if self._pending is pending:
                self._pending = None
                await self.on_change(self.status())

    async def _save_sign_in(
        self, result: CallbackResult, client: OAuthClient, pkce: PkcePair
    ) -> str | None:
        """Exchange the code and save the sign-in; the notice to show when it didn't happen."""
        if result.outcome != "code" or result.code is None:
            return NOTICE_FOR_FAILURE[
                "timed_out" if result.outcome == "timed_out" else "cancelled"
            ]
        try:
            async with self.http_factory() as http:
                grant = await oauth.exchange_code(http, client, result.code, pkce)
        except oauth.KaggleSignInError as failure:
            return NOTICE_FOR_FAILURE[failure.reason]
        if not grant.refresh_token:
            return REFUSED_NOTICE
        self.token_file.save(
            SavedSignIn(
                client_id=client.client_id,
                refresh_token=grant.refresh_token,
                username=grant.username or "your Kaggle account",
                connected_at=utc_now(),
            )
        )
        self._connection_generation += 1
        self._remember(grant)
        return None

    async def _refresh(self, saved: SavedSignIn, generation: int) -> str | None:
        try:
            async with self.http_factory() as http:
                grant = await oauth.refresh_access_token(
                    http, saved.client_id, saved.refresh_token
                )
        except oauth.KaggleSignInError as failure:
            if failure.reason == "signed_out" and self._can_use_generation(generation):
                await self._forget_signed_out_account()
            return None  # a network problem keeps the sign-in; the next download tries again
        if not self._can_use_generation(generation):
            return None
        if grant.refresh_token and grant.refresh_token != saved.refresh_token:
            self.token_file.save(
                SavedSignIn(
                    saved.client_id,
                    grant.refresh_token,
                    saved.username,
                    saved.connected_at,
                )
            )
        self._remember(grant)
        return grant.access_token

    async def _revoke_on_kaggle(self, saved: SavedSignIn) -> str | None:
        """Cancel the sign-in on Kaggle; the notice to show when Kaggle couldn't be reached."""
        access = (
            self._cached.token
            if self._cached_is_fresh()
            else await self._access_for_revocation(saved)
        )
        if access is None:
            return None if self.token_file.load() is None else REVOKE_UNREACHABLE_NOTICE
        try:
            async with self.http_factory() as http:
                await oauth.revoke_refresh_token(http, access, saved.refresh_token)
        except oauth.KaggleSignInError:
            return REVOKE_UNREACHABLE_NOTICE
        return None

    async def _access_for_revocation(self, saved: SavedSignIn) -> str | None:
        try:
            async with self.http_factory() as http:
                grant = await oauth.refresh_access_token(
                    http, saved.client_id, saved.refresh_token
                )
        except oauth.KaggleSignInError:
            return None
        return grant.access_token

    async def _forget_signed_out_account(self) -> None:
        self._connection_generation += 1
        self.token_file.delete()
        self._cached = None
        self._notice = SIGNED_OUT_NOTICE
        await self.on_change(self.status())

    def _remember(self, grant: TokenGrant) -> None:
        self._cached = CachedAccessToken(
            grant.access_token,
            self.now() + grant.expires_in_seconds - EXPIRY_MARGIN_SECONDS,
        )

    def _cached_is_fresh(self) -> bool:
        return self._cached is not None and self.now() < self._cached.refresh_at


KAGGLE_SWITCH_ID = "kaggle_account"
KAGGLE_SWITCH_LABEL = "Kaggle account"
WAITING_TOAST = "Waiting for Kaggle sign-in in your browser…"
DISCONNECTED_TOAST = "Kaggle disconnected."
WAITING_POPUP_MESSAGE = "Kaggle's approval page should have opened in your browser. If it didn't, open it here."
CONNECTED_DESCRIPTION = "Connected as {username}."
CONNECTING_DESCRIPTION = "Waiting for you to approve on Kaggle's page…"
NOT_CONNECTED_DESCRIPTION = (
    "Not connected. Connect to sign in with Kaggle in your browser."
)
# Public Kaggle datasets download without an account; only private and the user's own need one
PRIVATE_DATASETS_NOTE = "Public datasets work without an account. To use your private or own Kaggle datasets, connect first."

AccountChange = Literal["connect", "disconnect"]
SignInPopupState = Literal["waiting", "connected", "failed"]
OpenBrowser = Callable[[str], bool]  # webbrowser.open
SendToast = Callable[[str, str], Awaitable[None]]  # (message, type)
ResendSettings = Callable[[], Awaitable[None]]


def kaggle_switch(status: KaggleAccountStatus) -> SettingSwitch:
    return SettingSwitch(
        id=KAGGLE_SWITCH_ID,
        label=KAGGLE_SWITCH_LABEL,
        initial=status.state != "disconnected",
        disabled=False,
        description=switch_description(status),
    )


def switch_description(status: KaggleAccountStatus) -> str:
    if status.state == "connected":
        return CONNECTED_DESCRIPTION.format(username=status.username)
    if status.state == "connecting":
        return CONNECTING_DESCRIPTION
    if status.notice == SIGNED_OUT_NOTICE:
        return f"{SIGNED_OUT_NOTICE} {PRIVATE_DATASETS_NOTE}"
    return f"{NOT_CONNECTED_DESCRIPTION} {PRIVATE_DATASETS_NOTE}"


def account_change(was_on: bool, now_on: bool) -> AccountChange | None:
    if was_on == now_on:
        return None
    return "connect" if now_on else "disconnect"


def is_kaggle_authorize_url(url: str) -> bool:
    return url.startswith(f"{oauth.AUTHORIZE_URL}?")


class SignInPopup(Protocol):
    """The sign-in dialog in the acting chat; updated in place when the sign-in ends."""

    async def show(self, authorize_url: str) -> None: ...

    async def finish(self, state: SignInPopupState, message: str) -> None: ...


@dataclass(frozen=True)
class ChatSide:
    """What the acting chat can do while the account changes."""

    open_browser: OpenBrowser
    popup: SignInPopup
    send_toast: SendToast
    resend_settings: ResendSettings


_sign_in_watchers: set[asyncio.Task] = (
    set()
)  # keeps the background waits alive until they finish


async def apply_account_change(
    change: AccountChange, account: KaggleAccountService, chat: ChatSide
) -> None:
    if change == "connect":
        await connect_from_settings(account, chat)
    else:
        await disconnect_from_settings(account, chat)


async def connect_from_settings(account: KaggleAccountService, chat: ChatSide) -> None:
    try:
        authorize_url = await account.start_connect()
    except WorkspaceError as failure:
        await chat.resend_settings()
        await chat.send_toast(failure.message, "error")
        return
    if authorize_url is None:  # already connected: only the switch was stale
        await chat.resend_settings()
        return
    if not is_kaggle_authorize_url(authorize_url):
        await account.cancel_connect()
        await chat.send_toast(REFUSED_NOTICE, "error")
        return
    chat.open_browser(authorize_url)
    await chat.popup.show(authorize_url)
    await chat.send_toast(WAITING_TOAST, "info")
    watcher = asyncio.create_task(report_sign_in_result(account, chat))
    _sign_in_watchers.add(watcher)
    watcher.add_done_callback(_sign_in_watchers.discard)


async def report_sign_in_result(account: KaggleAccountService, chat: ChatSide) -> None:
    status = await account.wait_for_sign_in()
    if status.state == "connected":
        message = f"Kaggle connected as {status.username}"
        await chat.popup.finish("connected", message)
        await chat.send_toast(message, "success")
        return
    reason = status.notice or REFUSED_NOTICE
    await chat.popup.finish("failed", reason)
    await chat.send_toast(reason, "warning")


async def disconnect_from_settings(
    account: KaggleAccountService, chat: ChatSide
) -> None:
    if account.status().state == "connecting":
        await (
            account.cancel_connect()
        )  # the sign-in watcher reports it in the pop-up and a toast
        return
    await account.disconnect()
    notice = account.status().notice
    await chat.send_toast(notice or DISCONNECTED_TOAST, "warning" if notice else "info")
