"""Offline tests for ERNIE-first routing and one-time free-status Discord alert."""
import json
import unittest
import urllib.error
from unittest.mock import patch

from src import editorial_digest as editorial
from src.ai_providers import ERNIE_MODEL, KILO_MODEL, request_kilo
from src import ernie_free_monitor as monitor


class ErnieRoutingTests(unittest.TestCase):
    def setUp(self):
        self.metrics = {"calls": 0, "latencies": []}

    def test_ernie_first_no_fallback_on_valid_json(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "ernie"}), \
             patch.object(editorial, "request_kilo", return_value='{"ok":true}') as kilo, \
             patch.object(editorial, "_request_parsed_nvidia") as nvidia:
            result = editorial._request_parsed_ai([], 100, self.metrics, "shortlist")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(kilo.call_args.kwargs["model"], ERNIE_MODEL)
        nvidia.assert_not_called()

    def test_ernie_fails_then_nvidia_succeeds(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "ernie"}), \
             patch.object(editorial, "request_kilo",
                          side_effect=urllib.error.HTTPError("https://kilo.ai", 429, "limit", {}, None)) as kilo, \
             patch.object(editorial, "_request_parsed_nvidia", return_value={"ok": 2}) as nvidia:
            result = editorial._request_parsed_ai([], 100, self.metrics, "draft")
        self.assertEqual(result, {"ok": 2})
        self.assertEqual(kilo.call_count, 1)
        nvidia.assert_called_once()

    def test_nvidia_failure_uses_auto_free(self):
        def fake_kilo(*args, **kwargs):
            if kwargs["model"] == ERNIE_MODEL:
                return "not JSON"
            return '{"ok":"auto"}'
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "ernie"}), \
             patch.object(editorial, "request_kilo", side_effect=fake_kilo) as kilo, \
             patch.object(editorial, "_request_parsed_nvidia",
                          side_effect=RuntimeError("Missing NVIDIA_API_KEY")) as nvidia:
            result = editorial._request_parsed_ai([], 100, self.metrics, "stock_brief")
        self.assertEqual(result, {"ok": "auto"})
        self.assertEqual([c.kwargs["model"] for c in kilo.call_args_list],
                         [ERNIE_MODEL, KILO_MODEL])
        nvidia.assert_called_once()

    def test_nvidia_only_emergency_rollback(self):
        with patch.dict("os.environ", {"AI_PRIMARY_PROVIDER": "nvidia"}), \
             patch.object(editorial, "request_kilo") as kilo, \
             patch.object(editorial, "_request_parsed_nvidia", return_value={}) as nvidia:
            editorial._request_parsed_ai([], 100, self.metrics, "test")
        kilo.assert_not_called()
        nvidia.assert_called_once()

    def test_ernie_model_is_allowed_keyless(self):
        payload = {"choices": [{"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}]}
        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self, *_): return json.dumps(payload).encode()
        captured = []
        def opener(req, timeout):
            captured.append(json.loads(req.data.decode()))
            return FakeResponse()
        result = request_kilo([], 160, self.metrics, model=ERNIE_MODEL, opener=opener)
        self.assertEqual(result, '{"ok":true}')
        self.assertEqual(captured[0]["model"], ERNIE_MODEL)


class ErnieMonitorTests(unittest.TestCase):
    def setUp(self):
        self.repo = "test/project"
        self.token = "test-token"
        self.webhook = "https://discord.com/api/webhooks/test/token"
        self.good = {"data": [{"id": ERNIE_MODEL, "isFree": True},
                              {"id": KILO_MODEL, "isFree": True}]}
        self.bad = {"data": [{"id": ERNIE_MODEL, "isFree": False},
                             {"id": KILO_MODEL, "isFree": True}]}

    def test_catalog_free_and_removed_and_invalid(self):
        self.assertTrue(monitor.ernie_free_state(self.good))
        self.assertFalse(monitor.ernie_free_state(self.bad))
        self.assertFalse(monitor.ernie_free_state({"data": [{"id": KILO_MODEL, "isFree": True}]}))
        for invalid in ({}, {"data": []}, {"data": "oops"},
                        {"data": [{"id": ERNIE_MODEL}]},
                        {"data": [{"id": None}]}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    monitor.ernie_free_state(invalid)

    def test_first_removal_notifies_once_and_records_issue(self):
        issues = []
        calls = []
        def api(method, path, token, *, body=None):
            calls.append((method, path, body))
            if method == "GET": return list(issues)
            if method == "POST":
                row = {"number": 42, "body": body["body"]}
                issues.append(row)
                return row
            if method == "PATCH":
                issues.clear()
                return {}
            raise AssertionError(method)
        sent = []
        notify = lambda url: sent.append(url)
        args = {"api": api, "notify": notify, "repo": self.repo,
                "token": self.token, "webhook": self.webhook}
        self.assertEqual(monitor.check_once(catalog=self.bad, **args), "alerted")
        self.assertEqual(monitor.check_once(catalog=self.bad, **args), "already_alerted")
        self.assertEqual(sent, [self.webhook])
        self.assertEqual(monitor.check_once(catalog=self.good, **args), "free")
        self.assertEqual(monitor.check_once(catalog=self.bad, **args), "alerted")
        self.assertEqual(len(sent), 2)

    def test_catalog_error_never_alerts(self):
        with self.assertRaises(ValueError):
            monitor.check_once(catalog={"data": []}, api=lambda *a,**k: None,
                               notify=lambda _: self.fail("should not notify"),
                               repo=self.repo, token=self.token, webhook=self.webhook)

    def test_discord_failure_does_not_record_false_success(self):
        calls = []
        def api(method, path, token, *, body=None):
            calls.append(method)
            return []
        with self.assertRaisesRegex(RuntimeError, "network"):
            monitor.check_once(catalog=self.bad, api=api,
                               notify=lambda _: (_ for _ in ()).throw(RuntimeError("network")),
                               repo=self.repo, token=self.token, webhook=self.webhook)
        self.assertEqual(calls, ["GET"])

    def test_discord_message_has_no_mentions(self):
        class Response:
            status = 204
            def __enter__(self): return self
            def __exit__(self, *_): return False
        seen = []
        def opener(req, timeout):
            seen.append(json.loads(req.data))
            return Response()
        monitor.send_discord_alert(self.webhook, opener=opener)
        self.assertEqual(seen[0]["allowed_mentions"], {"parse": []})
        self.assertIn("ERNIE", seen[0]["content"])


if __name__ == "__main__":
    unittest.main()
