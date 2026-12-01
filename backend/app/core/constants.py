UNLIMITED = 999_999

PLAN_LIMITS: dict[str, dict[str, int]] = {
    "starter": {"clients": 2, "campaigns": 10, "image_gens": 10, "roadmaps": 1},
    "growth":  {"clients": 5, "campaigns": 30, "image_gens": 30, "roadmaps": 4},
    "agency":  {"clients": 20, "campaigns": UNLIMITED, "image_gens": 100, "roadmaps": UNLIMITED},
}


# ── Clipping allowances per tier (Story 31.11) ───────────────────────────────
# PLACEHOLDER NUMBERS FOR THE OWNER TO CONFIRM. Reasoning (2026-12-01):
# transcription costs 0.006 USD per audio minute (whisper-1), so 10 hours is
# 3.60 USD; a suggestion run spends LLM tokens (about 0.10 to 0.20 USD for a
# one hour recording, about 0.58 USD at worst for a 4 hour one: 6 windows of
# 12k input tokens plus up to 4k output each). Allowances scale with plan
# price (starter 29, growth 49, agency 149 USD a month) so that even the worst
# case (every minute transcribed, every run at the worst cost) stays well
# under the price: starter 1.80 + 5.80, growth 3.60 + 11.60, agency 14.40 +
# 46.40 USD. A trial gets a small taste: one recording of up to an hour.
#
# Keys: transcription_minutes (per UTC month; None would mean unlimited),
# max_recording_minutes, suggestion_runs (per UTC month; None unlimited).
# Reserved for Stories 31.13 and 31.14, added as data only: None means the
# feature is not available on that tier.
#   cloud_export_minutes, cloud_mode_minutes, cloud_mode_max_recording_minutes
# "lapsed" covers a cancelled, expired or unpaid subscription and an ended
# trial; "unverified" is used when the plan cannot be read (fail closed).
CLIPPING_PLAN_LIMITS: dict[str, dict[str, int | None]] = {
    "trial": {
        "transcription_minutes": 60, "max_recording_minutes": 60, "suggestion_runs": 3,
        "cloud_export_minutes": None, "cloud_mode_minutes": None, "cloud_mode_max_recording_minutes": None,
    },
    "starter": {
        "transcription_minutes": 5 * 60, "max_recording_minutes": 2 * 60, "suggestion_runs": 10,
        "cloud_export_minutes": None, "cloud_mode_minutes": None, "cloud_mode_max_recording_minutes": None,
    },
    "growth": {
        "transcription_minutes": 10 * 60, "max_recording_minutes": 3 * 60, "suggestion_runs": 20,
        "cloud_export_minutes": None, "cloud_mode_minutes": None, "cloud_mode_max_recording_minutes": None,
    },
    "agency": {
        "transcription_minutes": 40 * 60, "max_recording_minutes": 4 * 60, "suggestion_runs": 80,
        "cloud_export_minutes": None, "cloud_mode_minutes": None, "cloud_mode_max_recording_minutes": None,
    },
    "lapsed": {
        "transcription_minutes": 0, "max_recording_minutes": 60, "suggestion_runs": 0,
        "cloud_export_minutes": None, "cloud_mode_minutes": None, "cloud_mode_max_recording_minutes": None,
    },
    "unverified": {
        "transcription_minutes": 0, "max_recording_minutes": 60, "suggestion_runs": 0,
        "cloud_export_minutes": None, "cloud_mode_minutes": None, "cloud_mode_max_recording_minutes": None,
    },
}

#: Plan names shown in clipping messages.
CLIPPING_PLAN_LABELS: dict[str, str] = {
    "trial": "free trial",
    "starter": "Starter plan",
    "growth": "Growth plan",
    "agency": "Agency plan",
    "lapsed": "current account",
    "unverified": "current account",
}

#: Where a refusal sends the user to choose a plan (the trial banner link).
CHOOSE_PLAN_PATH = "/account#choose-plan"


def get_stripe_price_to_tier() -> dict[str, str]:
    from app.core.config import settings
    return {
        settings.STRIPE_PRICE_STARTER: "starter",
        settings.STRIPE_PRICE_GROWTH: "growth",
        settings.STRIPE_PRICE_AGENCY: "agency",
    }
