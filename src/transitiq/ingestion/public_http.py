"""Fetch a bounded public source response, retrying temporary failures."""

import time
from urllib.error import HTTPError, URLError

from src.transitiq.ingestion.subway_otp import fetch


def fetch_with_retry(url: str) -> bytes:
    """Retry HTTP 429/5xx and connection errors; preserve all other failures."""
    for attempt in range(4):
        try:
            return fetch(url)
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
        except (URLError, TimeoutError, ConnectionResetError):
            if attempt == 3:
                raise
        time.sleep(2 ** attempt)
    raise AssertionError("unreachable")
