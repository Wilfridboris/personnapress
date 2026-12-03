import { describe, it, expect } from "vitest";
import { parseOAuthStateCookie } from "@/lib/oauthState";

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
