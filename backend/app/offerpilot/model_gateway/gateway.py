"""Shared, bounded DeerFlow model access for OfferPilot application services."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from copy import copy

from langchain_core.exceptions import OutputParserException
from langchain_core.globals import get_debug, get_verbose
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.runnables.base import RunnableBindingBase, RunnableParallel, RunnableSequence
from langchain_core.runnables.config import ensure_config
from langchain_core.tracers import context as tracer_context
from langchain_core.utils.env import env_var_is_set
from langsmith import tracing_context
from langsmith.utils import tracing_is_enabled
from pydantic import BaseModel, ValidationError

from app.offerpilot.config.settings import get_settings
from app.offerpilot.privacy import assert_private_transport
from deerflow.config import get_app_config, get_tracing_config
from deerflow.config.model_config import ModelConfig
from deerflow.models.factory import create_chat_model

from .errors import ModelNotFoundError, ModelOutputInvalidError, ModelUnavailableError, VisionNotSupportedError
from .messages import ModelDelta, ModelResult, ModelUsage, has_images, normalize_output


class OfferPilotModelGateway:
    """Own one model per configured alias for the application's lifespan.

    Construct a single gateway in application composition and share it with all
    services. Initialization validates local setup without a provider request.

    Streaming adapters must finalize resources safely after one cancellation:
    awaited cleanup must survive that request and must finish before returning.
    AsyncIterator cannot expose a provider's internal finalizer state. HTTP
    gives natural cleanup a bounded drain window before cancelling active reads;
    adapters with longer natural cleanup must shield their finalizers themselves.
    """

    def __init__(
        self,
        *,
        factory: Callable[[str], BaseChatModel] | None = None,
        model_config_resolver: Callable[[str], ModelConfig | None] | None = None,
        default_model: str | None = None,
        max_concurrent: int | None = None,
    ):
        settings = get_settings() if default_model is None or max_concurrent is None else None
        self._default_model = default_model if default_model is not None else settings.offerpilot_default_model
        limit = max_concurrent if max_concurrent is not None else settings.offerpilot_model_max_concurrent
        if limit < 1:
            raise ValueError("Model concurrency must be positive")
        self._factory = factory if factory is not None else create_chat_model
        self._model_config_resolver = model_config_resolver if model_config_resolver is not None else lambda alias: get_app_config().get_model_config(alias)
        self._models: dict[str, BaseChatModel] = {}
        self._creation_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(limit)

    async def initialize(self) -> None:
        """Resolve and construct the default alias, without invoking it."""
        await self._get_model(self._default_model)

    async def aclose(self) -> None:
        """Release owned wrappers after application operations have drained."""
        async with self._creation_lock:
            self._models.clear()

    async def _get_model(self, alias: str) -> BaseChatModel:
        async with self._creation_lock:
            self._assert_private()
            if alias not in self._models:
                self._model_config(alias)
                try:
                    model = self._factory(alias)
                except ValueError as error:
                    if str(error) == f"Model {alias} not found in config":
                        raise ModelNotFoundError() from None
                    raise ModelUnavailableError() from None
                except Exception:
                    raise ModelUnavailableError() from None
                self._assert_private(model)
                self._models[alias] = model
            self._assert_private(self._models[alias])
            return self._models[alias]

    @staticmethod
    def _assert_private(model=None) -> None:
        """Fail closed before LangChain can deliver private data to callbacks.

        Do not rewrite shared model attributes or application tracing settings.
        Check the installed callback hook registry as well as model/runnable
        callbacks: collectors and integrations can auto-install handlers there.
        """
        try:
            assert_private_transport()
            unsafe = (
                any(env_var_is_set(name) for name in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGCHAIN_HANDLER"))
                or get_debug()
                or get_verbose()
                or get_tracing_config().enabled
                or tracing_is_enabled()
                or tracer_context.tracing_v2_callback_var.get() is not None
                or ensure_config().get("callbacks")
                or any(variable.get() is not None or (env_var is not None and env_var_is_set(env_var)) for variable, _, _, env_var in tracer_context._configure_hooks)
            )
            candidates = [model]
            seen = set()
            while candidates and not unsafe:
                candidate = candidates.pop()
                if candidate is None or id(candidate) in seen:
                    continue
                seen.add(id(candidate))
                unsafe = getattr(candidate, "callbacks", None) or getattr(candidate, "verbose", False) or getattr(candidate, "debug", False)
                if isinstance(candidate, RunnableBindingBase):
                    # Dynamic config factories (including with_listeners) can
                    # install callbacks only when invoked. Reject them rather
                    # than running untrusted configuration code with content.
                    unsafe = unsafe or candidate.config.get("callbacks") or candidate.kwargs.get("callbacks") or candidate.config_factories
                    candidates.append(candidate.bound)
                elif isinstance(candidate, RunnableSequence):
                    candidates.extend(candidate.steps)
                elif isinstance(candidate, RunnableParallel):
                    candidates.extend(candidate.steps__.values())
        except Exception:
            raise ModelUnavailableError() from None
        if unsafe:
            raise ModelUnavailableError() from None

    def _model_config(self, alias: str):
        try:
            config = self._model_config_resolver(alias)
        except Exception:
            raise ModelUnavailableError() from None
        if config is None:
            raise ModelNotFoundError() from None
        return config

    def _invocation_model(self, model: BaseChatModel) -> BaseChatModel:
        """Detach observer fields without constructing another provider/client.

        Check the source first: isolation must not silently accept unsafe state.
        Shallow copies retain client/weight references while getting their own
        model field dictionary and no shared mutable callbacks list.
        """
        self._assert_private(model)
        try:
            if isinstance(model, BaseChatModel):
                isolated = model.model_copy(update={"callbacks": None, "verbose": False})
            else:
                # Injected lightweight adapters must also be safely copyable.
                isolated = copy(model)
                if isolated is model or isolated.__dict__ is model.__dict__:
                    raise ModelUnavailableError()
                isolated.callbacks = None
                isolated.verbose = False
                isolated.debug = False
            if isolated is model:
                raise ModelUnavailableError()
        except Exception:
            raise ModelUnavailableError() from None
        self._assert_private(isolated)
        return isolated

    @staticmethod
    async def _private_stream(model: BaseChatModel, messages: list[BaseMessage]) -> AsyncIterator[AIMessageChunk]:
        # Enter the context only while driving the provider iterator. Keeping it
        # across yield would also change the consumer task's tracing context.
        with tracing_context(enabled=False, parent=False):
            stream = model.astream(messages)
        try:
            while True:
                with tracing_context(enabled=False, parent=False):
                    try:
                        chunk = await anext(stream)
                    except StopAsyncIteration:
                        break
                yield chunk
        finally:
            with tracing_context(enabled=False, parent=False):
                await stream.aclose()

    async def _prepare(self, messages: list[BaseMessage], model_name: str | None) -> BaseChatModel:
        alias = model_name if model_name is not None else self._default_model
        config = self._model_config(alias)
        if has_images(messages) and not config.supports_vision:
            raise VisionNotSupportedError() from None
        return await self._get_model(alias)

    async def stream_chat(self, messages: list[BaseMessage], model_name: str | None = None) -> AsyncIterator[ModelDelta]:
        model = await self._prepare(messages, model_name)
        async with self._semaphore:
            model = self._invocation_model(model)
            try:
                async with aclosing(self._private_stream(model, messages)) as stream:
                    async for chunk in stream:
                        delta = normalize_output(chunk)
                        if delta.text or delta.thinking or delta.usage is not None:
                            yield delta
            except Exception:
                raise ModelUnavailableError() from None

    async def generate_text(self, messages: list[BaseMessage], model_name: str | None = None) -> ModelResult:
        model = await self._prepare(messages, model_name)
        async with self._semaphore:
            model = self._invocation_model(model)
            try:
                with tracing_context(enabled=False, parent=False):
                    delta = normalize_output(await model.ainvoke(messages))
            except Exception:
                raise ModelUnavailableError() from None
        if not delta.text.strip():
            raise ModelOutputInvalidError() from None
        return ModelResult(delta.text, delta.usage or ModelUsage())

    async def generate_structured[Output: BaseModel](self, messages: list[BaseMessage], schema: type[Output], model_name: str | None = None) -> Output:
        model = await self._prepare(messages, model_name)
        async with self._semaphore:
            model = self._invocation_model(model)
            try:
                with tracing_context(enabled=False, parent=False):
                    structured = model.with_structured_output(schema)
                    self._assert_private(model)
                    self._assert_private(structured)
                    result = await structured.ainvoke(messages)
            except (ValidationError, OutputParserException):
                raise ModelOutputInvalidError() from None
            except Exception:
                raise ModelUnavailableError() from None
        try:
            # Dump existing objects so model_construct/mutated instances cannot
            # bypass validation via Pydantic's default instance reuse behavior.
            return schema.model_validate(result.model_dump(warnings=False) if isinstance(result, BaseModel) else result)
        except (ValidationError, TypeError, ValueError):
            raise ModelOutputInvalidError() from None
