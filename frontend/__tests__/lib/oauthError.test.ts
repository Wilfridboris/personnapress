import { describe, expect, it } from "vitest";
import { CONNECTION_NOT_FINISHED, connectionNotFinishedUrl, plainProviderError } from "@/lib/oauthError";

describe("plainProviderError", () => {
  it("decodes the entities providers send", () => {
    expect(plainProviderError("Scope &quot;r_member_postAnalytics&quot; is not authorized for your application"))
      .toBe('Scope "r_member_postAnalytics" is not authorized for your application');
    expect(plainProviderError("a &amp; b &#39;c&#39; &#x22;d&#x22; &lt;e&gt;")).toBe(`a & b 'c' "d" <e>`);
  });

  it("leaves unknown or invalid entities as they are", () => {
    expect(plainProviderError("&bogus; &#0; &#xFFFFFFF;")).toBe("&bogus; &#0; &#xFFFFFFF;");
  });

  it("never returns an em dash or a double hyphen, and drops a trailing period", () => {
    expect(plainProviderError("denied \u2014 try later -- or not.")).toBe("denied, try later, or not");
  });

  it("is empty for nothing", () => {
    expect(plainProviderError(null)).toBe("");
    expect(plainProviderError(undefined)).toBe("");
  });
});

describe("connectionNotFinishedUrl", () => {
  it("is /clients with the one fixed code and nothing else", () => {
    expect(CONNECTION_NOT_FINISHED).toBe("connection_not_finished");
    expect(connectionNotFinishedUrl("https://app.example.com")).toBe(
      "https://app.example.com/clients?error=connection_not_finished",
    );
  });
});
