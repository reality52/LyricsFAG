"""LyricsFAG library: audio metadata extraction, lyrics fetching, LRC formatting.

Versioning
----------
``__version__`` is the single source of truth for the ``[tool:LyricsFAG X.Y.Z]``
stamp written into every :func:`lyricsfag_lib.lrc.write_lrc` call.  It is
also the version printed by ``build.bat``'s end-of-run summary and the
version displayed in the GUI titlebar.  When adding a new feature,
update this BEFORE bumping the corresponding subsection in
``RELEASE_NOTES.md`` so the version is consistent across git history.
"""

__version__ = "1.2.2"

# ---- HuggingFace cache redirect (must run before huggingface_hub) ------
# faster-whisper downloads plain model-size ids ("base", "turbo", ...)
# through huggingface_hub, whose cache defaults to the user profile.
# Point it at ``models/hf-cache`` next to the script so runtime model
# downloads land inside the project tree (maintainer request), unless
# the user already manages HF_HUB_CACHE/HF_HOME explicitly.  The env
# var is read by huggingface_hub at ITS import time, so this has to
# happen before anything imports faster_whisper -- both entry points
# import this package first, which makes it the earliest safe hook.
from ._hf_cache import apply_hf_cache_redirect as _apply_hf_cache_redirect

_apply_hf_cache_redirect()
