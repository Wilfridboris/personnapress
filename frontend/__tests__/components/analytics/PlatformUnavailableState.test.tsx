import { describe, it, expect, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { PlatformUnavailableState } from "@/components/analytics/PlatformUnavailableState";
import { REASONS, connectionProblems } from "@/lib/postMetrics";
import { useClientStore } from "@/lib/stores/useClientStore";
import type { PostMetricItem } from "@/hooks/usePostMetrics";
import { HOUR, activeClient, ago, noNumbers, post } from "./fixtures";

// backend/tests/test_metric_reason_parity.py checks that every code of the backend is in REASONS.

const DAY = 24 * HOUR;
const CODES = Object.keys(REASONS);
const FIXED_BY_RECONNECT = CODES.filter((code) => REASONS[code].reconnect);
const NAMES: Record<string, string> = {
  instagram: "Instagram", facebook_page: "Facebook", threads: "Threads", linkedin: "LinkedIn",
};

beforeEach(activeClient);

function note(overrides: Partial<PostMetricItem>) {
  const { container, unmount } = render(<PlatformUnavailableState post={post(overrides)} now={Date.now()} />);
  const said = {
    text: container.querySelector("p")?.textContent ?? "",
    link: screen.queryByRole("link")?.textContent ?? null,
    href: screen.queryByRole("link")?.getAttribute("href") ?? null,
    alarm: !!container.querySelector(".lucide-triangle-alert"),
  };
  unmount();
  return said;
}
const without = (overrides: Partial<PostMetricItem>) => note({ ...noNumbers, ...overrides });

describe("without numbers", () => {
  it.each([
    ["permission_missing", "instagram", "PersonPress has no permission to read Instagram numbers.", "Reconnect Instagram"],
    ["token_expired", "threads", "The Threads connection has expired.", "Reconnect Threads"],
    ["scope_missing", "linkedin", "PersonPress is not allowed to read the numbers of this LinkedIn Company Page. An admin of the page has to reconnect it.", "Reconnect LinkedIn"],
    ["member_scope_missing", "linkedin", "LinkedIn asks for a new permission before it shares the numbers of personal posts.", "Reconnect LinkedIn"],
    ["consent_revoked", "linkedin", "LinkedIn does not let PersonPress read the numbers of this account.", "Reconnect LinkedIn"],
    ["not_connected", "facebook_page", "Facebook is not connected, so PersonPress cannot read the numbers of this post.", "Connect Facebook"],
    ["no_data_yet", "threads", "Threads had no numbers for this post at the last check. They can still come.", null],
    ["unknown", "facebook_page", "PersonPress could not read the numbers from Facebook at the last check. It tries again by itself.", null],
    ["page_under_100_likes", "facebook_page", "Facebook gives no numbers for this post. That can happen when the Page has fewer than 100 likes, or when the post was deleted.", null],
    ["post_stats_unsupported", "linkedin", "LinkedIn does not share numbers for this post with PersonPress.", null],
    ["metric_unsupported", "instagram", "Instagram does not share numbers for this post with PersonPress.", null],
    ["org_total_only", "linkedin", "LinkedIn gave only the total of the whole page, not the numbers of this post.", null],
    ["member_metrics_disabled", "linkedin", "PersonPress does not read the numbers of personal LinkedIn posts yet.", null],
    ["member_post_unsupported", "linkedin", "LinkedIn gave no numbers for this personal post.", null],
    ["post_unknown", "linkedin", "PersonPress did not get the details of this post from LinkedIn, so it cannot read its numbers.", null],
    ["a_code_from_tomorrow", "threads", "There are no Threads numbers for this post right now.", null],
  ])("%s", (unavailable_reason, platform, text, link) => {
    expect(without({ platform, unavailable_reason })).toMatchObject({
      text, link, alarm: false, href: link && "/clients/client-a/connections",
    });
  });

  it("a Facebook Reel that is refused", () => {
    expect(without({ platform: "facebook_page", post_format: "reel", unavailable_reason: "reel_stats_unsupported" })).toMatchObject({
      text: "Facebook does not share numbers for this Reel with PersonPress.", link: null,
    });
  });

  it("not checked yet: normal in the first two hours, a problem after that", () => {
    const reel = { post_format: "reel", unavailable_reason: "no_snapshot", last_checked_at: null };
    expect(without({ ...reel, published_at: ago(HOUR) })).toMatchObject({
      text: "This Reel has not been checked yet. The first check comes within about an hour.", link: null,
    });
    expect(without({ ...reel, published_at: ago(3 * HOUR) })).toMatchObject({
      text: "This Reel has not been checked yet. Check that Instagram is connected.",
      link: "Open Connections", href: "/clients/client-a/connections",
    });
  });

  it("no numbers yet: a few hours only on the first day", () => {
    expect(without({ platform: "threads", unavailable_reason: "no_data_yet", published_at: ago(5 * HOUR) }).text).toBe(
      "Threads has no numbers for this post yet. They can take a few hours.",
    );
  });

  it("no reason at all: a neutral sentence", () => {
    expect(without({ unavailable_reason: null }).text).toBe("There are no Instagram numbers for this post right now.");
  });

  it("not enough viewers: the numbers can still come only while the Story is up", () => {
    const story = { post_format: "story", unavailable_reason: "not_enough_viewers" };
    const FIVE = "Instagram gives the numbers of a Story only when at least 5 people have seen it.";
    expect(without({ ...story, published_at: ago(2 * HOUR) }).text).toBe(`${FIVE} They can still come while the Story is up.`);
    expect(without({ ...story, published_at: ago(30 * HOUR) }).text).toBe(FIVE);
  });
});

describe("a Story that ended, and a post past 90 days", () => {
  const ended = { post_format: "story", published_at: ago(30 * HOUR), unavailable_reason: "story_ended" };
  const ENDED = "This Story ended before its numbers were ready.";

  it("a Story without numbers; what a reconnect fixes is named, for the next Story", () => {
    expect(without(ended)).toMatchObject({ text: ENDED, link: null });
    expect(without({ ...ended, last_reason: "unknown" })).toMatchObject({ text: ENDED, link: null });
    expect(without({ ...ended, last_reason: "token_expired" })).toMatchObject({
      text: `${ENDED} The Instagram connection has expired.`, link: "Reconnect Instagram",
    });
    expect(without({ ...ended, last_reason: "not_enough_viewers" })).toMatchObject({
      text: `${ENDED} Instagram gives the numbers of a Story only when at least 5 people have seen it.`, link: null,
    });
  });

  it.each([...FIXED_BY_RECONNECT, "no_snapshot", "no_data_yet", "unknown"])("%s: nothing to wait for or to reconnect", (unavailable_reason) => {
    const story = { ...ended, unavailable_reason };
    const old = { published_at: ago(91 * DAY), unavailable_reason };
    expect(without(story)).toMatchObject({ text: ENDED, link: null });
    expect(note(story)).toMatchObject({ text: "These are the last numbers of this Story.", link: null });
    expect(without(old)).toMatchObject({
      text: "PersonPress reads a post for 90 days. This one is older, and it has no numbers.", link: null,
    });
    expect(note(old)).toMatchObject({ text: "These are the last numbers. PersonPress reads a post for 90 days.", link: null });
  });

  it("numbers and no reason: nothing to explain", () => {
    expect(note({ ...ended, unavailable_reason: null }).text).toBe("");
    expect(note({ published_at: ago(91 * DAY) }).text).toBe("");
  });
});

describe("beside numbers", () => {
  const sameReading = { captured_at: ago(HOUR), last_checked_at: ago(HOUR) };
  sameReading.last_checked_at = sameReading.captured_at;
  const earlier = {
    captured_at: new Date(2026, 11, 18, 9, 0).toISOString(),
    last_checked_at: new Date(2026, 11, 20, 9, 0).toISOString(),
  };
  const FROM = "The numbers here are from Fri 18 Dec 2026, 9:00 AM.";
  const INCOMPLETE = "The numbers here may be incomplete.";
  const NO_NEW = "LinkedIn did not share new numbers for this post with PersonPress.";
  const NOT_ALL = "LinkedIn did not share every number of this post with PersonPress.";
  const PAGE_ONLY = "At the last check LinkedIn gave only the total of the whole page, not the numbers of this post.";
  const FEW_LIKES =
    "LinkedIn did not give every number of this post at the last check. That can happen when the Page has fewer than 100 likes, or when the post was deleted.";

  // Reason, with numbers of the same reading, with numbers of an earlier one.
  const TEXTS: Record<string, [string, string]> = {
    permission_missing: [
      `PersonPress has no permission to read LinkedIn numbers. ${INCOMPLETE}`,
      `PersonPress has no permission to read LinkedIn numbers. ${FROM}`,
    ],
    token_expired: [`The LinkedIn connection has expired. ${INCOMPLETE}`, `The LinkedIn connection has expired. ${FROM}`],
    scope_missing: [
      `PersonPress is not allowed to read the numbers of this LinkedIn Company Page. An admin of the page has to reconnect it. ${INCOMPLETE}`,
      `PersonPress is not allowed to read the numbers of this LinkedIn Company Page. An admin of the page has to reconnect it. ${FROM}`,
    ],
    member_scope_missing: [
      `LinkedIn asks for a new permission before it shares the numbers of personal posts. ${INCOMPLETE}`,
      `LinkedIn asks for a new permission before it shares the numbers of personal posts. ${FROM}`,
    ],
    consent_revoked: [
      `LinkedIn does not let PersonPress read the numbers of this account. ${INCOMPLETE}`,
      `LinkedIn does not let PersonPress read the numbers of this account. ${FROM}`,
    ],
    not_connected: [
      "LinkedIn is not connected. These are the last numbers.",
      "LinkedIn is not connected. These are the last numbers.",
    ],
    no_data_yet: [
      "LinkedIn did not give every number of this post at the last check.",
      `LinkedIn did not give every number of this post at the last check. ${FROM}`,
    ],
    not_enough_viewers: [
      "LinkedIn gives all the numbers of a Story only when at least 5 people have seen it.",
      `LinkedIn gives all the numbers of a Story only when at least 5 people have seen it. ${FROM}`,
    ],
    unknown: [
      "PersonPress could not read every number from LinkedIn at the last check. It tries again by itself.",
      `PersonPress could not read new numbers from LinkedIn at the last check. It tries again by itself. ${FROM}`,
    ],
    page_under_100_likes: [FEW_LIKES, `${FEW_LIKES} ${FROM}`],
    reel_stats_unsupported: [NOT_ALL, `${NO_NEW} ${FROM}`],
    post_stats_unsupported: [NOT_ALL, `${NO_NEW} ${FROM}`],
    metric_unsupported: [NOT_ALL, `${NO_NEW} ${FROM}`],
    org_total_only: [PAGE_ONLY, `${PAGE_ONLY} ${FROM}`],
    member_metrics_disabled: [
      "PersonPress does not read new numbers of personal LinkedIn posts right now.",
      `PersonPress does not read new numbers of personal LinkedIn posts right now. ${FROM}`,
    ],
    member_post_unsupported: [
      "LinkedIn gave no new numbers for this personal post at the last check.",
      `LinkedIn gave no new numbers for this personal post at the last check. ${FROM}`,
    ],
    story_ended: ["These are the last numbers of this Story.", "These are the last numbers of this Story."],
    too_old: [
      "These are the last numbers. PersonPress reads a post for 90 days.",
      "These are the last numbers. PersonPress reads a post for 90 days.",
    ],
  };

  it("covers every reason that can stand beside numbers", () => {
    expect(Object.keys(TEXTS).sort()).toEqual(CODES.filter((code) => REASONS[code].beside).sort());
    // Only a post without a reading has the others.
    expect(CODES.filter((code) => !REASONS[code].beside)).toEqual(["no_snapshot", "post_unknown"]);
  });

  it.each(Object.entries(TEXTS))("%s", (unavailable_reason, [same, older]) => {
    expect(note({ platform: "linkedin", unavailable_reason, ...sameReading })).toMatchObject({ text: same, alarm: false });
    // Published now, so that the made-up dates of the readings do not matter.
    expect(note({ platform: "linkedin", unavailable_reason, ...earlier }).text).toBe(older);
  });

  it("a code from a newer backend", () => {
    expect(note({ unavailable_reason: "a_code_from_tomorrow", ...sameReading }).text).toBe(
      "There are no new Instagram numbers for this post right now.",
    );
  });

  const reel = { platform: "facebook_page", post_format: "reel", latest_impressions: null, latest_reach: null, ...sameReading };
  const NO_REEL = "Facebook does not give PersonPress the impressions of this Reel.";

  it.each([null, "reel_stats_unsupported", "no_data_yet", "unknown", "page_under_100_likes"])(
    "a Facebook Reel without impressions, reason %s: calm, no reconnect", (unavailable_reason) => {
      expect(note({ ...reel, unavailable_reason })).toMatchObject({ text: NO_REEL, link: null, alarm: false });
    });

  it("a Facebook Reel without impressions still says when to reconnect", () => {
    expect(note({ ...reel, unavailable_reason: "token_expired" })).toMatchObject({
      text: `The Facebook connection has expired. ${INCOMPLETE} ${NO_REEL}`, link: "Reconnect Facebook",
    });
  });

  it("a Facebook Story has only impressions", () => {
    expect(note({
      ...noNumbers, ...sameReading, platform: "facebook_page", post_format: "story", published_at: ago(HOUR), latest_impressions: 12,
    }).text).toBe("PersonPress reads only the impressions of Facebook Stories.");
  });

  it("another Facebook post with engagements only", () => {
    expect(note({ platform: "facebook_page", latest_impressions: null }).text).toBe("Facebook gave no impressions for this post.");
    expect(note({ platform: "facebook_page" }).text).toBe("");
    expect(note({ latest_impressions: null }).text).toBe("");
  });
});

describe("for every platform and reason", () => {
  it.each(Object.entries(NAMES))("%s: names no other platform, shows no code, has no dashes", (platform, own) => {
    for (const unavailable_reason of [...CODES, "a_code_from_tomorrow"]) {
      for (const say of [note, without]) {
        const { text } = say({ platform, unavailable_reason });
        for (const name of Object.values(NAMES)) if (name !== own) expect(text).not.toContain(name);
        expect(text).toMatch(/^[A-Z].*\.$/);
        expect(text).not.toMatch(/_|\u2014|\u2013|--|undefined|\bviews?\b/);
      }
    }
  });

  it.each(Object.entries(NAMES))("%s: every reconnect reason names the platform, with a 44px link", (platform, own) => {
    for (const unavailable_reason of FIXED_BY_RECONNECT) {
      const { text, link } = without({ platform, unavailable_reason });
      expect(text).toContain(own);
      expect(link).toMatch(new RegExp(`onnect ${own}$`));
    }
    render(<PlatformUnavailableState post={post({ platform, unavailable_reason: "token_expired" })} now={Date.now()} />);
    expect(screen.getByRole("link")).toHaveClass("min-h-11", "mt-1");
  });

  it("no link without an active Client, or before the Clients are loaded", () => {
    useClientStore.setState({ activeClientId: null });
    expect(without({ unavailable_reason: "token_expired" })).toMatchObject({ text: "The Instagram connection has expired.", link: null });
    useClientStore.setState({ activeClientId: "client-a", isInitialized: false });
    expect(without({ unavailable_reason: "token_expired" }).link).toBeNull();
  });
});

describe("connectionProblems: one for each platform", () => {
  it("names the newest problem of a platform, and says what stops", () => {
    expect(connectionProblems([
      post({ platform: "linkedin", unavailable_reason: "scope_missing" }),
      post({ platform: "linkedin", unavailable_reason: "token_expired" }),
      post({ platform: "threads", unavailable_reason: "not_connected" }),
      post({ unavailable_reason: "unknown" }),
    ])).toEqual([
      {
        platform: "linkedin",
        text: "PersonPress is not allowed to read the numbers of this LinkedIn Company Page. An admin of the page has to reconnect it. New numbers stop until you reconnect.",
        after: "Already reconnected? New numbers come within about an hour.",
        link: "Reconnect LinkedIn",
      },
    ]);
  });

  it("stays quiet about a platform somebody disconnected: its rows say so", () => {
    expect(connectionProblems([post({ platform: "threads", unavailable_reason: "not_connected" })])).toEqual([]);
  });

  it("leaves out posts that get no new numbers anyway", () => {
    expect(connectionProblems([
      post({ published_at: ago(91 * DAY), unavailable_reason: "token_expired" }),
      post({ post_format: "story", published_at: ago(30 * HOUR), unavailable_reason: "token_expired" }),
      post({ ...noNumbers, post_format: "story", published_at: ago(30 * HOUR), unavailable_reason: "story_ended", last_reason: "token_expired" }),
    ])).toEqual([]);
  });
});
