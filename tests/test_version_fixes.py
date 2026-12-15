"""Regression tests for the v1.2.1 fixes.

Covers: ``source=audio`` in settings.sanitize, ``__version__`` == README
badge, ``--version`` flag, the LRCLIB User-Agent header, and the README
claim that ``turbo`` (not ``base``) is the default Whisper model.

Run with:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

import requests

import lyricsfag
from lyricsfag_lib import __version__
from lyricsfag_lib.audio import AudioFile
from lyricsfag_lib.lyrics import (
    LRCLIB_USER_AGENT,
    LRCLIBClient,
    LyricsFetcher,
)
from lyricsfag_lib.settings import load_settings, sanitize, save_settings

ROOT = Path(__file__).resolve().parent.parent
EXPECTED_VERSION = "1.2.1"
EXPECTED_USER_AGENT = (
    f"LyricsFAG/{EXPECTED_VERSION} (https://github.com/reality52/LyricsFAG)"
)


class RecordingSession(requests.Session):
    """Real Session that records the User-Agent of every request.

    It returns ``canned`` instead of sending anything, so the test stays
    offline.
    """

    def __init__(self, canned=None):
        super().__init__()
        self.canned = canned
        self.seen_user_agents: list[str | None] = []

    def send(self, request, **kwargs):
        """Record the request User-Agent, then answer from ``canned`` or go out."""
        self.seen_user_agents.append(request.headers.get("User-Agent"))
        if self.canned is not None:
            return self.canned
        return super().send(request, **kwargs)


class SettingsAudioSourceTests(unittest.TestCase):
    def test_sanitize_keeps_audio_source(self):
        self.assertEqual(sanitize({"source": "audio"}), {"source": "audio"})

    def test_audio_source_survives_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            save_settings({"source": "audio", "audio_model": "turbo"}, path)
            self.assertEqual(
                load_settings(path),
                {"source": "audio", "audio_model": "turbo"},
            )


class SettingsSaveTmpCleanupTests(unittest.TestCase):
    def test_old_tmp_deleted_recent_tmp_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            old_tmp = Path(tmp) / "settings.json.abc123.tmp"
            recent_tmp = Path(tmp) / "settings.json.def456.tmp"
            old_tmp.write_text("{}", encoding="utf-8")
            recent_tmp.write_text("{}", encoding="utf-8")
            old_mtime = os.path.getmtime(old_tmp) - 2 * 86400
            os.utime(old_tmp, (old_mtime, old_mtime))
            save_settings({"source": "audio"}, path)
            self.assertFalse(old_tmp.exists())
            self.assertTrue(recent_tmp.exists())


class VersionTests(unittest.TestCase):
    def test_version_matches_readme_release(self):
        self.assertEqual(__version__, EXPECTED_VERSION)

    def test_readme_badges_and_current_version_match(self):
        for name in ("README.md", "README.ru.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn(
                f"badge/release-v{__version__}-blue", text, name
            )
            self.assertIn(f"[tool:LyricsFAG {__version__}]", text, name)
            self.assertNotIn("release-v0.9b", text, name)

    def test_cli_version_flag(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(SystemExit) as ctx:
                lyricsfag.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertEqual(buf.getvalue().strip(), f"LyricsFAG {__version__}")


class ReadmeDefaultModelTests(unittest.TestCase):
    def test_base_is_not_default_model(self):
        pattern = re.compile(r"`base`.*(default|по умолчанию)", re.IGNORECASE)
        for name in ("README.md", "README.ru.md"):
            for lineno, line in enumerate(
                (ROOT / name).read_text(encoding="utf-8").splitlines(), 1
            ):
                self.assertIsNone(
                    pattern.search(line),
                    f"{name}:{lineno} still calls base the default: {line}",
                )

    def test_turbo_is_named_default_model(self):
        pattern = re.compile(r"`turbo`.*(default|по умолчанию)", re.IGNORECASE)
        for name in ("README.md", "README.ru.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertRegex(text, pattern, name)


class LRCLIBUserAgentTests(unittest.TestCase):
    def test_user_agent_constant(self):
        self.assertEqual(LRCLIB_USER_AGENT, EXPECTED_USER_AGENT)

    def test_outgoing_request_carries_user_agent(self):
        canned = requests.Response()
        canned.status_code = 404
        canned.url = "https://lrclib.net/api/get"
        session = RecordingSession(canned=canned)
        client = LRCLIBClient(session=session)
        client.get(artist="Beatles", title="Yesterday", duration=125.0)
        # /get -> 404, then the /search fallback -> 404. Both carried the UA.
        self.assertGreaterEqual(len(session.seen_user_agents), 2)
        self.assertEqual(
            set(session.seen_user_agents), {EXPECTED_USER_AGENT}
        )


class FilenameBlocksAudioTests(unittest.TestCase):
    def check(self, filename):
        audio = AudioFile(path=Path(filename))
        return LyricsFetcher._filename_blocks_audio(audio)

    def test_karaoke_in_parentheses_blocks_audio(self):
        self.assertTrue(self.check("Song (Karaoke).flac"))

    def test_brackets_and_plain_names(self):
        self.assertTrue(self.check("Song [Karaoke].flac"))
        self.assertTrue(self.check("Song (Instrumental).mp3"))
        self.assertTrue(self.check("Song (Off Vocal).flac"))
        self.assertFalse(self.check("Song (Live).flac"))


if __name__ == "__main__":
    unittest.main()
