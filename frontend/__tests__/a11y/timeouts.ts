/**
 * One time limit for every page-level axe test (batch 15, s43). A full page
 * render plus an axe run can take several seconds when the suite runs in
 * parallel; the default 5 s is too tight. Use it as the describe option:
 * `describe("Dashboard a11y", { timeout: A11Y_TIMEOUT }, () => ...)`.
 */
export const A11Y_TIMEOUT = 20_000;
