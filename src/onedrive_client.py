"""Read-only Microsoft Graph client for browsing OneDrive."""

from __future__ import annotations

import io
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import requests

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
MAX_FILE_BYTES = 200 * 1024 * 1024


class OneDriveGraphError(RuntimeError):
    """A safe user-facing Microsoft Graph error."""


class NamedBytesIO(io.BytesIO):
    """BytesIO carrying the filename expected by existing parsers."""

    def __init__(self, content: bytes, name: str) -> None:
        super().__init__(content)
        self.name = name


@dataclass(frozen=True)
class DriveItem:
    id: str
    name: str
    size: int
    modified_at: str
    is_folder: bool
    web_url: str = ""

    @property
    def extension(self) -> str:
        return Path(self.name).suffix.lower()

    @classmethod
    def from_graph(cls, data: dict[str, Any]) -> "DriveItem":
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or ""),
            size=int(data.get("size") or 0),
            modified_at=str(data.get("lastModifiedDateTime") or ""),
            is_folder="folder" in data,
            web_url=str(data.get("webUrl") or ""),
        )


class OneDriveClient:
    def __init__(
        self,
        token_provider: Callable[[], str],
        *,
        session: requests.Session | Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.token_provider = token_provider
        self.session = session or requests.Session()
        self.sleep = sleep

    def list_children(self, folder_id: str | None = None) -> list[DriveItem]:
        if folder_id:
            url = f"{GRAPH_BASE_URL}/me/drive/items/{folder_id}/children"
        else:
            url = f"{GRAPH_BASE_URL}/me/drive/root/children"
        params: dict[str, str] | None = {
            "$select": "id,name,size,lastModifiedDateTime,folder,file,webUrl",
            "$top": "200",
        }
        items: list[DriveItem] = []
        while url:
            payload = self._get_json(url, params=params)
            items.extend(
                DriveItem.from_graph(item)
                for item in payload.get("value", [])
                if item.get("id") and item.get("name")
            )
            url = str(payload.get("@odata.nextLink") or "")
            params = None
        return sorted(items, key=lambda item: (not item.is_folder, item.name.casefold()))

    @staticmethod
    def filter_files(
        items: Iterable[DriveItem], extensions: Iterable[str]
    ) -> list[DriveItem]:
        allowed = {
            extension.lower()
            if extension.startswith(".")
            else f".{extension.lower()}"
            for extension in extensions
        }
        return [
            item
            for item in items
            if item.is_folder or item.extension in allowed
        ]

    def download(self, item: DriveItem) -> NamedBytesIO:
        if item.is_folder:
            raise OneDriveGraphError("A folder cannot be downloaded as a file.")
        if item.size > MAX_FILE_BYTES:
            raise OneDriveGraphError(
                f"{item.name} exceeds the 200 MB per-file limit."
            )
        url = f"{GRAPH_BASE_URL}/me/drive/items/{item.id}/content"
        response = self._request(url)
        content = bytes(response.content)
        if len(content) > MAX_FILE_BYTES:
            raise OneDriveGraphError(
                f"{item.name} exceeds the 200 MB per-file limit."
            )
        return NamedBytesIO(content, item.name)

    def _get_json(
        self, url: str, params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        response = self._request(url, params=params)
        try:
            payload = response.json()
        except ValueError as exc:
            raise OneDriveGraphError("Microsoft Graph returned invalid data.") from exc
        if not isinstance(payload, dict):
            raise OneDriveGraphError("Microsoft Graph returned an unexpected response.")
        return payload

    def _request(
        self, url: str, params: dict[str, str] | None = None
    ) -> requests.Response | Any:
        headers = {"Authorization": f"Bearer {self.token_provider()}"}
        try:
            response = self.session.get(
                url, headers=headers, params=params, timeout=30, allow_redirects=True
            )
            if response.status_code == 429:
                retry_after = min(float(response.headers.get("Retry-After", "1")), 10.0)
                self.sleep(retry_after)
                response = self.session.get(
                    url,
                    headers=headers,
                    params=params,
                    timeout=30,
                    allow_redirects=True,
                )
        except requests.RequestException as exc:
            raise OneDriveGraphError(
                "Could not reach Microsoft Graph. Check the network connection."
            ) from exc

        if response.status_code == 401:
            raise OneDriveGraphError(
                "The Microsoft session expired. Sign out and sign in again."
            )
        if response.status_code == 403:
            raise OneDriveGraphError(
                "Microsoft denied file access. Confirm delegated Files.Read permission."
            )
        if response.status_code == 429:
            raise OneDriveGraphError(
                "Microsoft is temporarily limiting requests. Try again shortly."
            )
        if not 200 <= response.status_code < 300:
            raise OneDriveGraphError(
                f"OneDrive request failed (HTTP {response.status_code})."
            )
        return response
