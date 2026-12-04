import { describe, expect, it } from "vitest";
import {
  articleTitle,
  campaignListTitle,
  campaignPageTitle,
  campaignTitle,
  decodeEntities,
  type CampaignTitleSource,
} from "@/lib/campaignTitle";

const empty: CampaignTitleSource = {
  blog_html: null,
  x_post: null,
  linkedin_post: null,
  facebook_post: null,
  instagram_caption: null,
  threads_post: null,
  origin: null,
  generation_job_status: null,
};

describe("campaignTitle (one source for the Campaign name)", () => {
  it("decodes named, decimal and hex entities", () => {
    expect(decodeEntities("Tom &amp; Jerry&#39;s &quot;plan&quot; &#x2F; &lt;b&gt; &bogus;")).toBe(
      `Tom & Jerry's "plan" / <b> &bogus;`,
    );
  });

  it("reads the article H1 anywhere in the HTML, without its tags", () => {
    expect(articleTitle(`<p>${"x".repeat(4000)}</p><h1 class="t">A <em>late</em>\n title</h1>`)).toBe("A late title");
    expect(articleTitle("<p>No heading</p>")).toBeNull();
    expect(articleTitle("<h1>  </h1>")).toBeNull();
  });

  it("prefers the article, then the clip title, then the first post text", () => {
    const clip = { type: "clip" as const, clip_id: null, recording_id: null, title: "Clip", copy_job_id: null };
    expect(campaignTitle({ ...empty, blog_html: "<h1>Article</h1>", origin: clip, x_post: "X" })).toBe("Article");
    expect(campaignTitle({ ...empty, origin: clip, x_post: "X" })).toBe("Clip");
    expect(campaignTitle({ ...empty, threads_post: "Threads only" })).toBe("Threads only");
    expect(campaignTitle({ ...empty, facebook_post: "Facebook only" })).toBe("Facebook only");
  });

  it("caps a title taken from post text", () => {
    expect(campaignTitle({ ...empty, x_post: "a".repeat(80) })).toBe(`${"a".repeat(60)}…`);
    expect(campaignTitle({ ...empty, x_post: "a".repeat(80) }, { postTextMax: 10 })).toBe(`${"a".repeat(10)}…`);
  });

  it("never returns an empty list title", () => {
    expect(campaignListTitle(empty)).toBe("Untitled Campaign");
    expect(campaignListTitle({ ...empty, x_post: "   " })).toBe("Untitled Campaign");
  });

  it("says Writing on the Campaign page only while writing", () => {
    expect(campaignPageTitle({ ...empty, generation_job_status: "pending" })).toBe("Writing");
    expect(campaignPageTitle({ ...empty, generation_job_status: "failed" })).toBe("Untitled Campaign");
    expect(campaignPageTitle({ ...empty, generation_job_status: "in_progress", threads_post: "T" })).toBe("T");
  });
});
