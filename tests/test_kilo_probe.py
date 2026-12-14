"""Offline regression tests for the keyless Kilo model probe."""
import unittest

from scripts.probe_kilo_free import free_models, pick_deepseek


class KiloProbeTests(unittest.TestCase):
    def test_only_explicitly_free_models_are_selected(self):
        payload = {"data": [
            {"id": "deepseek/v4", "isFree": False},
            {"id": "kilo-auto/free", "isFree": True},
            {"id": "deepseek/v3", "isFree": True},
            {"id": "unknown"},
        ]}
        self.assertEqual(free_models(payload),
                         ["kilo-auto/free", "deepseek/v3"])

    def test_no_free_deepseek_returns_none(self):
        models = free_models({"data": [
            {"id": "deepseek/v4", "isFree": False},
            {"id": "kilo-auto/free", "isFree": True},
        ]})
        self.assertIsNone(pick_deepseek(models))

    def test_malformed_catalog_is_empty(self):
        self.assertEqual(free_models({"raw_excerpt": "not json"}), [])
        self.assertEqual(free_models({"data": {}}), [])

    def test_prefers_chat_deepseek_if_available(self):
        ids = ["deepseek/v3", "deepseek/v4-chat", "other/free"]
        self.assertEqual(pick_deepseek(ids), "deepseek/v4-chat")


if __name__ == "__main__":
    unittest.main()
