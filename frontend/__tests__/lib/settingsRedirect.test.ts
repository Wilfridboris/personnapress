// @vitest-environment node
import { describe, expect, it } from "vitest";

import nextConfig from "../../next.config";

describe("retired Settings page", () => {
  it("sends /settings permanently to /account", async () => {
    const redirects = await nextConfig.redirects!();
    expect(redirects).toContainEqual({ source: "/settings", destination: "/account", permanent: true });
  });
});
