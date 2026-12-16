// Captures the real local app, signed in as the seeded demo account, for the
// homepage demo film (spec-homepage-demo-video.md).
//
//   node scripts/capture.mjs            (from video/)
//
// Env: DEMO_BASE_URL (default http://localhost:3001), DEMO_API_URL (default
// http://localhost:8001), CHROME_PATH (optional). Both URLs must be valid, on
// localhost or 127.0.0.1, and share a hostname (the session cookie is per
// host). Reads .demo-credentials.json (written by
// backend/scripts/seed_demo_video.py) and writes public/shots/*.png and
// src/measured.json (element rects in CSS px, read by src/shotList.ts).
//
// Read only: it opens pages, switches tabs, opens the profile editor and the
// recording file in the page, and selects a clip. It never saves, approves,
// rejects or publishes anything. Every page is checked for anything that is
// not demo data (see privacyCheck) and the run fails if it finds any.

import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const SHOTS = join(ROOT, 'public', 'shots');
const CREDENTIALS = join(ROOT, '.demo-credentials.json');
const RECORDING = join(ROOT, 'out', 'demo-recording.mp4');
const BASE = process.env.DEMO_BASE_URL ?? 'http://localhost:3001';
const API = process.env.DEMO_API_URL ?? 'http://localhost:8001';
const VIEWPORT = { width: 1440, height: 900 };
const DPR = 2;
const LOCAL = new Set(['localhost', '127.0.0.1']);
/** The only Client and platform handle the demo account may show. */
const DEMO_CLIENT = 'Example Advisory';
const DEMO_HANDLES = new Set(['exampleadvisory']);

function fail(message) {
  console.error(message);
  process.exit(1);
}

const hosts = {};
for (const [name, url] of [['DEMO_BASE_URL', BASE], ['DEMO_API_URL', API]]) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    fail(`${name} is not a valid URL: ${JSON.stringify(url)}.`);
  }
  if (!/^https?:$/.test(parsed.protocol)) fail(`${name} must be http or https, got ${url}.`);
  if (!LOCAL.has(parsed.hostname)) fail(`Refusing to run: ${name} host is ${parsed.hostname}, not localhost or 127.0.0.1.`);
  hosts[name] = parsed.hostname;
}
if (hosts.DEMO_BASE_URL !== hosts.DEMO_API_URL) {
  fail(
    `DEMO_BASE_URL (${hosts.DEMO_BASE_URL}) and DEMO_API_URL (${hosts.DEMO_API_URL}) must use the same hostname: ` +
      'the sign-in cookie is set for the API host and the app must see it.',
  );
}
if (!existsSync(CREDENTIALS)) {
  fail('No demo account: .demo-credentials.json is missing. Run the seed first (see README.md).');
}
let cred;
try {
  cred = JSON.parse(readFileSync(CREDENTIALS, 'utf8'));
} catch (err) {
  fail(`.demo-credentials.json is not valid JSON (${err.message}). Run the seed again: it writes a new one.`);
}
if (!cred.email || !cred.password || !cred.client_id || !cred.pending_campaign_id || !cred.recording_id || !cred.timezone) {
  fail('.demo-credentials.json is incomplete. Run the seed again (see README.md).');
}
if (!existsSync(RECORDING)) fail('out/demo-recording.mp4 is missing. Run `npm run make-recording`, then the seed.');

function browserPath() {
  const candidates = [
    process.env.CHROME_PATH,
    join(ROOT, 'node_modules/.remotion/chrome-headless-shell/win64/chrome-headless-shell-win64/chrome-headless-shell.exe'),
    join(ROOT, 'node_modules/.remotion/chrome-headless-shell/linux64/chrome-headless-shell-linux64/chrome-headless-shell'),
    join(ROOT, 'node_modules/.remotion/chrome-headless-shell/mac-arm64/chrome-headless-shell-mac-arm64/chrome-headless-shell'),
  ].filter(Boolean);
  const hit = candidates.find((p) => existsSync(p));
  if (!hit) fail('No Chromium found. Run `npx remotion browser ensure` or set CHROME_PATH.');
  return hit;
}

// Hidden on every capture: Next.js dev indicator and overlays, scrollbars,
// toasts, and carets left by scripted clicks.
const HIDE_CSS = `
  nextjs-portal, [data-nextjs-toast], [data-nextjs-dialog-overlay], #__next-build-watcher { display: none !important; }
  html { scrollbar-width: none !important; }
  ::-webkit-scrollbar { display: none !important; width: 0 !important; height: 0 !important; }
  [data-sonner-toaster], [role="status"][data-toast] { display: none !important; }
  * { caret-color: transparent !important; }
`;

/** The clock is frozen at the start of the capture, so every page shows the same "now". */
const NOW = new Date();

async function newContext(browser) {
  const context = await browser.newContext({
    viewport: VIEWPORT,
    deviceScaleFactor: DPR,
    locale: 'en-US',
    colorScheme: 'light',
    reducedMotion: 'reduce',
    // The seed schedules the Campaigns in this zone, so the calendar shows them on the intended days.
    timezoneId: cred.timezone,
  });
  await context.addInitScript(
    ({ css, clientId }) => {
      localStorage.setItem('personapress-active-client', JSON.stringify({ state: { activeClientId: clientId }, version: 0 }));
      const add = () => {
        const s = document.createElement('style');
        s.textContent = css;
        document.head.appendChild(s);
      };
      if (document.head) add();
      else document.addEventListener('DOMContentLoaded', add);
    },
    { css: HIDE_CSS, clientId: cred.client_id },
  );
  const login = await context.request.post(`${API}/api/v1/auth/login`, {
    data: { email: cred.email, password: cred.password },
  });
  if (login.status() === 401 || login.status() === 403) {
    fail(`Sign-in refused (${login.status()}): the demo user is missing or changed. Run the seed first (see README.md).`);
  }
  if (!login.ok()) fail(`Sign-in failed with ${login.status()}. Is the API running at ${API}?`);
  // Only the demo Client may exist on this account, so no other Client name can reach a frame.
  const clients = await context.request.get(`${API}/api/v1/clients`);
  if (!clients.ok()) fail(`Could not list the demo account's Clients (${clients.status()}).`);
  const names = ((await clients.json()).clients ?? []).map((c) => c.name);
  if (names.length !== 1 || names[0] !== DEMO_CLIENT) {
    fail(`The demo account must have exactly one Client, "${DEMO_CLIENT}". It has: ${JSON.stringify(names)}. Run the seed again.`);
  }
  return context;
}

async function newPage(context) {
  const page = await context.newPage();
  // Turbopack dev sends a spurious "restart" on connect, which reloads the page in a loop.
  await page.routeWebSocket(/\/_next\//, (ws) => {
    const server = ws.connectToServer();
    server.onMessage((m) => {
      if (String(m).includes('"restart"')) return;
      ws.send(m);
    });
    ws.onMessage((m) => server.send(m));
  });
  await page.clock.setFixedTime(NOW);
  return page;
}

/** Load a route and wait until the given texts show and nothing is loading. */
async function open(page, route, mustSee) {
  await page.goto(BASE + route, { waitUntil: 'load', timeout: 180_000 });
  const landed = new URL(page.url());
  if (landed.pathname !== new URL(route, BASE).pathname) {
    if (landed.pathname.startsWith('/login')) fail(`${route} redirected to sign-in (${page.url()}). Run the seed again.`);
    fail(`${route} redirected to ${page.url()}. The demo data may be missing: run the seed again.`);
  }
  await settle(page, mustSee);
}

const BUSY = ['[aria-busy="true"]', '.animate-pulse'];

async function settle(page, mustSee) {
  await page
    .waitForFunction(
      ({ texts, busy }) => {
        const body = document.body.innerText;
        if (!texts.every((t) => body.includes(t))) return false;
        return !busy.some((sel) => document.querySelector(sel));
      },
      { texts: mustSee, busy: BUSY },
      { timeout: 90_000, polling: 250 },
    )
    .catch(async () => {
      const why = await page.evaluate(
        ({ texts, busy }) => {
          const body = document.body.innerText;
          const missing = texts.filter((t) => !body.includes(t));
          const loading = busy.filter((sel) => document.querySelector(sel));
          return [
            missing.length ? `text not shown: ${missing.map((t) => JSON.stringify(t)).join(', ')}` : '',
            loading.length ? `still loading (matched ${loading.join(', ')})` : '',
          ].filter(Boolean).join('; ');
        },
        { texts: mustSee, busy: BUSY },
      );
      fail(`${page.url()} did not settle within 90 s: ${why || 'unknown reason'}.`);
    });
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(900);
  await page.mouse.move(VIEWPORT.width - 2, VIEWPORT.height - 2);
  await page.evaluate(() => {
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
  });
}

/**
 * Privacy check on the visible page. Fails when it shows:
 * - an email address other than the demo one;
 * - an @handle other than the demo handle;
 * - an element whose whole text is a platform name and a handle (post card
 *   headers, connection rows) naming a handle other than the demo one;
 * - a Client switcher naming a Client other than "Example Advisory".
 * The account itself holds only the demo Client (checked at sign-in), so no
 * other Client name can be loaded into any page.
 */
async function privacyCheck(page, name) {
  const issues = await page.evaluate(
    ({ email, client, handles }) => {
      const found = [];
      const text = document.body.innerText;
      for (const m of text.matchAll(/[\w.+-]+@[\w-]+\.[\w.]+/g)) {
        if (m[0].toLowerCase() !== email.toLowerCase()) found.push(`email address ${m[0]}`);
      }
      const withoutEmails = text.replace(/[\w.+-]+@[\w-]+\.[\w.]+/g, ' ');
      for (const m of withoutEmails.matchAll(/(^|[^\w])@([A-Za-z0-9_.]{2,})/g)) {
        if (!handles.includes(m[2].toLowerCase().replace(/\.$/, ''))) found.push(`handle @${m[2]}`);
      }
      // An account line: one element whose whole text is a platform name, then a handle (post cards, connections).
      const PLATFORM = /^(?:X|LinkedIn|Instagram|Facebook|Threads)\s*\n\s*@?([A-Za-z0-9_.]{2,})$/;
      const NOT_HANDLE = /^(?:X|LinkedIn|Instagram|Facebook|Threads|Blog|Post|Sun|Mon|Tue|Wed|Thu|Fri|Sat)$/;
      for (const el of document.body.querySelectorAll('*')) {
        if (!(el instanceof HTMLElement) || el.children.length > 4) continue;
        const m = PLATFORM.exec(el.innerText.trim());
        if (m && !NOT_HANDLE.test(m[1]) && !handles.includes(m[1].toLowerCase())) found.push(`platform account ${m[1]}`);
      }
      const switcher = [...document.querySelectorAll('button[aria-haspopup], [role="combobox"]')].find((b) =>
        /^[A-Z]\s*\n?/.test(b.innerText.trim()),
      );
      if (switcher) {
        const label = switcher.innerText.replace(/^[A-Z]\s*\n/, '').trim();
        if (label && !label.includes(client)) found.push(`Client switcher shows ${JSON.stringify(label)}`);
      }
      return found;
    },
    { email: cred.email, client: DEMO_CLIENT, handles: [...DEMO_HANDLES] },
  );
  if (issues.length) fail(`${name}: not demo data on screen: ${issues.join('; ')}`);
}

// In-page helpers, injected once per document.
const HELPERS = () => {
  const r = (el) => {
    const b = el.getBoundingClientRect();
    return { x: b.x + scrollX, y: b.y + scrollY, w: b.width, h: b.height };
  };
  /** Smallest element whose rendered text matches. */
  const byText = (re, root = document.body) => {
    let best = null;
    for (const e of root.querySelectorAll('*')) {
      const t = e.innerText;
      if (t && re.test(t) && (!best || t.length < best.innerText.length)) best = e;
    }
    return best;
  };
  /** Nearest ancestor that looks like a card: a border or a solid background, at least minW wide. */
  const card = (el, minW = 0) => {
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      const s = getComputedStyle(e);
      const bordered = parseFloat(s.borderTopWidth) > 0 && parseFloat(s.borderLeftWidth) > 0;
      const filled = s.backgroundColor !== 'rgba(0, 0, 0, 0)' && s.backgroundColor !== 'transparent';
      if ((bordered || filled) && e.getBoundingClientRect().width >= minW) return e;
    }
    return el;
  };
  /** Nearest fixed or sticky ancestor. */
  const pinned = (el) => {
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      const p = getComputedStyle(e).position;
      if (p === 'fixed' || p === 'sticky') return e;
    }
    return null;
  };
  const union = (...qs) => {
    const x = Math.min(...qs.map((q) => q.x));
    const y = Math.min(...qs.map((q) => q.y));
    return {
      x,
      y,
      w: Math.max(...qs.map((q) => q.x + q.w)) - x,
      h: Math.max(...qs.map((q) => q.y + q.h)) - y,
    };
  };
  /** The element, or a thrown error naming what was looked for. */
  const need = (el, what) => {
    if (!el) throw new Error(`capture: could not find ${what} on ${location.pathname}`);
    return el;
  };
  window.__m = { r, byText, card, pinned, union, need };
};

const round = (v) =>
  JSON.parse(JSON.stringify(v, (_, x) => (typeof x === 'number' ? Math.round(x * 10) / 10 : x)));

/** Hide or show the fixed approval bar (it would float mid-page in a full-page capture). */
async function approvalBar(page, visible) {
  await page.evaluate((show) => {
    const button = [...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Approve');
    const bar = button && window.__m.pinned(button);
    if (bar) bar.style.visibility = show ? '' : 'hidden';
  }, visible);
}

async function main() {
  mkdirSync(SHOTS, { recursive: true });
  const browser = await chromium.launch({ executablePath: browserPath() });
  const measured = { capturedAt: NOW.toISOString(), viewport: { w: VIEWPORT.width, h: VIEWPORT.height } };

  try {
    const context = await newContext(browser);
    const page = await newPage(context);

    // S2: the brand voice the app learned (read-only profile view).
    await open(page, `/clients/${cred.client_id}/voice`, ['How PersonPress understands your writing']);
    await page.evaluate(HELPERS);
    await privacyCheck(page, 'voice');
    measured.voice = round(
      await page.evaluate(() => {
        const { r, byText, card, union, need } = window.__m;
        const brief = card(need(byText(/^How PersonPress understands your writing/), 'the voice brief card'), 400);
        const metrics = card(need(byText(/^Writing metrics/i), 'the writing metrics card'), 400);
        const heading = need(document.querySelector('main h1') ?? document.querySelector('h1'), 'the page heading');
        return {
          height: document.documentElement.scrollHeight,
          top: union(r(heading), r(brief)),
          focus: union(r(brief), r(metrics)),
        };
      }),
    );
    await page.screenshot({ path: join(SHOTS, 'voice@2x.png'), fullPage: true });
    console.log('voice ok');

    // S3 and S5: the Campaign waiting for approval. Nothing here is clicked but the tabs.
    await open(page, `/campaigns/${cred.pending_campaign_id}`, ['Why customers go quiet in their first week', 'Approve']);
    await page.evaluate(HELPERS);
    await privacyCheck(page, 'campaign');

    // S5 first: the approval bar is fixed to the bottom of the viewport. Scroll the
    // article so its heading and opening paragraphs fill the space above the bar (no
    // heading cut by the bar's edge), then capture the viewport.
    await page.evaluate(() => {
      const { need } = window.__m;
      const heading = need(document.querySelector('[contenteditable="true"] h1'), 'the article heading in the editor');
      // Low enough that the film's top caption sits over the editor toolbar, not the heading.
      window.scrollBy(0, heading.getBoundingClientRect().top - 330);
    });
    await page.waitForTimeout(600);
    measured.approve = round(
      await page.evaluate(() => {
        const { need, byText, union } = window.__m;
        // Viewport coordinates: the capture is the viewport, not the full page.
        const vr = (el) => {
          const b = el.getBoundingClientRect();
          return { x: b.x, y: b.y, w: b.width, h: b.height };
        };
        const button = need(
          [...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Approve'),
          'the Approve button',
        );
        const bar = need(window.__m.pinned(button), 'the fixed approval bar');
        const candidates = [...bar.querySelectorAll('*')].filter(
          (e) =>
            e instanceof HTMLElement &&
            e.children.length > 0 &&
            /Post\s*$/.test(e.innerText.trim()) &&
            e.getBoundingClientRect().width < 400,
        );
        // The chips themselves: drop any candidate that contains another (wrappers).
        const chips = candidates.filter((e) => !candidates.some((o) => o !== e && e.contains(o)));
        need(chips.length ? chips : null, 'the platform chips in the approval bar');
        const chipRow = union(...chips.map(vr));
        const reject = need(
          [...bar.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Reject'),
          'the Reject button',
        );
        const heading = need(document.querySelector('[contenteditable="true"] h1'), 'the article heading');
        need(byText(/^Most customers decide in the first week/), 'the opening paragraph');
        return {
          bar: vr(bar),
          button: vr(button),
          reject: vr(reject),
          chips: chipRow,
          gate: union(chipRow, vr(reject), vr(button)),
          heading: vr(heading),
        };
      }),
    );
    await page.screenshot({ path: join(SHOTS, 'approve@2x.png') });
    console.log('approve ok');

    await approvalBar(page, false);
    measured.article = round(
      await page.evaluate(() => {
        const { r, byText, card, need } = window.__m;
        const lead = need(
          byText(/^Most customers decide in the first week whether your product is worth the effort\. If they/),
          'the blog post opening paragraph',
        );
        return { height: document.documentElement.scrollHeight, blog: r(card(lead, 600)) };
      }),
    );
    await page.screenshot({ path: join(SHOTS, 'article@2x.png'), fullPage: true });
    console.log('article ok');

    await approvalBar(page, true);
    await page.getByRole('tab', { name: /^Posts/ }).click();
    await settle(page, ['Threads', 'Format']);
    await approvalBar(page, false);
    await privacyCheck(page, 'posts');
    measured.posts = round(
      await page.evaluate(() => {
        const { r, byText, card, need } = window.__m;
        const head = (re, what) => card(need(byText(re), what), 600);
        const x = head(/^X\s*\n?\s*exampleadvisory$/, 'the X post card');
        const threads = head(/^Threads\s*\n?\s*exampleadvisory$/, 'the Threads post card');
        return { height: document.documentElement.scrollHeight, first: r(x), last: r(threads) };
      }),
    );
    await page.screenshot({ path: join(SHOTS, 'posts@2x.png'), fullPage: true });
    console.log('posts ok');

    // S4: the recording's suggested clips. The file is opened in the page (never uploaded:
    // the recording is already transcribed) so the player can show a selected clip.
    await open(page, `/clients/${cred.client_id}/clips/${cred.recording_id}`, ['Customers decide in week one', 'Score 92']);
    // Selecting a clip opens the editor, which asks for the recording file: the page
    // fingerprints it and matches the seeded recording, then the preview plays.
    await page.getByText('Customers decide in week one', { exact: true }).first().click();
    const input = page.locator('input[type="file"]');
    await input.first().waitFor({ state: 'attached', timeout: 30_000 }).catch(() => {});
    if (await input.count()) {
      await input.first().setInputFiles(RECORDING);
      await page.waitForFunction(() => !/needs the recording file/i.test(document.body.innerText), null, { timeout: 60_000 })
        .catch(() => fail('The page did not accept out/demo-recording.mp4. Re-run the seed after make-recording.'));
    } else {
      console.warn('clips: no file input on the page; capturing without the preview player');
    }
    await page.waitForFunction(() => {
      const v = document.querySelector('video');
      return v && v.readyState >= 2;
    }, null, { timeout: 60_000 }).catch(() => console.warn('clips: the preview video did not load a frame'));
    await page.waitForTimeout(2500);
    await settle(page, ['Customers decide in week one']);
    await page.evaluate(HELPERS);
    await privacyCheck(page, 'clips');
    measured.clips = round(
      await page.evaluate(() => {
        const { r, byText, card, union, need } = window.__m;
        const first = card(need(byText(/^Customers decide in week one$/), 'the first suggested clip'), 250);
        const third = card(need(byText(/^Nobody reads the welcome email$/), 'the third suggested clip'), 250);
        const video = document.querySelector('video');
        const list = union(r(first), r(third));
        const player = video ? r(card(video, 300)) : null;
        return {
          height: document.documentElement.scrollHeight,
          list,
          player,
          view: player ? union(list, player) : list,
        };
      }),
    );
    await page.screenshot({ path: join(SHOTS, 'clips@2x.png'), fullPage: true });
    console.log('clips ok', measured.clips.player ? '(player shown)' : '(no player)');

    // S6: the calendar, moved to the month of the scheduled week (the seed keeps that week in one month).
    await open(page, '/calendar', ['Calendar']);
    const wanted = new Date(`${cred.scheduled_month}-15T12:00:00`).toLocaleString('en-US', { month: 'long', year: 'numeric' });
    for (let step = 0; step < 3; step++) {
      const shown = await page.evaluate(() => document.querySelector('[role="grid"][aria-label^="Content calendar for "]')?.getAttribute('aria-label') ?? '');
      if (shown.endsWith(wanted)) break;
      if (step === 2) fail(`The calendar did not reach ${wanted} (it shows ${JSON.stringify(shown)}).`);
      await page.getByRole('button', { name: 'Next month' }).click();
      await page.waitForTimeout(600);
    }
    await page.waitForFunction(() => document.querySelectorAll('[data-entry-kind="scheduled"]').length >= 3, null, {
      timeout: 60_000,
    }).catch(() => fail('The calendar shows no scheduled posts. The seeded times may have passed: run the seed again.'));
    await settle(page, ['Calendar']);
    await page.evaluate(HELPERS);
    await privacyCheck(page, 'calendar');
    measured.calendar = round(
      await page.evaluate(() => {
        const { r, union, need } = window.__m;
        const grid = need(document.querySelector('[role="grid"][aria-label^="Content calendar for "]'), 'the calendar grid');
        const slips = [...grid.querySelectorAll('[data-entry-kind="scheduled"]')];
        // The day cell (a grid cell) holding each slip; all must sit in one week row.
        const cells = slips.map((e) => need(e.closest('[role="gridcell"]'), 'the day cell of a scheduled post'));
        const tops = new Set(cells.map((c) => Math.round(c.getBoundingClientRect().top)));
        if (tops.size !== 1) throw new Error(`capture: scheduled posts span ${tops.size} week rows; run the seed again`);
        const row = need(cells[0].closest('[role="row"]'), 'the week row');
        const g = r(grid);
        const rowRect = r(row);
        return {
          height: document.documentElement.scrollHeight,
          week: { x: g.x, y: rowRect.y, w: g.w, h: rowRect.h },
          slips: union(...slips.map((e) => r(e))),
        };
      }),
    );
    await page.screenshot({ path: join(SHOTS, 'calendar@2x.png'), fullPage: true });
    console.log('calendar ok');

    await context.close();
  } finally {
    await browser.close();
  }

  writeFileSync(join(ROOT, 'src', 'measured.json'), JSON.stringify(measured, null, 2) + '\n');
  console.log('Wrote src/measured.json');
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
