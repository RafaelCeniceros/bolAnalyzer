"""LLM client wrappers for OpenAI and Anthropic with JSON responses."""

from __future__ import annotations

import json
import re
from typing import Any


DEFAULT_MODELS = {
    "gpt": "gpt-4o",
    "claude": "claude-sonnet-4-5",
}


def _extract_json(text: str) -> Any:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"(\[.*\]|\{.*\})", text, re.DOTALL)
        if match:
            return json.loads(match.group(1))
        raise


class LLMClient:
    def __init__(self, provider: str, api_key: str, model: str | None = None) -> None:
        self.provider = provider.lower().strip()
        if self.provider not in ("gpt", "claude", "openai", "anthropic"):
            raise ValueError("Proveedor debe ser 'gpt' o 'claude'.")
        if self.provider == "openai":
            self.provider = "gpt"
        if self.provider == "anthropic":
            self.provider = "claude"
        self.api_key = api_key.strip()
        if not self.api_key:
            raise ValueError("API key vacía.")
        self.model = model or DEFAULT_MODELS[self.provider]

    def complete_json(self, system: str, user: str) -> Any:
        raw = self._complete(system=system, user=user)
        return _extract_json(raw)

    def _complete(self, system: str, user: str) -> str:
        if self.provider == "gpt":
            return self._complete_openai(system, user)
        return self._complete_anthropic(system, user)

    def _complete_openai(self, system: str, user: str) -> str:
        from openai import OpenAI

        client = OpenAI(api_key=self.api_key)
        response = client.chat.completions.create(
            model=self.model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        content = response.choices[0].message.content
        if not content:
            raise RuntimeError("Respuesta vacía de OpenAI.")
        return content

    def _complete_anthropic(self, system: str, user: str) -> str:
        from anthropic import Anthropic

        client = Anthropic(api_key=self.api_key)
        response = client.messages.create(
            model=self.model,
            max_tokens=8192,
            temperature=0,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        parts = []
        for block in response.content:
            if getattr(block, "type", None) == "text":
                parts.append(block.text)
        text = "".join(parts).strip()
        if not text:
            raise RuntimeError("Respuesta vacía de Anthropic.")
        return text
