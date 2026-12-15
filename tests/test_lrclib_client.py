"""Offline tests for LRCLIBClient retry and /search fallback.

No network: a stub session returns canned ``requests.Response`` objects
(or raises) and records every call.  ``time.sleep`` is patched out so the
429/5xx retry tests run instantly.

Run with:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import time
import unittest
from email.utils import formatdate
from unittest import mock

import requests

from lyricsfag_lib.lyrics import (
    LRCLIB_RETRIES,
    LRCLIB_RETRY_AFTER_MAX,
    LRCLIBClient,
    LRCLIB_SEARCH_MIN_TITLE_MATCH,
    LyricsFailure,
    LyricsResult,
)


def make_response(status_code: int, payload=None, headers=None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status_code
    if headers:
        resp.headers.update(headers)
    if payload is not None:
        resp._content = json.dumps(payload).encode("utf-8")
        resp.headers["Content-Type"] = "application/json"
    return resp


class StubSession:
    """Stand-in for ``requests.Session`` driven by a handler callable.

    ``handler(url, params)`` returns a response or raises.  Every call is
    recorded in ``calls`` as ``(url, params)``.
    """

    def __init__(self, handler):
        self.headers: dict[str, str] = {}
        self._handler = handler
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        return self._handler(url, params or {})


def queue_session(responses):
    """Session that returns ``responses`` in order; Exception items raise."""
    items = list(responses)

    def handler(url, params):
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return StubSession(handler)


def routed_session(get_response=None, search_payload=None, search_status=200):
    """Session for the /get -> /search fallback flow."""

    def handler(url, params):
        if url.endswith("/get"):
            return get_response if get_response is not None else make_response(404)
        if url.endswith("/search"):
            return make_response(search_status, search_payload)
        raise AssertionError(f"unexpected url {url!r}")

    return StubSession(handler)


def candidate(track_name, *, duration=None, synced="la-la", plain="", cid=1, artist="Artist"):
    item = {
        "id": cid,
        "trackName": track_name,
        "artistName": artist,
        "duration": duration,
        "syncedLyrics": synced,
        "plainLyrics": plain,
    }
    return item


class GetWithRetryTests(unittest.TestCase):
    def run_retry(self, responses):
        session = queue_session(responses)
        client = LRCLIBClient(session=session)
        with mock.patch("lyricsfag_lib.lyrics.time.sleep") as sleep:
            resp, error = client._get_with_retry("https://example.test/x", {})
        delays = [call.args[0] for call in sleep.call_args_list]
        return resp, error, session, delays

    def test_retries_429_then_succeeds(self):
        resp, error, session, delays = self.run_retry(
            [make_response(429), make_response(429), make_response(200, {})]
        )
        self.assertIsNone(error)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(session.calls), 3)
        # LRCLIB_RETRY_DELAY * attempt: 1s, then 2s.
        self.assertEqual(delays, [1.0, 2.0])

    def test_retry_after_header_overrides_fixed_delay_on_429(self):
        resp, error, session, delays = self.run_retry(
            [make_response(429, headers={"Retry-After": "5"}), make_response(200, {})]
        )
        self.assertIsNone(error)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(delays, [5.0])

    def test_retry_after_http_date_on_429(self):
        when = formatdate(time.time() + 10, usegmt=True)
        resp, error, session, delays = self.run_retry(
            [make_response(429, headers={"Retry-After": when}), make_response(200, {})]
        )
        self.assertIsNone(error)
        self.assertEqual(len(delays), 1)
        self.assertGreater(delays[0], 5.0)
        self.assertLessEqual(delays[0], 10.0)

    def test_retry_after_above_cap_is_capped(self):
        # The server value must not stall a batch for an hour (or
        # forever): the pause is cut at LRCLIB_RETRY_AFTER_MAX.
        # "inf" parses as float infinity; a far-future date does the same.
        far_future = formatdate(time.time() + 360000, usegmt=True)
        for big in ("3600", "inf", far_future):
            with self.subTest(value=big):
                resp, error, session, delays = self.run_retry(
                    [
                        make_response(429, headers={"Retry-After": big}),
                        make_response(200, {}),
                    ]
                )
                self.assertIsNone(error)
                self.assertEqual(delays, [LRCLIB_RETRY_AFTER_MAX])

    def test_retry_after_at_and_below_cap_is_kept(self):
        at_cap = str(int(LRCLIB_RETRY_AFTER_MAX))
        resp, error, session, delays = self.run_retry(
            [
                make_response(429, headers={"Retry-After": at_cap}),
                make_response(200, {}),
            ]
        )
        self.assertIsNone(error)
        self.assertEqual(delays, [LRCLIB_RETRY_AFTER_MAX])
        resp, error, session, delays = self.run_retry(
            [
                make_response(429, headers={"Retry-After": "30"}),
                make_response(200, {}),
            ]
        )
        self.assertIsNone(error)
        self.assertEqual(delays, [30.0])

    def test_retry_after_invalid_value_falls_back_to_fixed_delay(self):
        # "nan" parses as float NaN, but NaN < 0 is False, so without an
        # explicit guard it would reach time.sleep and raise ValueError.
        for bad in ("soon", "-5", "nan"):
            with self.subTest(value=bad):
                resp, error, session, delays = self.run_retry(
                    [
                        make_response(429, headers={"Retry-After": bad}),
                        make_response(200, {}),
                    ]
                )
                self.assertIsNone(error)
                self.assertEqual(delays, [1.0])

    def test_retry_after_is_ignored_on_5xx(self):
        resp, error, session, delays = self.run_retry(
            [make_response(503, headers={"Retry-After": "9"}), make_response(200, {})]
        )
        self.assertIsNone(error)
        self.assertEqual(delays, [1.0])

    def test_retries_5xx_then_succeeds(self):
        resp, error, session, delays = self.run_retry(
            [make_response(502), make_response(200, {})]
        )
        self.assertIsNone(error)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(delays, [1.0])

    def test_5xx_exhausts_all_tries(self):
        resp, error, session, delays = self.run_retry(
            [make_response(500), make_response(502), make_response(503)]
        )
        self.assertIsNone(resp)
        self.assertEqual(error, "server error 503")
        self.assertEqual(len(session.calls), LRCLIB_RETRIES)
        self.assertEqual(delays, [1.0, 2.0])

    def test_429_exhausts_all_tries(self):
        resp, error, session, delays = self.run_retry(
            [make_response(429)] * LRCLIB_RETRIES
        )
        self.assertIsNone(resp)
        self.assertEqual(error, "rate limited")
        self.assertEqual(len(session.calls), LRCLIB_RETRIES)
        self.assertEqual(delays, [1.0, 2.0])

    def test_404_is_not_retried(self):
        resp, error, session, delays = self.run_retry([make_response(404)])
        self.assertIsNone(error)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(delays, [])

    def test_other_4xx_is_not_retried(self):
        resp, error, session, delays = self.run_retry([make_response(400)])
        self.assertIsNone(error)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(delays, [])

    def test_429_then_404_stops_at_404(self):
        resp, error, session, delays = self.run_retry(
            [make_response(429), make_response(404)]
        )
        self.assertIsNone(error)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(delays, [1.0])

    def test_network_error_is_not_retried(self):
        resp, error, session, delays = self.run_retry(
            [requests.ConnectionError("boom"), make_response(200, {})]
        )
        self.assertIsNone(resp)
        self.assertTrue(error.startswith("network error:"))
        self.assertIn("boom", error)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(delays, [])


class SearchFallbackTests(unittest.TestCase):
    def search(self, payload, *, title="Blue Sky", artist="Artist", duration=200.0):
        session = routed_session(search_payload=payload)
        client = LRCLIBClient(session=session)
        result = client.get(artist=artist, title=title, duration=duration)
        # Flow must have gone through /get (404) then /search.
        urls = [url for url, _ in session.calls]
        self.assertTrue(urls[0].endswith("/get"), urls)
        self.assertTrue(urls[1].endswith("/search"), urls)
        return result

    def assert_picked(self, result, cid):
        self.assertIsInstance(result, LyricsResult, result)
        self.assertEqual(result.raw_extras.get("id"), cid)

    def test_drops_candidate_outside_duration_tolerance(self):
        result = self.search([
            candidate("Blue Sky", duration=210, synced="[00:01.00] wrong length", cid=1),
            candidate("Blue Sky", duration=201, synced="", plain="right length words", cid=2),
        ])
        self.assert_picked(result, 2)

    def test_closest_duration_wins_among_equal_candidates(self):
        result = self.search([
            candidate("Blue Sky", duration=201.5, synced="", plain="plain words here", cid=1),
            candidate("Blue Sky", duration=199.0, synced="", plain="plain words here", cid=2),
        ])
        self.assert_picked(result, 2)

    def test_synced_beats_plain_at_same_title_match(self):
        result = self.search([
            candidate("Blue Sky", duration=200.0, synced="", plain="plain words here", cid=1),
            candidate("Blue Sky", duration=201.0, synced="[00:01.00] synced", cid=2),
        ])
        self.assert_picked(result, 2)
        self.assertTrue(result.is_synced)

    def test_better_title_beats_synced_and_closer_duration(self):
        # Query tokens {blue, sky, night}: exact title = 1.0, partial = 2/3.
        result = self.search([
            candidate("Blue Rain Night", duration=200.0, synced="[00:01.00] synced", cid=1),
            candidate("Blue Sky Night", duration=201.5, synced="", plain="plain words here", cid=2),
        ], title="Blue Sky Night")
        self.assert_picked(result, 2)

    def test_drops_candidate_below_title_threshold(self):
        # Query {blue, sky, night, day} vs candidate sharing 1 of 4 words:
        # overlap 1/min(4, 4) = 0.25 < LRCLIB_SEARCH_MIN_TITLE_MATCH.
        self.assertLess(0.25, LRCLIB_SEARCH_MIN_TITLE_MATCH)
        result = self.search(
            [candidate("Blue Rain Falls Down", duration=200, cid=1)],
            title="Blue Sky Night Day",
        )
        self.assertIsInstance(result, LyricsFailure)
        self.assertEqual(result.reason, "no match")

    def test_drops_candidate_with_wrong_title_even_if_duration_exact(self):
        result = self.search([
            candidate("Red Rain", duration=200, cid=1),
            candidate("Blue Sky", duration=200, synced="", plain="plain words here", cid=2),
        ])
        self.assert_picked(result, 2)

    def test_drops_candidate_without_lyrics(self):
        result = self.search([
            candidate("Blue Sky", duration=200, synced="", plain="", cid=1),
            candidate("Blue Sky", duration=200, synced="", plain="plain words here", cid=2),
        ])
        self.assert_picked(result, 2)

    def test_unknown_candidate_duration_is_not_filtered(self):
        result = self.search([
            candidate("Blue Sky", duration=None, synced="", plain="plain words here", cid=1),
        ], duration=200.0)
        self.assert_picked(result, 1)

    def test_unknown_query_duration_is_not_filtered(self):
        result = self.search([
            candidate("Blue Sky", duration=999, synced="", plain="plain words here", cid=1),
        ], duration=0.0)
        self.assert_picked(result, 1)

    def test_no_candidates_is_no_match(self):
        result = self.search([])
        self.assertIsInstance(result, LyricsFailure)
        self.assertEqual(result.reason, "no match")

    def test_search_http_error_is_failure(self):
        session = routed_session(search_status=403, search_payload=[])
        client = LRCLIBClient(session=session)
        result = client.get(artist="Artist", title="Blue Sky", duration=200.0)
        self.assertIsInstance(result, LyricsFailure)
        self.assertEqual(result.reason, "search HTTP 403")

    def test_search_retries_5xx_before_picking(self):
        # /get -> 404, /search -> 500, then 200 with the match.
        responses = iter([
            make_response(404),
            make_response(500),
            make_response(200, [candidate("Blue Sky", duration=200, cid=7)]),
        ])

        def handler(url, params):
            return next(responses)

        client = LRCLIBClient(session=StubSession(handler))
        with mock.patch("lyricsfag_lib.lyrics.time.sleep") as sleep:
            result = client.get(artist="Artist", title="Blue Sky", duration=200.0)
        self.assert_picked(result, 7)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1.0])


if __name__ == "__main__":
    unittest.main()
