"""Bounded retries for read-only HTTP requests."""

import logging
import time
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError

logger = logging.getLogger(__name__)


def request_with_retry(fetch, url, *args, attempts=1, **kwargs):
    if attempts < 1:
        raise ValueError("attempts must be positive")
    for attempt in range(1, attempts + 1):
        try:
            return fetch(url, *args, **kwargs)
        except (URLError, TimeoutError, ConnectionError, IncompleteRead) as exc:
            if attempt == attempts:
                raise
            wait = min(2 ** min(attempt - 1, 4), 16)
            if isinstance(exc, HTTPError):
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    raise
                retry_after = (exc.headers or {}).get("Retry-After")
                if retry_after is not None:
                    if not retry_after.isdecimal() or int(retry_after) > 60:
                        raise
                    wait = max(wait, int(retry_after))
                exc.close()
            elif isinstance(exc, URLError) and not isinstance(
                exc.reason, (TimeoutError, ConnectionError)
            ):
                raise
            logger.warning(
                "%s — %s. Повтор %s/%s через %s с", url, exc, attempt + 1, attempts, wait
            )
            time.sleep(wait)
