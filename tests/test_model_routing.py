"""Regression: retired Muse is never selected; NVIDIA routes to Kilo Auto."""
import unittest
import urllib.error
from unittest.mock import patch

from src import editorial_digest as editorial
from src.ai_providers import KILO_MODEL, ALLOWED_KEYLESS_MODELS


class ModelRouteTests(unittest.TestCase):
    def setUp(self):
        self.metrics = {"calls": 0, "latencies": []}

    def test_unconfigured_default_avoids_kilo_auto(self):
        # Auto Free can dynamically select a model the user excluded.
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": ""}), \
             patch.object(editorial, "_request_parsed_nvidia",
                          return_value={"ok": True}) as n, \
             patch.object(editorial, "request_kilo") as k:
            # Empty env is an invalid override; actual default is unset.
            with self.assertRaisesRegex(ValueError, "Unsupported AI_PRIMARY_PROVIDER"):
                editorial._request_parsed_ai([], 150, self.metrics, "draft")
        with patch.dict("os.environ", {}, clear=True), \
             patch.object(editorial, "_request_parsed_nvidia",
                          return_value={"ok": True}) as n, \
             patch.object(editorial, "request_kilo") as k:
            self.assertEqual(editorial._request_parsed_ai([], 150, self.metrics, "draft"),
                             {"ok": True})
        n.assert_called_once()
        k.assert_not_called()

    def test_default_nvidia_first(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "nvidia"}), \
             patch.object(editorial, "_request_parsed_nvidia", return_value={"ok": 1}) as n, \
             patch.object(editorial, "request_kilo") as k:
            self.assertEqual(editorial._request_parsed_ai([], 200, self.metrics, "shortlist"), {"ok": 1})
        n.assert_called_once()
        k.assert_not_called()

    def test_nvidia_failure_uses_kilo_auto(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "nvidia"}), \
             patch.object(editorial, "_request_parsed_nvidia",
                          side_effect=RuntimeError("All NVIDIA models unavailable")) as n, \
             patch.object(editorial, "request_kilo",
                          return_value='{"selected":[]}') as k:
            result = editorial._request_parsed_ai([], 200, self.metrics, "shortlist")
        self.assertEqual(result, {"selected": []})
        n.assert_called_once()
        self.assertEqual(k.call_args.kwargs["model"], KILO_MODEL)

    def test_kilo_first_legacy_override(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "kilo"}), \
             patch.object(editorial, "request_kilo",
                          return_value='{"ok":true}') as k, \
             patch.object(editorial, "_request_parsed_nvidia") as n:
            self.assertEqual(editorial._request_parsed_ai([], 200, self.metrics, "draft"),
                             {"ok": True})
        k.assert_called_once()
        n.assert_not_called()

    def test_muse_neither_allowed_nor_configured(self):
        self.assertNotIn("meta/muse-ember-1.1:free", ALLOWED_KEYLESS_MODELS)
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "muse"}):
            with self.assertRaisesRegex(ValueError, "Unsupported AI_PRIMARY_PROVIDER"):
                editorial._request_parsed_ai([], 200, self.metrics, "draft")

    def test_nvidia_only_emergency_mode(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "nvidia_only"}), \
             patch.object(editorial, "_request_parsed_nvidia",
                          side_effect=RuntimeError("down")), \
             patch.object(editorial, "request_kilo") as k:
            with self.assertRaisesRegex(RuntimeError, "down"):
                editorial._request_parsed_ai([], 200, self.metrics, "shortlist")
        k.assert_not_called()


if __name__ == "__main__":
    unittest.main()
