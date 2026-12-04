---
title: 'Batch 4: glossary copy (s14, s15)'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_revision: 'a4d1d76eb87e9ed93faa9ac858c1d97e9bcc68ab'
baseline_commit: 'a4d1d76eb87e9ed93faa9ac858c1d97e9bcc68ab'
review_loop_iteration: 0
stories: ['34-14', '34-15']
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
  - '{project-root}/_bmad-output/implementation-artifacts/ux-rollout/SPEC.md'
warnings: ['oversized: batch of two stories, built one implementer per story in the order below']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The app calls the same thing by different names: "Brain Dump" and notes, "Social Campaign", "Campaign Review", "Untitled post", "Feed", "caption" for post text, "Article Manager", "Headless Blog", "delivery API", "Roadmap", "Platform Connections", "Re-analyze", "Rescan", "Accept" for clips, and upgrade actions that say "Upgrade your plan". Page titles still differ from the nav that leads to them ("Campaigns" under "Content").

**Approach:** Apply kit section 1 (Glossary) to user-facing text only, in two stories: **s14** the create and Campaign words (Notes, Campaign, Post, Format, Post text, Alt text, Article); **s15** the rest (Blog, Plan My Week and week plan, Brand voice, Connections, Platform, Clips, Content, See plans) and page titles that match the nav.

## Boundaries & Constraints

**Always:**
- Kit section 1 is the design of record for every name; D1 ("Notes"), D2 ("Post" for the feed format) and D3 ("week plan") apply. Only what people read or hear changes: visible text, `aria-label`, `title`, metadata titles, `SkeletonGroup` labels, toasts, and the error and empty copy. Code identifiers, comments, routes, query keys, API fields and enum values stay.
- Copy rules: sentence case, no em-dash, double-dash, exclamation marks or emoji; never "draft" for articles; proper names keep their capitals (Campaign, Client, Plan My Week, PersonnaPress, platform names).
- s14 names: notes page H1 and tab title "Write from my notes", field label and `aria-label` "Your notes", voice control "Record your notes", "Type your notes below."; Campaign fallbacks "Untitled Campaign" (not "Social Campaign" or "Untitled post"); Campaign page tab title is the Campaign title, else "Campaign" (not "Campaign Review"; "Generating..." becomes "Writing"); "Regenerate from same Brain Dump" becomes "Rewrite from the same notes"; "Save social posts" becomes "Save posts" and "social post(s)" in rendered text becomes "post(s)"; "blog post" as a noun becomes "article"; format label "Post" for `feed` in `FormatSelector.tsx`, `lib/publishReadiness.ts` and `backend/app/services/post_formats.py` `FORMAT_DISPLAY_NAMES`, with every backend sentence built from it still reading naturally (no "X Post post"); "caption" meaning a post's words becomes "Post text", meaning an image description becomes "Alt text"; burned-in clip "Captions" stay.
- s15 names: H1, tab title and loading label match the nav: "Content" (`/campaigns`), "Blog" (`/articles`), "Calendar", "Analytics", "Help", "Connections", "Brand voice", "Plan My Week"; "Headless Blog" becomes "Blog" everywhere it names the platform, and "Facebook Page" as a platform name becomes "Facebook" (the Meta Page picker keeps "Facebook Page", it chooses a Page); article editor "Description" becomes "Search description", "delivery API" becomes "Blog API" ("Blog API tokens"); user-facing "Roadmap" becomes "Plan My Week" (the feature) or "week plan" (one output), and "plan" alone meaning a week plan becomes "week plan"; "Re-analyze", "Rescan", "Relearning" become "Update brand voice" and "Updating brand voice", GitHub "Rescan" becomes "Check again"; clip "Accept"/"Accepted" become "Keep"/"Kept" in labels and `aria-label` only; every upgrade action reads "See plans" and goes to `CHOOSE_PLAN_HREF`, and no logged-in page links to `/pricing`.
- A new guard test fails if a retired phrase returns to rendered text in logged-in code.

**Ask First:** any backend change beyond `FORMAT_DISPLAY_NAMES` and the sentences built from it; renaming routes, API fields or stored values.

**Never:** public marketing and SEO pages under `app/(public)`, `components/marketing` and root metadata (except the three in-app references in the Blog API docs named in the Code Map); code identifiers and comments; Client tab structure and "Voice profile has been generated." (s31); clip Keep behaviour and grouping (s42); Campaign page header layout (s17); onboarding outside its notes step (s35); emails; new dependencies; `npm run build`; database migrations.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Notes page | Open `/campaigns/new` | H1 and tab "Write from my notes", field "Your notes" | |
| No title | Campaign list item without a title | "Untitled Campaign" | |
| Feed format | X post in `feed` format | Label "Post"; backend message "An X post ..." reads naturally | |
| Blog platform | Headless Blog published | Toast "Published to the Blog." | |
| Content page | Open `/campaigns` | H1, tab and loading label "Content" | |
| Upgrade | Image limit reached | "See plans" to `/account#choose-plan` | |
| Clips | Suggested clip | Button "Keep", `aria-label` "Keep {title}"; kept shows "Kept" | Behaviour unchanged |
| Guard | "Brain Dump" added to a component's JSX | Guard test fails | Comments ignored |

</frozen-after-approval>

## Code Map

All frontend paths under `frontend/`. Find every rendered occurrence with grep; the lines below are the known ones.

- s14 notes: `app/(app)/campaigns/new/layout.tsx:5`, `loading.tsx:3,6`, `page.tsx:377` (H1), `:530` (aria-label), the "Article and posts" option copy near `:46-55`; `components/campaigns/VoiceBrainDump.tsx:18,114`; `components/onboarding/OnboardingFlow.tsx:937` (step 3 label; its comments stay); `components/roadmap/PlanMyWeekClient.tsx` notes-field labels; `app/(app)/campaigns/[id]/approval-panel.tsx:1898`.
- s14 Campaign: `app/(app)/campaigns/[id]/page.tsx:62,97`; `ApprovalGateClient.tsx:90`; `components/campaigns/CampaignList.tsx:150`; `components/calendar/ContentCalendar.tsx:79,136`.
- s14 Post and format: `components/campaigns/FormatSelector.tsx:7`; `lib/publishReadiness.ts:123,135`; `backend/app/services/post_formats.py:123-132` and its sentence builders `:207,218`, callers `backend/app/routers/campaigns.py:1225`, `services/clipping/clip_campaign.py:186`, `services/pre_publish_validation.py:132,270`; backend tests asserting those messages (`backend/tests`, grep "Feed"). "Save social posts" and "social post" in `components/campaigns/SocialPostEditors.tsx` and `approval-panel.tsx`; "Blog post saved." `components/campaigns/BlogEditor.tsx:304`, "Blog post" `PlanMyWeekClient.tsx:521`.
- s14 post text and alt text: `components/campaigns/MediaItemsManager.tsx`, `LegVideoPicker.tsx`, `MediaFormatPreview.tsx`, `VideoFormatPreview.tsx`.
- s15 Blog: `app/(app)/articles/page.tsx:7`, `app/(app)/blog/blog-list.tsx:71`; `app/(app)/blog/[id]/article-editor.tsx` ("Description", `:613,621` delivery API); `components/publishing/DeliveryTokensCard.tsx:120`; `approval-panel.tsx:47,135-137,835,918,921` (platform labels and toasts); `components/ui/PlatformIcon.tsx`; `components/publishing/PlatformConnectionCard.tsx:28`; Blog API docs in-app references `app/(public)/headless-blog-api/docs/page.tsx:188,928,1123` only.
- s15 other titles: `app/(app)/campaigns/page.tsx` and `campaigns/loading.tsx` ("Campaigns"); `app/(app)/calendar/page.tsx` ("Content Calendar"); `app/(app)/analytics/page.tsx` ("Post Performance Analytics"); `app/(app)/account/support/page.tsx` ("Help & Support"); `app/(app)/clients/[id]/connections/page.tsx:9`, `loading.tsx:3,6`, `components/publishing/PlatformConnectionsClient.tsx:187`; `app/(app)/clients/[id]/voice/page.tsx:36`, `loading.tsx:6`, `components/clients/VoiceSetupPage.tsx`, `ClientDetail.tsx`, `FileUploadPanel.tsx`, `ExpandedProfileReview.tsx` (Brand Voice casing, Re-analyze, Relearning); `components/publishing/GitHubConnect.tsx` (Rescan).
- s15 week plans: `app/(app)/roadmap/page.tsx`, `roadmap/[id]/review/page.tsx` metadata, `components/roadmap/RoadmapListClient.tsx`, `RoadmapReviewClient.tsx:30`, `PlanMyWeekClient.tsx`.
- s15 clips: `components/clipping/ClipReviewList.tsx:19-21,96,100`, `ClipReviewWorkspace.tsx` (labels only, keep `onAccept` and the `"accept"` status value).
- s15 upgrade: `components/campaigns/ImagePanel.tsx:153`, `components/common/UpgradePromptModal.tsx`, `PlanMyWeekClient.tsx`; `lib/plans/links.ts:7` `CHOOSE_PLAN_HREF`.
- Guard: new `__tests__/components/ui/glossary-copy.test.ts`, pattern of `choice-migration.test.ts` (walk `app` without `app/(public)`, `components` without `components/marketing`, `lib`, `hooks`; strip comments; build the retired phrases from parts). Phrases: "Brain Dump", "brain dump", "Social Campaign", "Campaign Review", "Untitled post", "Save social posts", "Article Manager", "Headless Blog", "delivery API", "Platform Connections", "Re-analyze", "Rescan", "Relearning", "Upgrade your plan", "Upgrade now", "My Blog", `href="/pricing"`. Allow list only for identifiers the walk cannot tell from text, each with a reason.
- Tests: many assert old strings. Update each to the new name; never delete an assertion to make it pass.

## Tasks & Acceptance

**Execution:**
- [x] s14: apply the s14 names in the Code Map, including the backend display name and its sentences; update frontend and backend tests (`cd backend && pytest tests -k "format or validation or clip_campaign"` at minimum). The guard test lands with s14 holding only the s14 phrases.
- [x] s15: apply the s15 names and page titles in the Code Map; add the s15 phrases to the guard; update the tests.

**Acceptance Criteria:**
- Given the guard test, when it runs, then no retired phrase appears in rendered text in logged-in code.
- Given the notes page, when it loads, then the H1 and the field label use "notes".
- Given an X post in the `feed` format, when its format is shown or a backend message names it, then it reads "Post" and the sentence reads naturally.
- Given any upgrade button in the app, when clicked, then it goes to `/account#choose-plan` and is labelled "See plans".
- Given a nav item, when its page opens, then the H1 and tab title use the same name as the nav.

## Spec Change Log

## Review Triage Log

### 2026-12-04 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 21 (high 0, medium 4, low 17)
- defer: 1 (platform display names copied into five maps)
- reject: 7 (frontend "X Post" chip against backend "X post" in sentences, label vs prose; guard not scanning the backend, out of scope; "Loading Content", a page name; "Generating featured image...", not a retired term; public docs page title, public pages out of scope; doubled `unstubAllGlobals` folded into a patch; backend copy outside display names, Ask First, raised with Boris)
- medium patches: Campaign H1 and tab title from one helper (entities, failed status, no 2000-character cut); one "Untitled Campaign" fallback across list, calendar and panel; "Instagram Feed post" notice; per-image "Alt text" only where it is published as alt text.

## Design Notes

Every implementer loads the `bmad-agent-ux-designer` skill (Sally) and the `frontend-design:frontend-design` skill before changing copy; not `web-uiux-architect`. Kit and this spec win any conflict. Where a sentence needs rewording to use the new name, keep its meaning and length.

Implementers run one story each, s14 then s15, s15 starting from s14's working tree. After each story: `npx tsc --noEmit` and the tests for the files touched. The full suite runs once at the end of the batch.

The deferred item this batch closes: back links and empty-state actions that use glossary names while the pages they lead to still have the old H1s (b02).

## Verification

**Commands:**
- `cd frontend && npx tsc --noEmit` -- expected: no errors.
- `cd frontend && npx vitest run` -- expected: full suite passes, guard included.
- `cd backend && pytest tests -q -k "format or validation or clip"` -- expected: pass.
- `cd frontend && npx eslint <touched files>` -- expected: no new errors.

## Suggested Review Order

**Campaign titles from one helper**

- Entry point: H1, tab and lists share one title rule, with entities decoded.
  [`campaignTitle.ts:102`](../../../../frontend/lib/campaignTitle.ts#L102)

- List fallback never empty: article, origin, then any platform's text.
  [`campaignTitle.ts:88`](../../../../frontend/lib/campaignTitle.ts#L88)

- Campaign page H1 uses it.
  [`ApprovalGateClient.tsx:30`](../../../../frontend/app/(app)/campaigns/[id]/ApprovalGateClient.tsx#L30)

- Tab title uses it.
  [`page.tsx:10`](../../../../frontend/app/(app)/campaigns/[id]/page.tsx#L10)


**Post and format (s14)**

- Feed shown as "Post" without "X Post post" sentences.
  [`post_formats.py:163`](../../../../backend/app/services/post_formats.py#L163)

- Sentence-initial article picked by sound of the platform name.
  [`post_formats.py:176`](../../../../backend/app/services/post_formats.py#L176)

- Frontend format label.
  [`FormatSelector.tsx:7`](../../../../frontend/components/campaigns/FormatSelector.tsx#L7)

- "Alt text" only where publishing sends it as alt text; elsewhere "Note".
  [`MediaItemsManager.tsx:39`](../../../../frontend/components/campaigns/MediaItemsManager.tsx#L39)

- Instagram featured-image notice without "Feed".
  [`SocialPostEditors.tsx:799`](../../../../frontend/components/campaigns/SocialPostEditors.tsx#L799)


**Notes (s14)**

- H1 "Write from my notes".
  [`page.tsx:377`](../../../../frontend/app/(app)/campaigns/new/page.tsx#L377)

- Visible "Your notes" label names the field.
  [`page.tsx:503`](../../../../frontend/app/(app)/campaigns/new/page.tsx#L503)


**Blog, titles and plans (s15)**

- Blog platform in sentences: "Publish to the Blog", "Schedule the article".
  [`approval-panel.tsx:55`](../../../../frontend/app/(app)/campaigns/[id]/approval-panel.tsx#L55)

- Page titles match the nav.
  [`blog-list.tsx:71`](../../../../frontend/app/(app)/blog/blog-list.tsx#L71)

- Search description in the article editor.
  [`article-editor.tsx:528`](../../../../frontend/app/(app)/blog/[id]/article-editor.tsx#L528)

- Blog API tokens.
  [`DeliveryTokensCard.tsx:120`](../../../../frontend/components/publishing/DeliveryTokensCard.tsx#L120)

- Update brand voice replaces Re-analyze and Relearning.
  [`ClientDetail.tsx:475`](../../../../frontend/components/clients/ClientDetail.tsx#L475)

- One name for the week plan panel.
  [`PlanMyWeekClient.tsx:378`](../../../../frontend/components/roadmap/PlanMyWeekClient.tsx#L378)

- Clip Keep and Kept, labels only.
  [`ClipReviewList.tsx:96`](../../../../frontend/components/clipping/ClipReviewList.tsx#L96)

- Upgrade actions read "See plans".
  [`ImagePanel.tsx:10`](../../../../frontend/components/campaigns/ImagePanel.tsx#L10)


**Guard**

- Parses text tokens with TypeScript, so comments and code names never count.
  [`glossary-copy.test.ts:84`](../../../../frontend/__tests__/components/ui/glossary-copy.test.ts#L84)
