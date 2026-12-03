import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { RevoiceButton } from "@/components/campaigns/RevoiceButton";

const mockPush = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
}));

function openDialog() {
  render(<RevoiceButton campaignId="c1" campaignTitle="Spring launch" />);
  const trigger = screen.getByRole("button", { name: "Re-voice: Spring launch" });
  trigger.focus();
  fireEvent.click(trigger);
  return trigger;
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("RevoiceButton dialog (Kit 4.4)", () => {
  it("states what re-voicing creates and keeps", () => {
    openDialog();
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "Re-voice this Campaign?" })).toBeInTheDocument();
    expect(within(dialog).getByText("Spring launch")).toBeInTheDocument();
    expect(within(dialog).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "A new Campaign is written with the current brand voice.",
      "The original Campaign does not change.",
      "The new Campaign needs review before it publishes.",
    ]);
    expect(within(dialog).queryByText(/draft/i)).not.toBeInTheDocument();
  });

  it("focuses the confirm button on open and returns focus to the trigger on Esc", () => {
    const trigger = openDialog();
    expect(screen.getByRole("button", { name: "Create re-voiced Campaign" })).toHaveFocus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("shows Creating while busy and ignores Esc until the request ends", async () => {
    let resolve!: (r: Response) => void;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((r) => (resolve = r))));
    openDialog();
    fireEvent.click(screen.getByRole("button", { name: "Create re-voiced Campaign" }));
    expect(await screen.findByRole("button", { name: "Creating" })).toHaveAttribute("aria-busy", "true");

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    resolve(new Response(JSON.stringify({ new_campaign_id: "c2", job_id: "j1" }), { status: 200 }));
    await waitFor(() => expect(mockPush).toHaveBeenCalledWith("/campaigns/c2?job_id=j1"));
  });

  it("falls back to a plain error when the server gives no message", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 500 })));
    openDialog();
    fireEvent.click(screen.getByRole("button", { name: "Create re-voiced Campaign" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not create the re-voiced Campaign. Try again."
    );
  });
});
