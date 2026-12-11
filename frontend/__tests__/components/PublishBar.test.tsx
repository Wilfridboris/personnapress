import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { PublishBar, type PublishChipData } from "@/components/campaigns/PublishBar";

const chips: PublishChipData[] = [
  { platform: "instagram", label: "Instagram Reel", state: "ready" },
  {
    platform: "linkedin",
    label: "LinkedIn Post",
    state: "not_ready",
    reason: "Not ready: Post text is 12 characters over the LinkedIn limit.",
    goToPost: { label: "Go to LinkedIn post", onClick: vi.fn() },
  },
  { platform: "x", label: "X Post", state: "checking" },
];

describe("PublishBar (s22)", () => {
  it("is one sticky region with a chip per post and its actions", () => {
    render(
      <PublishBar chips={chips} selected={new Set(["instagram", "linkedin"])} actions={<button type="button">Publish now</button>} />,
    );
    const bar = screen.getByRole("region", { name: "Publish" });
    expect(bar).toHaveClass("fixed", "bottom-0");
    expect(screen.getByRole("button", { name: /Instagram Reel/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Publish now" })).toBeInTheDocument();
  });

  it("toggles a ready chip", () => {
    const onToggleChip = vi.fn();
    render(<PublishBar chips={chips} selected={new Set(["instagram"])} onToggleChip={onToggleChip} />);
    fireEvent.click(screen.getByRole("button", { name: /Instagram Reel/ }));
    expect(onToggleChip).toHaveBeenCalledWith("instagram");
  });

  it("lets a not-ready chip be unticked and opens its reason", () => {
    const onToggleChip = vi.fn();
    render(<PublishBar chips={chips} selected={new Set(["linkedin"])} onToggleChip={onToggleChip} />);
    const chip = screen.getByRole("button", { name: /LinkedIn Post, not ready/ });
    fireEvent.click(chip);
    expect(onToggleChip).toHaveBeenCalledWith("linkedin");
    fireEvent.click(screen.getByRole("button", { name: "Why LinkedIn Post is not ready" }));
    expect(screen.getByText(/12 characters over the LinkedIn limit/)).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Go to LinkedIn post" }));
    expect(chips[1].goToPost!.onClick).toHaveBeenCalled();
  });

  it("never toggles a chip that cannot be chosen", () => {
    const onToggleChip = vi.fn();
    render(<PublishBar chips={chips} selected={new Set(["x"])} onToggleChip={onToggleChip} />);
    const chip = screen.getByRole("button", { name: /X Post/ });
    expect(chip).toHaveAttribute("aria-disabled", "true");
    expect(chip).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(chip);
    expect(onToggleChip).not.toHaveBeenCalled();
  });

  it("follows a Publish now (s23): Publishing, then Published with View live, Failed with its reason", () => {
    const run: PublishChipData[] = [
      { platform: "instagram", label: "Instagram Reel", state: "publishing", stateText: "Uploading 40%" },
      {
        platform: "x",
        label: "X Post",
        state: "published",
        extra: <a href="https://x.com/p/1">View live</a>,
      },
      { platform: "linkedin", label: "LinkedIn Post", state: "failed", reason: "LinkedIn refused the post." },
    ];
    const onToggleChip = vi.fn();
    render(<PublishBar chips={run} chipsLabel="Publish results" chipsLive onToggleChip={onToggleChip} />);
    const list = screen.getByRole("list", { name: "Publish results" });
    expect(list).toHaveAttribute("aria-live", "polite");
    expect(screen.getByRole("button", { name: "Instagram Reel, uploading 40%" })).toHaveAttribute("aria-disabled", "true");
    const published = screen.getByRole("button", { name: "X Post, published" });
    fireEvent.click(published);
    expect(onToggleChip).not.toHaveBeenCalled();
    expect(screen.getByRole("link", { name: "View live" })).toHaveAttribute("href", "https://x.com/p/1");
    fireEvent.click(screen.getByRole("button", { name: "Why LinkedIn Post failed" }));
    expect(screen.getByText("LinkedIn refused the post.")).toBeVisible();
  });
});
