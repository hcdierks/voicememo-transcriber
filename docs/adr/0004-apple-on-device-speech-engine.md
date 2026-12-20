# ADR 0004: Apple on-device speech engine with per-sentence voiceprints

## Status
Accepted (2026-12-20, #67)

## Context
whisperx + pyannote on the CPU processed audio at about real time on an M3 MacBook Air, so a backlog of 53 recordings (several over 100 minutes) would take more than a day. Measurements on 2026-12-20 (PST), with the old pipeline running in the background:

| Step | Option | 9.7-min recording |
|---|---|---|
| Speech to text | whisperx small, CPU | ~10 min |
| | mlx-whisper large-v3-turbo, GPU | 48.5 s |
| | Apple SpeechAnalyzer / SpeechTranscriber | 11.3 s (107-min recording: 115 s) |
| Speakers | pyannote 3.1 diarization, MPS | 97.6 s |
| | pyannote 3.1 diarization, CPU | over 8 min (stopped) |
| | pyannote/embedding per transcribed sentence, CPU, then clustering | 2.1 s |

FluidAudio (Core ML diarization and Parakeet speech recognition on the Neural Engine) may be faster still, but it was not evaluated: building and running that third-party package needs Henner's approval.

## Decision
Make Apple's on-device speech recognition the default engine (`--engine apple`), through a small Swift helper compiled from repo source with `swiftc` and cached by source hash. Get speakers by extracting one voiceprint per transcribed sentence with the same pyannote/embedding model the speaker registry uses (CPU; MPS was ~40x slower for this model), clustering sentences of 2 s or longer by average-linkage cosine distance, folding small groups away as noise, and giving every sentence to the nearest voice. Each voice is then matched against the registry exactly as before. The whisperx pipeline stays available as `--engine whisperx`.

## Consequences
- About 40x faster end to end; the transcript and manifest formats do not change, so `vmt review` and `vmt view` keep working.
- Needs macOS 26 or later and the Xcode command-line tools. On older systems the apple engine fails with a message pointing to `--engine whisperx`.
- The language is fixed per run (`--locale`, default `en-US`) instead of auto-detected, which also avoids #52's crash. Mixed-language backlogs need a run per locale, or the whisperx engine.
- Speaker turns are only as fine as Apple's sentences: a sentence spanning two speakers gets one label. On a hand-labeled 15-minute recording the labels agreed on about 97% of speaking time.
- Voiceprints enrolled from one long segment (the old `vmt review` path) can score lower against a many-sentence voice centroid: Fabian scored 0.65 against a 0.75 threshold while unrelated voices scored under 0.16.
