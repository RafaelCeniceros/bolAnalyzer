"""Persistent LLM settings with API keys stored in the OS keychain."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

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
        raise RuntimeError("Instala `keyring` para guardar la API key de forma segura.") from exc
    return keyring


def load_llm_config(path: Path | None = None) -> LLMConfig:
    path = path or DEFAULT_CONFIG_PATH
    provider = "claude"
    model = ""
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            provider = str(data.get("provider") or provider).strip().lower()
            model = str(data.get("model") or "").strip()
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    try:
        api_key = _keyring().get_password(KEYRING_SERVICE, KEYRING_ACCOUNT) or ""
    except Exception:  # noqa: BLE001 - unavailable keychain must not break startup
        api_key = ""
    if provider not in ("claude", "gpt"):
        provider = "claude"
    return LLMConfig(provider=provider, model=model, api_key=api_key)


def save_llm_config(
    provider: str,
    model: str,
    api_key: str,
    path: Path | None = None,
) -> LLMConfig:
    path = path or DEFAULT_CONFIG_PATH
    provider = provider.strip().lower()
    model = model.strip()
    api_key = api_key.strip()
    if provider not in ("claude", "gpt"):
        raise ValueError("Proveedor debe ser 'claude' o 'gpt'.")
    if not model:
        raise ValueError("El modelo no puede estar vacío.")
    if not api_key:
        raise ValueError("La API key no puede estar vacía.")
    _keyring().set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, api_key)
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
