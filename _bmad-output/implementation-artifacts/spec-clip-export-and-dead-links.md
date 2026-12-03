---
title: 'Clip export truth and dead links'
type: 'bugfix'
created: '2026-12-03'
status: 'done'
baseline_commit: '56d4acd4266de00b66e703ef2640b1506d099a9c'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/project-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** UX review 2026-12-02, section 1, items 6 and 10:
- On a computer that cannot encode video, the studio promises cloud export, but cloud export is always off. The user finds out only at Export, after editing.
- "Upload content" opens the questionnaire, and "Complete questionnaire" can open the profile review.
- The Analytics reconnect link goes to `/connections`, which does not exist.
- An OAuth callback with no usable state cookie sends its error to `/clients`, which redirects and drops it.

**Approach:** Tell the truth as soon as the capability check finishes, with wording driven by the cloud seam. Point each link at a real place, and show one fixed notice on `/clients` when an OAuth state check fails.

## Boundaries & Constraints

**Always:**
- Paper Style: paper #F9F9F6, ink #111111, graphite #555555, border #E5E5E5, danger #8B0000. Square corners, 44 px targets.
- Icons from lucide-react only. Errors use `role="alert"`; status lines use `role="status"`.
- Copy: sentence case. No em dashes, double dashes or emojis. Never "please" or "successfully". Brand: PersonnaPress.
- Keep `local_export_unavailable`, its reasons and `cloudExportAvailability()`. When Story 31.13 makes cloud available, "Clips will be exported in the cloud." must return with no other change.
- Never echo a query string value as text.

**Ask First:** any backend change or DB migration; building cloud export.

**Never:** Story 31.13 work; `useSearchParams` in `/clients` or the voice page; touching the Google sign-in callback.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| No local export | `local_export_unavailable`, cloud off | Clips page, audio step and clip studio each show the notice. Export panel shows one line (Design Notes); Export stays disabled. | N/A |
| Cloud on later | Same, `cloudExportAvailability` available | Notice and note read "{cause} Clips will be exported in the cloud." Cloud is preselected. | N/A |
| Full support | `full` | No notice; export panel unchanged except the cloud reason text | N/A |
| Upload content | No profile | Opens the file picker of the Content files panel and scrolls it into view | N/A |
| Questionnaire link | `?mode=questionnaire`, no job running | Questionnaire, even with a profile or a failed ingestion | N/A |
| Reconnect | LinkedIn reconnect reason, active client A | Link to `/clients/A/connections`, no external icon | No active client: no link |
| State lost | Any of linkedin, meta, threads, wordpress-com, x, github; cookie missing, malformed or state mismatched | Redirect to `/clients?error=connection_not_finished`. The page stays and shows the alert notice. | Any other `error` value: same fixed notice |

</frozen-after-approval>

## Code Map

- `frontend/lib/clipping/capabilities.ts`:
  - `CLIPPING_REQUIREMENT` is at :97.
  - `LOCAL_EXPORT_MESSAGES` (:109-116) ends each cause with "so clips will be exported in the cloud". `cloudOnly` is at :236-245. The header comment at :10 says the same.
- `frontend/lib/clipping/export/target.ts`:
  - `CLOUD_UNAVAILABLE_REASON` is at :37; the seam is at :40-42.
  - `localExportAvailability` (:44-47) uses `support.message` as the disabled reason for Local.
  - :80-83 joins the cause and "Export on this computer instead." into the contradictory note, with `target: null`.
- `frontend/components/clipping/ClippingCapabilityGate.tsx`:
  - The live region is at :76-86, and children render at :106-113.
  - The gate is mounted before any recording opens (`library/ClipsLibrary.tsx:106`), at the audio step (`library/RecordingPage.tsx:249`) and in the studio (`RecordingPage.tsx:284`).
  - `ClippingCapabilityMessage.tsx` is the styling reference (`MonitorX`, heading, `CLIPPING_REQUIREMENT`).
- `frontend/components/clipping/export/ClipExportPanel.tsx`: radios with reasons at :249-273 and the note at :295. `ClipCampaignAction` renders only when `exported` (:396-404), so Create Campaign needs an export.
- What is saved (read-only evidence):
  - The server keeps the transcript, accept, discard and restore, trim (`clipsApi.ts:187-197`), pause cleanup (:119-126), crop (`reframe/reframeApi.ts:24`) and captions (`captions/captionsApi.ts:23`).
  - The video stays local. On another computer the user picks the same file, matched by fingerprint (`ClipReviewWorkspace.tsx:271-277`).
  - An earlier export still downloads and can still start a campaign here.
- `frontend/components/clients/ClientDetail.tsx`:
  - :397 already opens the picker through `fileUploadRef.current?.triggerFileInput()`.
  - The dead link is at :434-436. The `?mode=questionnaire` links are at :421-426 (a failed refresh with a kept profile, which lands on review) and :437.
  - The panel is at :466.
- `frontend/components/clients/FileUploadPanel.tsx`: the handle `{ triggerFileInput }` is at :11-13 and :44-48; the section is at :263.
- `frontend/components/clients/VoiceSetupPage.tsx` :310-316 `initialView` ignores `mode`. Its server page is `app/(app)/clients/[id]/voice/page.tsx`; follow the `searchParams: Promise<...>` pattern in `app/(auth)/login/page.tsx:9-13`.
- `frontend/components/analytics/PlatformUnavailableState.tsx`: link at :117-126 and import at :4. The active client comes from `useClientStore((s) => s.activeClientId)`, as in `app/(app)/analytics/AnalyticsDashboard.tsx:21`.
- OAuth callbacks `frontend/app/api/auth/{linkedin,meta,threads,wordpress-com,x}/callback/route.ts`:
  - With no cookie, the provider-error, missing-code (threads :42-45) and state branches fall back to `${APP_URL}/clients`.
  - The "tampered" copy is at linkedin :45, meta :57, threads :50, wordpress-com :44 and x :45. Every route has a "Please try" message.
  - `github/callback/route.ts` :15-46 sends cookie and state failures to `/dashboard?error=`, which nothing reads. GitHub is a publishing connection, not a sign-in.
  - Google (`/register?error=oauth_failed`) stays out.
- `frontend/app/(app)/clients/page.tsx` plus `components/clients/ClientsRedirectClient.tsx` :12-15: `/clients` is not a list. It redirects to the active client or `/dashboard` and drops the query.
- `components/publishing/PlatformConnectionsClient.tsx` :87-104 toasts `?error=` on the Connections page. It is not changed.
- Tests: `__tests__/lib/clipping/capabilities.test.ts:157-169` (expects `/cloud/`), `exportTarget.test.ts:59-66`, `components/clipping/ClipExportPanel.test.tsx:120-125`, `components/ClippingCapabilityGate.test.tsx`, `components/ClientDetail.test.tsx`, `components/analytics/PlatformUnavailableState.test.tsx:19-33`, `app/api/auth/meta.test.ts:140-183`, `x.test.ts:54-77`.

## Tasks & Acceptance

**Execution:**
- [x] `lib/clipping/capabilities.ts`
  - `LOCAL_EXPORT_MESSAGES` hold the cause only (Design Notes); fix the :10 comment.
- [x] `lib/clipping/export/target.ts`
  - Add `localExportUnavailableCopy(support, cloud)`, which returns `{ title, body, note }` for each availability.
  - Use its `note` in `defaultExportChoice` for `local_export_unavailable`.
  - Set `CLOUD_UNAVAILABLE_REASON` to "Cloud export is not available yet."
- [x] `components/clipping/ClipExportNotice.tsx` (new) -- a section with a heading and an `Info` icon. It renders `title` and `body`; styling follows `ClippingCapabilityMessage`.
- [x] `ClippingCapabilityGate.tsx` -- for `local_export_unavailable`, render the notice above the children, and set the live region to "Check finished: you can edit clips here, but not export them. The reason is below." Fix the :27 comment.
- [x] `ClientDetail.tsx`, `FileUploadPanel.tsx` -- "Upload content" becomes a `<button type="button">` that calls `triggerFileInput`. `triggerFileInput` first runs `sectionRef.current?.scrollIntoView?.({ block: "start" })`.
- [x] `app/(app)/clients/[id]/voice/page.tsx`, `VoiceSetupPage.tsx` -- pass `initialMode`. `initialView` returns "questionnaire" when `initialMode === "questionnaire"` and `!client.job_id`.
- [x] `PlatformUnavailableState.tsx` -- add a `next/link` to `/clients/{activeClientId}/connections` with the text "Reconnect LinkedIn in Connections". No `aria-label` override, no `ExternalLink` icon, and no link without an active client.
- [x] `lib/oauthError.ts` -- add `CONNECTION_NOT_FINISHED = "connection_not_finished"` and `connectionNotFinishedUrl(appUrl)`.
- [x] The 5 callbacks and `github/callback/route.ts`:
  - Every redirect made before the state is validated, when the cookie is missing or malformed or the state does not match, goes to `connectionNotFinishedUrl`. Clear the cookie as today.
  - Change "Please try connecting again." to "Try connecting again." and "Please try again." to "Try again."
- [x] `app/(app)/clients/page.tsx`, `ClientsRedirectClient.tsx`
  - The page awaits `searchParams` and passes `connectionError={!!error}`.
  - With it set, the client does not redirect. It renders a `role="alert"` notice plus a 44 px link: "Open connections" to `/clients/{activeClientId}/connections` once initialized, else "Go to dashboard".
- [x] Tests:
  - Update the files listed in the Code Map.
  - Add `__tests__/components/clipping/ClipExportNotice.test.tsx` (both availabilities and each reason, BANNED copy check), `__tests__/components/clients/ClientsRedirectClient.test.tsx`, `__tests__/components/clients/VoiceSetupPage.test.tsx` (mode) and `__tests__/lib/oauthError.test.ts`.
  - Add linkedin, threads, wordpress-com and github state-lost cases beside `meta.test.ts`.

**Acceptance Criteria:**
- Given a browser without an AAC encoder, when the Clips page finishes its check, then the notice is visible before any recording is opened, and no text on the page contains "cloud" except the disabled radio.
- Given a keyboard user on a Client with no profile, when they activate "Upload content", then the system file picker opens and the Content files panel is in view.
- Given an OAuth callback with no state cookie, when it redirects, then the URL contains no provider or free text, and `/clients` shows the fixed notice and does not redirect.

## Design Notes

Clip copy:
- Causes:
  - "This computer cannot create H.264 video in the browser."
  - "This computer cannot create AAC audio in the browser."
  - "This browser cannot draw video frames in the background."
- When cloud is off:
  - title: "You can edit clips here, but not export them"
  - body: "{cause} Your transcript, clips, trims, crops and captions are saved as you work. To export, open this recording in {CLIPPING_REQUIREMENT} on a computer that can create H.264 video and AAC audio, and choose the same video file."
  - note: "{cause} Export this clip from {CLIPPING_REQUIREMENT} on another computer."
- When cloud is on: title "Clips will be exported in the cloud"; body and note "{cause} Clips will be exported in the cloud."

OAuth notice:
- Heading: "The connection did not finish".
- Body: "PersonnaPress could not tell which client this sign-in was for, so nothing was connected. This can happen when the sign-in takes too long or is finished in another tab. Open the client's connections and connect again."
- One fixed code and no echo, because the cookie is the only proof of which client the sign-in was for.

## Spec Change Log

- Review iteration 0, finding from two reviewers: for the `no_offscreen_canvas` reason (a browser limit, not the computer), the Design Notes remedy sent users to another computer. Amended as a patch, not a loopback, because only the copy for one reason changes: that reason now says to open the recording in {CLIPPING_REQUIREMENT} and choose the same video file, and its note says "{cause} Export this clip from {CLIPPING_REQUIREMENT}." The two encoder reasons keep the Design Notes copy. KEEP: every other part of the build.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/components __tests__/lib __tests__/app && npx tsc --noEmit` -- all pass
- `cd frontend && npx eslint <touched files>` -- clean

**Manual checks:**
- In DevTools, stub `AudioEncoder.isConfigSupported` to resolve `{supported:false}`, then open Clips and a recording. The notice shows, and the export panel shows one line.
- Open `/clients?error=x`: the notice shows, the page stays, and "x" never appears.

## Suggested Review Order

**Clip export copy**

- Entry point: one function picks the title, body and note from the cause and cloud availability.
  [`target.ts:58`](../../frontend/lib/clipping/export/target.ts#L58)
- The export choice takes its note from that copy; cloud is preselected once available.
  [`target.ts:108`](../../frontend/lib/clipping/export/target.ts#L108)
- The gate shows the notice above every clipping page and updates its status line.
  [`ClippingCapabilityGate.tsx:126`](../../frontend/components/clipping/ClippingCapabilityGate.tsx#L126)
- Capability messages now hold only the cause.
  [`capabilities.ts:109`](../../frontend/lib/clipping/capabilities.ts#L109)

**OAuth state lost**

- One cookie parser: UUID client id and a non-empty state, or nothing.
  [`oauthState.ts:10`](../../frontend/lib/oauthState.ts#L10)
- Typical callback: no usable cookie or a mismatched state goes to the fixed notice.
  [`linkedin/callback/route.ts:24`](../../frontend/app/api/auth/linkedin/callback/route.ts#L24)
- GitHub: same parser; an org install waiting for approval is not a failure.
  [`github/callback/route.ts:37`](../../frontend/app/api/auth/github/callback/route.ts#L37)
- `/clients` reads the flag on the server and never shows the query text.
  [`clients/page.tsx:13`](../../frontend/app/(app)/clients/page.tsx#L13)
- The notice, with its link rendered only after the client store is ready.
  [`ClientsRedirectClient.tsx:23`](../../frontend/components/clients/ClientsRedirectClient.tsx#L23)

**Links on the Client, voice and Analytics pages**

- "Upload content" opens the picker on the same page.
  [`ClientDetail.tsx:436`](../../frontend/components/clients/ClientDetail.tsx#L436)
- Scroll, then focus the panel, then open the picker.
  [`FileUploadPanel.tsx:46`](../../frontend/components/clients/FileUploadPanel.tsx#L46)
- `?mode=questionnaire` opens the questionnaire unless a job runs; profiles compared by value.
  [`VoiceSetupPage.tsx:315`](../../frontend/components/clients/VoiceSetupPage.tsx#L315)
- Reconnect link goes to the active client's Connections, only once known.
  [`PlatformUnavailableState.tsx:79`](../../frontend/components/analytics/PlatformUnavailableState.tsx#L79)

**Tests**

- State-lost cases for all six callbacks.
  [`connectionStateLost.test.ts:23`](../../frontend/__tests__/app/api/auth/connectionStateLost.test.ts#L23)
- The `/clients` server page turning the query into the notice.
  [`ClientsPage.test.tsx`](../../frontend/__tests__/app/clients/ClientsPage.test.tsx)
- Notice copy for each cause and both cloud states.
  [`ClipExportNotice.test.tsx`](../../frontend/__tests__/components/clipping/ClipExportNotice.test.tsx)
