"""The one object the app uses for model providers: the merged list, the remembered pick, and the connection for a model."""

import asyncio
import hashlib
import logging
from collections.abc import Callable

import httpx

from sillytherin_agent import config
from sillytherin_agent.agent.catalog import (
    ProviderListFailed,
    fetch_provider_models,
    model_catalog,
)
from sillytherin_agent.agent.models import LlmConnection, ModelInfo, ProviderSpec
from sillytherin_agent.features.llm_provider.constants import (
    OPENROUTER_ID,
    OPENROUTER_LABEL,
    WIRE_SEPARATOR,
)
from sillytherin_agent.features.llm_provider.models import (
    GroupNote,
    ModelGroup,
    ModelSelection,
)
from sillytherin_agent.features.llm_provider.repository import PickFile
from sillytherin_agent.features.llm_provider.rules import (
    split_wire_id,
    unavailable_note,
)
from sillytherin_agent.features.provider_keys.service import ProviderKeyService

log = logging.getLogger(__name__)
LIST_TIMEOUT_SECONDS = 10


class LlmProviderService:
    """Builds the model list from every provider that has a working key; holds nothing in the database."""

    def __init__(
        self,
        keys: ProviderKeyService,
        specs: Callable[[], dict[str, ProviderSpec]],
        picks: PickFile,
        http_factory: Callable[..., httpx.AsyncClient] = httpx.AsyncClient,
    ) -> None:
        self._keys = keys
        self._specs = specs
        self._picks = picks
        self._http_factory = http_factory
        self._cache: dict[
            str, tuple[str, dict[str, ModelInfo]]
        ] = {}  # provider id -> (key fingerprint, its models)
        self._failed: dict[
            str, str
        ] = {}  # provider id -> label, for providers with a key whose last list failed
        self._offered: set[str] = set()  # wire ids of the last list built
        self._last_groups: list[ModelGroup] = []

    async def catalog(self) -> list[ModelGroup]:
        """OpenRouter first, then each other provider, built in parallel; a provider without a working key has no group."""
        specs = self._all_specs()
        built = await asyncio.gather(*(self._group(spec) for spec in specs.values()))
        self._failed = {
            spec.id: spec.label
            for spec, group in zip(specs.values(), built, strict=True)
            if group is None and self._key(spec)
        }
        groups = [group for group in built if group is not None]
        self._offered = {wire_id for group in groups for wire_id in group.models}
        self._last_groups = groups
        return groups

    def model_providers(self) -> set[str]:
        """The key ids of the providers that list models."""
        return {spec.key_id for spec in self._all_specs().values()}

    def invalidate(self, key_id: str) -> None:
        """A key was saved or removed: forget the cached list of the provider that uses it."""
        for spec in self._all_specs().values():
            if spec.key_id == key_id:
                self._cache.pop(spec.id, None)

    def connection_for(self, wire_id: str) -> LlmConnection | None:
        """Address, key and model id for a picked model; None when that provider has no saved key."""
        specs = self._all_specs()
        provider_id, model_id = split_wire_id(wire_id, set(specs))
        spec = specs[provider_id]
        api_key = self._key(spec)
        if api_key is None:
            return None
        return LlmConnection(
            kind=spec.kind, base_url=spec.base_url, api_key=api_key, model=model_id
        )

    def offers(self, wire_id: str) -> bool:
        """Whether the list built last has this model."""
        return wire_id in self._offered

    def provider_of(self, wire_id: str) -> str:
        """The id of the provider a picked model belongs to."""
        return split_wire_id(wire_id, set(self._all_specs()))[0]

    def label_of(self, wire_id: str) -> str:
        """The heading of the provider a picked model belongs to, e.g. "OpenAI API"."""
        specs = self._all_specs()
        return specs[split_wire_id(wire_id, set(specs))[0]].label

    def kind_of(self, wire_id: str) -> str:
        """ "openrouter" or "openai-compatible": how the model is called."""
        specs = self._all_specs()
        return specs[split_wire_id(wire_id, set(specs))[0]].kind

    def name_of(self, wire_id: str) -> str:
        """The name the list shows for a model, or its id when the list doesn't have it."""
        for group in self._last_groups:
            if wire_id in group.models:
                return group.models[wire_id].name
        return wire_id

    def remembered(self, project_id: str) -> ModelSelection | None:
        """The workspace's stored pick, only while its model is in the list built last."""
        pick = self._picks.load().get(project_id)
        return pick if pick and pick.model in self._offered else None

    def remember(self, project_id: str, picks: ModelSelection) -> None:
        """Store the pick; nothing is written when it is unchanged, and a failed write is logged, never raised."""
        if self._picks.load().get(project_id) == picks:
            return
        try:
            self._picks.save(project_id, picks)
        except OSError as error:
            log.warning("Couldn't save the model pick: %s", type(error).__name__)

    def notes(self) -> list[GroupNote]:
        """One note per provider that has a saved key whose list could not be loaded."""
        return [
            GroupNote(group=label, text=unavailable_note(label))
            for label in self._failed.values()
        ]

    def _all_specs(self) -> dict[str, ProviderSpec]:
        """OpenRouter (its address is its own setting) first, then the configured providers."""
        openrouter = ProviderSpec(
            OPENROUTER_ID,
            OPENROUTER_LABEL,
            "openrouter",
            config.settings().openrouter_url,
            OPENROUTER_ID,
        )
        return {OPENROUTER_ID: openrouter, **self._specs()}

    def _key(self, spec: ProviderSpec) -> str | None:
        return self._keys.key_for(spec.key_id)

    async def _group(self, spec: ProviderSpec) -> ModelGroup | None:
        """The provider's models under their wire ids; None when it has no key or its list can't be loaded."""
        api_key = self._key(spec)
        if api_key is None:
            return None
        try:
            models = await self._models(spec, api_key)
        except ProviderListFailed as failure:
            log.warning("%s model list failed: %s", spec.id, failure)
            return None
        if spec.kind == "openrouter":
            return ModelGroup(spec.id, spec.label, models) if models else None
        return ModelGroup(
            spec.id,
            spec.label,
            {
                f"{spec.id}{WIRE_SEPARATOR}{model_id}": model
                for model_id, model in models.items()
            },
        )

    async def _models(self, spec: ProviderSpec, api_key: str) -> dict[str, ModelInfo]:
        if spec.kind == "openrouter":
            return (
                await model_catalog()
            )  # public list, kept for the whole run by the engine
        fingerprint = hashlib.sha256(api_key.encode()).hexdigest()
        cached = self._cache.get(spec.id)
        if cached and cached[0] == fingerprint:
            return cached[1]
        async with self._http_factory(timeout=LIST_TIMEOUT_SECONDS) as http:
            models = await fetch_provider_models(spec, api_key, http)
        self._cache[spec.id] = (fingerprint, models)
        return models
