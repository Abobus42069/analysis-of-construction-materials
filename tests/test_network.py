import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from materials_pipeline.network import request_with_retry


class RetryTests(unittest.TestCase):
    @patch("materials_pipeline.network.time.sleep")
    def test_recovers_from_handshake_and_service_timeout(self, sleep):
        fetch = Mock(
            side_effect=[
                URLError(TimeoutError("handshake")),
                HTTPError("url", 503, "busy", {"Retry-After": "5"}, None),
                b"ok",
            ]
        )
        with self.assertLogs("materials_pipeline.network"):
            self.assertEqual(request_with_retry(fetch, "url", attempts=3, timeout=7), b"ok")
        fetch.assert_called_with("url", timeout=7)
        sleep.assert_called_with(5)

    @patch("materials_pipeline.network.time.sleep")
    def test_stops_at_limit(self, sleep):
        fetch = Mock(side_effect=TimeoutError("handshake"))
        with self.assertLogs("materials_pipeline.network"), self.assertRaises(TimeoutError):
            request_with_retry(fetch, "url", attempts=2)
        self.assertEqual(fetch.call_count, 2)

    def test_no_retry_for_permanent_error(self):
        fetch = Mock(side_effect=HTTPError("url", 404, "missing", {}, None))
        with self.assertRaises(HTTPError):
            request_with_retry(fetch, "url", attempts=3)
        fetch.assert_called_once()
