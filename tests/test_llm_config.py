from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.llm_config import clear_llm_config, load_llm_config, save_llm_config


class LLMConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "llm_config.json"
        self.keyring = Mock()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_save_and_load_separates_key_from_json(self):
        self.keyring.get_password.return_value = "secret-key"
        with patch("src.llm_config._keyring", return_value=self.keyring):
            saved = save_llm_config("gpt", "gpt-test", "secret-key", self.path)
            loaded = load_llm_config(self.path)

        self.assertEqual(saved.provider, "gpt")
        self.assertEqual(loaded.model, "gpt-test")
        self.assertEqual(loaded.api_key, "secret-key")
        self.assertNotIn("secret-key", self.path.read_text(encoding="utf-8"))
        self.keyring.set_password.assert_called_once()

    def test_clear_removes_file_and_keyring_entry(self):
        self.path.write_text("{}", encoding="utf-8")
        with patch("src.llm_config._keyring", return_value=self.keyring):
            clear_llm_config(self.path)
        self.assertFalse(self.path.exists())
        self.keyring.delete_password.assert_called_once()


if __name__ == "__main__":
    unittest.main()
