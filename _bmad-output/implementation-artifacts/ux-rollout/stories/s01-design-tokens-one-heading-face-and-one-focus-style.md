---
title: 'Design tokens, one heading face and one focus style'
type: 'refactor'
created: '2026-12-03'
status: 'done'
baseline_revision: '74b6e3d8bee8375cdec7f4e2c5fcab7796318372'
review_loop_iteration: 0
followup_review_recommended: true
context:
  - '{project-root}/_bmad-output/planning-artifacts/ux-design-kit-names-statuses-2026-12-03.md'
warnings: ['oversized']
deferred:
  - summary: >-
      The raw hex lint gate is not enforced anywhere automated, and npm run lint already exits 1 on 60 unrelated errors.
    evidence: |-
      .github/workflows/frontend-deploy.yml runs only npm ci and npm run build. npm run lint exits non-zero from 60 errors
      that existed before this story (react-hooks/set-state-in-effect and others, plus vendored mediapipe files), so a new
      no-restricted-syntax error does not change the pass or fail result. The workflow also uses Node 20 while package.json
      declares node >=24.
    location: >-
      .github/workflows/frontend-deploy.yml; frontend/package.json lint script
    severity: medium
  - summary: >-
      Elements that already draw a focus-visible ring now show the ring and the new global outline together.
    evidence: |-
      About 189 call sites pair focus-visible:outline-none with focus-visible:ring-*. The unlayered rule restores the outline
      on purpose (spec Design Notes); with ring-offset-2 the two overlap, but ring-inset and ring-offset-1 sites show a
      double indicator, for example app/(public)/best-ai-blog-writers/page.tsx:360. Remove the ring utilities as kit stories
      touch each file.
    location: >-
      frontend/app/globals.css focus rule; component ring utilities
    severity: low
---

<intent-contract>

## Intent

**Problem:** Styling has no single source: a duplicate `highlight` token, no `paper-deep` token (raw `bg-[#F0F0ED]`), `font-serif` headings that render the browser serif instead of Playfair, an uppercase tracked label style, about 189 `focus-visible:outline-none` overrides with inconsistent rings, and nothing stops new raw hex classes.

**Approach:** Put Kit section 0 (Tokens, Type, Focus) into `app/globals.css`, swap `font-serif` for `font-display` in the ten Kit files, rename every `*-highlight` colour utility to `*-highlighter`, add one unlayered `:focus-visible` outline, and add a `no-restricted-syntax` lint rule for raw hex in `className` with an ESLint bulk-suppressions baseline so existing uses are not swept but new ones fail.

## Boundaries & Constraints

**Always:** Token values exactly as Kit section 0 table. Focus = `outline: 2px solid ink; outline-offset: 2px`, white when the focused element sits inside an ink surface. Lint rule error level, rule id `no-restricted-syntax`, pattern `/\[#[0-9A-Fa-f]{6}\]/`. Brand name PersonnaPress; no em-dash or double-dash in any copy or comment added.

**Block If:** Removing `--color-highlight` breaks the production build in a way that cannot be fixed by renaming utilities.

**Never:** Migrate raw hex outside the ten Kit files; change component structure or behaviour; remove `--font-heading` (still used by `ClientSwitcher.tsx`, `MobileDrawer.tsx`, `Modal.tsx`) or `--color-success-muted` (still used by `PostCard.tsx`, `headless-blog-api/docs/page.tsx`); strip existing `focus-visible:ring-*` classes from components; fix the 60 pre-existing lint errors unrelated to this rule.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Keyboard focus on paper | Tab to any link/button/input, including ones with `focus-visible:outline-none` | 2px ink outline, 2px offset | Unlayered rule beats layered utilities |
| Keyboard focus inside ink surface | Focused element is a descendant of `.bg-ink`, `.bg-[#111111]` or `[data-surface="ink"]` | Outline colour white | `[data-surface="light"]` inside an ink surface resets to ink |
| Primary button itself (`bg-ink`) on paper | Tab to it | Ink outline (outline sits on paper) | Only descendants of ink surfaces turn white |
| New raw hex className | `<div className="text-[#123456]" />` in a file, or in `cn("...")` / template literal inside `className` | `no-restricted-syntax` error | Message names the token classes to use |
| Existing raw hex | Unchanged legacy file | Suppressed via `eslint-suppressions.json` | Counts per file; adding more in that file fails |

</intent-contract>

## Code Map

- `frontend/app/globals.css` -- `@theme` (lines 4-45): has `--color-highlight` duplicate (line 16), `--color-success-muted`, `--font-heading` alias; no `paper-deep`, no label text token, no focus rule. Unlayered rules sit after `@import "tailwindcss"`, so they beat Tailwind `@layer utilities`.
- `frontend/eslint.config.mjs` -- flat config with `nextVitals` + `nextTs`; add a block for `**/*.{ts,tsx,js,jsx}` with `no-restricted-syntax`.
- `frontend/package.json` -- `lint` script is bare `eslint`; ESLint 9.39.5 supports `--suppress-rule`, `--prune-suppressions`, `--pass-on-unpruned-suppressions`, and reads `eslint-suppressions.json` from cwd by default.
- font-serif targets (one each): `app/(app)/clients/[id]/page.tsx:61`, `components/clients/ClientDetail.tsx:326`, `components/clients/CreateClientForm.tsx:71`, `components/clients/ExpandedProfileReview.tsx:198`, `components/clients/VoiceSetupPage.tsx:413`, `components/clipping/export/ClipExportPanel.tsx:241`, `components/clipping/library/ClipsLibrary.tsx:95`, `components/clipping/library/RecordingPage.tsx:196`, `components/common/UpgradePromptModal.tsx:78`, `components/publishing/PlatformConnectionsClient.tsx:179`. Investigation: none of these ten files has a text use of `#999999`, `#888888` or `#BBBBBB`; the only grey is `hover:border-[#999999]` (border, not text) at `PlatformConnectionsClient.tsx:249`, so no grey text replacement is needed.
- `*-highlight` colour utilities (29 uses): `ApprovalGateClient.tsx:29`, `RoadmapListClient.tsx:11-13`, `CampaignGenerationOverlay.tsx:144` (`bg-highlight/10`, `border-highlight/30`), `FaqAccordion.tsx:23`, `ComparisonPage.tsx`, `PersonaPage.tsx`, and public pages under `app/(public)/`, `app/page.tsx`, `app/github-publisher/page.tsx` (including `prose-code:bg-highlight`, `bg-highlight/30`). Unrelated `highlight` identifiers in `lib/clipping/captions/render.ts` must not change.
- Tests live in `frontend/__tests__/{app,components,hooks,lib}`; vitest + jsdom, `@` alias to `frontend/`.

## Tasks & Acceptance

**Execution:**
- `frontend/app/globals.css` -- add `--color-paper-deep: #F0F0ED`; remove `--color-highlight`; comment `success-muted` as deprecated; keep one `danger`; add `--text-label: 0.75rem` with `--text-label--line-height: 1.4`, `--text-label--font-weight: 500`, `--text-label--letter-spacing: 0` (sentence case, no transform); add unlayered `:focus-visible` outline rule plus white variant for descendants of ink surfaces and `[data-surface="light"]` reset -- Kit section 0 Tokens, Type, Focus.
- the ten font-serif files above -- replace `font-serif` with `font-display` -- one heading face.
- every file with a `*-highlight` colour utility -- rename to `*-highlighter` (keep opacity suffix and variant prefixes) -- token removal.
- `frontend/eslint.config.mjs` -- add `no-restricted-syntax` error for string `Literal` and `TemplateElement` nodes inside a `className` `JSXAttribute` matching the hex pattern, with a message pointing to token classes -- stops new raw hex.
- `frontend/eslint-suppressions.json` -- generate with `npx eslint --suppress-rule no-restricted-syntax` -- baseline for existing uses.
- `frontend/package.json` -- `lint` becomes `eslint --pass-on-unpruned-suppressions`; add `lint:prune-hex` = `eslint --prune-suppressions` -- later stories that migrate hex are not failed by stale counts and can tighten the baseline.
- `frontend/__tests__/lib/design-tokens.test.ts` -- assert globals.css tokens (paper-deep present, highlight absent, label token, focus rule) and that no source file under `app`, `components`, `hooks`, `lib` contains `font-serif` or a `*-highlight` colour utility; and use the ESLint Node API with the project config to assert a new raw hex className fails and a token class passes.

**Acceptance Criteria:**
- Given the app builds, when grep runs for `bg-highlight` (not highlighter) and `font-serif` in `frontend/` source, then there are no matches.
- Given a new className with a raw hex colour, when lint runs, then it fails with `no-restricted-syntax`.
- Given any interactive element, when reached by keyboard, then it shows a 2px ink outline with 2px offset (white on ink surfaces).
- Given `npm run build`, when it runs, then it succeeds.

## Spec Change Log

## Review Triage Log

### 2026-12-03 — Review pass
- intent_gap: 0
- bad_spec: 0
- patch: 5 (high 0, medium 3, low 2)
- defer: 2 (high 0, medium 1, low 1)
- reject: 14 (high 0, medium 2, low 12)
- addressed_findings:
  - `[medium]` `[patch]` Ink surface selector missed opacity variants (`bg-ink/90`): added `[class^="bg-ink/"]` and `[class*=" bg-ink/"]` to all three ink focus rules in `frontend/app/globals.css`.
  - `[low]` `[patch]` Ink surface nested inside a `data-surface="light"` area got an ink outline on ink: added a later rule that turns it white again; test asserts rule order.
  - `[medium]` `[patch]` Lint rule only covered the `className` JSX attribute: it now also covers `*ClassName` props and `className` / `*ClassName` object keys (status maps); baseline regenerated (65 files, 659 uses); three new tests.
  - `[medium]` `[patch]` The literal grep for `font-serif` in `frontend/` matched the new test file itself: the test now builds the class name from parts.
  - `[low]` `[patch]` Suppression probe test crashed with a TypeError if the child process failed without stdout: guarded `status` and `stdout`.

## Design Notes

Why unlayered: Tailwind v4 emits utilities in `@layer utilities`; an unlayered `:focus-visible` rule wins over `focus-visible:outline-none` without touching 189 call sites. Existing `ring-2 ring-offset-2 ring-ink` draws at the same 2 to 4px band as the outline, so most elements look unchanged; components drop their rings as later kit stories touch them.

```css
:focus-visible { outline: 2px solid var(--color-ink); outline-offset: 2px; }
:is(.bg-ink, .bg-\[\#111111\], [data-surface="ink"]) :focus-visible { outline-color: var(--color-white); }
:is(.bg-ink, .bg-\[\#111111\], [data-surface="ink"]) [data-surface="light"] :focus-visible { outline-color: var(--color-ink); }
```

Why suppressions, not a file allowlist: an allowlist lets new hex into legacy files; bulk suppressions count per file, so any increase fails.

## Verification

**Commands:**
- `cd frontend && npx vitest run __tests__/lib/design-tokens.test.ts` -- expected: pass.
- `cd frontend && grep -rnE "font-serif|(bg|border|text)-highlight\b" app components hooks lib` -- expected: no output.
- `cd frontend && npx eslint` -- expected: zero `no-restricted-syntax` errors (pre-existing 60 unrelated errors may remain).
- `cd frontend && npx tsc --noEmit` and `npm run build` -- expected: success.

**Manual checks (if no CLI):**
- Tab through a page with an ink banner and a primary button; outline ink on paper, white inside the banner.

## Auto Run Result

Status: done (changes left uncommitted in the working tree, as the caller instructed; the workflow's commit and clean-tree finalize steps were skipped on that instruction).

**Summary:** Kit section 0 tokens, type and focus are in `app/globals.css`; `font-serif` is gone from the ten Kit files; every `*-highlight` colour utility is now `*-highlighter`; a `no-restricted-syntax` rule rejects new raw hex in class sites, with an ESLint bulk-suppressions baseline for existing uses.

**Files changed (under `frontend/`):**
- `app/globals.css` -- `paper-deep` added, `highlight` removed, `success-muted` marked deprecated, `--text-label` token (12px, 1.4, 500, no tracking), unlayered `:focus-visible` 2px ink outline with 2px offset, white inside ink surfaces (`bg-ink`, `bg-ink/NN`, `bg-[#111111]`, `data-surface="ink"`), ink again inside `data-surface="light"`.
- Ten Kit files (`clients/[id]/page.tsx`, `ClientDetail`, `CreateClientForm`, `ExpandedProfileReview`, `VoiceSetupPage`, `ClipExportPanel`, `ClipsLibrary`, `RecordingPage`, `UpgradePromptModal`, `PlatformConnectionsClient`) -- `font-serif` to `font-display`. No text use of `#999999`, `#888888` or `#BBBBBB` existed in them.
- 15 files in `app/` and `components/` (public pages, `FaqAccordion`, `ComparisonPage`, `PersonaPage`, `ApprovalGateClient`, `RoadmapListClient`, `CampaignGenerationOverlay`) -- `*-highlight` to `*-highlighter`.
- `eslint.config.mjs` -- raw hex rule on `className` and `*ClassName` JSX props and object keys.
- `eslint-suppressions.json` (new) -- baseline of 659 existing uses in 65 files.
- `package.json` -- `lint` uses `--pass-on-unpruned-suppressions`; new `lint:prune-hex`.
- `__tests__/lib/design-tokens.test.ts` (new) -- 15 tests: tokens, focus rules and order, unlayered focus, source scan, lint rule probes, suppression ratchet probe.

**Review:** 5 patches applied (3 medium, 2 low), 2 deferred, 14 rejected. Follow-up review recommended: true (patched high 0, medium 3, low 2; score 3x3 + 2 = 11).

**Verification:**
- `npx vitest run __tests__/lib/design-tokens.test.ts`: 15/15 pass. Full suite `npx vitest run`: 120 files, 1716 tests pass.
- `grep -rn font-serif` and `grep -rnE "bg-highlight\b"` over `frontend/` (excluding node_modules and .next): no matches.
- `npx eslint`: 0 `no-restricted-syntax` errors; 60 pre-existing unrelated errors remain (unchanged from baseline).
- `npx tsc --noEmit`: pass. `npm run build`: compiled successfully.
- Browser (dev server, home page, real Tab key presses): primary `bg-ink` button on paper shows 2px solid ink outline, offset 2px; injected probe confirmed white inside `bg-ink`, ink inside `data-surface="light"`, white inside a nested `bg-ink/90`.

**Residual risks:**
- Elements with `transition-all` animate the outline colour for 300ms on focus (cosmetic).
- Focus outline can be clipped by `overflow-hidden` ancestors, same as the old ring offsets.
- Light cards inside ink areas need `data-surface="light"`; no markup sets it yet.
- `--pass-on-unpruned-suppressions` lets a file regrow to its old count until someone runs `npm run lint:prune-hex`.
- ESLint must run from `frontend/` for the baseline paths to apply.
