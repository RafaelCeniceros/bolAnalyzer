from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from pypdf import PdfWriter

from src.catalog import load_catalog
from src.onedrive_auth import OneDriveAuth, OneDriveAuthError, OneDriveConfig
from src.onedrive_client import (
    MAX_FILE_BYTES,
    DriveItem,
    NamedBytesIO,
    OneDriveClient,
    OneDriveGraphError,
)
from src.pdf_extract import extract_pdf_text


class FakeAuthApp:
    def __init__(self) -> None:
        self.account = {"username": "analyst@example.com"}
        self.removed: list[dict[str, str]] = []

    def get_accounts(self):
        return [self.account] if self.account else []

    def acquire_token_silent(self, scopes, account):
        return {"access_token": "silent-token"}

    def initiate_device_flow(self, scopes):
        return {"user_code": "ABCD-EFGH", "verification_uri": "https://example.test"}

    def acquire_token_by_device_flow(self, flow):
        return {"access_token": "device-token"}

    def remove_account(self, account):
        self.removed.append(account)
        self.account = None


class FakeResponse:
    def __init__(
        self,
        status_code=200,
        *,
        payload=None,
        content=b"",
        headers=None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.content = content
        self.headers = headers or {}

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


class OneDriveAuthTests(unittest.TestCase):
    def test_config_reads_mapping(self):
        config = OneDriveConfig.from_sources(
            {"onedrive": {"client_id": "client", "tenant_id": "tenant"}}
        )
        self.assertEqual(config.client_id, "client")
        self.assertEqual(config.authority, "https://login.microsoftonline.com/tenant")

    def test_silent_token_and_sign_out(self):
        fake = FakeAuthApp()
        with tempfile.TemporaryDirectory() as directory:
            auth = OneDriveAuth(
                OneDriveConfig("client", "tenant"),
                Path(directory) / "cache",
                app=fake,
            )
            self.assertEqual(auth.acquire_token_silent(), "silent-token")
            self.assertEqual(auth.account_name(), "analyst@example.com")
            auth.sign_out()
            self.assertEqual(fake.removed, [{"username": "analyst@example.com"}])
            self.assertIsNone(auth.signed_in_account())

    def test_device_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            auth = OneDriveAuth(
                OneDriveConfig("client", "tenant"),
                Path(directory) / "cache",
                app=FakeAuthApp(),
            )
            flow = auth.start_device_flow()
            self.assertEqual(flow["user_code"], "ABCD-EFGH")
            self.assertEqual(
                auth.complete_device_flow(flow)["access_token"], "device-token"
            )

    def test_missing_account_requires_sign_in(self):
        fake = FakeAuthApp()
        fake.account = None
        with tempfile.TemporaryDirectory() as directory:
            auth = OneDriveAuth(
                OneDriveConfig("client", "tenant"),
                Path(directory) / "cache",
                app=fake,
            )
            with self.assertRaises(OneDriveAuthError):
                auth.access_token()


class OneDriveClientTests(unittest.TestCase):
    def test_list_children_paginates_and_sorts(self):
        first = FakeResponse(
            payload={
                "value": [
                    {"id": "2", "name": "z.pdf", "size": 20, "file": {}},
                    {"id": "1", "name": "Docs", "size": 0, "folder": {}},
                ],
                "@odata.nextLink": "https://graph.test/page2",
            }
        )
        second = FakeResponse(
            payload={
                "value": [
                    {"id": "3", "name": "a.xlsx", "size": 10, "file": {}},
                ]
            }
        )
        session = FakeSession([first, second])
        client = OneDriveClient(lambda: "token", session=session)
        items = client.list_children()
        self.assertEqual([item.name for item in items], ["Docs", "a.xlsx", "z.pdf"])
        self.assertEqual(len(session.calls), 2)
        self.assertIsNone(session.calls[1][1]["params"])

    def test_extension_filter_keeps_folders(self):
        items = [
            DriveItem("1", "Folder", 0, "", True),
            DriveItem("2", "bol.pdf", 1, "", False),
            DriveItem("3", "notes.txt", 1, "", False),
        ]
        filtered = OneDriveClient.filter_files(items, ("pdf",))
        self.assertEqual([item.name for item in filtered], ["Folder", "bol.pdf"])

    def test_download_returns_named_stream(self):
        session = FakeSession([FakeResponse(content=b"pdf-bytes")])
        client = OneDriveClient(lambda: "token", session=session)
        stream = client.download(DriveItem("1", "bol.pdf", 9, "", False))
        self.assertIsInstance(stream, NamedBytesIO)
        self.assertEqual(stream.name, "bol.pdf")
        self.assertEqual(stream.read(), b"pdf-bytes")

    def test_rejects_oversized_file_before_request(self):
        session = FakeSession([])
        client = OneDriveClient(lambda: "token", session=session)
        with self.assertRaises(OneDriveGraphError):
            client.download(
                DriveItem("1", "large.pdf", MAX_FILE_BYTES + 1, "", False)
            )
        self.assertEqual(session.calls, [])

    def test_named_streams_work_with_existing_parsers(self):
        catalog = pd.DataFrame(
            [{"Supplier": "OLIN", "Commodity": "SODIUM", "Shipper": "OLIN"}]
        )
        excel = io.BytesIO()
        catalog.to_excel(excel, index=False)
        loaded = load_catalog(NamedBytesIO(excel.getvalue(), "catalog.xlsx"), "catalog.xlsx")
        self.assertEqual(loaded.iloc[0]["Supplier"], "OLIN")

        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        pdf = io.BytesIO()
        writer.write(pdf)
        extracted = extract_pdf_text(NamedBytesIO(pdf.getvalue(), "bol.pdf"))
        self.assertEqual(extracted.page_count, 1)


if __name__ == "__main__":
    unittest.main()
