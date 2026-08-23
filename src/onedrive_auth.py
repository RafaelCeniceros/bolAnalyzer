"""Tenant-scoped Microsoft identity authentication for OneDrive."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

GRAPH_SCOPES = ["Files.Read"]
DEFAULT_CACHE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "onedrive_token_cache.bin"
)


class OneDriveAuthError(RuntimeError):
    """Raised when Microsoft authentication cannot be completed safely."""


@dataclass(frozen=True)
class OneDriveConfig:
    client_id: str
    tenant_id: str

    @property
    def authority(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}"

    @classmethod
    def from_sources(
        cls, secrets: Mapping[str, Any] | None = None
    ) -> "OneDriveConfig | None":
        section: Mapping[str, Any] = {}
        if secrets:
            candidate = secrets.get("onedrive", {})
            if isinstance(candidate, Mapping):
                section = candidate
        client_id = str(
            section.get("client_id") or os.getenv("ONEDRIVE_CLIENT_ID") or ""
        ).strip()
        tenant_id = str(
            section.get("tenant_id") or os.getenv("ONEDRIVE_TENANT_ID") or ""
        ).strip()
        if not client_id or not tenant_id:
            return None
        return cls(client_id=client_id, tenant_id=tenant_id)


class OneDriveAuth:
    """MSAL public-client device flow with platform-encrypted persistence."""

    def __init__(
        self,
        config: OneDriveConfig,
        cache_path: Path | None = None,
        *,
        app: Any | None = None,
    ) -> None:
        self.config = config
        self.cache_path = cache_path or DEFAULT_CACHE_PATH
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)

        if app is not None:
            self.app = app
            return

        try:
            import msal
            from msal_extensions import PersistedTokenCache, build_encrypted_persistence

            persistence = build_encrypted_persistence(str(self.cache_path))
            cache = PersistedTokenCache(persistence)
            self.app = msal.PublicClientApplication(
                client_id=config.client_id,
                authority=config.authority,
                token_cache=cache,
            )
        except Exception as exc:  # noqa: BLE001
            raise OneDriveAuthError(
                "Encrypted Microsoft token storage is unavailable on this computer. "
                "No plaintext token cache was created."
            ) from exc

    def accounts(self) -> list[dict[str, Any]]:
        return list(self.app.get_accounts() or [])

    def signed_in_account(self) -> dict[str, Any] | None:
        accounts = self.accounts()
        return accounts[0] if accounts else None

    def account_name(self) -> str:
        account = self.signed_in_account() or {}
        return str(
            account.get("username")
            or account.get("name")
            or account.get("home_account_id")
            or ""
        )

    def acquire_token_silent(self) -> str | None:
        account = self.signed_in_account()
        if not account:
            return None
        result = self.app.acquire_token_silent(GRAPH_SCOPES, account=account)
        if result and result.get("access_token"):
            return str(result["access_token"])
        return None

    def start_device_flow(self) -> dict[str, Any]:
        flow = self.app.initiate_device_flow(scopes=GRAPH_SCOPES)
        if "user_code" not in flow:
            raise OneDriveAuthError(self._error_message(flow, "Could not start sign-in."))
        return flow

    def complete_device_flow(self, flow: Mapping[str, Any]) -> dict[str, Any]:
        result = self.app.acquire_token_by_device_flow(dict(flow))
        if not result or "access_token" not in result:
            raise OneDriveAuthError(
                self._error_message(result or {}, "Microsoft sign-in failed.")
            )
        return dict(result)

    def access_token(self) -> str:
        token = self.acquire_token_silent()
        if not token:
            raise OneDriveAuthError("Microsoft sign-in is required.")
        return token

    def sign_out(self) -> None:
        for account in self.accounts():
            self.app.remove_account(account)

    @staticmethod
    def _error_message(result: Mapping[str, Any], fallback: str) -> str:
        return str(
            result.get("error_description")
            or result.get("error")
            or result.get("message")
            or fallback
        )
