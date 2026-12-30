import { describe, it, expect } from "vitest";
import {
  connectionsHref,
  oauthCallbackTargets,
  oauthPagePickerUrl,
  oauthProviderErrorUrl,
  oauthReturnCookieFields,
  oauthStartHref,
  campaignPath,
  connectedToastMessage,
  parseCampaignId,
  parseOAuthReturnTo,
  parseOAuthStateCookie,
} from "@/lib/oauthState";

const ID = "11111111-2222-4333-8444-555555555555";

describe("parseOAuthStateCookie", () => {
  it("returns the cookie when state and clientId are usable", () => {
    expect(parseOAuthStateCookie(JSON.stringify({ state: "s", clientId: ID, returnTo: "onboarding" }))).toEqual({
      state: "s",
      clientId: ID,
      returnTo: "onboarding",
    });
  });

  it.each([
    [undefined],
    [""],
    ["not-json"],
    ["null"],
    ["[]"],
    [JSON.stringify({ clientId: ID })],
    [JSON.stringify({ state: "", clientId: ID })],
    [JSON.stringify({ state: 1, clientId: ID })],
    [JSON.stringify({ state: "s" })],
    [JSON.stringify({ state: "s", clientId: "client-1" })],
    [JSON.stringify({ state: "s", clientId: `${ID}/../x` })],
  ])("treats %j as missing", (raw) => {
    expect(parseOAuthStateCookie(raw)).toBeNull();
  });
});

const CAMPAIGN = "22222222-3333-4444-8555-666666666666";
const APP = "http://localhost:3000";

describe("return keys (s32)", () => {
  it("knows connections and campaign beside onboarding and media", () => {
    expect(parseOAuthReturnTo("connections")).toBe("connections");
    expect(parseOAuthReturnTo("campaign")).toBe("campaign");
    expect(parseOAuthReturnTo("/campaigns/x")).toBeUndefined();
  });

  it("accepts only a UUID campaign id", () => {
    expect(parseCampaignId(CAMPAIGN)).toBe(CAMPAIGN);
    expect(parseCampaignId(`${CAMPAIGN}/../x`)).toBeUndefined();
    expect(parseCampaignId("https://evil.example")).toBeUndefined();
    expect(parseCampaignId(undefined)).toBeUndefined();
  });

  it("keeps cookie fields for known keys only", () => {
    expect(oauthReturnCookieFields("campaign", CAMPAIGN)).toEqual({ returnTo: "campaign", campaignId: CAMPAIGN });
    expect(oauthReturnCookieFields("campaign", "nope")).toEqual({ returnTo: "connections" });
    expect(oauthReturnCookieFields("connections", CAMPAIGN)).toEqual({ returnTo: "connections" });
    expect(oauthReturnCookieFields("https://evil.example", null)).toEqual({});
    expect(oauthReturnCookieFields("media", null, new Set(["connections"]))).toEqual({});
  });

  it("builds start links with the return for the platforms that honour it", () => {
    expect(oauthStartHref("x", "c1", "connections")).toBe("/api/auth/x?client_id=c1&return_to=connections");
    expect(oauthStartHref("wordpress-com", "c1", "campaign", CAMPAIGN)).toBe(
      `/api/auth/wordpress-com?client_id=c1&return_to=campaign&campaign_id=${CAMPAIGN}`,
    );
    expect(oauthStartHref("meta", "c1", "campaign", "bad")).toBe("/api/auth/meta?client_id=c1&return_to=connections");
    expect(oauthStartHref("github", "c1", "connections")).toBe("/api/auth/github?client_id=c1");
  });

  it("builds the Campaign page Connect link", () => {
    expect(connectionsHref("c1", "campaign", CAMPAIGN)).toBe(
      `/clients/c1/connections?return_to=campaign&campaign_id=${CAMPAIGN}`,
    );
    expect(connectionsHref("c1", "campaign", "bad")).toBe("/clients/c1/connections");
  });

  it("sends callbacks to the tab or the Campaign page", () => {
    const tab = oauthCallbackTargets(APP, "c1", "connections", "x");
    expect(tab.successUrl).toBe(`${APP}/clients/c1?tab=connections&success=x`);
    expect(tab.errorUrl("No.")).toBe(`${APP}/clients/c1?tab=connections&error=No.`);
    const campaign = oauthCallbackTargets(APP, "c1", "campaign", "x", CAMPAIGN);
    expect(campaign.successUrl).toBe(`${APP}/campaigns/${CAMPAIGN}?connected=x`);
    expect(campaign.errorUrl("No.")).toBe(
      `${APP}/clients/c1/connections?error=No.&return_to=campaign&campaign_id=${CAMPAIGN}`,
    );
    expect(oauthCallbackTargets(APP, "c1", "campaign", "x", "bad").successUrl).toBe(
      `${APP}/clients/c1?tab=connections&success=x`,
    );
  });

  it("trusts a provider error's return only when the state was echoed", () => {
    const cookie = { clientId: "c1", returnTo: "connections" };
    expect(oauthProviderErrorUrl(APP, cookie, true, "No.")).toBe(`${APP}/clients/c1?tab=connections&error=No.`);
    expect(oauthProviderErrorUrl(APP, cookie, false, "No.")).toBe(`${APP}/clients/c1/connections?error=No.`);
    expect(oauthProviderErrorUrl(APP, { clientId: "c1", returnTo: "media" }, true, "No.")).toBe(
      `${APP}/clients/c1/connections?error=No.&return_to=media`,
    );
    expect(oauthProviderErrorUrl(APP, { clientId: "c1", returnTo: "onboarding" }, true, "No.")).toBe(
      `${APP}/clients/c1/connections?error=No.`,
    );
  });

  it("opens the Meta page picker where the return can carry on", () => {
    expect(oauthPagePickerUrl(APP, "c1", undefined)).toBe(`${APP}/clients/c1/connections?meta_picker=1`);
    expect(oauthPagePickerUrl(APP, "c1", "connections")).toBe(`${APP}/clients/c1?tab=connections&meta_picker=1`);
  });
});

describe("Campaign return confirmation (s32)", () => {
  it("names the provider on the Campaign page, never an unknown value", () => {
    expect(campaignPath(CAMPAIGN, "linkedin")).toBe(`/campaigns/${CAMPAIGN}?connected=linkedin`);
    expect(campaignPath(CAMPAIGN, "<b>")).toBe(`/campaigns/${CAMPAIGN}`);
    expect(campaignPath(CAMPAIGN, "constructor")).toBe(`/campaigns/${CAMPAIGN}`);
    expect(connectedToastMessage("linkedin")).toBe("LinkedIn is connected.");
    expect(connectedToastMessage("meta")).toBe("Facebook and Instagram are connected.");
    expect(connectedToastMessage("youtube")).toBe("YouTube connected.");
    expect(connectedToastMessage("toString")).toBeNull();
    expect(connectedToastMessage(null)).toBeNull();
  });
});
