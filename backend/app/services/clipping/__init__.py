"""Clip services for the Video Clipping Studio (Epic 31, Story 31.4 onward).

- ``suggestion_windows``: timed transcript lines and overlapping, token-sized windows.
- ``suggestion_validation``: the strict reply schema and the in-code checks that
  turn model output into word-snapped, bounded, de-duplicated candidates.
- ``suggestion_llm``: the provider adapter (Anthropic or Gemini, ``LLM_PROVIDER``).
- ``suggestion_usage``: the monthly run count (cost guard; Story 31.11 sets it per plan).
- ``suggestion_job``: the durable ``clip_suggestion`` job.
- ``pause_cleanup`` (31.6): keep-segments from word timings, enable, disable, trim recompute.
- ``clip_time`` (31.6): microsecond rounding and effective duration, shared with the schema.
"""
