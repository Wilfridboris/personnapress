---
status: done
---

# Story 31.3: Word-level transcription behind a provider interface

As a user, I want my recording transcribed with word timing quickly and cheaply, so that clips, captions, and pause removal can be computed.

## Acceptance Criteria (from epics-video-clipping.md)

- `services/transcription/` exposes a `TranscriptionProvider` protocol returning ordered words with start and end times, with one OpenAI implementation (`whisper-1`, word granularity) selected by `TRANSCRIPTION_PROVIDER` (default `openai`).
- The word-timestamp request shape and file size limit are verified against OpenAI's current official reference and recorded here.
- Parts are sent in bounded parallel, offsets merged into one ordered word list stored in `source_transcripts`, completed parts never re-sent on retry.
- The voice brain-dump transcription (`gpt-4o-mini-transcribe`) is unchanged.
- No key or token in any log line or response.

## OpenAI verification (2026-11-30)

- API reference, Create transcription: https://developers.openai.com/api/reference/resources/audio/subresources/transcriptions/methods/create (the platform.openai.com URL now redirects there). Multipart `file` (flac, mp3, mp4, mpeg, mpga, m4a, ogg, wav, webm), `model`, optional `language` (ISO-639-1), `prompt`, `response_format=verbose_json`, `timestamp_granularities[]` = `word`, `segment` or both (needs verbose_json), `temperature`. Verbose response: `duration`, `language`, `text`, `segments[]` (`id, seek, start, end, text, tokens, temperature, avg_logprob, compression_ratio, no_speech_prob`), `words[]` (`word, start, end`). "There is no additional latency for segment timestamps, but generating word timestamps incurs additional latency." whisper-1 ignores `stream`.
- Speech to text guide: https://developers.openai.com/api/docs/guides/speech-to-text : "Files can be up to 25 MB"; word timestamps are supported only for `whisper-1`, which is marked **deprecated** (no shutdown date). Do not split mid-sentence (31.2 cuts in silence).
- Model page: https://developers.openai.com/api/docs/models/whisper-1 : rate limits 3 RPM free, 2,500 Build, 7,500 Launch, 10,000 Grow; $0.006 per minute; status Deprecated.
- Punctuation: the reference only says `word` is "the text content of the word". whisper-1 returns bare tokens in `words[]` and punctuation in segment `text`. Handling: words are requested with both granularities, assigned to segments by midpoint, and aligned to the segment text (`app/services/transcription/align.py`); each word is stored with `raw` (token) and `text` (display, with punctuation and casing). The alignment also works if the provider ever returns punctuated words.
- Silence: the docs say nothing about timestamps across silence. Whisper can hallucinate words in silent stretches; segments with `no_speech_prob > 0.6` and `avg_logprob < -1.0` (Whisper's own heuristic) are dropped. Word ends may stretch into pauses, so 31.6 gap detection may under-count short pauses.
- `language` comes back as a full name (for example `english`); it is stored as returned.

## Design Notes

See "Decisions and API Surface (Story 31.3)" in `epic-31-context.md`.

## Code Map

- Backend: `app/services/transcription/` (`base.py`, `align.py`, `openai_whisper.py`, `merge.py`, `store.py`, `usage.py`, `job.py`, `__init__.py`), `app/workers/recording_transcription.py`, `app/db/repositories/source_transcripts.py`, models `SourceTranscript`, `SourceTranscriptPart`, `TranscriptionUsage` and new `SourceRecordingStatus` values, state machine in `app/services/recordings.py`, sweep phase in `app/workers/recording_cleanup.py`, limits in `app/services/clipping_limits.py`, `TRANSCRIPTION_PROVIDER` in `app/core/config.py`, three routes at the end of `app/routers/recordings.py`, schemas in `app/schemas/recording.py`, migration `f29b5397b2b6` (down_revision `c1a5e2d7b934`).
- Frontend: `lib/clipping/transcriptionApi.ts`, `components/clipping/TranscriptionStatus.tsx`, `components/clipping/TranscriptView.tsx`.
- Tests: `tests/services/test_transcription_provider.py`, `tests/services/test_transcription_job.py`, `tests/routers/test_recording_transcription.py`, updated `tests/workers/test_recording_cleanup.py`; `__tests__/components/clipping/TranscriptionStatus.test.tsx`.

## Review (2026-11-30)

Two parallel reviewers (backend adversarial, frontend edge case and accessibility). Fixed: failed transcriptions can re-upload their audio (`transcription_failed -> audio_uploading`, part results keyed to the confirmed upload); only the latest job may change a recording (an older reaped run only fails itself); locked re-reads use `populate_existing` (job and repository); stale window 60 minutes against a 45 minute run; a pending job lost before it started is replaced on start; per-part commits shielded from the timeout, and a failed commit stops the other parts; usage charged to the user who started the run; setup errors end the job; oversized parts are `provider_rejected`; overlapping segments keep word order; the key is not held in a frame local; transcript segments chosen by word index. Frontend: per-recording generation token (no late answers from a previous recording), polling continues through a failed read with backoff, timers cleared before rescheduling, offline start errors get a plain message and the status refreshes, status card heading "Transcription", "Status not available." line, `aria-valuetext` on progress, retry icon, focus moves to the status line when a button goes away, polling pauses in a hidden tab, `onTranscribed` once per recording. Deferred with reasons in `deferred-work.md` (Story 31.3 section).

## Auto Run Result

Status: done. Backend 2517 passed (2443 before), frontend vitest 795 passed (785 before), `tsc --noEmit` clean, `npm run build` passes, eslint clean on the new files.
