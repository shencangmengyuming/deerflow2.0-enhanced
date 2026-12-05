"""Immutable gateway outputs and LangChain message normalization."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage


@dataclass(frozen=True)
class ModelUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class ModelDelta:
    text: str = ""
    thinking: str = ""
    usage: ModelUsage | None = None


@dataclass(frozen=True)
class ModelResult:
    text: str
    usage: ModelUsage = field(default_factory=ModelUsage)


def image_message(text: str, images: Sequence[str] = ()) -> HumanMessage:
    """Preserve input ordering using LangChain text and image URL blocks.

    Application services validate permitted MIME types, byte limits and URLs.
    """
    if not images:
        return HumanMessage(content=text)
    return HumanMessage(content=[{"type": "text", "text": text}, *({"type": "image_url", "image_url": {"url": image}} for image in images)])


def has_images(messages: Sequence[BaseMessage]) -> bool:
    return any(isinstance(block, dict) and block.get("type") in {"image", "image_url", "input_image"} for message in messages if isinstance(message.content, list) for block in message.content)


def normalize_output(message: AIMessage) -> ModelDelta:
    """Extract visible text, reasoning and usage without repr of opaque blocks."""
    text = []
    thinking = []
    # content_blocks handles standard reasoning and provider reasoning_content.
    # Native Anthropic thinking blocks can remain wrapped as non_standard.
    for block in message.content_blocks:
        if block.get("type") == "non_standard":
            block = block.get("value", {})
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text" and isinstance(block.get("text"), str):
            text.append(block["text"])
        elif kind in {"reasoning", "thinking"}:
            reasoning = block.get("reasoning") if kind == "reasoning" else block.get("thinking")
            if isinstance(reasoning, str):
                thinking.append(reasoning)
    usage = message.usage_metadata
    if usage is None:
        usage = message.response_metadata.get("token_usage") or message.response_metadata.get("usage")
    normalized_usage = None
    if isinstance(usage, dict):
        normalized_usage = ModelUsage(
            input_tokens=_token_count(usage.get("input_tokens", usage.get("prompt_tokens", 0))),
            output_tokens=_token_count(usage.get("output_tokens", usage.get("completion_tokens", 0))),
        )
    return ModelDelta(text="".join(text), thinking="".join(thinking), usage=normalized_usage)


def _token_count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
