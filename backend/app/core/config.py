import re

from pydantic import field_validator
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Transcription providers that exist (Story 31.3, decision D-3: OpenAI only).
SUPPORTED_TRANSCRIPTION_PROVIDERS: tuple[str, ...] = ("openai",)


#: "https://host" or "http://localhost[:port]", with at most a trailing slash.
_PUBLIC_ORIGIN_RE = re.compile(
    r"(https://[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?|http://(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?)/?",
    re.IGNORECASE | re.ASCII,
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "postgresql+asyncpg://user:password@localhost:5432/personnapress"
    JWT_SECRET: str = "change-me-in-production"
    CREDENTIAL_ENCRYPTION_KEY: str = "change-me-32-bytes-key-for-prod!!"

    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""

    X_CLIENT_ID: str = ""
    X_CLIENT_SECRET: str = ""
    X_REDIRECT_URI: str = ""
    LINKEDIN_CLIENT_ID: str = ""
    LINKEDIN_CLIENT_SECRET: str = ""
    LINKEDIN_REDIRECT_URI: str = ""

    WP_COM_CLIENT_ID: str = ""
    WP_COM_CLIENT_SECRET: str = ""
    WP_COM_REDIRECT_URI: str = ""  # e.g. http://localhost:3000/api/auth/wordpress-com/callback

    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    STRIPE_PRICE_STARTER: str = ""
    STRIPE_PRICE_GROWTH: str = ""
    STRIPE_PRICE_AGENCY: str = ""

    INTERNAL_API_URL: str = "http://localhost:8000"

    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    LLM_PROVIDER: str = "anthropic"    # "anthropic" | "gemini"
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_MODEL: str = "claude-haiku-4-5-20251001"
    REPLICATE_API_TOKEN: str = ""
    IMAGE_PROVIDER: str = "replicate"  # "replicate" | "gemini"
    IMAGE_MODEL: str = "google/nano-banana-2"
    OPENAI_API_KEY: str = ""
    # Word-level transcription for the Clipping Studio (Story 31.3). Only
    # "openai" (whisper-1 with word timestamps) exists; any other value fails
    # at startup (see the validator below).
    TRANSCRIPTION_PROVIDER: str = "openai"

    SENTRY_DSN: str = ""
    RESEND_API_KEY: str = ""
    RESEND_SEGMENT_ID: str = ""
    EMAIL_FROM: str = "PersonPress <noreply@personnapress.com>"

    APP_URL: str = "http://localhost:3000"
    COOKIE_DOMAIN: str | None = None

    TRIAL_DAYS: int = 14

    # Supabase Storage (for brand content files)
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""
    # Optional base of the links to public objects, when platforms and viewers
    # reach Storage under another address than this server does (a media
    # hostname in front of it). Used only to build and recognise public links;
    # uploads and Storage API calls always use SUPABASE_URL.
    SUPABASE_PUBLIC_URL: str = ""
    # Extra hosts (comma-separated, e.g. an older Supabase project) whose media
    # the server may still fetch for publishing. The SUPABASE_URL host is
    # always allowed; nothing else is (see app/core/safe_fetch.py).
    MEDIA_FETCH_EXTRA_HOSTS: str = ""
    # Story 29.2: the public (anon or publishable) Supabase key the browser may
    # send as ``apikey`` on a resumable video upload. Optional; never the
    # service key.
    SUPABASE_ANON_KEY: str = ""
    # Story 29.2: optional cap in bytes on one uploaded video. Unset uses the
    # conservative default in video_constraints; the largest complete
    # platform limit bounds it either way.
    VIDEO_UPLOAD_MAX_BYTES: Optional[int] = None
    # Story 36-9: a video is deleted from our storage this many days after the
    # cleanup first finds that no post needs it any more (never fewer than 7,
    # which is what customers are told). A lower number does not change dates
    # that customers see already. Off: videos are only counted in the log,
    # nothing is deleted, also no leftover file.
    VIDEO_RETENTION_ENABLED: bool = True
    VIDEO_RETENTION_DAYS: int = 7
    # The day of the release (UTC), such as 2027-01-31, or a time with its zone.
    # The days count from the end of this day at the earliest. Empty, or not
    # readable: nothing is deleted.
    VIDEO_RETENTION_STARTS_AT: str = ""
    # Story 35-3: the folder for the temporary files of media imports, two
    # videos at most at a time. It must be on a real disk with a few GB free,
    # never on a memory file system. Empty uses /var/tmp where there is one.
    MEDIA_IMPORT_DIR: str = ""

    # GitHub App (required in production — register at github.com/settings/apps)
    GITHUB_APP_ID: str = ""
    GITHUB_APP_CLIENT_ID: str = ""
    GITHUB_APP_PRIVATE_KEY: str = ""
    GITHUB_APP_WEBHOOK_SECRET: str = ""
    # Optional (story 36-3). Set: connecting GitHub goes through GitHub's sign-in, which
    # proves which installations the person can use. Empty: the older, weaker checks.
    GITHUB_APP_CLIENT_SECRET: str = ""

    @field_validator(
        "GITHUB_APP_CLIENT_ID", "GITHUB_APP_CLIENT_SECRET", "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"
    )
    @classmethod
    def _oauth_app_value(cls, value: str) -> str:
        return (value or "").strip()

    # Meta Business App (Instagram, Facebook Page, Threads publishing)
    META_APP_ID: str = ""
    META_APP_SECRET: str = ""

    # Threads App (separate credentials from Meta Business App — threads.net developer portal)
    THREADS_APP_ID: str = ""
    THREADS_APP_SECRET: str = ""

    # Connecting a YouTube channel (Epic 32). Another OAuth client than Google sign-in
    # (GOOGLE_CLIENT_ID). Empty: YouTube shows as "not available yet".
    YOUTUBE_CLIENT_ID: str = ""
    YOUTUBE_CLIENT_SECRET: str = ""
    # Google allows 100 uploads a day for all accounts together, so one account gets a part of them.
    YOUTUBE_DAILY_UPLOADS_PER_ACCOUNT: int = 20

    # LinkedIn Marketing Developer Platform approval gate
    # Org scopes (r_organization_admin + w_organization_social) are approved and active.
    LINKEDIN_ORG_POSTING_ENABLED: bool = True

    # Post analytics feature flag (Epic 24). Controls whether metrics_poll is registered.
    # Enabled by default for Meta (free reads). Disable to pause harvesting during incidents.
    ANALYTICS_ENABLED: bool = True

    # LinkedIn member (personal-profile) post analytics gate (Story 25-2).
    # Default false: personal-profile analytics require the r_member_postAnalytics scope,
    # which older connections predate. Org-path analytics (Story 25.1) are always on when
    # ANALYTICS_ENABLED is True. Flip true once users have reconnected LinkedIn to grant the
    # scope; connections lacking it degrade gracefully to the "not available" state.
    LINKEDIN_MEMBER_METRICS_ENABLED: bool = False

    # MCP server for AI agents (Story 35-2). Off: /mcp answers 404 and nothing
    # else changes.
    MCP_ENABLED: bool = False
    # The public address of the MCP server, as an AI app is told to use it. It
    # must equal the frontend's NEXT_PUBLIC_API_URL plus /mcp.
    MCP_RESOURCE_URL: str = "http://localhost:8000/mcp"

    @field_validator("MCP_RESOURCE_URL")
    @classmethod
    def _mcp_resource_url(cls, value: str) -> str:
        """An origin plus /mcp: https, or plain http on this machine only."""
        url = (value or "").strip()
        origin, suffix = url[:-len("/mcp")], url[-len("/mcp"):]
        match = _PUBLIC_ORIGIN_RE.fullmatch(origin)
        if suffix != "/mcp" or not match or origin.endswith("/"):
            raise ValueError("MCP_RESOURCE_URL must be an address such as https://api.example.com/mcp")
        return url

    @field_validator("SUPABASE_PUBLIC_URL")
    @classmethod
    def _public_storage_origin(cls, value: str) -> str:
        """Empty, or an origin the server itself can fetch from.

        That is https on the default port (see ``safe_fetch``); plain http is
        for this machine only. A wrong value would break every stored link.
        """
        origin = (value or "").strip()
        if not origin:
            return ""
        match = _PUBLIC_ORIGIN_RE.fullmatch(origin)
        if not match:
            raise ValueError("SUPABASE_PUBLIC_URL must be an origin such as https://media.example.com")
        return match.group(1)

    @property
    def public_storage_url(self) -> str:
        """Base of public object links, without a trailing slash."""
        return (self.SUPABASE_PUBLIC_URL or self.SUPABASE_URL).rstrip("/")

    @field_validator("TRANSCRIPTION_PROVIDER")
    @classmethod
    def _known_transcription_provider(cls, value: str) -> str:
        """Fail fast at startup on an unknown provider (Story 31.3)."""
        name = (value or "").strip().lower()
        if name not in SUPPORTED_TRANSCRIPTION_PROVIDERS:
            raise ValueError(
                f"TRANSCRIPTION_PROVIDER must be one of {', '.join(SUPPORTED_TRANSCRIPTION_PROVIDERS)}"
            )
        return name


settings = Settings()
