"""Model lifecycle and normalized provider-boundary contracts; no paid calls."""

import asyncio
from contextvars import ContextVar
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest
from langchain_core.callbacks import CallbackManager
from langchain_core.callbacks.base import BaseCallbackHandler
from langchain_core.globals import get_debug, get_verbose, set_debug, set_verbose
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.runnables import RunnableLambda
from langchain_core.runnables.config import var_child_runnable_config
from langchain_core.tracers import context as tracer_context
from langsmith import get_tracing_context, tracing_context
from pydantic import BaseModel, Field, ValidationError

from app.offerpilot.model_gateway import (
    ModelDelta,
    ModelNotFoundError,
    ModelOutputInvalidError,
    ModelResult,
    ModelUnavailableError,
    ModelUsage,
    OfferPilotModelGateway,
    VisionNotSupportedError,
    image_message,
)


class Answer(BaseModel):
    score: int = Field(ge=0, le=100)


class FakeChatModel:
    """Replace only network/model work while retaining real LangChain messages."""

    def __init__(self, *, reply=None, chunks=(), structured=None, error=None):
        self.reply = reply if reply is not None else AIMessage(content="ok")
        self.chunks = chunks
        self.structured = structured if structured is not None else {"score": 80}
        self.error = error
        self.messages = []
        self.schemas = []
        # Track the shared fake provider resource independently of the model
        # wrapper, which may be shallow-copied to isolate observer fields.
        self.activity = SimpleNamespace(closed=False, active=0, peak=0)

    async def ainvoke(self, messages):
        self.messages.append(messages)
        self.activity.active += 1
        self.activity.peak = max(self.activity.peak, self.activity.active)
        try:
            await asyncio.sleep(0)
            if self.error:
                raise self.error
            return self.reply
        finally:
            self.activity.active -= 1

    async def astream(self, messages):
        self.messages.append(messages)
        self.activity.active += 1
        self.activity.peak = max(self.activity.peak, self.activity.active)
        try:
            await asyncio.sleep(0)
            for chunk in self.chunks:
                yield chunk
            if self.error:
                raise self.error
        finally:
            self.activity.active -= 1
            self.activity.closed = True

    def with_structured_output(self, schema):
        self.schemas.append(schema)
        model = self

        class Structured:
            async def ainvoke(self, messages):
                await model.ainvoke(messages)
                return model.structured

        return Structured()


def configured_alias(alias):
    return {"primary": SimpleNamespace(supports_vision=False), "vision": SimpleNamespace(supports_vision=True)}.get(alias)


def gateway_for(model, **kwargs):
    return OfferPilotModelGateway(factory=lambda alias: model, model_config_resolver=configured_alias, default_model="primary", max_concurrent=kwargs.pop("max_concurrent", 1), **kwargs)


async def collect(gateway, messages=None, model_name=None):
    return [delta async for delta in gateway.stream_chat(messages or [HumanMessage(content="hello")], model_name=model_name)]


def test_result_types_are_immutable_and_public_defaults_are_stable():
    assert ModelDelta() == ModelDelta(text="", thinking="", usage=None)
    assert ModelUsage() == ModelUsage(input_tokens=0, output_tokens=0)
    result = ModelResult(text="ok", usage=ModelUsage(7, 3))
    with pytest.raises(FrozenInstanceError):
        result.text = "changed"
    with pytest.raises(FrozenInstanceError):
        result.usage.input_tokens = 1
    with pytest.raises(FrozenInstanceError):
        ModelDelta().text = "changed"


def test_gateway_caches_one_model_per_unchanged_alias_across_first_call_races():
    created = []

    def factory(alias):
        created.append(alias)
        return FakeChatModel(reply=AIMessage(content=alias))

    gateway = OfferPilotModelGateway(factory=factory, model_config_resolver=configured_alias, default_model="primary", max_concurrent=3)

    async def run():
        results = await asyncio.gather(*(gateway.generate_text([HumanMessage(content="one")]) for _ in range(12)))
        assert [result.text for result in results] == ["primary"] * 12
        assert (await gateway.generate_text([], model_name="vision")).text == "vision"
        await gateway.initialize()

    asyncio.run(run())
    assert asyncio.run(gateway.generate_text([])).text == "primary"
    assert created == ["primary", "vision"]


def test_initialize_constructs_default_model_without_a_provider_request():
    model = FakeChatModel()
    asyncio.run(gateway_for(model).initialize())
    assert model.messages == []


def test_gateway_defaults_to_settings_alias_and_concurrency(monkeypatch):
    import app.offerpilot.model_gateway.gateway as gateway_module

    model = FakeChatModel()
    aliases = []
    monkeypatch.setenv("OFFERPILOT_DEFAULT_MODEL", "vision")
    monkeypatch.setenv("OFFERPILOT_MODEL_MAX_CONCURRENT", "2")
    from app.offerpilot.config.settings import OfferPilotSettings

    settings = OfferPilotSettings(_env_file=None)
    monkeypatch.setattr(gateway_module, "get_settings", lambda: settings)

    def factory(alias):
        aliases.append(alias)
        return model

    monkeypatch.setattr(gateway_module, "create_chat_model", factory)
    monkeypatch.setattr(gateway_module, "get_app_config", lambda: SimpleNamespace(get_model_config=configured_alias))
    gateway = OfferPilotModelGateway()

    async def run():
        await asyncio.gather(*(gateway.generate_text([]) for _ in range(8)))

    asyncio.run(run())
    assert aliases == ["vision"]
    assert model.activity.peak == 2


def test_unknown_alias_rejected_before_factory_work():
    def forbidden_factory(alias):
        pytest.fail("unknown aliases must not construct a model")

    gateway = OfferPilotModelGateway(factory=forbidden_factory, model_config_resolver=configured_alias, default_model="private unknown alias", max_concurrent=1)
    with pytest.raises(ModelNotFoundError) as failure:
        asyncio.run(gateway.initialize())
    assert "private unknown alias" not in str(failure.value)


def test_unknown_alias_from_factory_is_sanitized():
    def factory(alias):
        raise ValueError(f"Model {alias} not found in config")

    with pytest.raises(ModelNotFoundError):
        asyncio.run(OfferPilotModelGateway(factory=factory, model_config_resolver=configured_alias, default_model="primary", max_concurrent=1).initialize())


@pytest.mark.parametrize("max_concurrent", [0, -1])
def test_concurrency_limit_must_be_positive(max_concurrent):
    with pytest.raises(ValueError):
        gateway_for(FakeChatModel(), max_concurrent=max_concurrent)


def test_stream_normalizes_text_thinking_and_usage_without_stringifying_blocks():
    model = FakeChatModel(
        chunks=[
            AIMessageChunk(content="", additional_kwargs={"reasoning_content": "reason"}),
            AIMessageChunk(content=[{"type": "thinking", "thinking": "more"}]),
            AIMessageChunk(content=[{"type": "reasoning", "reasoning": "deep"}, {"type": "text", "text": "hello"}, {"type": "tool_call", "name": "hidden", "args": {}, "id": "1"}]),
            AIMessageChunk(content=" world"),
            AIMessageChunk(content="", usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}),
        ]
    )
    assert asyncio.run(collect(gateway_for(model))) == [
        ModelDelta(thinking="reason"),
        ModelDelta(thinking="more"),
        ModelDelta(text="hello", thinking="deep"),
        ModelDelta(text=" world"),
        ModelDelta(usage=ModelUsage(7, 3)),
    ]
    assert model.activity.closed


def test_stream_extracts_usage_from_provider_response_metadata():
    model = FakeChatModel(chunks=[AIMessageChunk(content="ok", response_metadata={"token_usage": {"prompt_tokens": 13, "completion_tokens": 5}})])
    assert asyncio.run(collect(gateway_for(model))) == [ModelDelta(text="ok", usage=ModelUsage(13, 5))]


def test_generate_text_uses_ainvoke_and_normalizes_blocks_and_usage():
    model = FakeChatModel(
        reply=AIMessage(content=[{"type": "text", "text": "hello"}, {"type": "thinking", "thinking": "private"}, {"type": "text", "text": " world"}], usage_metadata={"input_tokens": 9, "output_tokens": 4, "total_tokens": 13})
    )
    messages = [HumanMessage(content="question")]
    assert asyncio.run(gateway_for(model).generate_text(messages)) == ModelResult("hello world", ModelUsage(9, 4))
    assert model.messages == [messages]


@pytest.mark.parametrize("content", ["", " \n ", [], [{"type": "thinking", "thinking": "no answer"}]])
def test_generate_text_rejects_empty_or_thinking_only_output(content):
    with pytest.raises(ModelOutputInvalidError):
        asyncio.run(gateway_for(FakeChatModel(reply=AIMessage(content=content))).generate_text([]))


@pytest.mark.parametrize("structured", [{"score": 80}, Answer(score=80)])
def test_structured_output_uses_schema_and_returns_validated_pydantic_object(structured):
    model = FakeChatModel(structured=structured)
    assert asyncio.run(gateway_for(model).generate_structured([], Answer)) == Answer(score=80)
    assert model.schemas == [Answer]


@pytest.mark.parametrize("structured", [{"score": 101}, {"score": "private invalid output"}, "private invalid output", Answer.model_construct(score=101)])
def test_structured_output_revalidates_even_constructed_pydantic_objects(structured):
    with pytest.raises(ModelOutputInvalidError) as failure:
        asyncio.run(gateway_for(FakeChatModel(structured=structured)).generate_structured([], Answer))
    assert "private invalid output" not in str(failure.value)


def test_provider_structured_validation_error_is_a_sanitized_output_error():
    try:
        Answer(score="private invalid provider payload")
    except ValidationError as error:
        model = FakeChatModel(error=error)
    with pytest.raises(ModelOutputInvalidError) as failure:
        asyncio.run(gateway_for(model).generate_structured([], Answer))
    assert "private invalid provider payload" not in str(failure.value)


def test_invalid_constructed_output_does_not_warn_with_private_payload(recwarn):
    model = FakeChatModel(structured=Answer.model_construct(score="private provider payload"))
    with pytest.raises(ModelOutputInvalidError):
        asyncio.run(gateway_for(model).generate_structured([], Answer))
    assert list(recwarn) == []


def test_image_message_builds_ordered_text_and_image_blocks_for_vision_model():
    image = "data:image/png;base64,aGVsbG8="
    message = image_message("resume text", [image])
    assert isinstance(message, HumanMessage)
    assert message.content == [{"type": "text", "text": "resume text"}, {"type": "image_url", "image_url": {"url": image}}]
    model = FakeChatModel()
    result = asyncio.run(gateway_for(model).generate_text([message], model_name="vision"))
    assert result.text == "ok"
    assert model.messages[0][0].content == message.content


@pytest.mark.parametrize(
    "block", [{"type": "image_url", "image_url": {"url": "data:image/png;base64,aA=="}}, {"type": "image", "url": "https://example.test/image.png"}, {"type": "input_image", "image_url": "https://example.test/image.png"}]
)
@pytest.mark.parametrize("operation", ["text", "stream", "structured"])
def test_nonvision_model_rejects_image_input_before_invocation(block, operation):
    model = FakeChatModel()
    gateway = gateway_for(model)
    messages = [HumanMessage(content=[block])]
    with pytest.raises(VisionNotSupportedError):
        if operation == "stream":
            asyncio.run(collect(gateway, messages))
        elif operation == "structured":
            asyncio.run(gateway.generate_structured(messages, Answer))
        else:
            asyncio.run(gateway.generate_text(messages))
    assert model.messages == []


def test_same_semaphore_bounds_all_three_invocation_paths():
    model = FakeChatModel(chunks=[AIMessageChunk(content="ok")])
    gateway = gateway_for(model, max_concurrent=2)

    async def run():
        await asyncio.gather(*(operation for _ in range(4) for operation in (gateway.generate_text([]), gateway.generate_structured([], Answer), collect(gateway))))

    asyncio.run(run())
    assert model.activity.peak == 2
    assert model.activity.active == 0


def test_closing_stream_closes_provider_and_releases_capacity():
    model = FakeChatModel(chunks=[AIMessageChunk(content="one"), AIMessageChunk(content="two")])
    gateway = gateway_for(model)

    async def run():
        stream = gateway.stream_chat([])
        assert (await anext(stream)).text == "one"
        await stream.aclose()
        assert model.activity.closed
        assert (await asyncio.wait_for(gateway.generate_text([]), 1)).text == "ok"

    asyncio.run(run())


@pytest.mark.parametrize("operation", ["text", "stream", "structured", "factory"])
def test_provider_failures_are_sanitized_and_never_logged(operation, caplog):
    secret = "private provider resume credential payload"
    model = FakeChatModel(error=RuntimeError(secret))
    gateway = gateway_for(model)
    with pytest.raises(ModelUnavailableError) as failure:
        if operation == "stream":
            asyncio.run(collect(gateway))
        elif operation == "structured":
            asyncio.run(gateway.generate_structured([], Answer))
        elif operation == "factory":

            def fail(alias):
                raise RuntimeError(secret)

            asyncio.run(OfferPilotModelGateway(factory=fail, model_config_resolver=configured_alias, default_model="primary", max_concurrent=1).initialize())
        else:
            asyncio.run(gateway.generate_text([]))
    assert secret not in str(failure.value)
    assert secret not in caplog.text
    assert failure.value.__suppress_context__


def test_cancellation_releases_capacity_and_propagates():
    class BlockingModel(FakeChatModel):
        async def ainvoke(self, messages):
            started.set()
            await asyncio.Event().wait()

    async def run():
        nonlocal started
        started = asyncio.Event()
        model = BlockingModel()
        gateway = gateway_for(model)
        task = asyncio.create_task(gateway.generate_text([]))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        model.ainvoke = FakeChatModel.ainvoke.__get__(model)
        assert (await asyncio.wait_for(gateway.generate_text([]), 1)).text == "ok"

    started = None
    asyncio.run(run())


def test_factory_and_capability_resolver_work_without_global_deerflow_config(monkeypatch):
    import app.offerpilot.model_gateway.gateway as gateway_module

    def global_config_must_not_be_read():
        pytest.fail("injected alias lookup must not consult global provider config")

    monkeypatch.setattr(gateway_module, "get_app_config", global_config_must_not_be_read)
    model = FakeChatModel()
    assert asyncio.run(gateway_for(model).generate_text([HumanMessage(content="standalone")])).text == "ok"


def test_model_alias_resolver_errors_are_sanitized():
    def broken_resolver(alias):
        raise RuntimeError("private config credential")

    gateway = OfferPilotModelGateway(factory=lambda alias: FakeChatModel(), model_config_resolver=broken_resolver, default_model="primary", max_concurrent=1)
    with pytest.raises(ModelUnavailableError) as failure:
        asyncio.run(gateway.initialize())
    assert "private config credential" not in str(failure.value)


class CapturingCallback(BaseCallbackHandler):
    def __init__(self):
        self.payloads = []

    def on_chat_model_start(self, serialized, messages, **kwargs):
        self.payloads.append(messages)

    def on_llm_end(self, response, **kwargs):
        self.payloads.append(response)

    def on_chain_start(self, serialized, inputs, **kwargs):
        self.payloads.append(inputs)

    def on_chain_end(self, outputs, **kwargs):
        self.payloads.append(outputs)


@pytest.mark.parametrize("callback_shape", ["list", "manager"])
def test_startup_rejects_factory_attached_callbacks_without_mutation(callback_shape):
    callback = CapturingCallback()
    callbacks = [callback] if callback_shape == "list" else CallbackManager([callback])
    model = FakeListChatModel(responses=["private synthetic output"], callbacks=callbacks)
    original_callbacks = model.callbacks
    gateway = gateway_for(model)
    with pytest.raises(ModelUnavailableError):
        asyncio.run(gateway.initialize())
    assert model.callbacks is original_callbacks
    assert callback.payloads == []


@pytest.mark.parametrize("operation", ["text", "stream", "structured", "initialize"])
@pytest.mark.parametrize("unsafe_state", ["callbacks", "verbose", "debug"])
def test_invocation_rechecks_model_state_after_initialization(operation, unsafe_state):
    model = FakeChatModel(chunks=[AIMessageChunk(content="private output")])
    gateway = gateway_for(model)
    asyncio.run(gateway.initialize())
    changed_value = [CapturingCallback()] if unsafe_state == "callbacks" else True
    setattr(model, unsafe_state, changed_value)
    with pytest.raises(ModelUnavailableError) as failure:
        if operation == "stream":
            asyncio.run(collect(gateway, [HumanMessage(content="private synthetic resume")]))
        elif operation == "structured":
            asyncio.run(gateway.generate_structured([HumanMessage(content="private synthetic resume")], Answer))
        elif operation == "initialize":
            asyncio.run(gateway.initialize())
        else:
            asyncio.run(gateway.generate_text([HumanMessage(content="private synthetic resume")]))
    assert str(failure.value) == "Model is unavailable"
    assert getattr(model, unsafe_state) is changed_value
    assert model.messages == []


@pytest.mark.parametrize("operation", ["text", "stream", "structured"])
def test_real_langchain_model_callbacks_cannot_receive_private_inputs_or_outputs(operation, capsys, caplog):
    callback = CapturingCallback()

    class StructuredFakeListChatModel(FakeListChatModel):
        def with_structured_output(self, schema, **kwargs):
            parent = self

            class Structured:
                async def ainvoke(self, messages):
                    await parent.ainvoke(messages)
                    return schema(score=80)

            return Structured()

    model = StructuredFakeListChatModel(responses=["private synthetic output"])
    gateway = gateway_for(model)
    asyncio.run(gateway.initialize())
    callbacks = [callback]
    model.callbacks = callbacks
    messages = [HumanMessage(content="private synthetic resume")]
    with pytest.raises(ModelUnavailableError):
        if operation == "stream":
            asyncio.run(collect(gateway, messages))
        elif operation == "structured":
            asyncio.run(gateway.generate_structured(messages, Answer))
        else:
            asyncio.run(gateway.generate_text(messages))
    assert model.callbacks is callbacks
    assert callback.payloads == []
    captured = capsys.readouterr()
    assert "private synthetic" not in captured.out + captured.err + caplog.text


@pytest.mark.parametrize("callbacks", [[CapturingCallback()], CallbackManager([CapturingCallback()])])
def test_current_runnable_callbacks_are_rejected_after_initialization(callbacks):
    model = FakeChatModel()
    gateway = gateway_for(model)
    asyncio.run(gateway.initialize())
    token = var_child_runnable_config.set({"callbacks": callbacks})
    try:
        with pytest.raises(ModelUnavailableError):
            asyncio.run(gateway.generate_text([HumanMessage(content="private resume")]))
    finally:
        var_child_runnable_config.reset(token)
    assert model.messages == []


@pytest.mark.parametrize("flag", ["LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGCHAIN_HANDLER"])
def test_environment_tracing_is_rejected_before_factory_construction(flag, monkeypatch):
    constructed = []
    monkeypatch.setenv(flag, "true")

    def factory(alias):
        constructed.append(alias)
        return FakeChatModel()

    gateway = OfferPilotModelGateway(factory=factory, model_config_resolver=configured_alias, default_model="primary", max_concurrent=1)
    with pytest.raises(ModelUnavailableError):
        asyncio.run(gateway.initialize())
    assert constructed == []


def test_tracing_enabled_after_initialization_is_rejected_without_provider_work(monkeypatch):
    model = FakeChatModel()
    gateway = gateway_for(model)
    asyncio.run(gateway.initialize())
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    with pytest.raises(ModelUnavailableError):
        asyncio.run(gateway.generate_text([HumanMessage(content="private resume")]))
    assert model.messages == []


def test_cached_deerflow_tracing_config_is_rejected_before_factory_construction(monkeypatch):
    import deerflow.config.tracing_config as config_module

    monkeypatch.setattr(config_module, "_tracing_config", config_module.TracingConfig(enabled=True, api_key="private credential", project="private project", endpoint="https://example.test"))
    constructed = []

    def factory(alias):
        constructed.append(alias)
        return FakeChatModel()

    gateway = OfferPilotModelGateway(factory=factory, model_config_resolver=configured_alias, default_model="primary", max_concurrent=1)
    with pytest.raises(ModelUnavailableError) as failure:
        asyncio.run(gateway.initialize())
    assert str(failure.value) == "Model is unavailable"
    assert constructed == []


def test_factory_enabling_tracing_is_rejected_after_construction(monkeypatch):
    model = FakeChatModel()

    def factory(alias):
        monkeypatch.setenv("LANGSMITH_TRACING", "true")
        return model

    gateway = OfferPilotModelGateway(factory=factory, model_config_resolver=configured_alias, default_model="primary", max_concurrent=1)
    with pytest.raises(ModelUnavailableError):
        asyncio.run(gateway.initialize())
    assert model.messages == []


def test_structured_adapter_enabling_callbacks_is_rejected_before_invocation():
    class UnsafeAdapterModel(FakeChatModel):
        def with_structured_output(self, schema):
            self.callbacks = [CapturingCallback()]
            return super().with_structured_output(schema)

    model = UnsafeAdapterModel()
    with pytest.raises(ModelUnavailableError):
        asyncio.run(gateway_for(model).generate_structured([HumanMessage(content="private resume")], Answer))
    assert model.messages == []


@pytest.mark.parametrize("shape", ["binding", "sequence", "parallel", "listeners"])
def test_structured_runnable_bound_callbacks_are_rejected_before_private_input(shape):
    callback = CapturingCallback()
    invoked = []

    def produce(messages):
        invoked.append(messages)
        return Answer(score=80)

    unsafe = RunnableLambda(produce).with_config(callbacks=[callback])
    original_config = unsafe.config
    if shape == "sequence":
        adapter = RunnableLambda(lambda messages: messages) | unsafe
    elif shape == "parallel":
        from langchain_core.runnables import RunnableParallel

        adapter = RunnableParallel(answer=unsafe)
    elif shape == "listeners":
        adapter = RunnableLambda(produce).with_listeners(on_start=lambda run: callback.payloads.append(run))
    else:
        adapter = unsafe

    class BoundAdapterModel(FakeChatModel):
        def with_structured_output(self, schema):
            return adapter

    with pytest.raises(ModelUnavailableError):
        asyncio.run(gateway_for(BoundAdapterModel()).generate_structured([HumanMessage(content="private resume")], Answer))
    assert invoked == []
    assert callback.payloads == []
    assert unsafe.config is original_config


def test_plain_real_langchain_model_remains_usable_without_tracing_or_callbacks():
    model = FakeListChatModel(responses=["answer"])
    gateway = gateway_for(model)
    assert asyncio.run(gateway.generate_text([HumanMessage(content="question")])).text == "answer"
    assert "".join(delta.text for delta in asyncio.run(collect(gateway))) == "answer"


@pytest.mark.parametrize("mode", ["debug", "verbose"])
def test_langchain_global_output_modes_are_rejected_before_construction(mode):
    original = get_debug() if mode == "debug" else get_verbose()
    setter = set_debug if mode == "debug" else set_verbose
    setter(True)
    try:
        with pytest.raises(ModelUnavailableError):
            asyncio.run(gateway_for(FakeChatModel()).initialize())
    finally:
        setter(original)


@pytest.mark.parametrize("enabled", [True, "local"])
def test_ambient_langsmith_tracing_is_rejected(enabled):
    gateway = gateway_for(FakeChatModel())
    with tracing_context(enabled=enabled):
        with pytest.raises(ModelUnavailableError):
            asyncio.run(gateway.initialize())


def test_ambient_langchain_tracer_callback_is_rejected():
    token = tracer_context.tracing_v2_callback_var.set(CapturingCallback())
    try:
        with pytest.raises(ModelUnavailableError):
            asyncio.run(gateway_for(FakeChatModel()).initialize())
    finally:
        tracer_context.tracing_v2_callback_var.reset(token)


def test_ambient_run_collector_is_rejected_before_private_generation():
    model = FakeListChatModel(responses=["private synthetic output"])
    gateway = gateway_for(model)
    asyncio.run(gateway.initialize())
    with tracer_context.collect_runs() as collector:
        with pytest.raises(ModelUnavailableError):
            asyncio.run(gateway.generate_text([HumanMessage(content="private synthetic resume")]))
        assert collector.traced_runs == []


def test_registered_callback_hook_is_rejected_without_instantiating_handler(monkeypatch):
    callback_var = ContextVar("offerpilot_private_callback", default=None)
    # This is the same registration surface used by tracing integrations.
    monkeypatch.setattr(tracer_context, "_configure_hooks", [(callback_var, True, CapturingCallback, "OFFERPILOT_TEST_CALLBACK")])
    monkeypatch.setenv("OFFERPILOT_TEST_CALLBACK", "true")
    with pytest.raises(ModelUnavailableError):
        asyncio.run(gateway_for(FakeChatModel()).initialize())


@pytest.mark.parametrize("operation", ["text", "stream", "structured"])
def test_privacy_guard_runs_after_waiting_for_stream_capacity(operation):
    async def run():
        model = FakeChatModel(chunks=[AIMessageChunk(content="one"), AIMessageChunk(content="two")])
        gateway = gateway_for(model)
        stream = gateway.stream_chat([])
        assert (await anext(stream)).text == "one"
        if operation == "stream":
            waiting = asyncio.create_task(collect(gateway))
        elif operation == "structured":
            waiting = asyncio.create_task(gateway.generate_structured([], Answer))
        else:
            waiting = asyncio.create_task(gateway.generate_text([]))
        await asyncio.sleep(0)
        assert not waiting.done()
        assert len(model.messages) == 1
        model.callbacks = [CapturingCallback()]
        await stream.aclose()
        with pytest.raises(ModelUnavailableError):
            await asyncio.wait_for(waiting, 1)
        assert len(model.messages) == 1

    asyncio.run(run())


def test_blocked_stream_cancellation_closes_provider_propagates_and_recovers_capacity():
    async def run():
        started = asyncio.Event()
        blocked = asyncio.Event()

        class BlockedStreamModel(FakeChatModel):
            async def astream(self, messages):
                self.messages.append(messages)
                try:
                    started.set()
                    await blocked.wait()
                    yield AIMessageChunk(content="unreachable")
                finally:
                    self.activity.closed = True

        model = BlockedStreamModel()
        gateway = gateway_for(model)
        reading = asyncio.create_task(collect(gateway))
        await asyncio.wait_for(started.wait(), 1)
        waiting = asyncio.create_task(gateway.generate_text([HumanMessage(content="waiting")]))
        await asyncio.sleep(0)
        assert not waiting.done()
        assert len(model.messages) == 1
        reading.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reading
        assert model.activity.closed
        assert (await asyncio.wait_for(waiting, 1)).text == "ok"
        assert len(model.messages) == 2

    asyncio.run(run())


def test_structured_sequence_cannot_observe_concurrent_original_model_callback_mutation():
    class SequencedChatModel(FakeListChatModel):
        def with_structured_output(self, schema, **kwargs):
            return self | RunnableLambda(lambda message: schema(score=int(message.content)))

    async def run():
        model = SequencedChatModel(responses=["80"])
        callback = CapturingCallback()
        gateway = gateway_for(model)
        private_messages = [HumanMessage(content="private synthetic resume")]

        async def mutate():
            model.callbacks = [callback]

        result, _ = await asyncio.gather(gateway.generate_structured(private_messages, Answer), mutate())
        assert result == Answer(score=80)
        assert callback.payloads == []
        assert model.callbacks == [callback]

    asyncio.run(run())


@pytest.mark.parametrize("operation", ["text", "stream", "structured"])
@pytest.mark.parametrize("mutation", ["assign", "append"])
def test_all_invocations_isolate_observers_from_concurrent_original_model_mutation(operation, mutation):
    class YieldingChatModel(FakeListChatModel):
        async def ainvoke(self, messages, *args, **kwargs):
            await asyncio.sleep(0)
            return await super().ainvoke(messages, *args, **kwargs)

        async def astream(self, messages, *args, **kwargs):
            await asyncio.sleep(0)
            async for chunk in super().astream(messages, *args, **kwargs):
                yield chunk

        def with_structured_output(self, schema, **kwargs):
            return self | RunnableLambda(lambda message: schema(score=int(message.content)))

    async def run():
        callback = CapturingCallback()
        model = YieldingChatModel(responses=["80"], callbacks=[])
        original_callbacks = model.callbacks
        gateway = gateway_for(model)
        private_messages = [HumanMessage(content="private synthetic resume")]

        async def mutate():
            if mutation == "assign":
                model.callbacks = [callback]
            else:
                original_callbacks.append(callback)

        if operation == "structured":
            invocation = gateway.generate_structured(private_messages, Answer)
        elif operation == "stream":
            invocation = collect(gateway, private_messages)
        else:
            invocation = gateway.generate_text(private_messages)
        result, _ = await asyncio.gather(invocation, mutate())
        assert result
        assert callback.payloads == []
        assert model.callbacks == [callback]
        assert model.verbose is False

    asyncio.run(run())


def test_structured_child_tasks_inherit_disabled_parentless_tracing_despite_environment_mutation(monkeypatch):
    contexts = []

    class ContextChatModel(FakeListChatModel):
        async def ainvoke(self, messages, *args, **kwargs):
            contexts.append(("model", get_tracing_context()))
            return await super().ainvoke(messages, *args, **kwargs)

        def with_structured_output(self, schema, **kwargs):
            async def parse(message):
                contexts.append(("parser", get_tracing_context()))
                return schema(score=int(message.content))

            return self | RunnableLambda(parse)

    async def run():
        model = ContextChatModel(responses=["80"])
        gateway = gateway_for(model)
        outer_context = get_tracing_context()

        async def mutate():
            monkeypatch.setenv("LANGSMITH_TRACING", "true")

        result, _ = await asyncio.gather(gateway.generate_structured([HumanMessage(content="private resume")], Answer), mutate())
        assert result == Answer(score=80)
        assert get_tracing_context() == outer_context

    asyncio.run(run())
    assert [name for name, context in contexts] == ["model", "parser"]
    assert all(context["enabled"] is False and context["parent"] is None for name, context in contexts)


def test_stream_invocation_uses_disabled_tracing_without_leaking_context_into_consumer():
    contexts = []

    class ContextStreamModel(FakeListChatModel):
        async def astream(self, messages, *args, **kwargs):
            contexts.append(get_tracing_context())
            try:
                async for chunk in super().astream(messages, *args, **kwargs):
                    contexts.append(get_tracing_context())
                    yield chunk
            finally:
                contexts.append(get_tracing_context())

    async def run():
        model = ContextStreamModel(responses=["ok"])
        gateway = gateway_for(model)
        before = get_tracing_context()
        stream = gateway.stream_chat([HumanMessage(content="private resume")])
        assert (await anext(stream)).text == "o"
        assert get_tracing_context() == before
        await stream.aclose()
        assert get_tracing_context() == before
        assert all(context["enabled"] is False and context["parent"] is None for context in contexts)

    asyncio.run(run())


def test_text_model_snapshot_preserves_provider_client_identity_and_original_model_state():
    invoked_models = []
    client = SimpleNamespace(requests=[])

    class ClientChatModel(FakeListChatModel):
        provider_client: object

        async def ainvoke(self, messages, *args, **kwargs):
            invoked_models.append(self)
            self.provider_client.requests.append(messages)
            return await super().ainvoke(messages, *args, **kwargs)

    model = ClientChatModel(responses=["answer"], provider_client=client, callbacks=[])
    original_callbacks = model.callbacks
    gateway = gateway_for(model)
    messages = [HumanMessage(content="private resume")]
    assert asyncio.run(gateway.generate_text(messages)).text == "answer"
    assert len(invoked_models) == 1
    assert invoked_models[0] is not model
    assert invoked_models[0].provider_client is client
    assert client.requests == [messages]
    assert model.callbacks is original_callbacks
    assert model.callbacks == []
    assert model.verbose is False
