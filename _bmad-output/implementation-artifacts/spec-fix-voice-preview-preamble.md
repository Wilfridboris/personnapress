---
title: 'Keep only the sample in the onboarding voice preview'
type: 'bugfix'
created: '2026-12-01'
status: 'done'
route: 'one-shot'
---

# Keep only the sample in the onboarding voice preview

## Intent

**Problem:** The onboarding voice preview showed the model's introduction ("Here's the rewritten version in that voice:") as part of the sample.

**Approach:** Ask the model to put the sample between tags and keep only what is inside; when a reply ignores the tags, drop known introduction lines. Also fix the stray spaces left where dashes are replaced.

## Suggested Review Order

- Takes the last tagged sample; known introductions only as a fallback.
  [`clients.py:631`](../../backend/app/routers/clients.py#L631)

- The output format is stated last, after the voice section.
  [`clients.py:679`](../../backend/app/routers/clients.py#L679)

- Cases for tags, cut-off replies, introductions and hooks that must stay.
  [`test_onboarding_step.py:179`](../../backend/tests/test_onboarding_step.py#L179)
