"""Provider routing and Kilo keyless transport regression tests."""
from __future__ import annotations

import io
import json
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

from src import editorial_digest as editorial
from src.ai_providers import request_kilo


class ProviderRoutingTests(unittest.TestCase):
    def setUp(self):
        self.metrics = {"calls": 0, "latencies": []}

    def test_default_is_kilo_and_nvidia_is_not_used_on_valid_json(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "kilo"}), \
             patch.object(editorial, "request_kilo",
                          return_value='{"selected":[1]}') as kilo, \
             patch.object(editorial, "_request_parsed_nvidia") as nvidia:
            result = editorial._request_parsed_ai([], 100, self.metrics, "shortlist")
        self.assertEqual(result, {"selected": [1]})
        kilo.assert_called_once()
        nvidia.assert_not_called()

    def test_kilo_invalid_json_uses_nvidia(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "kilo"}), \
             patch.object(editorial, "request_kilo", return_value="not json"), \
             patch.object(editorial, "_request_parsed_nvidia",
                          return_value={"selected": []}) as nvidia:
            result = editorial._request_parsed_ai([], 100, self.metrics, "shortlist")
        self.assertEqual(result, {"selected": []})
        nvidia.assert_called_once()

    def test_kilo_http_429_falls_back_without_waiting(self):
        err = urllib.error.HTTPError("https://example.com", 429, "Rate limited", {}, None)
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "kilo"}), \
             patch.object(editorial, "request_kilo", side_effect=err), \
             patch.object(editorial, "_request_parsed_nvidia",
                          return_value={"ok": True}) as nvidia, \
             patch.object(editorial.time, "sleep") as sleeper:
            result = editorial._request_parsed_ai([], 100, self.metrics, "stock_verify")
        self.assertTrue(result["ok"])
        nvidia.assert_called_once()
        sleeper.assert_not_called()

    def test_nvidia_only_avoids_kilo(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "nvidia"}), \
             patch.object(editorial, "request_kilo") as kilo, \
             patch.object(editorial, "_request_parsed_nvidia",
                          return_value={"ok": True}) as nvidia:
            editorial._request_parsed_ai([], 100, self.metrics, "draft")
        kilo.assert_not_called()
        nvidia.assert_called_once()

    def test_invalid_provider_configuration_is_error_not_silent_fallback(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "unknown"}):
            with self.assertRaisesRegex(ValueError, "Unsupported AI_PRIMARY_PROVIDER"):
                editorial._request_parsed_ai([], 100, self.metrics, "draft")


class KiloTransportTests(unittest.TestCase):
    def setUp(self):
        self.metrics = {"calls": 0, "latencies": []}

    def test_keyless_json_request_and_result(self):
        reply = {"choices": [{"message": {"content": '{"ok":true}'},
                              "finish_reason": "stop"}]}
        responses = []
        class FakeResponse:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return False
            def read(self, *_):
                return json.dumps(reply).encode("utf-8")
        def opener(request, timeout):
            responses.append((request, timeout))
            return FakeResponse()
        with patch.dict("os.environ", {"KILO_MODEL": "kilo-auto/free",
                                       "KILO_BASE_URL": "https://example.com/v1"}, clear=False):
            answer = request_kilo(
                [{"role": "user", "content": "測試"}], 300, self.metrics,
                opener=opener,
            )
        self.assertEqual(answer, '{"ok":true}')
        request, _ = responses[0]
        self.assertEqual(request.full_url, "https://example.com/v1/chat/completions")
        self.assertNotIn("Authorization", request.headers)
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["model"], "kilo-auto/free")
        self.assertEqual(payload["stream"], False)
        self.assertEqual(self.metrics["calls"], 1)

    def test_rejects_other_models_without_a_key(self):
        with patch.dict("os.environ", {"KILO_MODEL": "deepseek/some-paid-model"}):
            with self.assertRaisesRegex(ValueError, "verified keyless Kilo allowlist"):
                request_kilo([], 100, self.metrics)
        self.assertEqual(self.metrics["calls"], 0)

    def test_empty_content_is_not_treated_as_success(self):
        reply = {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}
        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self, *_): return json.dumps(reply).encode("utf-8")
        with self.assertRaisesRegex(RuntimeError, "empty content"):
            request_kilo([], 100, self.metrics, opener=lambda *_a, **_k: FakeResponse())

    def test_length_truncated_content_is_rejected(self):
        reply = {"choices": [{"message": {"content": "incomplete"},
                              "finish_reason": "length"}]}
        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self, *_): return json.dumps(reply).encode("utf-8")
        with self.assertRaisesRegex(RuntimeError, "truncated"):
            request_kilo([], 100, self.metrics, opener=lambda *_a, **_k: FakeResponse())


if __name__ == "__main__":
    unittest.main()
