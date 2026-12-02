import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from mock_server import create_server
from moderator import Failure, SiteAPI, parse_verdict, precheck, report, run


class ModerationTests(unittest.TestCase):
    def setUp(self):
        items = [{"id": number, "name": "Невидим синтетичен текст", "action": "Брои облаци"}
                 for number in range(1, 53)]
        self.server = create_server(items, "test-token")
        thread = Thread(target=self.server.serve_forever)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.api = SiteAPI(self.base, "test-token")

    def test_dry_run_checks_one_batch_without_submitting(self):
        results, skipped = run(self.api, lambda: lambda _: {"verdict": "unsure", "reason": ""},
                               dry_run=True)
        self.assertEqual(len(results), 50)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(self.server.pending), 52)
        self.assertFalse(self.server.processed)
        summary = report(results, skipped, True)
        self.assertIn("първите до 50", summary)
        self.assertNotIn("Невидим", summary)

    def test_batches_and_already_processed(self):
        results, skipped = run(
            self.api, lambda: lambda _: {"verdict": "approved", "reason": ""}
        )
        self.assertEqual([item["id"] for item in results], list(range(1, 53)))
        self.assertEqual(skipped, 0)
        self.assertFalse(self.server.pending)
        self.assertEqual(self.api.submit([{"id": 1, "verdict": "approved", "reason": ""}]), 1)
        self.assertEqual(run(self.api, self.fail), ([], 0))

    def test_model_failure_leaves_batch_pending(self):
        def fail():
            raise Failure("моделът не зареди")

        with self.assertRaises(Failure):
            run(self.api, fail)
        self.assertEqual(len(self.server.pending), 52)

    def test_unauthorized(self):
        with self.assertRaisesRegex(Failure, "401"):
            SiteAPI(self.base, "wrong-token").pending()

    def test_transient_api_errors_retry_three_times(self):
        for status in (403, 406, 429):
            with self.subTest(status=status):
                error = HTTPError(self.base, status, "private response", {}, None)
                with patch("moderator.OPENER.open", side_effect=error) as send:
                    with patch("moderator.time.sleep") as sleep:
                        with self.assertRaisesRegex(Failure, f"^API: HTTP {status}"):
                            self.api.pending()
                    self.assertEqual(send.call_count, 4)
                    self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2, 4])

    def test_cli_with_mock_and_without_model(self):
        self.server.pending = {7: {"id": 7, "name": "Синтетично име",
                                   "action": "https://example.invalid/"}}
        settings = os.environ | {"MODERATION_TOKEN": "test-token",
                                 "MODERATION_BASE_URL": self.base}
        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / "summary"
            command = [sys.executable, "moderator.py", "--report-file", str(summary)]
            dry = subprocess.run(command + ["--dry-run"], env=settings, capture_output=True,
                                 text=True, timeout=5, check=True)
            self.assertIn(7, self.server.pending)
            self.assertIn("rejected — 7", dry.stdout)
            self.assertNotIn("example.invalid", summary.read_text())
            subprocess.run(command, env=settings, capture_output=True, timeout=5, check=True)
            self.assertEqual(self.server.processed[7]["verdict"], "rejected")
            empty = subprocess.run(command, env=settings, capture_output=True, text=True,
                                   timeout=5, check=True)
            self.assertIn("approved — 0", empty.stdout)


class ParsingTests(unittest.TestCase):
    def test_strict_verdict(self):
        self.assertEqual(parse_verdict('{"verdict":"approved","reason":""}')["verdict"], "approved")
        for value in (None, "junk", "[]", '{"verdict":"approved","reason":null}',
                      '{"verdict":"approved","reason":"","extra":0}',
                      '{"verdict":"rejected","verdict":"approved","reason":""}',
                      '{"verdict":"rejected","reason":"входен текст"}'):
            with self.subTest(value=value):
                self.assertEqual(parse_verdict(value)["verdict"], "unsure")

    def test_prechecks(self):
        for value in ("https://example.invalid", "www.example.bg", "example.com",
                      "name@example.invalid", "+359 (88) 000-0000", "9999999999"):
            with self.subTest(value=value):
                self.assertEqual(precheck({"name": "Мира", "action": value})["verdict"], "rejected")
        self.assertIsNone(precheck({"name": "Мира Облачна", "action": "Брои 42 облака."}))
