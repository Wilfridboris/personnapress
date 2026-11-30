# Epic 22 Context: Mobile Responsive Web

<!-- Generated from planning artifacts. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Make PersonnaPress genuinely usable on phones and tablets through a focused responsiveness pass on the existing Next.js + Tailwind CSS v4 app. This is not a native app and not a visual redesign: the Paper Style identity is preserved exactly, desktop layouts stay pixel-unchanged, and the work only adds mobile behavior (drawer nav, reflowed lists, tabbed Approval Gate, bottom sheets, full-screen modals, calendar/roadmap reflow) so that the core review-and-approve loop and light writing work from a 375px screen with zero horizontal scroll.

## Stories

- Story 22.1: Mobile Navigation and Global Touch Targets
- Story 22.2: Campaign Dashboard and Brain Dump Mobile UX
- Story 22.3: Approval Gate Mobile Layout
- Story 22.4: Connections, Client Switcher, and Modals Mobile
- Story 22.5: Calendar, Roadmap Mobile Reflow and Overflow Audit

## Requirements & Constraints

- Frontend-only epic (`frontend/`). No backend, API, or DB changes.
- Breakpoints: mobile `< md` (< 768px), tablet `md` (768 to 1023px, icon-only 56px sidebar), desktop `lg` (>= 1024px, full 240px sidebar, 720px content max-width). Use existing Tailwind `md:` / `lg:` utilities only; no new CSS files.
- Desktop (>= `md`) must show no regressions on every touched surface; mobile-only UI is hidden at `md` and up.
- Zero horizontal overflow at 375px: `document.documentElement.scrollWidth <= clientWidth` on every app and public page. Wide tables/structures either reflow to stacked lists or clip inside `overflow-x-auto` with `min-w-max` inner content.
- Touch targets: every interactive element at least 44x44px (`min-h-[44px]`, plus `min-w-[44px]` for icon buttons) via sizing or padding expansion.
- Accessibility: WCAG 2.2 AA. Dialogs/drawers/sheets use `role="dialog"` with `aria-labelledby`, focus moves in on open and returns to trigger on close, `Esc` closes, tab cycles within. Icon-only buttons carry `sr-only` or `aria-label` text. Inputs have visible labels (not placeholder-only). Status never conveyed by color alone. Respect `prefers-reduced-motion` for transitions.
- No hover-only affordances on mobile: anything revealed on desktop hover must be visible or tap-revealed on mobile. No swipe gestures, no drag-to-reorder.
- Mobile is primarily for reviewing and approving; writing (Brain Dump) is accommodated, not optimized. Some mobile surfaces already shipped earlier (app shell drawer from the original responsive shell work), so audit existing code before building and extend rather than duplicate.

## Technical Decisions

- Next.js 16.2.9 App Router: APIs differ from older versions; consult `frontend/node_modules/next/dist/docs/` before using framework APIs.
- Animations are plain CSS: `transition-transform duration-300` on `translateX` (drawer) or `translateY` (bottom sheet). No Framer Motion for these.
- Shared overlay layering: backdrop `fixed inset-0 z-40 bg-[#111111]/40` (tap to close); overlay panel `z-50`; fixed bottom action bars `z-40`.
- Mobile full-screen pattern (modals, PostEditPanel): `fixed inset-0 z-50 bg-[#FFFFFF] overflow-y-auto`, close `X` top-right (44x44), actions in a fixed bottom bar `fixed bottom-0 inset-x-0 border-t border-[#111111] p-4 flex gap-3` with full-width buttons. Scroll content behind any fixed bottom bar needs bottom padding (about `pb-[80px]`) so the last element is not hidden.
- Viewport units: use `dvh` (`min-h-[100dvh]`, `max-h-[60dvh]`) so layouts survive the mobile virtual keyboard and browser chrome.
- Text inputs/textarea on mobile use at least 16px font-size to prevent iOS focus auto-zoom.
- Prefer one shared mobile overlay/drawer/sheet/full-screen-dialog approach reused across stories rather than per-page variants.

## UX & Interaction Patterns

- Paper Style is mandatory: monochrome (Ink `#111111`, white/Paper surfaces, `#E5E5E5` hairline dividers), `rounded-none` everywhere (no border-radius on drawers, sheets, modals, chips), `font-serif` headings, `font-mono` labels and nav items, no shadows beyond existing hard-shadow patterns.
- Icons: `lucide-react` only (e.g. `Menu`, `X`, `Plus`, chevrons). No emojis anywhere.
- Copy: no em-dash or double-dash in user-facing text; brand is always "PersonnaPress" (double n). Hidden articles are never called "drafts".
- Mobile nav: hamburger in the top-left of the top bar opens a full-height overlay drawer; tapping a link, the `X`, or the backdrop closes it; route change auto-closes it.
- Mobile Approval Gate: four-tab strip (Blog, X, LinkedIn, Image) with one pane at a time and an always-visible fixed Approve/Reject bar.
- Client switcher on mobile: bottom sheet instead of dropdown.
- Calendar on mobile: scroll-snapped 7-day week strip with a day detail panel below; Roadmap/WeekGrid: single-column day accordion.
- Campaign list on mobile: single-column card stack; floating 44x44 "New Campaign" ink button with `Plus` icon and `sr-only` label.

## Cross-Story Dependencies

- 22.1 establishes the mobile app shell, drawer/backdrop pattern, and global 44px touch-target baseline that 22.2 to 22.5 build on; do it first.
- 22.4 defines the mobile full-screen modal and bottom-sheet patterns; 22.5's PostEditPanel takeover should reuse the same full-screen pattern.
- 22.5's overflow audit covers every page, including surfaces changed in 22.1 to 22.4, so it runs last.
