import type { Metadata } from "next";
import Link from "next/link";
import { BRAND_NAME, LEGACY_BRAND_NAME } from "@/lib/brand";

import { aiAgentsEnabled } from "@/lib/aiAgentsSwitch";
import { PROFILE_HREF } from "@/lib/plans/links";

export const metadata: Metadata = {
  title: "Privacy Policy",
  description: "PersonPress Privacy Policy",
  robots: { index: true, follow: true },
};

export default function PrivacyPage() {
  return (
    <article className="prose max-w-3xl mx-auto px-6 py-12">
      <p className="not-prose mb-6">
        <Link href="/" className="text-sm text-[#555555] hover:text-[#111111] underline underline-offset-2">
          Back to PersonPress
        </Link>
      </p>

      <h1>Privacy Policy</h1>
      <p className="lead">Effective date: 30 December 2026</p>
      <p>{BRAND_NAME} was formerly named {LEGACY_BRAND_NAME}.</p>

      <p>
        PersonPress (&quot;we&quot;, &quot;us&quot;, or &quot;our&quot;) is
        committed to protecting your privacy. This policy explains what data we
        collect, how we use it, and your rights.
      </p>

      <h2>1. What We Collect</h2>
      <p>We collect the following information when you use PersonPress:</p>
      <ul>
        <li>
          Your email address and hashed password, or your Google profile
          information (name, email, Google account ID) if you sign in with
          Google OAuth
        </li>
        <li>
          Website URLs and content you provide for brand voice analysis
        </li>
        <li>Brain Dump text you enter when creating campaigns</li>
        <li>Files you upload (images and documents for content generation)</li>
        <li>Billing information processed by Stripe (we do not store card numbers)</li>
      </ul>

      <h3>Social Platform Connections</h3>
      <p>
        When you connect a social platform or publishing destination,
        PersonPress stores the OAuth credentials required to publish on your
        behalf. Specifically:
      </p>
      <ul>
        <li>
          <strong>Facebook Pages and Instagram</strong>: encrypted Page Access
          Tokens, long-lived user tokens, Facebook Page IDs, Instagram Business
          Account user IDs, and account display names
        </li>
        <li>
          <strong>Threads</strong>: encrypted long-lived user access tokens and
          Threads user IDs
        </li>
        <li>
          <strong>YouTube</strong>: encrypted OAuth 2.0 access and refresh
          tokens, your channel&apos;s name, handle and ID, and your answer
          about whether the channel is made for kids
        </li>
        <li>
          <strong>X (Twitter)</strong>: encrypted OAuth 2.0 access and refresh
          tokens
        </li>
        <li>
          <strong>LinkedIn</strong>: encrypted OAuth 2.0 access tokens and
          LinkedIn member URNs
        </li>
        <li>
          <strong>WordPress.com</strong>: encrypted OAuth access tokens and site
          identifiers
        </li>
        <li>
          <strong>WordPress (self-hosted)</strong>: credentials you provide
          (stored encrypted)
        </li>
        <li>
          <strong>GitHub Pages</strong>: GitHub App installation IDs and
          repository identifiers
        </li>
        <li>
          <strong>Webflow</strong>: encrypted API tokens and site identifiers
        </li>
      </ul>
      <p>
        All OAuth tokens are encrypted at rest. We do not collect or store your
        social posts, followers, messages, or any other content from connected
        platforms beyond what is necessary to authenticate and publish.
      </p>

      <h2>2. How We Use Your Data</h2>
      <p>We use your data solely to provide the PersonPress service:</p>
      <ul>
        <li>
          Blog posts and social content are generated using an AI language
          model. Depending on your account configuration, content may be
          processed by the <strong>Google Gemini API</strong> or the{" "}
          <strong>Anthropic Claude API</strong>. Your content is sent to the
          active AI provider for processing.
        </li>
        <li>
          Featured images are generated using the{" "}
          <strong>Replicate API (FLUX 1.1 Pro model)</strong>, developed by
          Black Forest Labs. Images you request may be processed by their
          infrastructure.
        </li>
        <li>Authentication and session management</li>
        <li>Billing and subscription management via Stripe</li>
        <li>
          Publishing content to platforms you have connected (Facebook Pages,
          Instagram, Threads, YouTube, X, LinkedIn, WordPress, GitHub Pages,
          Webflow) using the OAuth credentials you authorized
        </li>
      </ul>

      {/* Approved by the owner on 2026-12-24, connected apps and cookies on 2026-12-25, to appear with the AI agents release. */}
      {aiAgentsEnabled() && (
        <>
          <h3>AI Agents You Connect</h3>
          <p>
            If you connect an AI app to PersonPress, that app can read the
            content of your account: your Clients, brand voices, Campaigns,
            articles, results, recording transcripts, and the names of your
            connected accounts. The app&apos;s provider handles that data under
            its own terms and privacy policy. For each access token you
            create, we store the name and access level you choose, a hashed
            access key and its first characters, when you created it, when it
            expires or was revoked, and when it was last used. An agent cannot
            see your password, card details or the credentials of your
            connected platforms. You can end its access at any time in your Account.
          </p>
          {/* The times come from backend/app/db/repositories/oauth.py; tests/mcp/test_sign_in_rules.py compares them. */}
          <p>
            When you connect an AI app by signing in, we store the name the app
            gives itself, the addresses it sends you back to, the access level
            you choose, when you connected it, last used it and disconnected
            it, and hashed keys. We delete this 30 days after you disconnect
            the app, or after about four months without use. The app&apos;s
            own registration, with its name and addresses, stays until 30 days
            after we delete the last person&apos;s connection to it, or 90 days
            if nobody connected it. Each sign-in request is deleted after about a day.
          </p>
        </>
      )}

      <h2>3. Third-Party Services</h2>
      <p>
        PersonPress relies on the following third-party services to operate.
        Each has its own privacy policy:
      </p>
      <ul>
        <li>
          <strong>Google Gemini API</strong>: content generation (optional AI
          provider)
        </li>
        <li>
          <strong>Anthropic (Claude API)</strong>: content generation (default
          AI provider)
        </li>
        <li>
          <strong>Replicate / Black Forest Labs (FLUX 1.1 Pro)</strong>: image
          generation
        </li>
        <li>
          <strong>Meta (Facebook, Instagram, Threads)</strong>: publishing
          integration via the Meta Graph API and Threads API
        </li>
        <li>
          <strong>YouTube (Google)</strong>: publishing integration via YouTube
          API Services
        </li>
        <li>
          <strong>X Corp (Twitter)</strong>: publishing integration via the X
          API v2
        </li>
        <li>
          <strong>LinkedIn</strong>: publishing integration via the LinkedIn API
        </li>
        <li>
          <strong>WordPress.com / Automattic</strong>: publishing integration
        </li>
        <li>
          <strong>GitHub</strong>: publishing integration via the GitHub App API
        </li>
        <li>
          <strong>Webflow</strong>: publishing integration via the Webflow API
        </li>
        <li>
          <strong>Stripe</strong>: billing and payment processing
        </li>
        <li>
          <strong>Supabase</strong>: data storage and file hosting
        </li>
        <li>
          <strong>Vercel</strong>: frontend hosting and edge delivery
        </li>
        <li>
          <strong>Resend</strong>: transactional email (account verification,
          notifications)
        </li>
        <li>
          <strong>Sentry</strong>: error monitoring (anonymized stack traces;
          no personal content is sent)
        </li>
      </ul>
      <p>
        We encourage you to review the privacy policies of these services, as
        they govern how your data is handled on their platforms.
      </p>

      <h2>4. Data Retention</h2>
      <p>
        Except for videos you have posted, your data is retained for the
        lifetime of your account. OAuth tokens for connected platforms are
        deleted immediately when you disconnect a platform or when your
        account is deleted.
      </p>
      <p>
        Videos you upload are deleted from our storage 7 days after they are
        posted everywhere you chose. When a posted video was made from a clip,
        the finished export of that clip is deleted too. A clip you have not
        posted yet is kept. This does not change the posts on your social
        accounts.
      </p>
      <p>After your free trial expires and you do not upgrade:</p>
      <ul>
        <li>After 30 days your account is flagged for deletion</li>
        <li>A 7-day warning email is sent</li>
        <li>
          After 37 days total, your account and all associated data (clients,
          campaigns, platform connections, uploaded files, and OAuth tokens) are
          permanently deleted
        </li>
      </ul>

      <h2>5. Meta Platform Data and Data Deletion</h2>
      <p>
        PersonPress is a registered Meta app that uses the Meta Graph API to
        publish to Facebook Pages, Instagram Business Accounts, and Threads.
        In accordance with Meta&apos;s Platform Terms:
      </p>
      <ul>
        <li>
          We only request the permissions necessary to publish content on your
          behalf:{" "}
          <code>
            instagram_content_publish, pages_manage_posts,
            threads_content_publish
          </code>{" "}
          and the read permissions required to discover your connected accounts.
        </li>
        <li>
          We do not access or store your personal Facebook profile, friend
          lists, private messages, or any data beyond platform tokens and
          account identifiers.
        </li>
        <li>
          Meta may notify us when you remove PersonPress from your Facebook
          app settings. To fully remove all associated data, delete your
          PersonPress account from the{" "}
          <Link href={PROFILE_HREF}>Account page</Link>.
        </li>
      </ul>
      <p>
        To delete all data PersonPress holds from your Meta platform
        connections, delete your PersonPress account from the{" "}
        <Link href={PROFILE_HREF}>Account page</Link>.
      </p>

      {/* The connection card links here. Google reads this section when it reviews the app. */}
      <h2 id="youtube">6. YouTube and Google User Data</h2>
      <p>
        PersonPress uses YouTube API Services to upload Shorts to the YouTube
        channel you connect. When you use this feature, the{" "}
        <a href="https://www.google.com/policies/privacy">Google Privacy Policy</a>{" "}
        also applies.
      </p>
      <ul>
        <li>
          We ask for two permissions: to upload videos, and to view your
          YouTube account. We use the first only to post the videos you choose.
          We use the second only to show which channel is connected and to check
          whether YouTube has finished processing a Short you posted.
        </li>
        <li>
          We send YouTube the video, title, description and settings of each
          Short you publish. We store the address and ID of the published Short
          so you can open it, and what we told YouTube about whether it is made
          for kids.
        </li>
        <li>
          While a Short is being sent, we also keep the address of its upload,
          encrypted. We count how many uploads your account starts each day,
          because YouTube limits them.
        </li>
        <li>
          We do not read your comments, subscribers, watch history or other
          videos.
        </li>
        <li>
          We do not sell this data, use it for advertising, or use it to train
          AI models. PersonPress&apos;s use of information received from Google
          APIs follows the{" "}
          <a href="https://developers.google.com/terms/api-services-user-data-policy">
            Google API Services User Data Policy
          </a>
          , including the Limited Use requirements.
        </li>
        {/* The 30 days are kept by backend/app/workers/youtube_check.py. */}
        <li>
          When you disconnect YouTube or delete a client, we delete that
          client&apos;s tokens, channel details and made for kids answer. We
          give up our access at Google when the last of your clients that uses
          the channel is disconnected or deleted. After you disconnect, your
          Campaigns keep the record of the Shorts you sent until you delete the
          Campaign, the client or your account.
        </li>
        <li>
          If Google does not confirm that our access has ended, or if you
          connect a different channel and no client uses the old one any more,
          you can remove our access yourself on your{" "}
          <a href="https://security.google.com/settings/security/permissions">
            Google security settings page
          </a>
          . You can do this at any time. If you do, we delete this data within
          30 days.
        </li>
      </ul>
      <p>
        Questions about this data:{" "}
        <a href="mailto:support@personnapress.com">support@personnapress.com</a>.
      </p>

      <h2>7. Your Rights</h2>
      <p>
        Depending on your location, you may have the following rights regarding
        your personal data:
      </p>
      <ul>
        <li>
          <strong>Access</strong>: request a copy of the personal data we hold
          about you
        </li>
        <li>
          <strong>Deletion</strong>: request that we delete your personal data.
          You can do this at any time by deleting your account on the{" "}
          <Link href={PROFILE_HREF}>Account page</Link>, or by contacting us.
        </li>
        <li>
          <strong>Correction</strong>: request correction of inaccurate data
        </li>
        <li>
          <strong>Portability</strong>: download a machine-readable copy of
          your data from the <Link href={PROFILE_HREF}>Account page</Link>, or ask
          us for one
        </li>
        <li>
          <strong>Objection</strong>: object to certain processing of your data
        </li>
      </ul>
      <p>
        To exercise any of these rights, email us at{" "}
        <a href="mailto:support@personnapress.com">support@personnapress.com</a>{" "}
        with the subject line &ldquo;Privacy Request&rdquo;. We will respond
        within 30 days.
      </p>
      <p>
        You can also delete your account at any time from the{" "}
        <Link href={PROFILE_HREF}>Account page</Link>. Deleting your account
        removes your content, connections and files and cannot be undone. We
        keep an anonymized record that the account existed.
      </p>

      <h2>8. Cookies</h2>
      <p>
        We use the following cookies only:
      </p>
      <ul>
        <li>
          <strong>Session cookie</strong> (httpOnly, 7-day expiry): used for
          authentication only
        </li>
        <li>
          <strong>OAuth state cookies</strong> (httpOnly, 10-minute expiry):
          short-lived cookies set during platform OAuth flows to prevent
          cross-site request forgery. Deleted immediately after the OAuth flow
          completes.
        </li>
        {aiAgentsEnabled() && (
          <>
            <li>
              <strong>AI app request cookie</strong> (<code>oauth_request</code>,
              httpOnly, 10-minute expiry): remembers which AI app asked to
              connect while you decide
            </li>
            <li>
              <strong>Return cookie</strong> (<code>login_return</code>,
              httpOnly, expires after 10 minutes, or 2 hours when you sign up):
              remembers which page to open after you log in or finish setting
              up your account
            </li>
          </>
        )}
      </ul>
      <p>
        We do not use tracking cookies, advertising cookies, or any third-party
        analytics cookies.
      </p>

      <h2>9. Contact</h2>
      <p>
        If you have questions about this policy, contact us at{" "}
        <a href="mailto:support@personnapress.com">support@personnapress.com</a>.
      </p>
    </article>
  );
}
