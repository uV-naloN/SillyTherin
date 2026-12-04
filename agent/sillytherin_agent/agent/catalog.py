"""What OpenRouter offers: its model catalog and each model's capabilities."""

import json
import re

import httpx

from sillytherin_agent import config
from sillytherin_agent.agent.models import ModelInfo, ProviderSpec

_catalog: dict[str, ModelInfo] | None = None

PROVIDER_LIST_TIMEOUT_SECONDS = 10
PROVIDER_LIST_MAX_BYTES = 2 * 1024 * 1024  # a longer list is refused
SAFE_MODEL_ID = r"[A-Za-z0-9._:/\-]{1,200}"  # a listed id outside this is dropped
ALL_ABILITIES = frozenset(
    {"reasoning", "tools"}
)  # an OpenAI-style list says nothing about abilities: every model may try both


class ProviderListFailed(Exception):
    """A provider's model list could not be loaded: key rejected, provider down, timeout, or a bad or oversized body."""


async def model_catalog() -> dict[str, ModelInfo]:
    """Every OpenRouter model that answers in text, fetched once per app run."""
    global _catalog
    if _catalog is None:
        try:
            async with httpx.AsyncClient(timeout=10) as http:
                resp = await http.get(f"{config.settings().openrouter_url}/models")
                resp.raise_for_status()
            _catalog = parse_catalog(resp.json()["data"])
        except Exception:  # noqa: BLE001 - any failure leaves the catalog empty for this chat
            return {}  # don't cache, so the next chat retries
    return _catalog


def parse_catalog(entries: list[dict]) -> dict[str, ModelInfo]:
    """Keep the models that can write a chat answer; image- or audio-only models can't."""
    return {
        entry["id"]: ModelInfo(
            id=entry["id"],
            name=entry.get("name") or entry["id"],
            params=frozenset(entry.get("supported_parameters", [])),
            **thinking_fields(entry.get("reasoning")),
        )
        for entry in entries
        if answers_in_text(entry)
    }


def thinking_fields(reasoning: object) -> dict:
    """ModelInfo's thinking fields from OpenRouter's `reasoning` object; missing or odd data adds no limits."""
    if not isinstance(reasoning, dict):
        return {}
    efforts = reasoning.get("supported_efforts")
    default_effort = reasoning.get("default_effort")
    return {
        "thinking_mandatory": reasoning.get("mandatory") is True,
        "supported_efforts": tuple(e for e in efforts if isinstance(e, str))
        if isinstance(efforts, list)
        else (),
        "default_effort": default_effort if isinstance(default_effort, str) else None,
    }


def answers_in_text(entry: dict) -> bool:
    """Models that don't list their outputs are taken as text models, as most are."""
    outputs = (entry.get("architecture") or {}).get("output_modalities") or ["text"]
    return "text" in outputs


async def model_params(model_id: str | None = None) -> set[str]:
    """Which request parameters `model_id` supports; none when it is unknown or OpenRouter can't be reached."""
    model_id = config.settings().model if model_id is None else model_id
    model = (await model_catalog()).get(model_id)
    return set(model.params) if model else set()


async def fetch_provider_models(
    spec: ProviderSpec, api_key: str, http: httpx.AsyncClient
) -> dict[str, ModelInfo]:
    """Every model an OpenAI-style provider lists, by id; raises ProviderListFailed on any failure."""
    try:
        async with http.stream(
            "GET",
            f"{spec.base_url}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=PROVIDER_LIST_TIMEOUT_SECONDS,
        ) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > PROVIDER_LIST_MAX_BYTES:
                    raise ProviderListFailed("The model list is too large.")
        entries = json.loads(body)["data"]
        ids = [entry["id"] for entry in entries]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        raise ProviderListFailed(
            type(error).__name__
        ) from None  # never the provider's text: it may quote the key
    return {
        model_id: ModelInfo(id=model_id, name=model_id, params=ALL_ABILITIES)
        for model_id in ids
        if isinstance(model_id, str) and re.fullmatch(SAFE_MODEL_ID, model_id)
    }
