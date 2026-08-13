@echo off
REM Build the "standard" LyricsFAG variant: a SINGLE dual-mode .exe that
REM bundles the FULL local audio-analysis stack (faster-whisper + demucs +
REM scipy + torch) but ships with CPU-ONLY torch and WITHOUT any model
REM weights, so whisper + demucs weights download on first
REM ``--use-audio-analysis`` use.  This is the middle ground between the
REM ~50 MB ``lite`` (no audio stack at all) and the ~3.5 GB ``portable``
REM (CUDA torch + bundled weights, fully offline).
REM
REM Output (alongside any lite / portable variant):
REM   dist\LyricsFAG-Standard.exe  -- single dual-mode binary (~300 MB)
REM
REM Why ~300 MB instead of ~3.5 GB
REM ------------------------------
REM The portable build's ~3.5 GB is almost entirely the CUDA build of
REM torch (cuBLAS / CUDA / cuDNN DLLs, ~3.8 GB on Windows), NOT the model
REM weights (whisper-small ~500 MB + htdemucs_ft ~336 MB).  We install
REM torch + torchaudio from the PyTorch CPU index
REM (``https://download.pytorch.org/whl/cpu``) so the bundled environment
REM stays ~300 MB, and we do NOT seed ``models\`` -- the analyzer already
REM falls back to the HuggingFace / torch-hub cache and downloads the
REM weights on first use (see ``lyricsfag_lib/audio_analysis.py``).
REM
REM Trade-off
REM ----------
REM CPU-only torch means ``torch.cuda.is_available()`` is always False, so
REM ``--device cuda`` falls back to CPU.  For GPU acceleration or fully
REM offline use, build the ``portable`` variant instead.  NOTE: this script
REM installs CPU-only torch into the shared environment; if you later run
REM ``build-portable.bat`` it detects the CPU build and reinstalls CUDA
REM torch automatically (and vice-versa -- a subsequent standard build
REM reinstalls CPU torch).  Building both variants in one ``build.bat all``
REM run is ordered portable-first so both binaries come out correct.
REM
REM Cleanup
REM -------
REM We clean our own previous .spec + .exe only, mirroring build-lite.bat /
REM build-portable.bat.  The orchestrator ``build.bat all`` does a wholesale
REM wipe of dist\ + build\ up front.

setlocal

set "ROOT=%~dp0"
pushd "%ROOT%"

echo === Cleaning our own previous outputs ===
if exist dist\LyricsFAG-Standard.exe   del /q dist\LyricsFAG-Standard.exe
if exist LyricsFAG-Standard.spec       del /q LyricsFAG-Standard.spec

echo === Installing build + runtime dependencies (standard; CPU-only torch) ===
pip install --upgrade pip
pip install -r requirements.txt
REM CPU-only torch + torchaudio.  Uninstall FIRST: pip treats the CPU
REM wheel's local version (``2.9.1+cpu``) as LOWER than an installed
REM CUDA build (``2.9.1+cu126``), so a bare ``pip install ... --index-url
REM .../whl/cpu`` silently no-ops and the .exe would keep bundling CUDA
REM torch (~3 GB).  Installing both from the CPU index before
REM ``requirements-audio.txt`` also keeps demucs from re-pulling the
REM CUDA torchaudio wheel via its exact ``torch==`` pin.
pip uninstall -y torch torchaudio
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-audio.txt
pip install pyinstaller==6.*

echo === Building dual-mode binary (LyricsFAG-Standard.exe) ===
REM --collect-all faster_whisper / demucs pull in their runtime data +
REM CTranslate2 / demucs remote YAML descriptors, which the on-demand model
REM download needs at runtime (the portable build only passes the demucs
REM collect when it also bundles the weights -- here we need it always so
REM the first-run download can resolve the model descriptors).
REM No --add-data models\... flags: weights are intentionally NOT bundled.
REM --exclude-module list below pins out UNRELATED packages that torch's
REM PyInstaller hook otherwise drags in from a busy shared environment
REM (torchvision CUDA, tensorflow, transformers, numba, matplotlib, ...).
REM None of these are used by LyricsFAG, demucs, openunmix, faster-whisper
REM or ctranslate2, so excluding them slims the .exe without touching the
REM audio path.  Excludes take precedence over any hook hidden-imports.
pyinstaller ^
  --noconfirm ^
  --onefile ^
  --console ^
  --name LyricsFAG-Standard ^
  --paths . ^
  --collect-all faster_whisper ^
  --collect-all demucs ^
  --exclude-module torchvision ^
  --exclude-module tensorflow ^
  --exclude-module transformers ^
  --exclude-module numba ^
  --exclude-module llvmlite ^
  --exclude-module matplotlib ^
  --exclude-module librosa ^
  lyricsfag.py
if errorlevel 1 goto :fail

echo.
echo === Standard build complete ===
echo   dist\LyricsFAG-Standard.exe    (~300 MB; CPU-only; downloads models on first use)
echo     Double-click in Explorer -> GUI window.
echo     From PowerShell:           dist\LyricsFAG-Standard.exe "C:\Music\Library"
popd
endlocal
exit /b 0

:fail
echo Standard build FAILED.
popd
endlocal
exit /b 1
