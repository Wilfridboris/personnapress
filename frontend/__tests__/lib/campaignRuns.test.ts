import { describe, expect, it } from "vitest";
import { apiErrorFromBody } from "@/lib/api";
import { formatScheduledDetail } from "@/lib/status";
import type { Campaign } from "@/lib/types";
import {
  changedText,
  changedTimes,
  goingOutText,
  isSameMinute,
  knownTimes,
  listNames,
  losesTimeText,
  postWaits,
  progressText,
  publishedText,
  refusalsByPost,
  runsAreKnown,
  scheduleRuns,
  staysPublishedText,
  timeGroups,
  timesChanged,
  waitingTime,
} from "@/lib/campaignRuns";

const NOW = new Date(2026, 5, 17, 12, 0).getTime();
/** 9:00 local on that day of June, as the server writes it: UTC without a zone. */
const at = (day: number, minute = 0, second = 0) =>
  new Date(2026, 5, day, 9, minute, second).toISOString().replace("Z", "");

describe("scheduleRuns", () => {
  const campaign = { scheduled_at: at(18), scheduled_platforms: ["x"] };

  it("reads the server's list, and only the next time of a server without one", () => {
    const runs = [{ scheduled_at: at(18), platforms: ["x"] }];
    expect(scheduleRuns({ ...campaign, schedule_runs: runs })).toBe(runs);
    expect(scheduleRuns(campaign)).toEqual(runs);
    expect(scheduleRuns({ scheduled_at: at(18), scheduled_platforms: null })).toEqual([
      { scheduled_at: at(18), platforms: null },
    ]);
    expect(scheduleRuns({ scheduled_at: null, scheduled_platforms: null, schedule_runs: [] })).toEqual([]);
  });

  it("knows the time of each post; an empty list is every connected platform, null is unknown", () => {
    const runs = [
      { scheduled_at: at(18), platforms: ["x"] },
      { scheduled_at: at(19), platforms: ["linkedin", "threads"] },
    ];
    expect(waitingTime(runs, "threads")).toBe(at(19));
    expect(waitingTime(runs, "instagram")).toBeNull();
    expect(waitingTime([{ scheduled_at: at(18), platforms: [] }], "instagram")).toBe(at(18));
    expect(waitingTime([{ scheduled_at: at(18), platforms: null }], "instagram")).toBeNull();
    expect(runsAreKnown(runs)).toBe(true);
    expect(runsAreKnown([{ scheduled_at: at(18), platforms: null }])).toBe(false);
  });
});

describe("postWaits", () => {
  it("is unknown when nobody knows which posts wait", () => {
    expect(postWaits([], "x")).toBe(false);
    expect(postWaits([{ scheduled_at: at(18), platforms: ["x"] }], "x")).toBe(true);
    expect(postWaits([{ scheduled_at: at(18), platforms: null }], "x")).toBeUndefined();
    expect(postWaits(undefined, "x")).toBeUndefined();
  });
});

describe("timesChanged", () => {
  const with_ = (over: Partial<Campaign>) => ({ scheduled_at: null, ...over }) as Campaign;
  const known = knownTimes(
    with_({
      schedule_runs: [
        { scheduled_at: at(18), platforms: ["x"] },
        { scheduled_at: at(19), platforms: ["linkedin"] },
      ],
      article_scheduled_at: at(20),
    }),
  );
  const later = { schedule_runs: [{ scheduled_at: at(19), platforms: ["linkedin"] }], article_scheduled_at: at(20) };

  it("leaves out a post that went out, failed or is being sent", () => {
    for (const field of ["published_platforms", "failed_platforms", "publishing_platforms", "unknown_result_platforms"]) {
      expect(timesChanged(known, with_({ ...later, [field]: ["x"] })), field).toBe(false);
    }
    expect(
      timesChanged(known, with_({ ...later, publish_job: { id: "j", status: "in_progress" } as Campaign["publish_job"] })),
    ).toBe(false);
  });

  it("sees a time that was moved, taken away or added", () => {
    expect(timesChanged(known, with_(later))).toBe(true);
    const x = { scheduled_at: at(18, 0, 30), platforms: ["x"] };
    expect(timesChanged(known, with_({ ...later, schedule_runs: [x, ...later.schedule_runs] }))).toBe(false);
    expect(timesChanged(known, with_({ ...later, schedule_runs: [{ ...x, scheduled_at: at(21) }, ...later.schedule_runs] }))).toBe(true);
    expect(
      timesChanged(known, with_({ ...later, schedule_runs: [x, ...later.schedule_runs, { scheduled_at: at(21), platforms: ["threads"] }] })),
    ).toBe(true);
    expect(timesChanged(known, with_({ ...later, schedule_runs: [x, ...later.schedule_runs], article_scheduled_at: null }))).toBe(true);
  });

  it("does not excuse a post that had failed, or had no answer, when the times were read", () => {
    for (const field of ["failed_platforms", "unknown_result_platforms"]) {
      const before = knownTimes(with_({ ...later, schedule_runs: [{ scheduled_at: at(18), platforms: ["x"] }, ...later.schedule_runs], [field]: ["x"] }));
      expect(timesChanged(before, with_({ ...later, [field]: ["x"] })), field).toBe(true);
    }
  });

  it("names what differs, and nothing else", () => {
    const name = (p: string) => ({ x: "X Post", linkedin: "LinkedIn Post", threads: "Threads Post" })[p] ?? p;
    const said = (over: Partial<Campaign>, from = known) => {
      const now = with_(over);
      return changedText(changedTimes(from, now), now, name);
    };
    const x = { scheduled_at: at(18), platforms: ["x"] };
    const moved = { scheduled_at: at(21), platforms: ["linkedin"] };
    expect(said({ schedule_runs: [x, moved], article_scheduled_at: at(20) })).toBe(
      `LinkedIn Post is now set for ${formatScheduledDetail(at(21))}.`,
    );
    expect(said({ schedule_runs: [x, { scheduled_at: at(21), platforms: ["linkedin", "threads"] }] })).toBe(
      `LinkedIn Post and Threads Post are now set for ${formatScheduledDetail(at(21))}. The Blog has no time any more.`,
    );
    // From names to every connected platform, and back.
    const all = { schedule_runs: [{ scheduled_at: at(21), platforms: [] }], article_scheduled_at: at(20) };
    expect(said(all)).toBe(`All connected platforms are now set for ${formatScheduledDetail(at(21))}.`);
    expect(said({ schedule_runs: [{ scheduled_at: at(21), platforms: ["x"] }], article_scheduled_at: at(20) }, knownTimes(with_(all)))).toBe(
      `Now only X Post is set, for ${formatScheduledDetail(at(21))}.`,
    );
  });
});

describe("timeGroups", () => {
  it("puts the Blog at the posts of the same minute, else at its own place in the order", () => {
    const runs = [
      { scheduled_at: at(18), platforms: ["x"] },
      { scheduled_at: at(20), platforms: ["threads"] },
    ];
    expect(isSameMinute(at(18), at(18, 0, 40))).toBe(true);
    expect(isSameMinute(at(18), at(18, 1))).toBe(false);
    expect(isSameMinute(null, null)).toBe(false);
    expect(timeGroups(runs, at(18, 0, 40))).toEqual([
      { at: at(18), platforms: ["x"], scope: "named", blog: true },
      { at: at(20), platforms: ["threads"], scope: "named", blog: false },
    ]);
    expect(timeGroups(runs, at(19)).map((g) => [g.at, g.blog])).toEqual([
      [at(18), false],
      [at(19), true],
      [at(20), false],
    ]);
    expect(timeGroups([{ scheduled_at: at(18), platforms: [] }], null)[0].scope).toBe("all");
    expect(timeGroups([{ scheduled_at: at(18), platforms: null }], null)[0].scope).toBe("unknown");
    expect(timeGroups([], null)).toEqual([]);
  });
});

describe("the sentences", () => {
  const none = { published: [], failed: [], blogIsLive: false, groups: [] };
  const instagram = timeGroups([{ scheduled_at: at(18), platforms: ["instagram"] }], null);

  it("names one, two and three", () => {
    expect(listNames(["X"])).toBe("X");
    expect(listNames(["X", "LinkedIn"])).toBe("X and LinkedIn");
    expect(listNames(["X", "LinkedIn", "Threads"])).toBe("X, LinkedIn and Threads");
    expect(publishedText(["x"])).toBe("The X post is published.");
    expect(publishedText(["x", "linkedin"], true)).toBe("The X and LinkedIn posts and the Blog are published.");
    expect(publishedText(["wordpress"])).toBe("WordPress is published.");
    expect(publishedText([])).toBeNull();
  });

  it("says what is out, what failed, and what goes out next and when", () => {
    expect(progressText({ ...none, published: ["x"], groups: instagram }, NOW)).toBe(
      "The X post is published. The Instagram post goes out next, Thu 18 Jun 2026, 9:00 AM.",
    );
    expect(progressText({ ...none, published: ["x"], failed: ["linkedin"], groups: instagram }, NOW)).toBe(
      "The X post is published. The LinkedIn post failed. The Instagram post goes out next, Thu 18 Jun 2026, 9:00 AM.",
    );
    expect(progressText({ ...none, blogIsLive: true, groups: instagram }, NOW)).toMatch(/^The Blog is published\. The Instagram/);
    const together = timeGroups([{ scheduled_at: at(18), platforms: ["instagram", "threads"] }], at(18));
    expect(progressText({ ...none, published: ["x"], groups: together }, NOW)).toContain(
      "The Instagram and Threads posts and the Blog go out next, ",
    );
  });

  it("never promises a time that has passed", () => {
    const late = timeGroups([{ scheduled_at: at(16), platforms: ["instagram"] }], null);
    expect(progressText({ ...none, published: ["x"], groups: late }, NOW)).toBe(
      "The X post is published. The Instagram post was due Tue 16 Jun 2026, 9:00 AM and has not gone out yet.",
    );
  });

  it("is silent while nothing is out and nothing failed, and when nothing waits", () => {
    expect(progressText({ ...none, groups: instagram }, NOW)).toBeNull();
    expect(progressText({ ...none, published: ["x"] }, NOW)).toBeNull();
  });

  it("says what loses its time", () => {
    expect(losesTimeText([])).toBeNull();
    expect(staysPublishedText(["linkedin", "x"])).toBe("The LinkedIn and X posts stay published.");
    expect(staysPublishedText(["x"], true)).toBe("The X post and the Blog stay published.");
    expect(staysPublishedText([])).toBeNull();
    expect(goingOutText(["LinkedIn Post"])).toBe("LinkedIn Post is going out now, so its time stays.");
    expect(goingOutText(["X Post", "Threads Post"])).toBe("X Post and Threads Post are going out now, so their times stay.");
    expect(losesTimeText(["X Post"])).toBe("X Post loses its time and will not go out.");
    expect(losesTimeText(["Instagram Reel", "Threads Post", "Blog"])).toBe(
      "Instagram Reel, Threads Post and Blog lose their times and will not go out.",
    );
  });
});

describe("refusalsByPost", () => {
  const refuse = (error: object, status = 409) => refusalsByPost(apiErrorFromBody({ detail: { error } }, status));

  it("gives each post its own sentence, or the whole message when it cannot be split", () => {
    const platforms = ["x", "linkedin"];
    expect(
      refuse({ code: "ALREADY_POSTED", message: "The X post is out. The LinkedIn post is out.", detail: { platforms } }),
    ).toEqual({ x: "The X post is out.", linkedin: "The LinkedIn post is out." });
    const message = "These posts are out already.";
    expect(refuse({ code: "ALREADY_POSTED", message, detail: { platforms } })).toEqual({ x: message, linkedin: message });
  });

  it("reads what is wrong with each post from a format refusal", () => {
    const violations = [{ platform: "x", post_format: "feed", messages: ["Too long.", "No media."] }];
    expect(refuse({ code: "FORMAT_VALIDATION_FAILED", message: "Not valid.", violations }, 422)).toEqual({
      x: "Too long. No media.",
    });
  });

  it("is empty when the refusal names no post", () => {
    expect(refuse({ code: "SCHEDULED_TIME_IN_PAST", message: "Choose a time ahead." }, 400)).toEqual({});
    expect(refuse({ code: "X", message: "m", detail: { platforms: "x" } }, 400)).toEqual({});
  });
});
