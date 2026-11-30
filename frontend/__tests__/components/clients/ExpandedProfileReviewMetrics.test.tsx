import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@/lib/api", () => ({ clientsApi: {} }));

import { ExpandedProfileReview } from "@/components/clients/ExpandedProfileReview";
import type { ExpandedBrandVoiceProfile } from "@/lib/types";

function renderWith(fields: Record<string, unknown>) {
  const bvp = {
    tone: ["warm"],
    cadence: "short and direct",
    banned_jargon: [],
    ...fields,
  } as unknown as ExpandedBrandVoiceProfile;
  return render(<ExpandedProfileReview bvp={bvp} clientId="c1" />);
}

describe("ExpandedProfileReview computed micro-style metrics (Story 26.2)", () => {
  it("shows enum and boolean metrics in plain language, not raw tokens", () => {
    renderWith({
      casing_style: "lowercase_leaning",
      comma_density: "heavy",
      ellipsis_usage: false,
      sentence_length_stdev: 7,
    });
    expect(screen.getByText("Lowercase leaning")).toBeInTheDocument();
    expect(screen.getByText("Heavy")).toBeInTheDocument();
    expect(screen.getByText("No")).toBeInTheDocument();
    expect(screen.getByText("7")).toBeInTheDocument();
    expect(screen.queryByText("lowercase_leaning")).not.toBeInTheDocument();
    expect(screen.queryByText("false")).not.toBeInTheDocument();
  });

  it("renders no metric rows for a legacy profile without computed fields", () => {
    renderWith({});
    expect(screen.queryByText("Writing Metrics")).not.toBeInTheDocument();
    expect(screen.queryByText("Casing")).not.toBeInTheDocument();
  });
});
