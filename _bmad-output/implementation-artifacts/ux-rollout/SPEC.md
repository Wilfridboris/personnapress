---
id: SPEC-ux-rollout
companions:
  - ../../planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md
  - ../../planning-artifacts/ux-designs/ux-PersonnaPress-2026-06-14/EXPERIENCE.md
  - ../../planning-artifacts/ux-designs/ux-PersonnaPress-2026-06-14/DESIGN.md
  - ../../planning-artifacts/ux-review-whole-app-2026-12-02.md
  - brownfield.md
sources: []
---

> **Canonical contract.** This SPEC and the files in `companions:` are the complete contract for the UX rollout. The kit document (`ux-design-kit-names-statuses-2026-12-03.md`) is the design of record for props, copy and states; `EXPERIENCE.md` is the behaviour spine; the review gives the problem behind each story. `stories.yaml` in this folder lists the build order.

# PersonnaPress UX rollout

## Why

A pain to solve. The app grew images, carousels, Stories, Reels, video, five more platforms, Plan My Week, a Blog API and the clip studio on top of a spec written for text-only Campaigns, so each feature found its own corner, names, badges and dialogs. People who arrive with a video, images, a recording or a week to plan are forced through a notes-first flow, and the Campaign page tells them a valid Reel is not ready. The approved design (2026-12-03, decisions D1 to D11 as recommended) gives one vocabulary, one status set, one shared kit and the Media tray and destination card; this rollout builds it, shared pieces first, so every later page is cheaper and consistent.

## Capabilities

- **CAP-1**
  - **intent:** Every page draws buttons, badges, dialogs, fields, errors, toasts, headers, empty states, cards, loading and error screens, choice groups, steppers, tooltips and disclosures from one shared kit on one token set, with WCAG 2.2 AA built into each component.
  - **success:** The kit components in kit section 4 exist in `components/ui/`; the files each kit story names use them; no new raw hex class passes lint; the section 7 accessibility checklist items are each closed by a component.
- **CAP-2**
  - **intent:** Users see one name per concept, one status set, one sidebar and one Create entry point.
  - **success:** Retired names in kit section 1 no longer appear in the files listed there; every status renders through `StatusBadge` with labels from `lib/status.ts`; the sidebar matches kit section 3 from one `nav-items.ts`; Create opens the dialog of kit section 5.
- **CAP-3**
  - **intent:** On the Campaign page a user manages all media in one tray, sets each platform's format, media and post text in one card, sees exactly what is missing, and publishing never contradicts the cards.
  - **success:** Marcus's Flow 2 in `EXPERIENCE.md` runs with no "Requires a featured image" for a valid Reel; Publish now is disabled with the same reason the card shows; an edit after approval returns the Campaign to Needs review and holds the scheduled publish (D5).
- **CAP-4**
  - **intent:** A user finds everything going out in one Content list and a Calendar that shows posts at their real time, including items waiting for review.
  - **success:** Content rows show thumbnail, source, one chip per post, time and View live, with the kit 2.2 filters; Calendar places published posts by publish time, lists Needs review and Partly published items, has a platform filter and no 100-item cap.
- **CAP-5**
  - **intent:** A user starting from media uploads it, confirms where it goes with formats preselected by fit, and lands on a Campaign page with every card set.
  - **success:** Flow 2 takes three steps: Add media, Choose where it goes, Review; fit reasons come from backend fit results.
- **CAP-6**
  - **intent:** A user manages a Client's profile, brand voice and connections in one place, sees real connection health, and every destructive action says exactly what it removes.
  - **success:** Client has three tabs; connection cards share one pattern and show Connected, Reconnect needed, Missing permission or Not connected; delete and revoke dialogs list consequences and irreversibility.
- **CAP-7**
  - **intent:** Sign-up, onboarding and Account are consistent and show plan state before an action is refused.
  - **success:** After sign-up a "Check your inbox" page shows the address and resend; onboarding has one 4-step indicator, Back, "Skip this step" and "Finish later"; Account has Profile (email, change password, export, delete), Plan and usage, Billing; past due and canceled get the banner.
- **CAP-8**
  - **intent:** Plan My Week saves what users change, fits the page, summarises before scheduling and supports video formats; the clip studio guides one next action at a time.
  - **success:** Review section 5 and 6 recommendations hold in the running app; the clip studio shows a six-step stepper with one visible next action.

## Constraints

- Brand name is PersonnaPress (double n), in copy and code comments.
- Article status is only Published or Hidden; never "draft" in UI, code labels or copy.
- No emoji anywhere; icons only from `lucide-react`; an icon never carries meaning alone.
- No em-dash and no double-dash in user-facing copy or prompts; no exclamation marks in interface copy; sentence case for every label, button, badge, tab and heading.
- Public feature page titles follow [Feature] + [Action] + [Platform]; app page titles use the glossary noun.
- Shared components come before the pages that use them; a page never defines its own badge, dialog or primary button once the kit component exists.
- Copy and limits shown to users come from backend values (format hints, fit reasons, readiness lines), never typed lists in the frontend.
- Backend or Alembic changes only in stories that say so; every migration is reviewed for unintended drops (deploy runs `alembic upgrade head` only).
- Every upgrade action is labelled "See plans" and goes to `/account#choose-plan`.
- Next.js in this repo has breaking changes; builders read `node_modules/next/dist/docs/` before writing code (AGENTS.md).

## Non-goals

- Public marketing pages (except the legal pages' links to Account).
- PDF upload in the Media tray (D6); LinkedIn Document stays made from slides.
- Drag-to-reorder, infinite scroll, breadcrumbs, keyboard shortcuts beyond those in `EXPERIENCE.md`.
- Renaming internal code names (`roadmap`, `brain_dump`, `campaign_posts`, leg) or routes, except the new `/campaigns/new/media`.
- Separate per-platform generated text fields (deferred "platform-native content" work).
- A one-sweep migration of all raw hex or all hand-written buttons; files move as stories touch them.

## Success signal

- Marcus posts a 20-second video to Instagram Reel and LinkedIn Video in three steps (Create, Choose where it goes, Approve and Publish now) with no contradictory readiness message, and the Content list and Calendar then show both posts at their real publish time with View live links.
- An axe pass, a keyboard-only pass and a screen reader pass on Dashboard, Content, Campaign page, Create, Blog, article editor, Clips, Plan My Week, Client tabs and Account find no WCAG 2.2 AA failures from kit components.

## Assumptions

- Content source derives from `Campaign.origin` and `roadmap_id`, and publish time from `published_posts` or publish jobs, so CAP-4 needs no migration (see `brownfield.md`).
- Change password needs a new authenticated backend endpoint without a migration; account delete and export endpoints already exist.
- The Create dialog ships with three choices; the Post my media story adds the fourth card with its route, so no dead link ships.
- Connection health (D8) needs new stored fields (token expiry, granted scopes), hence a migration.
- Plan My Week video formats need new storage for per-post format and media, hence a migration.

## Open Questions

- None blocking. D1 to D11 are approved as recommended; any story that finds an assumption above false must record it in its own spec's change log rather than widen scope.
