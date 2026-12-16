from __future__ import annotations

import json
import os
import tempfile
import unittest

from app.db import init_storage
from app.secrets import (
    get_public_settings,
    load_secrets,
    secrets_file_path,
    update_settings,
)


class SecretSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("AI_COLLAB_DATA_DIR")
        os.environ["AI_COLLAB_DATA_DIR"] = self._tmp.name
        init_storage()

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("AI_COLLAB_DATA_DIR", None)
        else:
            os.environ["AI_COLLAB_DATA_DIR"] = self._old_env
        self._tmp.cleanup()

    def test_roundtrip_is_encrypted_and_masked(self) -> None:
        deepseek_key = "test-deepseek-key-placeholder"
        doubao_key = "ark-test-key-abcdef"
        status = update_settings(
            {
                "deepseek": {
                    "api_key": deepseek_key,
                    "base_url": "https://api.deepseek.com",
                    "chat_model": "deepseek-chat",
                    "reasoner_model": "deepseek-reasoner",
                },
                "doubao": {
                    "api_key": doubao_key,
                    "base_url": "https://ark.cn-beijing.volces.com/api/v3",
                    "chat_model": "ep-text",
                    "image_model": "ep-image",
                    "video_model": "ep-video",
                },
            }
        )
        self.assertTrue(status["deepseek"]["configured"])
        self.assertTrue(status["doubao"]["configured"])
        self.assertEqual("deepseek-chat", status["deepseek"]["chat_model"])
        self.assertEqual("free_only", status["doubao"]["quota_mode"])
        self.assertNotIn(deepseek_key, json.dumps(status))
        self.assertNotIn(doubao_key, json.dumps(status))

        encrypted = secrets_file_path().read_bytes()
        self.assertNotIn(deepseek_key.encode(), encrypted)
        self.assertNotIn(doubao_key.encode(), encrypted)

        stored = load_secrets()
        self.assertEqual(deepseek_key, stored["deepseek"]["api_key"])
        self.assertEqual(doubao_key, stored["doubao"]["api_key"])

    def test_blank_key_preserves_existing_secret_and_updates_models(self) -> None:
        update_settings({"deepseek": {"api_key": "test-original-key-placeholder", "chat_model": "old-model"}})
        update_settings({"deepseek": {"api_key": "", "chat_model": "new-model"}})
        stored = load_secrets()
        self.assertEqual("test-original-key-placeholder", stored["deepseek"]["api_key"])
        self.assertEqual("new-model", stored["deepseek"]["chat_model"])
        public = get_public_settings()
        self.assertTrue(public["deepseek"]["configured"])
        self.assertNotIn("api_key", public["deepseek"])

    def test_doubao_quota_mode_defaults_to_free_only(self) -> None:
        update_settings({"doubao": {"api_key": "ark-key", "quota_mode": "paid_allowed"}})
        self.assertEqual("paid_allowed", get_public_settings()["doubao"]["quota_mode"])
        update_settings({"doubao": {"quota_mode": "something_else"}})
        self.assertEqual("free_only", get_public_settings()["doubao"]["quota_mode"])


if __name__ == "__main__":
    unittest.main()
