"""Persistent LLM settings with API keys stored in the OS keychain.

On Streamlit Community Cloud (and other hosts without a keychain), configure
secrets instead — see `.streamlit/secrets.toml.example` — and the app loads
the API key from there when keyring is unavailable.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "data" / "llm_config.json"
KEYRING_SERVICE = "BOL PDF Analyzer"
KEYRING_ACCOUNT = "llm-api-key"


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "claude"
    model: str = ""
    api_key: str = ""


def _keyring():
    try:
        import keyring
    except ImportError as exc:  # pragma: no cover - dependency error in deployment
        raise RuntimeError(
            "Instala `keyring` para guardar la API key de forma segura."
        ) from exc
    return keyring


def _normalize_provider(value: object, default: str = "claude") -> str:
    provider = str(value or default).strip().lower()
    return provider if provider in ("claude", "gpt") else default


def api_key_from_mapping(secrets: Mapping[str, object] | None) -> str:
    """Read an API key from a secrets-like mapping or environment variables."""
    if secrets is not None:
        llm = secrets.get("llm")
        if isinstance(llm, Mapping):
            for key in ("api_key", "token", "key"):
                value = str(llm.get(key) or "").strip()
                if value:
                    return value
        for key in ("LLM_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
            value = str(secrets.get(key) or "").strip()
            if value:
                return value
    for key in ("LLM_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        value = str(os.environ.get(key) or "").strip()
        if value:
            return value
    return ""


def provider_model_from_mapping(
    secrets: Mapping[str, object] | None,
) -> tuple[str, str]:
    """Optional provider/model overrides from secrets or environment."""
    provider = ""
    model = ""
    if secrets is not None:
        llm = secrets.get("llm")
        if isinstance(llm, Mapping):
            provider = str(llm.get("provider") or "").strip().lower()
            model = str(llm.get("model") or "").strip()
        if not provider:
            provider = str(secrets.get("LLM_PROVIDER") or "").strip().lower()
        if not model:
            model = str(secrets.get("LLM_MODEL") or "").strip()
    if not provider:
        provider = str(os.environ.get("LLM_PROVIDER") or "").strip().lower()
    if not model:
        model = str(os.environ.get("LLM_MODEL") or "").strip()
    if provider and provider not in ("claude", "gpt"):
        provider = ""
    return provider, model


def load_llm_config(
    path: Path | None = None,
    secrets: Mapping[str, object] | None = None,
) -> LLMConfig:
    path = path or DEFAULT_CONFIG_PATH
    provider = "claude"
    model = ""
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            provider = _normalize_provider(data.get("provider"), provider)
            model = str(data.get("model") or "").strip()
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    api_key = ""
    try:
        api_key = _keyring().get_password(KEYRING_SERVICE, KEYRING_ACCOUNT) or ""
    except Exception:  # noqa: BLE001 - unavailable keychain must not break startup
        api_key = ""

    if not api_key:
        api_key = api_key_from_mapping(secrets)

    secret_provider, secret_model = provider_model_from_mapping(secrets)
    if secret_provider:
        provider = secret_provider
    if secret_model:
        model = secret_model

    return LLMConfig(provider=provider, model=model, api_key=api_key)


def save_llm_config(
    provider: str,
    model: str,
    api_key: str,
    path: Path | None = None,
) -> LLMConfig:
    path = path or DEFAULT_CONFIG_PATH
    provider = _normalize_provider(provider)
    model = model.strip()
    api_key = api_key.strip()
    if provider not in ("claude", "gpt"):
        raise ValueError("Proveedor debe ser 'claude' o 'gpt'.")
    if not model:
        raise ValueError("El modelo no puede estar vacío.")
    if not api_key:
        raise ValueError("La API key no puede estar vacía.")

    try:
        _keyring().set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, api_key)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "No se pudo guardar la API key en el keychain del sistema. "
            "En Streamlit Cloud configura [llm] api_key en Secrets "
            "(App settings → Secrets) en lugar del botón Guardar."
        ) from exc

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"provider": provider, "model": model}, indent=2),
        encoding="utf-8",
    )
    return LLMConfig(provider=provider, model=model, api_key=api_key)


def clear_llm_config(path: Path | None = None) -> None:
    path = path or DEFAULT_CONFIG_PATH
    if path.exists():
        path.unlink()
    try:
        _keyring().delete_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    except Exception:  # noqa: BLE001 - missing entry/backend is already cleared
        pass
