import { describe, it, expect } from "vitest";
import { accountLink, connectedSite } from "@/lib/accountLink";
import type { PlatformConnectionStatus } from "@/lib/types";

const on = (platform: string, account_identifier?: string, extra: object = {}) =>
  [{ platform, connected: true, account_identifier, ...extra }] as PlatformConnectionStatus[];

describe("accountLink", () => {
  it.each([
    ["x", "acme", "https://x.com/acme", "Open @acme on X"],
    ["x", "@acme", "https://x.com/acme", "Open @acme on X"],
    ["instagram", "acme.studio", "https://www.instagram.com/acme.studio/", "Open @acme.studio on Instagram"],
    ["threads", "acme.studio", "https://www.threads.com/@acme.studio", "Open @acme.studio on Threads"],
    ["wordpress", "https://acme.example", "https://acme.example", "Open your WordPress site"],
    ["github_pages", "acme/site", "https://github.com/acme/site", "Open acme/site on GitHub"],
  ])("opens the %s account %s", (platform, id, href, label) => {
    expect(accountLink(platform, on(platform, id))).toEqual({ href, label });
  });

  it("finds a WordPress.com site by how it was connected", () => {
    const items = on("wordpress", "https://acme.wordpress.com", { connected_via: "wordpress-com" });
    expect(accountLink("wordpress-com", items)?.href).toBe("https://acme.wordpress.com");
  });

  it("does not send a person to the other WordPress to look for the post", () => {
    const own = on("wordpress", "https://acme.example");
    const com = on("wordpress", "https://acme.wordpress.com", { connected_via: "wordpress-com" });
    expect(accountLink("wordpress-com", own)).toBeNull();
    expect(accountLink("wordpress", com)).toBeNull();
    // Both are one destination for a new post.
    expect(connectedSite("wordpress-com", own)?.name).toBe("wordpress");
    expect(connectedSite("wordpress", com)?.name).toBe("wordpress-com");
    expect(connectedSite("wordpress", on("webflow"))).toBeNull();
    expect(connectedSite("wordpress", [{ platform: "wordpress", connected: false }])).toBeNull();
  });

  it.each([
    ["linkedin", "Acme Studio"],
    ["facebook_page", "Acme"],
    ["webflow", "65f0c0"],
    ["x", "Acme Studio"],
    ["wordpress", "javascript:alert(1)"],
    ["github_pages", "acme"],
    ["instagram", undefined],
  ])("invents no link for %s with %s", (platform, id) => {
    expect(accountLink(platform, on(platform, id))).toBeNull();
  });

  it("has none for an account that is not connected", () => {
    expect(accountLink("x", [{ platform: "x", connected: false, account_identifier: "acme" }])).toBeNull();
    expect(accountLink("x", undefined)).toBeNull();
  });
});
