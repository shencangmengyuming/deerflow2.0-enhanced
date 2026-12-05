"""DeerFlow model client wrapper."""

from typing import Any


class DeerFlowModelClient:
    """
    Wrapper for DeerFlow model client.
    Provides unified interface for LLM calls.
    """

    def __init__(self, model_name: str = "gpt-4"):
        self.model_name = model_name
        self._model = None

    async def _get_model(self):
        """Lazy load model from DeerFlow factory."""
        if self._model is None:
            try:
                # Try to import DeerFlow model factory
                from deerflow.agents.model_factory import get_model_factory

                factory = get_model_factory()
                self._model = await factory.get_model(self.model_name)
            except ImportError:
                # Fallback to mock if DeerFlow not available
                from app.offerpilot.infrastructure.llm.mock_client import MockModelClient

                self._model = MockModelClient()
        return self._model

    async def structured_generate(
        self,
        prompt: str,
        schema: dict,
        temperature: float = 0.7,
        max_tokens: int = 2000,
    ) -> dict:
        """
        Generate structured output matching schema.

        Args:
            prompt: Input prompt
            schema: JSON schema for output
            temperature: Sampling temperature
            max_tokens: Max tokens to generate

        Returns:
            Dict matching schema
        """
        model = await self._get_model()

        # DeerFlow structured generation
        if hasattr(model, "structured_generate"):
            return await model.structured_generate(
                prompt=prompt,
                schema=schema,
                temperature=temperature,
                max_tokens=max_tokens,
            )

        # Fallback: regular generation + JSON parsing
        response = await model.generate(
            prompt=f"{prompt}\n\nOutput JSON matching schema:\n{schema}",
            temperature=temperature,
            max_tokens=max_tokens,
        )

        # Parse JSON from response
        import json
        import re

        text = response.get("text", "")
        # Extract JSON from markdown code blocks if present
        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if json_match:
            text = json_match.group(1)

        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Return empty dict matching schema structure
            return self._empty_response_for_schema(schema)

    async def generate(
        self,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: int = 1000,
    ) -> dict:
        """
        Generate unstructured text.

        Args:
            prompt: Input prompt
            temperature: Sampling temperature
            max_tokens: Max tokens to generate

        Returns:
            Dict with 'text' key
        """
        model = await self._get_model()

        if hasattr(model, "generate"):
            return await model.generate(
                prompt=prompt,
                temperature=temperature,
                max_tokens=max_tokens,
            )

        # Fallback
        return {"text": "LLM generation not available"}

    def _empty_response_for_schema(self, schema: dict) -> dict:
        """Create empty response matching schema."""
        result = {}
        properties = schema.get("properties", {})

        for key, prop in properties.items():
            prop_type = prop.get("type", "string")
            if prop_type == "string":
                result[key] = ""
            elif prop_type == "integer":
                result[key] = 0
            elif prop_type == "number":
                result[key] = 0.0
            elif prop_type == "boolean":
                result[key] = False
            elif prop_type == "array":
                result[key] = []
            elif prop_type == "object":
                result[key] = {}

        return result
