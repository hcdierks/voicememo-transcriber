# voicememo-transcriber

Local-first CLI that transcribes and diarizes Apple Voice Memos recordings, and
recognizes speakers across recordings by voice — no audio ever leaves the
machine. See [`docs/requirements.md`](docs/requirements.md) and
[`docs/design.md`](docs/design.md) for the full requirements and design.

## Prerequisites (one-time setup)

1. **Full Disk Access.** macOS blocks direct access to the Voice Memos data
   folder. Grant Full Disk Access under **System Settings → Privacy &
   Security → Full Disk Access** to whichever app *actually* runs your
   terminal process — not necessarily "Terminal". If you use an editor's
   integrated terminal (VS Code, etc.), grant access to the editor app
   itself, then fully quit and reopen it (permission changes need a
   restart). If unsure what's running your shell, run:
   `ps -o pid,ppid,comm -p $$` and walk up the `ppid` chain.
2. **ffmpeg:**
   ```
   brew install ffmpeg
   ```
3. **Hugging Face account + token**, for the gated pyannote models this
   pipeline uses:
   - Create a free account at huggingface.co.
   - Accept the model licenses (each is an instant "Agree and access
     repository" click, not manual review) at:
     - `hf.co/pyannote/speaker-diarization-3.1`
     - `hf.co/pyannote/segmentation-3.0`
     - `hf.co/pyannote/embedding`
     - `hf.co/pyannote/speaker-diarization-community-1` — a newer model
       that `speaker-diarization-3.1`'s pipeline config now depends on
       server-side for its clustering step, even though we don't call it
       directly. Easy to miss; you'll hit a `GatedRepoError` mentioning it
       if you skip this one.
   - Create a **Read**-scoped access token at huggingface.co/settings/tokens
     and save it — don't paste it into a chat/AI session. Either:
     `export HF_TOKEN=hf_...`, or write it directly to
     `~/.config/vmt/config.toml` yourself (see Configuration below).
4. **Python 3.11+ SSL certificates**, if you're on the python.org installer
   build (not Homebrew's Python): it ships without a wired-up CA bundle,
   which breaks HTTPS downloads (you'll see
   `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`
   the first time a model downloads). Fix once with:
   ```
   "/Applications/Python 3.11/Install Certificates.command"
   ```
5. **Python 3.11+** and a virtualenv:
   ```
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -e ".[core,ml,dev]"
   ```
   `ml` pulls in PyTorch/whisperx/pyannote.audio and is only needed to
   actually run transcription — not for running the test suite.

## Usage

### 1. See what's new

```
source .venv/bin/activate
vmt scan
```
Lists Voice Memos not yet in the local manifest, e.g.:
```
9336c71c079f  20260624 192043-08C0ECF2.m4a
```

### 2. Process them

```
vmt process                         # every unprocessed recording
vmt process --file PATH             # or just one, by path
VMT_RECORDINGS_DIR=~/VoMe vmt process   # recordings exported to a folder
```
While a recording is processed, its line is a live progress bar:
```
[3/53] 2026-07-11 New Recording 4  [##########----------]  50%
```
When it finishes, the bar is replaced by a counter and how long that recording
took, and a summary follows at the end:
```
53 recordings to process (apple engine). Log: data/logs/process-20261220-134248.log
[1/53] 2026-07-10 8825 Wilde Ave SE 3 — 0:41
[2/53] 2026-07-11 New Recording 4 — FAILED after 0:03 (see log)
...
Finished: 52 done, 1 failed in 1:12:09.
```
Everything else (model loading, library warnings, error tracebacks) goes to
the log file under `data/logs/`. A recording that fails is not marked
processed; the run carries on with the next one and exits with code 1. Safe to
interrupt (Ctrl-C): re-run the same command to pick up where you left off.

**Engines.** The default `apple` engine uses Apple's on-device speech
recognition (macOS 26 or later, Xcode command-line tools for `swiftc`): a
90-minute recording takes about 1.5–2 minutes on an M3 MacBook Air. Speakers
come from one voiceprint per sentence, grouped into voices and matched against
the registry. The first run compiles a small Swift helper
(`src/vmt/apple_stt.swift`) into `data/bin/`, and macOS may download its
speech model once. Pick the language with `--locale` (default `en-US`, e.g.
`--locale de-DE`). `--engine whisperx` runs the original whisperx + pyannote
pipeline: about real time on a CPU-only Mac, with automatic language
detection; it cannot report progress, so its bar stays at 0% until each
recording is done.

Output lands at `data/transcripts/<recording_id>.json` and `.md` — the
`.md` is the one to just read; the `.json` is for scripting against. The
`recording_id` is a content hash, printed by `vmt scan`/`vmt process` and
also usable as a filename prefix (`ls data/transcripts/`). The whole `data/`
directory (recordings cache, transcripts, speaker voiceprints, manifest) is
git-ignored — private and machine-local. Override its location with
`VMT_DATA_DIR` if desired.

### 3. Teach it who's speaking

Every recording starts with unlabeled aliases (`Speaker 1`, `Speaker 2`, ...).
Naming one *enrolls* that voice, so it's auto-recognized in future recordings
without you having to label it again:

```
vmt review <recording_id>
```
Interactively walks through each unlabeled alias in that transcript, shows a
sample line, and prompts for a real name (blank = skip). Or, non-interactively
for a specific alias:
```
vmt review <recording_id> --alias "Speaker 1" --name "Jane"
```
Both rewrite that recording's `.json`/`.md` in place and save a voiceprint
under `data/speakers/embeddings/`. From then on, `vmt process` on any *new*
recording containing Jane's voice will label her segments `Jane` directly
instead of a fresh alias (similarity threshold configurable, see below).

Manage the registry directly with:
```
vmt speakers list
vmt speakers rename OLD NEW
vmt speakers merge SOURCE INTO   # two aliases turned out to be the same person
```

### 4. Validate against the audio

```
vmt view <recording_id>
```
Starts a small localhost-only server (once; reused across recordings and
`vmt view` calls) and opens `http://127.0.0.1:8743/view/<recording_id>` in
your browser: an audio player (streaming the original recording directly —
nothing copied) with the transcript below it, color-coded by speaker. Click
any line to jump playback there; the currently-playing line highlights
automatically.

Unlabeled speakers (`Speaker 1`, `Speaker 2`, ...) get a **rename** link
right in the page — click it, type a name, and it writes straight to the
transcript and the speaker registry via the same code path as `vmt review`.
There's no separate mapping to keep in sync. The first rename in a session
takes ~10s (loading the voice-matching model into the server process once);
later renames in the same session are fast.

The server only binds to `127.0.0.1` and only serves recordings that exist
in your local manifest. It keeps running in the background after `vmt view`
returns (so repeat calls are instant); find and stop it with
`lsof -ti:8743 | xargs kill` if you want it gone. Port configurable via
`viewer_port` in `~/.config/vmt/config.toml` or `VMT_VIEWER_PORT`.

## Configuration

`~/.config/vmt/config.toml` (all optional, env vars override):

```toml
data_dir = "/path/to/data"
recordings_dir = "/path/to/voice/memos"
whisper_model = "small"          # tiny|base|small|medium|large-v3
similarity_threshold = 0.75      # cosine similarity for speaker matching
locale = "en-US"                 # apple engine speech locale (VMT_LOCALE)
hf_token = "hf_..."
```

## Development

```
pip install -e ".[core,dev]"     # no ML deps needed for tests
ruff check src tests
pytest
```

CI runs lint + the unit test suite (manifest, discovery, speaker-matching
math, voice clustering, Apple helper wrapper, progress/log output, output
formatting, review logic) on every push — see
[`docs/test-plan.md`](docs/test-plan.md) for what is and isn't covered by
automated tests, and why.

## Legal note

Recording conversations may require the consent of all parties depending on
your jurisdiction. This tool does not verify or enforce consent — that's on
whoever operates it.

This project is MIT-licensed — see [`LICENSE`](LICENSE). It uses several
third-party pretrained models at runtime; see [`NOTICE.md`](NOTICE.md) for
attribution, in particular the CC-BY-4.0-licensed
`pyannote/speaker-diarization-community-1`.

## Contributing / Security

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for development setup and
[`SECURITY.md`](SECURITY.md) to report a vulnerability privately.
