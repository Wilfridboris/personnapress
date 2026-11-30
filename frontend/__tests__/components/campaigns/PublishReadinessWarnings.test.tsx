import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { PublishReadiness } from "@/components/campaigns/PublishReadiness";
import type { CampaignPostFormatState } from "@/lib/types";

function state(overrides: Partial<CampaignPostFormatState> = {}): CampaignPostFormatState {
  return {
    platform: "instagram",
    post_format: "carousel",
    available_formats: ["feed", "carousel", "story"],
    locked: false,
    content: { caption: "c" },
    status: "pending",
    job_id: null,
    validation: { valid: true, messages: [] },
    media_refs: [],
    media_limits: null,
    publish_ready: true,
    publishable_formats: ["feed", "carousel", "story"],
    document: null,
    ...overrides,
  } as CampaignPostFormatState;
}

describe("PublishReadiness — non-blocking warnings (FN-8)", () => {
  it("shows a JPEG warning next to the ready verdict without changing it", () => {
    const { container } = render(
      <PublishReadiness
        formatState={state({
          validation: {
            valid: true,
            messages: [],
            warnings: ["Instagram asks for JPEG images. Image 2 is a PNG and may be refused."],
          },
        })}
        platformLabel="Instagram"
        formatTitle="Instagram Carousel"
      />,
    );
    expect(container.querySelector('[data-readiness="ready"]')).not.toBeNull();
    const list = screen.getByRole("list", { name: "Notes before publishing on Instagram" });
    expect(list).toHaveTextContent("Instagram asks for JPEG images. Image 2 is a PNG and may be refused.");
    expect(list.textContent).not.toMatch(/—|--/);
  });

  it("renders no notes list when there are no warnings or the field is absent", () => {
    render(<PublishReadiness formatState={state()} platformLabel="Instagram" formatTitle="Instagram Story" />);
    expect(screen.queryByRole("list", { name: /Notes before publishing/ })).toBeNull();
  });
});
