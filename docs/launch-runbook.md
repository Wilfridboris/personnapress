# PersonnaPress — Production Launch Runbook

This runbook covers every manual step required to take PersonnaPress from a passing local dev environment to a live production system on `personnapress.com`. Follow each section in order — later sections depend on values produced by earlier ones.

**Audience:** Boris (operator). Code changes from Story 9.1 Group A are already committed and deployed.

---

## Architecture Overview

```mermaid
graph TB
    User["Browser / Social Crawler"]
    Vercel["Vercel (Next.js 16)\npersonnapress.com"]
    DO["DigitalOcean Droplet\napi.personnapress.com\n(FastAPI + uvicorn)"]
    Supabase["Supabase\n(PostgreSQL)"]
    Stripe["Stripe\n(Billing)"]
    Resend["Resend\n(Transactional Email)"]
    Sentry["Sentry\n(Error Tracking)"]

    User -->|HTTPS| Vercel
    Vercel -->|HTTPS API calls| DO
    DO -->|asyncpg| Supabase
    DO -->|webhooks & portal| Stripe
    DO -->|send email| Resend
    DO -->|error events| Sentry
    Vercel -->|Stripe webhook forward| DO
```

**Key constraint:** The Next.js frontend on Vercel forwards Stripe webhooks to FastAPI on the Droplet via the `INTERNAL_API_URL` env var. Both services must be live before end-to-end testing.

---

## Pre-flight Checklist

Work through this checklist before starting any provisioning.

- [ ] You have SSH access to a key pair (will be used for the Droplet)
- [ ] `personnapress.com` is registered and you have DNS management access
- [ ] Stripe account exists and you know how to switch to Live mode
- [ ] Resend account exists with API key available
- [ ] Supabase project is provisioned (reuse dev project or create a production one)
- [ ] Sentry account exists (or will be created in Step 7)
- [ ] GitHub repo is accessible at the URL you will use for `git clone`

---

## Step B1 — Fix Local `.env` (Do This First)

Your local `backend/.env` has a **duplicate** `CREDENTIAL_ENCRYPTION_KEY` entry that causes pydantic-settings to silently use the shorter key. Fix this before any other step so your local testing uses the correct key.

1. Open `backend/.env`
2. Find the two `CREDENTIAL_ENCRYPTION_KEY` lines
3. **Delete** the second one (the shorter `bugrn2MrPTe4LZHxAen7EPcqDy8Bu+1Z` entry on line 38)
4. Verify only one entry remains

> **Why this matters:** pydantic-settings reads the *last* occurrence of a duplicate key. The 32-char shorter key was silently overriding your hex key locally. Production will use a freshly generated key, so this only matters for local consistency.

---

## Step B2 — Stripe Live Mode Setup

### 2.1 Switch to Live Mode

In Stripe Dashboard, click the **Live mode** toggle in the top-left corner (it will turn green).

### 2.2 Create Products and Prices

Create three recurring monthly subscription products:

| Product Name | Price / month | Env var |
|---|---|---|
| Starter | $29 | `STRIPE_PRICE_STARTER` |
| Growth | $79 | `STRIPE_PRICE_GROWTH` |
| Agency | $199 | `STRIPE_PRICE_AGENCY` |

For each:
1. **Products → Add product** → set name and description
2. Add a **recurring monthly price** at the correct amount
3. Copy the `price_live_...` ID — you will need it for the Droplet `.env`

### 2.3 Copy API Keys

From **Developers → API keys**:
- `sk_live_...` → `STRIPE_SECRET_KEY` (backend Droplet + Vercel)
- `pk_live_...` → `NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY` (Vercel only)

### 2.4 Create the Webhook Endpoint

1. **Developers → Webhooks → Add endpoint**
2. URL: `https://api.personnapress.com/api/v1/webhooks/stripe`
3. Select events:
   - `customer.subscription.created`
   - `customer.subscription.updated`
   - `customer.subscription.deleted`
4. Copy the `whsec_...` signing secret → `STRIPE_WEBHOOK_SECRET`

### 2.5 Configure the Customer Portal

**Settings → Billing → Customer portal:**

| Setting | Value |
|---|---|
| Products and prices | Add all 3 live products |
| Allow customers to switch plans | Enabled |
| Allow customers to cancel subscriptions | Enabled |
| Allow customers to subscribe to products | Enabled (needed for trialing users) |
| Business information → Support email | your support email |
| Business information → Privacy policy URL | `https://www.personpress.com/privacy` |

> **Critical:** Without "Allow customers to subscribe to products", trialing users who click "Subscribe" see an empty portal and cannot add a payment method.

---

## Step B3 — Provision DigitalOcean Droplet

### 3.1 Create the Droplet

In DigitalOcean Dashboard:
- **Image:** Ubuntu 24.04 LTS
- **Size:** $6/mo — 1 vCPU / 1 GB RAM
- **Region:** NYC1 or SFO3
- **Authentication:** add your SSH key
- Note the Droplet's **IPv4 address** — you need it for DNS (Step B5)

### 3.2 Run the Provisioning Commands

SSH in as root and run:

```bash
# Update system
apt-get update && apt-get upgrade -y
apt-get install -y python3.12 python3.12-venv python3-pip git nginx certbot python3-certbot-nginx

# Create app directory
mkdir -p /var/www/personnapress
chown www-data:www-data /var/www/personnapress

# Clone the repo
git clone https://github.com/<your-org>/PersonnaPress.git /var/www/personnapress
chown -R www-data:www-data /var/www/personnapress

# Create Python venv and install dependencies
python3.12 -m venv /var/www/personnapress/.venv
/var/www/personnapress/.venv/bin/pip install --upgrade pip
/var/www/personnapress/.venv/bin/pip install -r /var/www/personnapress/backend/requirements.txt
```

### 3.3 Create the Production `.env`

```bash
nano /var/www/personnapress/backend/.env
```

Populate using the checklist below. **Generate fresh secrets** — do not reuse dev values.

**Generate a new `CREDENTIAL_ENCRYPTION_KEY`:**
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(24))"
```

**Generate a new `JWT_SECRET`:**
```bash
openssl rand -hex 32
```

#### Backend `.env` Checklist

```bash
# Database
DATABASE_URL=postgresql+asyncpg://postgres.[PROJECT-REF]:[PASSWORD]@aws-1-us-west-2.pooler.supabase.com:5432/postgres

# Secrets (generate fresh — do NOT reuse dev values)
JWT_SECRET=<openssl rand -hex 32>
CREDENTIAL_ENCRYPTION_KEY=<python3 -c "import secrets; print(secrets.token_urlsafe(24))">

# Google OAuth
GOOGLE_CLIENT_ID=229637131132-v86i6grtpllqgr2gqas1c3advori518g.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=<from Google Cloud Console>

# YouTube (optional; see "YouTube" in Step B6; never the login client above)
YOUTUBE_CLIENT_ID=<from Google Cloud Console>
YOUTUBE_CLIENT_SECRET=<from Google Cloud Console>
YOUTUBE_DAILY_UPLOADS_PER_ACCOUNT=20

# Twitter/X OAuth
X_CLIENT_ID=dW56bXF0YnhBTExiUUZRYUZYMGw6MTpjaQ
X_CLIENT_SECRET=<from Twitter Dev Portal>
X_REDIRECT_URI=https://www.personpress.com/api/auth/x/callback

# LinkedIn OAuth
LINKEDIN_CLIENT_ID=86ayg7642eu9pw
LINKEDIN_CLIENT_SECRET=<from LinkedIn Developer Portal>
LINKEDIN_REDIRECT_URI=https://www.personpress.com/api/auth/linkedin/callback

# WordPress.com OAuth
WP_COM_CLIENT_ID=143164
WP_COM_CLIENT_SECRET=<from WordPress.com App>
WP_COM_REDIRECT_URI=https://www.personpress.com/api/auth/wordpress-com/callback

# Stripe (live mode — from Step B2)
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_STARTER=price_live_...
STRIPE_PRICE_GROWTH=price_live_...
STRIPE_PRICE_AGENCY=price_live_...

# AI services
GEMINI_API_KEY=<same as dev or new key>
REPLICATE_API_TOKEN=<same as dev or new key>

# Observability (from Step B7)
SENTRY_DSN=https://<key>@sentry.io/<project-id>

# Email (from Step B8)
RESEND_API_KEY=re_...
EMAIL_FROM="PersonnaPress <noreply@personnapress.com>"

# App URL
APP_URL=https://www.personpress.com

# Supabase Storage
SUPABASE_URL=https://btulxmvzxhlqfrnwoxtm.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<from Supabase Dashboard → Settings → API>

# Trial period
TRIAL_DAYS=14
```

> **Security:** After creating the file, run `chown root:www-data /var/www/personnapress/backend/.env && chmod 640 /var/www/personnapress/backend/.env`. The file must not be world-readable. The app opens it as `www-data`, so with mode 600 and owner root it does not start.

### 3.3b AI agents (MCP): settings and checks

Set these only when the AI agents feature is released. Until then the server answers 404 on `/mcp`.

- `MCP_ENABLED=true` and `MCP_RESOURCE_URL=https://api.personpress.com/mcp`.
- `NEXT_PUBLIC_AI_AGENTS_ENABLED=true` on the web app. It is read while the site is built, so it takes a new build.
- `MEDIA_IMPORT_DIR`: folder for the temporary files of media imports. Empty uses `/var/tmp`. It must be on a real disk (`findmnt -T /var/tmp` must not say `tmpfs`), writable by `www-data`, with more than 3 GB free (`df -h /var/tmp`).
- Supabase, Storage settings: the project-wide upload limit must be at least the video limit (1 GB unless `VIDEO_UPLOAD_MAX_BYTES` is set). If it is lower, storage refuses to make the video bucket and every video upload fails, also a small one. The Free plan stops at 50 MB: production runs with `VIDEO_UPLOAD_MAX_BYTES=50000000` on the server and `NEXT_PUBLIC_VIDEO_MAX_MB=50` on the web app since the AI agents release. After an upgrade to Pro: raise the limit in Supabase first, then remove both settings, restart the server and build the web app.

**Order.** Turn on: first the server (`MCP_ENABLED`, then restart), then the web app's build. Turn off: first the web app's build, then the server. The pages then never offer something the server does not have. Between the two steps the server is on alone. An app that asks for a sign-in then ends on a page that says "AI apps cannot connect right now", and nothing is connected. The other way round, the AI agents page would show steps and errors for something that does not work. Turning off keeps all connections and tokens. They work again after the next turn on, so ask people to disconnect their apps if they should not.

After the release, once each:

1. Import a video over 200 MB from a public link, and an image. Watch `curl -w '%{time_total}'` on the health address and `free -m` while two large imports run.
2. Upload an image through an agent: the bucket `image-uploads` must be private, and a file over 5 MB must be refused.
3. Restart the service during an import: the restart is quick and the import ends as interrupted within about 5 minutes.
4. A Sentry event from a failed import holds no link.

### 3.4 Initialize the Database

```bash
cd /var/www/personnapress/backend
/var/www/personnapress/.venv/bin/alembic upgrade head
```

### 3.5 Install the spaCy Model

```bash
/var/www/personnapress/.venv/bin/python -m spacy download en_core_web_sm
```

> **Required:** the API will crash-loop on startup without this. The `deploy.sh` script runs this automatically on every deploy, but it must be done manually on first install.

### 3.6 Install and Start the Service

```bash
# Install systemd service
cp /var/www/personnapress/backend/deploy/personnapress-api.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable personnapress-api
systemctl start personnapress-api
systemctl status personnapress-api  # confirm: "active (running)"
```

### 3.6 Configure Nginx

> **Do this after DNS is pointing to the Droplet IP** — Certbot needs the domain to resolve.

```bash
# Install the site config
cp /var/www/personnapress/backend/deploy/nginx.conf /etc/nginx/sites-available/personnapress
ln -s /etc/nginx/sites-available/personnapress /etc/nginx/sites-enabled/personnapress
rm -f /etc/nginx/sites-enabled/default

# Test and reload
nginx -t          # must print "syntax is ok"
systemctl reload nginx

# Obtain TLS certificate
certbot --nginx -d api.personnapress.com
```

### 3.7 Smoke Test the API

```bash
curl https://api.personnapress.com/api/v1/health
# Expected: {"status":"ok"}
```

---

## Step B4 — Configure Vercel

### 4.1 Import the Project

1. Go to [vercel.com](https://vercel.com) → **Add New Project**
2. Import the PersonnaPress GitHub repository
3. Vercel will detect `vercel.json` at the repo root and set the root directory to `frontend` automatically

### 4.2 Set Environment Variables

Add these in **Project → Settings → Environment Variables** (set scope to *Production*):

| Variable | Value |
|---|---|
| `NEXT_PUBLIC_API_URL` | `https://api.personnapress.com` |
| `NEXT_PUBLIC_APP_URL` | `https://www.personpress.com` |
| `APP_URL` | `https://www.personpress.com` |
| `BACKEND_URL` | `https://api.personnapress.com` |
| `INTERNAL_API_URL` | `https://api.personnapress.com` |
| `NEXT_PUBLIC_STRIPE_PUBLISHABLE_KEY` | `pk_live_...` |
| `STRIPE_SECRET_KEY` | `sk_live_...` |
| `STRIPE_WEBHOOK_SECRET` | `whsec_...` (live) |
| `JWT_SECRET` | same as backend |
| `NEXT_PUBLIC_GOOGLE_CLIENT_ID` | same as backend |
| `GOOGLE_CLIENT_ID` | same as backend |
| `GOOGLE_CLIENT_SECRET` | same as backend ¹ |
| `NEXT_PUBLIC_X_CLIENT_ID` | `dW56bXF0YnhBTExiUUZRYUZYMGw6MTpjaQ` |
| `NEXT_PUBLIC_LINKEDIN_CLIENT_ID` | `86ayg7642eu9pw` |
| `WP_COM_CLIENT_ID` | `143164` |

> ¹ **Google only:** The Next.js Google callback route exchanges the token directly with Google's API, so `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are needed here. LinkedIn and X/Twitter callbacks just forward the auth code to the FastAPI backend — their secrets live on the Droplet only and must **not** be added to Vercel.

### 4.3 Trigger the First Deploy

Push to `main` or click **Redeploy** in the Vercel dashboard. Confirm the build succeeds and the preview URL loads the landing page.

### 4.4 Add Custom Domain

1. **Project → Settings → Domains** → add `personnapress.com` and `www.personnapress.com`
2. Vercel provides DNS records — you will apply them in Step B5

---

## Step B5 — DNS Configuration

In your DNS provider (wherever `personnapress.com` is registered):

| Record type | Name | Value |
|---|---|---|
| A or CNAME | `@` (root) | Vercel-provided value |
| CNAME | `www` | Vercel-provided value |
| A | `api` | Droplet IPv4 address |

> **Propagation:** DNS changes can take 5–30 minutes globally. Check with `dig personnapress.com` and `dig api.personnapress.com` until both resolve correctly.

After `api.personnapress.com` resolves, re-run the API smoke test:
```bash
curl https://api.personnapress.com/api/v1/health
# Expected: {"status":"ok"}
```

---

## Step B6 — Update OAuth Redirect URIs

Each OAuth provider must allowlist the production callback URL. Update all of them.

### Twitter/X

1. [developer.twitter.com](https://developer.twitter.com) → your App → **App settings → Authentication settings**
2. **Callback URIs** → add `https://www.personpress.com/api/auth/x/callback`
3. Update `X_REDIRECT_URI` in the Droplet's backend `.env` (already set correctly if you used the checklist above)

### LinkedIn

1. [linkedin.com/developers](https://www.linkedin.com/developers) → your App → **Auth tab**
2. **Authorized redirect URLs** → add `https://www.personpress.com/api/auth/linkedin/callback`
3. Update `LINKEDIN_REDIRECT_URI` in the Droplet `.env` (already set)

### WordPress.com

1. [apps.wordpress.com](https://developer.wordpress.com/apps/) → your App
2. **Redirect URL** → set to `https://www.personpress.com/api/auth/wordpress-com/callback`
3. Update `WP_COM_REDIRECT_URI` in the Droplet `.env` (already set)

### Google

1. [console.cloud.google.com](https://console.cloud.google.com) → **APIs & Services → Credentials** → your OAuth client
2. **Authorized redirect URIs** → add `https://www.personpress.com/api/auth/google/callback`
3. Update `APP_URL=https://www.personpress.com` in the Droplet `.env` (already set) — the backend constructs the Google redirect URI from `APP_URL`

### YouTube

People connect a YouTube channel with a **second** OAuth client. Google login keeps its own. Without the two keys, the YouTube card says "Connecting YouTube is not available yet." and nothing else changes.

**Do not set the YouTube keys before the release that can publish Shorts.** Until then people could connect a channel, but no post would go there.

`APP_URL` of the web app (Vercel) and of the server (Droplet) must be the same address, or the sign-in cookie is lost.

Release the server (with migration `3b1c9606adc7`) and the web app first. Then, in [console.cloud.google.com](https://console.cloud.google.com):

1. **APIs & Services → Library** → enable **YouTube Data API v3**.
2. **Google Auth Platform → Branding**: home page `https://www.personpress.com`, privacy policy `https://www.personpress.com/privacy`, terms `https://www.personpress.com/terms`.
3. **Google Auth Platform → Data Access**: add the scopes `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`.
4. **Google Auth Platform → Clients → Create client → Web application**. **Authorized redirect URIs**: exactly `https://www.personpress.com/api/auth/youtube/callback`. It must be `APP_URL` from the server's `.env` followed by `/api/auth/youtube/callback`, letter for letter. To test on another address, add that address too.
5. **Google Auth Platform → Audience**: set the app to **In production before customers connect**. While it is in Testing, only listed test users can connect, and Google ends their access after 7 days.
6. Put both keys in the Droplet's backend `.env` as `YOUTUBE_CLIENT_ID=...` and `YOUTUBE_CLIENT_SECRET=...` (never in Vercel) and restart the service.
7. Check on a test Client: connect, tick both boxes at Google, answer the question about children, disconnect. Then look at [the Google account's connections](https://security.google.com/settings/security/permissions): PersonPress is gone from the list.

Until Google has verified the app, people see "Google hasn't verified this app". The card explains it. When Google approves, set `YOUTUBE_REVIEW_PENDING` in `frontend/lib/youtube.ts` to `false` and release the web app.

**The first real Short.** Look at it by hand on YouTube, signed out: it has the visibility that was chosen in PersonPress. Until 2 November 2026 Google made every video of an unverified project private. It says that this has ended ([revision history](https://developers.google.com/youtube/v3/revision_history)). If a public Short is private all the same, stop offering YouTube and wait until Google has checked the app.

**Tests before a release that changes how a Short is sent.** The tests that guard against a second video only run on Postgres, and the normal test run skips them without an error. Use an empty throwaway database, never the real one:

```bash
cd backend
export DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:54999/youtube_check
export TEST_POSTGRES_URL=$DATABASE_URL
alembic upgrade head
python -m pytest -q tests/mcp/test_youtube_short.py -k postgres
```

No test may be skipped or fail.

Every day at 04:30 UTC the server reads each channel's name again. A channel whose access is gone (taken away at Google, or the channel or its account was closed) shows "Reconnect needed", and its connection is deleted 14 days later. A channel that could not be read for 28 days is deleted whatever the reason, and the log has an error for it: `its channel was not read for 28 days`. Google asks for this, so do not switch it off.

**Daily limit.** Google allows 100 uploads a day, for all customers together and not for each channel. Its day ends at midnight in California. Every upload that is started counts, also one that fails later. When the limit is reached, a Short is not sent and its card gives the time to retry. PersonPress does not retry by itself, and such a refusal uses up none of the three attempts. To see today's use: Google Cloud Console → **APIs & Services → YouTube Data API v3 → Quotas**, the row for video uploads.

So that one customer cannot use up the day for all others, one account can start 20 uploads a day. Change it with `YOUTUBE_DAILY_UPLOADS_PER_ACCOUNT` in the backend `.env` and restart. An account that reached it reads how many it sent and when it can retry, and no attempt is used up. When all customers together have started 80 uploads on one day, Sentry gets one warning, `PersonPress opened 80 YouTube uploads today`: ask Google for more then, as below.

To ask Google for more:

1. Read [Quota and Compliance Audits](https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits). Google raises the limit only after it has checked that the app follows the YouTube API Services Terms.
2. Send the [YouTube API Services Audit and Quota Extension Form](https://support.google.com/youtube/contact/yt_api_form) with the project number, how many uploads a day are needed and why, and the links to the privacy policy and the terms. If an audit was finished in the last 12 months, the same form asks for more without a full new audit.
3. Ask early. The limit stays 100 until Google answers.

**Way back:** remove both keys and restart. The card then offers only Disconnect to people who are connected. Without keys no channel can be read, so the daily check deletes every YouTube connection 28 days after its channel was last read: Google wants stored channel data refreshed or deleted within 30 days. Those people have to connect again once the keys are back.

### GitHub App

Connecting GitHub works with or without this. With it, people sign in at GitHub and can only connect accounts and repositories they can write to. Without it, somebody could claim an installation that a stranger made less than an hour ago, and organization accounts an owner approves later do not connect. The backend log then warns at every start: `The GitHub App is configured without GITHUB_APP_CLIENT_SECRET`.

**Before the release: look for installations that two accounts use.** Nothing is disconnected by this release, so an installation somebody claimed earlier stays connected. This query only reads. Run it on the live database:

```sql
SELECT github_installation_id,
       count(*) AS accounts,
       array_agg(email ORDER BY created_at) AS emails
FROM users
WHERE github_installation_id IS NOT NULL
GROUP BY github_installation_id
HAVING count(*) > 1
ORDER BY accounts DESC;
```

Two colleagues of one company are fine. Accounts that have nothing to do with each other are not: ask the owner of the GitHub account, and disconnect the other one. The query sees only the last installation of each account. Older ones are inside the encrypted connections, where SQL cannot read them.

Do the steps in this order. Release the server (with its database migration) and the web app first.

1. [github.com/settings/apps](https://github.com/settings/apps) → the PersonPress app → **General**.
2. **Callback URL**: add exactly `https://www.personpress.com/api/auth/github/callback`. It must be `APP_URL` from the server's `.env` followed by `/api/auth/github/callback`, letter for letter, or GitHub refuses every sign-in. To test on another address, add that address too.
3. **Setup URL**: keep `https://www.personpress.com/api/auth/github/callback`, and keep **Redirect on update** on. It is the same address on purpose.
4. **Request user authorization (OAuth) during installation**: leave it **off**. It switches the Setup URL off.
5. **User-to-server token expiration** (under Optional features): leave it on. We use the person's token once and never store it.
6. **Client secrets** → **Generate a new client secret**. Put it in the Droplet's backend `.env` as `GITHUB_APP_CLIENT_SECRET=...` (never in Vercel) and restart the service.
7. Check: connect GitHub on a test Client. GitHub asks once to authorize PersonPress, then the repository list shows only repositories you can write to.

Existing connections keep publishing and are never asked. A person signs in at GitHub the next time they connect or reconnect, and again when their last sign-in is more than 30 days old.

**Way back:** remove `GITHUB_APP_CLIENT_SECRET` and restart. What then holds:

- Connections keep publishing.
- A connection made with the sign-in keeps its list of repositories, and only those can be chosen. The list cannot be renewed while the secret is missing, so a repository that was added later does not appear.
- A new number is accepted only when nobody else uses it and the app was installed in the last 60 minutes. A number GitHub confirmed for the person, or that one of their connections uses, always passes.
- If somebody disconnects every Client of an installation, its list is gone. When they connect it again, they see every repository of the installation, also those they cannot write to.
- Every refused number gets the same answer. The reason is in the log: `GitHub installation ... refused`.

Do not tell a customer to remove the app on GitHub without saying what it does: it cuts off **every** PersonPress connection that uses that GitHub account, also those of their colleagues.

After updating the addresses above, restart the backend service so the new env values take effect:
```bash
systemctl restart personnapress-api
```

---

## Step B7 — Sentry Error Tracking

### 7.1 Create a Sentry Project

1. Go to [sentry.io](https://sentry.io) → **Projects → Create Project**
2. Platform: **Python**
3. Set alert frequency and notification preferences

### 7.2 Configure the DSN

1. Copy the DSN from the project settings (format: `https://<key>@<org>.ingest.sentry.io/<project-id>`)
2. Set `SENTRY_DSN=<your-dsn>` in the Droplet's `/var/www/personnapress/backend/.env`
3. Restart the service: `systemctl restart personnapress-api`

### 7.3 Verify

Trigger a test error (or wait for the first natural exception in production). Confirm the event appears in your Sentry project dashboard within ~60 seconds.

---

## Step B8 — Resend Email Domain Verification

### 8.1 Add the Domain

1. [resend.com/domains](https://resend.com/domains) → **Add Domain** → enter `personnapress.com`
2. Resend provides DKIM and SPF DNS records

### 8.2 Add DNS Records

In your DNS provider, add:

| Record type | Name | Value |
|---|---|---|
| TXT | `resend._domainkey` | DKIM public key (from Resend) |
| TXT | `@` | SPF record (from Resend — merge with existing if present) |
| MX | `send` | Resend MX (only needed for inbound — optional) |

### 8.3 Verify in Resend

Click **Verify** in the Resend dashboard. Status turns green when DNS propagates (~5–15 minutes).

### 8.4 Send a Test Email

In the app, trigger a user verification email or deletion warning email. Confirm delivery to your inbox with the correct `from` header: `PersonnaPress <noreply@personnapress.com>`.

---

## End-to-End Smoke Test

Once all steps are complete, walk through this checklist:

```
[ ] Landing page loads at https://www.personpress.com
[ ] "Get Started" button routes to /register
[ ] User can register with email — verification email arrives from noreply@personnapress.com
[ ] User can log in with Google OAuth
[ ] Authenticated user can reach /dashboard
[ ] User can create a client and run the onboarding flow
[ ] Brain dump → campaign generation completes successfully
[ ] "Subscribe" button opens the Stripe Customer Portal with plans visible
[ ] Test subscription via Stripe test card → subscription webhook fires → user tier updates
[ ] Platform connection (Twitter/LinkedIn/WordPress) OAuth flow completes
[ ] Stripe billing portal shows correct plan and cancel option
[ ] Any backend exception appears in Sentry within 60 seconds
[ ] curl https://api.personnapress.com/api/v1/health → {"status":"ok"}
```

---

## Ongoing Deployments

After the initial launch, use the `deploy.sh` script at the repo root for all subsequent releases.

### Setup (one-time)

```bash
# Add to your shell profile (~/.zshrc or ~/.bashrc)
export DROPLET_IP=<your-droplet-ip>
export SSH_USER=root
```

### Deploy

```bash
# After merging to main:
./deploy.sh
```

The script: SSHs into the Droplet → `git pull origin main` → `pip install -r requirements.txt` → `alembic upgrade head` → `systemctl restart personnapress-api`. It fails fast on any error (`set -euo pipefail`).

> **Vercel deploys automatically** on every push to `main` — no manual step needed on the frontend side.

**When a migration fails.** Each migration has its own transaction, so the ones before it stay applied and the failed one changes nothing. The old code keeps running. Read the message, then run `./deploy.sh` again: it goes on where it stopped. Do not leave it for later: after migration `2aa62cd3cde3` the old code publishes no scheduled Blog.

**A restart lets running publishes finish (36-4).** Before the migrations, the script copies `backend/deploy/personnapress-api.service.d/drain.conf` to `/etc/systemd/system/personnapress-api.service.d/`, which gives a stop up to 180 seconds, and it stops there when systemd does not report `3min`. With no publish running and no long request open a stop takes a second or two. The API answers nothing until the new process is up. After the start, writing, scans and week plans that were cut off are closed with a reason, and the Campaign or week plan they used is given back.

A publish that takes longer than 90 seconds after the stop, such as a large video, is cut off. An upload that blocks the process can use up the whole 180 seconds, and systemd then kills it. Either way nothing is posted twice: about two minutes after the start the post shows that its result is unknown, and asks to check the platform first.

**One process only.** What was cut off is recognised by its start: every open job from before the start of this process counts as left over. So keep `--workers 1`, and never run a second backend on the live database, not on a laptop either. It would close work that is going on.

**The release that brings this in** is stopped by the old code. That process gets the 180 seconds, because systemd reads the new file first, and uvicorn waits for open requests, publish now and writing among them. But it cancels a scheduled publish at once. Work that runs outside a request is cut off too. Start the release when this returns no row:

```sql
SELECT id::text, job_type, status, coalesce(started_at, created_at) AS since FROM jobs
WHERE status IN ('pending', 'in_progress')
  AND job_type IN ('publish', 'scheduled_publish', 'github_publish', 'generation', 'ingestion', 'questionnaire',
                   'recording_transcription', 'clip_suggestion')
  AND created_at > now() AT TIME ZONE 'UTC' - interval '1 day'
UNION ALL
SELECT id::text, 'week plan', status::text, updated_at FROM roadmaps
WHERE status IN ('pending', 'generating') AND updated_at > now() AT TIME ZONE 'UTC' - interval '1 day'
UNION ALL
SELECT id::text, job_type, status, scheduled_at FROM jobs
WHERE status = 'scheduled'
  AND scheduled_at > now() AT TIME ZONE 'UTC' - interval '10 minutes'
  AND scheduled_at < now() AT TIME ZONE 'UTC' + interval '5 minutes';
```

**Posts that would go out at the first start.** The old code could lose a scheduled post. The new one finds it: up to 24 hours late it goes out at once, later than that it is closed as failed with a Retry. Run this just before the release, which only reads, and show the result to the owner first. Whatever should not go out has to be cancelled on its Campaign page, or held by editing the Campaign, which sends it back to review.

```sql
SELECT cl.name AS client, c.id AS campaign, coalesce(c.scheduled_at, j.scheduled_at) AS was_due,
       CASE WHEN coalesce(c.scheduled_at, j.scheduled_at) >= now() AT TIME ZONE 'UTC' - interval '24 hours'
            THEN 'goes out' ELSE 'fails, with a Retry' END AS at_the_start,
       left(coalesce(c.x_post, c.linkedin_post, c.facebook_post, c.instagram_caption, c.brain_dump), 80) AS text
FROM jobs j
JOIN campaigns c ON c.id = j.campaign_id
JOIN clients cl ON cl.id = c.client_id
WHERE j.job_type = 'scheduled_publish' AND j.status = 'scheduled' AND c.status = 'approved'
  AND coalesce(c.scheduled_at, j.scheduled_at) < now() AT TIME ZONE 'UTC'
ORDER BY was_due;
```

Afterwards, on the server. Ask for this one property only: the environment of the service holds its secrets.

```bash
systemctl show personnapress-api --property=TimeoutStopUSec     # TimeoutStopUSec=3min
systemctl show personnapress-api --property=DropInPaths         # names drain.conf
systemctl show personnapress-api --property=ExecStart           # runs the uvicorn command, with one worker
```

**Going back** to a release before this one: the old code waits longer than it needs to with the file in place, so take it away before the restart.

```bash
sudo rm /etc/systemd/system/personnapress-api.service.d/drain.conf
sudo systemctl daemon-reload
```

### The release with post numbers for every format (36-5a)

These notes are for migrations `ef20a40f0108` and `34be9a2c8b80`. Both queries only read, and both work before the release.

Migration `01ec99fa7a64` (36-5b) follows them. It removes the texts and names in comments that the old release stored with Facebook numbers, keeps their count, and prints how many readings it cleaned. There is no way back, and nothing needs one. What the old code still writes until its restart, the first sweep of the new code cleans.

**1. Before the release: do stored LinkedIn answers name their post?** The migration empties every LinkedIn reading whose answer names no post, because such an answer is the total of the whole company page. The answer itself is kept in `raw`.

```sql
SELECT CASE WHEN pp.platform_post_id LIKE 'urn:li:share:%' THEN 'share'
            WHEN pp.platform_post_id LIKE 'urn:li:ugcPost:%' THEN 'ugcPost'
            ELSE 'other' END AS kind,
       count(*) AS answers,
       count(*) FILTER (WHERE named) AS with_a_name,
       count(*) FILTER (WHERE NOT named) AS without_a_name,
       max(pm.captured_at) AS newest
FROM post_metrics pm
JOIN published_posts pp ON pp.id = pm.published_post_id
CROSS JOIN LATERAL (SELECT COALESCE(pm.raw #>> '{elements,0,share}', '') <> ''
                        OR COALESCE(pm.raw #>> '{elements,0,ugcPost}', '') <> '' AS named) answer
WHERE pm.platform = 'linkedin' AND pm.raw #> '{elements,0,totalShareStatistics}' IS NOT NULL
GROUP BY 1
ORDER BY 1;
```

`ugcPost` and `other` should be without a name: those are the false totals. `share` should be with a name. If shares have none, stop: LinkedIn then does not answer as documented, and the release would empty good numbers and store no new ones for shares.

**2. Release between two metrics sweeps.** The old sweep can hold `post_metrics` for minutes while it waits for LinkedIn. The migration waits 30 seconds for it and then fails. A sweep starts every 30 minutes, counted from the last start of the service:

```sql
SELECT status, created_at, completed_at, now() AT TIME ZONE 'UTC' AS now
FROM jobs WHERE job_type = 'metrics_poll' ORDER BY created_at DESC LIMIT 1;
```

Start `./deploy.sh` when the status is `complete` and `created_at` is less than 20 minutes ago. If the migration still says that a table `stayed in use for 30 seconds`, wait a minute and run `./deploy.sh` again.

**3. Read what the migrations print.** They list the feed rows they made or corrected, and count the readings they joined, left alone and emptied. Publishing waits for well under a second. Deleting a Campaign or Client can wait longer, about 20 seconds for 100,000 readings.

### The release with covers and Trial Reels (36-8a)

No migration. `deploy.sh` restarts one service with one worker, and the old process ends before the new one starts, so the two releases never publish side by side.

**Before the release: old posts that nothing remembers.** Until now, a retry that worked wiped the results of its job. For LinkedIn, Instagram, Facebook and Threads the new code finds the post in `published_posts` and never sends it again. That table has no X posts, no blog sites (WordPress, Webflow) and no post whose id never came back. This query only reads. It counts, per platform, the published Campaigns where the post is probably out and nothing says so:

```sql
SELECT pc.platform, count(*) AS campaigns
FROM campaigns c
JOIN platform_connections pc ON pc.client_id = c.client_id AND pc.platform <> 'github_pages'
WHERE c.status = 'published'
  AND EXISTS (SELECT 1 FROM jobs j WHERE j.campaign_id = c.id AND j.status = 'complete'
              AND j.job_type IN ('publish', 'scheduled_publish') AND j.error_details IS NULL)
  AND NOT c.excluded_platforms ? pc.platform::text
  AND NOT EXISTS (SELECT 1 FROM published_posts p WHERE p.campaign_id = c.id AND p.platform = pc.platform::text)
  AND NOT EXISTS (SELECT 1 FROM campaign_posts p WHERE p.campaign_id = c.id AND p.platform = pc.platform::text
                  AND p.status = 'published' AND p.post_format <> 'feed')
  AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.campaign_id = c.id AND j.status IN ('complete', 'failed')
                  AND j.job_type IN ('publish', 'scheduled_publish')
                  AND j.error_details ~ ('"' || pc.platform || '": "(success|success_text_only|already_published)"'))
  AND CASE pc.platform::text WHEN 'x' THEN c.x_post WHEN 'linkedin' THEN c.linkedin_post
      WHEN 'instagram' THEN c.image_url WHEN 'facebook_page' THEN coalesce(c.facebook_post, c.linkedin_post)
      WHEN 'threads' THEN coalesce(c.threads_post, c.linkedin_post) ELSE c.blog_html END <> ''
GROUP BY pc.platform
ORDER BY 2 DESC;
```

Known limit: for these, "Publish to more platforms" still offers the platform, and sending there posts a second time. A platform that was connected after the Campaign was published is counted too, and there the first post is really missing. To see the Campaigns, replace the first line with `SELECT c.id, c.client_id, pc.platform` and leave out the last two lines. Every retry after the release keeps its results, so the number does not grow.

**Going back.** Fix forward if you can. The old code refuses to publish a video post that holds a cover or a trial. If you must go back:

1. Wait until this query finds nothing. It lists the posts with a cover or a trial that are being published now, or whose result is not known yet. A post that stays in the list has to be checked on the platform by hand.

```sql
SELECT id, platform, status, content ->> 'trial' AS trial, meta ->> 'publish_attempt' AS attempt
FROM campaign_posts
WHERE content ?| ARRAY['cover_media_id', 'cover_offset_ms', 'trial'] AND status <> 'published'
  AND (meta ? 'publish_attempt' OR meta ? 'publish_continuation'
       OR (meta #>> '{publish_claim,expires_at}')::float8 > extract(epoch FROM now()));
```

2. Stop the service, remove the covers, then start the old code: it tries every due post as soon as it starts. These posts go out without their own cover.

```sql
UPDATE campaign_posts
SET content = content - 'cover_media_id' - 'cover_offset_ms'
WHERE content ?| ARRAY['cover_media_id', 'cover_offset_ms'] AND status <> 'published';
```

3. **Never remove `trial`.** The old code would post a Trial Reel as a normal Reel, to every follower. With `trial` in place it refuses the post and nothing goes out. Those posts wait for the new release, or for a customer who makes the post again.

4. **Check the plain Posts with an unknown result by hand.** For these the old code ignores `publish_attempt`: a plain Retry sends the Post again, even when the first one is live. Before you go back, look at the account for each row below, and let the customer choose "It is live" or "Post again anyway". What is still in the list after going back must not be retried in the app unless you checked that the Post is not there.

```sql
SELECT campaign_id, platform, status, updated_at, meta ->> 'publish_attempt' AS attempt
FROM campaign_posts
WHERE post_format = 'feed' AND meta ? 'publish_attempt'
ORDER BY updated_at;
```

   The old code does not read `confirmed_live` either. A Post that was confirmed as live is safe from Retry, because its result is stored as a success. If its Campaign still has a schedule, cancel that before you go back:

```sql
SELECT j.campaign_id, j.scheduled_at, p.platform
FROM jobs j JOIN campaign_posts p ON p.campaign_id = j.campaign_id
WHERE j.job_type = 'scheduled_publish' AND j.status = 'scheduled' AND p.meta ? 'confirmed_live';
```

**The first real Trial Reel.** Instagram documents no field that says a published Reel is a trial, so PersonPress cannot check it. Its documentation also does not say what `share_to_feed` does together with `trial_params`; both are sent. Look at the first one by hand, in the Instagram app of that account:

- The Reel is marked as a trial, and followers do not see it in their Feed or on the profile.
- With "manual", the app offers to share it with everyone. With "auto", it says that this happens by itself.
- If it went out as a normal Reel, stop offering trials and send `share_to_feed` only when there is no trial.

### The release that deletes posted videos (36-9)

No migration. From this release on, a video is deleted from storage 7 days after nothing needs it any more. **A deleted file cannot be brought back.** The hourly cleanup does the work, 20 videos per run, and nothing is deleted until you set a start date.

**How the 7 days count.** The cleanup looks at every video once an hour. When it first finds that no post needs a video any more, it notes that moment on the video. The video goes 7 days after the latest of three: that moment, the last post, and the start date. From the note on, the customer sees "Will be deleted on 4 Jan 2027." at the video. When a post needs the video again, the next run takes the note off, and the 7 days begin again later. Every run also confirms the notes that still hold. A note that no run confirmed for 3 hours does not count: the page shows no date, and the next run starts the 7 days again. So an old post, a mistyped start date, a server that was down or a restored backup never deletes anything without 7 days in which the date was visible.

The number of days is kept with the note. When you lower `VIDEO_RETENTION_DAYS`, the dates that customers see already do not become earlier. A higher number counts for every video at once.

**1. Before the release: run the tests on Postgres.** Required. The locks and the notes only exist there, and the normal test run leaves these tests out. Use an empty throwaway database, never the real one:

```bash
cd backend
export DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:54999/retention_check
export TEST_POSTGRES_URL=$DATABASE_URL
alembic upgrade head
python -m pytest -q tests/db/test_video_retention_postgres.py
```

No test may be skipped or fail.

**2. Set the start date.** In `/var/www/personnapress/backend/.env`, the day of the release (UTC):

```bash
VIDEO_RETENTION_STARTS_AT=2027-01-31
```

The rule begins at the end of that day. A time with its zone works too, such as `2027-01-31T10:00Z`. Anything else (another order of day and month, a time without a zone, a day before the rule was written) counts as not set. Set it on the day the customers can read the notice, not earlier: the notice is in the frontend, so that release has to be live too.

Also update the effective date of the Privacy page (`frontend/app/(public)/privacy/page.tsx`, with its test) and `GUIDE_MODIFIED` in `frontend/components/marketing/mcp/mcp.data.ts`: both texts changed.

**3. Check that storage and database belong together.** The server deletes nothing when the project in `SUPABASE_URL` is not in the user or the host of `DATABASE_URL`, or when `DATABASE_URL` names another host or user after the question mark (`?host=`). That protects the files when somebody runs this code with the storage keys of production and another database. It also means that a custom domain in `SUPABASE_URL` stops all deletion. The log then says once: `SUPABASE_URL and DATABASE_URL do not name the same Supabase project`.

**4. See what would be deleted.** This only reads: every database transaction of the script is read only, and storage is only asked for lists of files. Run it on the server after the deploy, and again on the day before the first deletion.

```bash
cd /var/www/personnapress/backend
/var/www/personnapress/.venv/bin/python -m scripts.video_retention_preview                       # with the settings in .env
/var/www/personnapress/.venv/bin/python -m scripts.video_retention_preview --release 2027-01-31  # as if the rule began on that day
```

It says whether the rule is on, how many videos go and how much space that frees, from which day, how many have their date already, the first 20 videos by name (`--list 200` for more), why the others stay, and how many leftover files there are. The hourly log says the same in one line:

```bash
journalctl -u personnapress-api --since "2 hours ago" | grep "video retention"
```

`counting only, no start date` means that the date is missing. `waiting` are the videos with a date, `done` the ones that get it next. The others stay for as long as the reason holds:

| In the log | Why the video stays |
|---|---|
| `never_posted` | No published post sent it. Such a video is never deleted by this rule. |
| `post_pending` | A post that has it is not out yet. |
| `post_failed` | A post that has it failed, and can be tried again. |
| `publish_open` | The Campaign has a publish that runs, waits or is scheduled. |
| `result_unknown` | Nobody knows whether a post went out. The customer has to choose "It is live" or "Post again anyway". |
| `sent_unclear` | A person confirmed the post, or a later run found it posted, and no record says which video was sent. |
| `no_post_time` | A post has no time at which it went out. |
| `file_unclear` | The file is not where a Campaign video is kept. |
| `file_shared` | Another video uses the same file. |

**Leftover files.** The same cleanup looks for video files in the Campaign folders of storage that no video in the database names, such as a cancelled upload that still arrived. It deletes them only while the rule is on, only when they are older than 7 days, and 20 at most per run. When fewer than half of the Campaign folders are known to the database, it deletes nothing and reports it to Sentry. Other folders, such as `clip-exports`, are not looked into.

**To stop it,** set `VIDEO_RETENTION_ENABLED=false` and restart the service. Nothing is deleted then, no video, no leftover file and no file of a video that was marked already: those go once it is on again. The first hourly run while it is off takes all dates away, and every video starts its 7 days again when it is back on. If that is what you want, wait for that run before you switch it on again: the log says `counting only, switched off`. When it was off for less than an hour and no run came, the old dates still hold.

**After an outage or a restored backup of the database** there is nothing to do. Dates that no run confirmed for 3 hours do not count, so those videos get 7 new days.

**When Sentry says "Deleted videos still have their file in storage after a day",** storage refuses to delete them. Look for `storage` in the log of the same hour. The run tries again every hour.

**Going back** to a release before this one: the old code does not know the status `removed`. It deletes nothing by itself, but the Media of a Campaign with a deleted video does not load. Fix forward if you can. This lists those Campaigns:

```sql
SELECT campaign_id, count(*) FROM media_items WHERE media_type = 'video' AND meta ->> 'status' = 'removed' GROUP BY 1;
```

### The release with a separate time per platform (36-6a)

No migration. A Campaign can now have several waiting `scheduled_publish` jobs, one for each time. Schedules made by the old release go out as before.

**Backend first.** The screens that offer several times, and the calendar that asks for `status=may_be_live`, need this backend. An old backend answers 422 to both.

**After the release** this lists the Campaigns with more than one time. Each row is one Campaign, with its next time and its last one:

```sql
SELECT c.id AS campaign, cl.name AS client, count(*) AS times, min(j.scheduled_at) AS next, max(j.scheduled_at) AS last
FROM jobs j
JOIN campaigns c ON c.id = j.campaign_id
JOIN clients cl ON cl.id = c.client_id
WHERE j.job_type = 'scheduled_publish' AND j.status = 'scheduled'
GROUP BY c.id, cl.name
HAVING count(*) > 1
ORDER BY next;
```

In the log, `waits for it` at a `run_publish` line means that a run found another publish of its Campaign still open. It tries again every 30 seconds. That is normal while a video is processed. When the same job says so for more than half an hour, look at the open publish of that Campaign.

**A blog post without an answer.** When WordPress, WordPress.com or Webflow takes the request and gives no answer, the Campaign now says that the article may be live and asks the person to check. Before, it said that it failed, and Retry could post it a second time. This also holds when the client changes from its own WordPress site to WordPress.com, or back.

**Approved after its time.** When a Campaign is approved after the time of one of its posts, that post is not sent. It now shows as failed with a Retry, and the Campaign as partly published, unless nothing went out and nothing waits. Then the Campaign stays Approved without a time, as before.

**Published, then scheduled again.** A Published, partly published or failed Campaign can get a time for the posts that are not out. It then shows as Approved or scheduled until the last of them ended. That is right, and cancelling brings the old status back.

**WordPress.com.** A schedule or a publish that named `wordpress` for a WordPress.com site was accepted and then sent nothing, without a word. Those that still wait are sent now. This finds the ones that wait:

```sql
SELECT j.id AS job, j.campaign_id AS campaign, j.scheduled_at
FROM jobs j
JOIN campaigns c ON c.id = j.campaign_id
WHERE j.job_type = 'scheduled_publish' AND j.status = 'scheduled'
  AND j.result->'scheduled_platforms' ? 'wordpress'
  AND EXISTS (SELECT 1 FROM platform_connections p WHERE p.client_id = c.client_id AND p.platform = 'wordpress-com')
  AND NOT EXISTS (SELECT 1 FROM platform_connections p WHERE p.client_id = c.client_id AND p.platform = 'wordpress')
ORDER BY j.scheduled_at;
```

**Going back** to a release before this one: **the query above must find nothing first.** The old code expects one waiting job per Campaign. With two, the Campaign page and every change of the schedule answer with an error, and a time that is missed is not caught up. The first run that ends would also close the Campaign and show it as published, although other posts still wait. So, for each Campaign in the list, with the new release still running: let it go out, or set one time for everything that waits, or unschedule it. A Campaign with one waiting time needs nothing. When some of its posts went out at an earlier time, the old code takes its status from the last run alone.

### The release where agents write and schedule articles (36-7)

No migration, and nothing to switch on. Agents see the new tools the next time they connect.

**The text of a blog that is still hidden.** Before, a hidden article of a Campaign could keep the text from before the last edit, and publishing it in Blog put that old text live. Approving the Campaign, publishing the article and scheduling it now bring it up to the approved text first. This holds for articles from before the release too. An article that somebody edited in Blog, or that was live before, keeps its own text.

**A blog that was taken out of its Campaign.** Its hidden article cannot be published or scheduled any more: the answer is a 409 that says to edit the article in Blog first. After an edit there it can go live. This lists them:

```sql
SELECT a.id AS article, a.title, c.id AS campaign, cl.name AS client
FROM articles a
JOIN campaigns c ON c.id = a.campaign_id
JOIN clients cl ON cl.id = a.client_id
WHERE a.status = 'hidden' AND a.first_published_at IS NULL AND coalesce(c.blog_html, '') = ''
  AND c.status IN ('approved', 'published')
  AND (SELECT count(*) FROM article_revisions r WHERE r.article_id = a.id) = 1;
```

**Going back** needs nothing. Articles that were brought up to date keep the approved text.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `curl` to API returns `502 Bad Gateway` | uvicorn not running | `systemctl status personnapress-api` — check logs with `journalctl -u personnapress-api -n 50` |
| Stripe webhook returns `400` | Wrong `STRIPE_WEBHOOK_SECRET` | Re-copy the `whsec_...` from Stripe Dashboard → Webhooks → your endpoint |
| OAuth callback returns `400 Redirect URI mismatch` | Provider allowlist not updated | Recheck Step B6 for that provider |
| Email not delivered | Resend domain not verified | Check Resend → Domains → `personnapress.com` status |
| Sentry events not appearing | `SENTRY_DSN` empty or wrong | `grep SENTRY_DSN /var/www/personnapress/backend/.env` — restart service after fix |
| Trialing user sees empty Stripe portal | Customer portal not configured | Recheck Step B2.5 — "Allow customers to subscribe to products" must be enabled |
| `alembic upgrade head` fails | DB connection string wrong | Verify `DATABASE_URL` uses the **pooler** URL (not direct connection) from Supabase |
