"""Redirect HuggingFace model downloads into ``models/hf-cache`` next to the script.

Why this exists
---------------
faster-whisper resolves plain model-size ids (``"base"``, ``"turbo"``, ...)
through :mod:`huggingface_hub`, whose default cache lives in the *user
profile* (``~/.cache/huggingface/hub`` on Windows/Linux).  The maintainer
wants every weight the tool downloads at runtime to land under
``models/`` next to the script -- the same tree the offline seeding
(``scripts/download_whisper_model.py``) and the portable build already
use -- so the project stays self-contained and the cache survives
user-profile cleanups and machine moves.

How
---
``huggingface_hub`` computes its cache path **at import time**
(module-level constants read ``HF_HUB_CACHE`` / ``HF_HOME``), so the env
vars must be set BEFORE ``huggingface_hub`` is first imported in the
process.  faster-whisper imports it transitively but only lazily (on the
first analyzer construction), so the earliest reliable hook is
:mod:`lyricsfag_lib`'s own package import -- both entry points
(``lyricsfag.py`` / ``lyricsfag_gui.py``) import the package before
anything audio-related.

Rules
-----
* An explicit ``HF_HUB_CACHE`` / ``HF_HOME`` in the user's environment
  WINS -- power users and shared clusters keep their own layout, we
  never override a deliberate setting.
* Applies to dev runs and frozen builds alike (a writable cache next to
  the exe mirrors the existing ``models/demucs`` convention).
* If the target directory cannot be created (read-only install dir),
  the redirect is silently skipped and the default cache stays in
  effect -- a missing cache location must never break a run.
* No migration: weights previously downloaded into the default cache
  are left where they are (other tools on the machine may share it).
  The redirect only affects NEW downloads.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

LOG = logging.getLogger(__name__)

_APPLIED = False
_RESOLVED: Optional[Path] = None


def models_root() -> Path:
    """The project's ``models/`` directory (``sys._MEIPASS``-aware).

    Frozen ``--onefile`` builds resolve inside the per-launch temp tree,
    which matches how :func:`audio_analysis._resolve_model_path` and
    :func:`_resolve_demucs_repo` already locate bundled weights.
    """
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return base / "models"


def default_hf_cache() -> Path:
    """The stock per-user hub cache (informational; used in log lines)."""
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or str(Path.home())
    return Path(home) / ".cache" / "huggingface" / "hub"


def apply_hf_cache_redirect() -> Optional[Path]:
    """Point the HuggingFace hub cache at ``models/hf-cache`` (once per process).

    Returns the redirected cache directory, or ``None`` when the redirect
    did not apply (user-managed cache env present, directory creation
    failed, or already applied).  Idempotent: repeat calls are no-ops.

    Must run before :mod:`huggingface_hub` is imported anywhere in the
    process -- :mod:`lyricsfag_lib.__init__` calls it first thing for
    exactly that reason.
    """
    global _APPLIED, _RESOLVED
    if _APPLIED:
        return _RESOLVED
    _APPLIED = True

    # 1. The user explicitly manages their cache location -> hands off.
    if os.environ.get("HF_HUB_CACHE") or os.environ.get("HF_HOME"):
        LOG.debug(
            "HF cache redirect skipped: HF_HUB_CACHE/HF_HOME already set "
            "(HF_HUB_CACHE=%r HF_HOME=%r)",
            os.environ.get("HF_HUB_CACHE"), os.environ.get("HF_HOME"),
        )
        return None

    # 2. Best-effort directory creation; read-only installs keep the
    #    default per-user cache instead of failing.
    target = models_root() / "hf-cache"
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        LOG.debug("HF cache redirect skipped: cannot create %s (%s)", target, exc)
        return None

    # 3. Redirect.  ``HF_HUB_CACHE`` is read directly by
    #    ``huggingface_hub.constants`` at import time; setting it before
    #    any ``faster_whisper`` import makes every runtime download
    #    (snapshot_download) land under models/hf-cache.
    os.environ["HF_HUB_CACHE"] = str(target)
    _RESOLVED = target
    LOG.info(
        "HuggingFace cache redirected to %s (was %s). New Whisper model "
        "downloads land inside the project; existing files in the old "
        "cache are left untouched.",
        target, default_hf_cache(),
    )
    return _RESOLVED


__all__ = ("apply_hf_cache_redirect", "default_hf_cache", "models_root")
