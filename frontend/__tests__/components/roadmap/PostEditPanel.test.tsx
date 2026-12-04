import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import type { RoadmapCampaignSummary } from "@/lib/types";

vi.mock("@/lib/stores/useClientStore", () => ({
  useClientStore: () => ({ activeClientId: "client-1" }),
}));
vi.mock("@/lib/api", () => ({
  campaignsApi: { patch: vi.fn() },
  roadmapsApi: { uploadCampaignImage: vi.fn() },
  APIError: class APIError extends Error {
    status: number;
    constructor(message: string, _code: string, status = 0) {
      super(message);
      this.status = status;
    }
  },
}));

import { PostEditPanel } from "@/components/roadmap/PostEditPanel";
import { campaignsApi, roadmapsApi, APIError } from "@/lib/api";

const patch = vi.mocked(campaignsApi.patch);
const upload = vi.mocked(roadmapsApi.uploadCampaignImage);

function blogCampaign(): RoadmapCampaignSummary {
  return {
    id: "b1",
    campaign_type: "blog_full",
    platform_hint: "blog_full",
    x_post: null,
    linkedin_post: null,
    facebook_post: null,
    instagram_caption: null,
    blog_title: "Old title",
    image_url: null,
    status: "pending_approval",
    scheduled_for: null,
  };
}

function renderPanel(onUpdate = vi.fn(), onClose = vi.fn()) {
  render(
    <PostEditPanel
      campaign={blogCampaign()}
      charLimit={0}
      postText="Old title"
      platformLabel="Blog"
      onClose={onClose}
      onUpdate={onUpdate}
    />
  );
  return { onUpdate, onClose };
}

describe("PostEditPanel blog title", () => {
  beforeEach(() => {
    patch.mockReset();
  });

  it("saves the title through PATCH blog_title and updates the card", async () => {
    patch.mockResolvedValue({} as never);
    const { onUpdate, onClose } = renderPanel();
    const input = screen.getByLabelText("Title");
    expect(input).toHaveValue("Old title");
    fireEvent.change(input, { target: { value: "  New title  " } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(patch).toHaveBeenCalledWith("b1", { blog_title: "New title" });
    expect(onUpdate).toHaveBeenCalledWith({ blog_title: "New title" });
  });

  it("asks for a title instead of saving an empty one", async () => {
    const { onUpdate, onClose } = renderPanel();
    const input = screen.getByLabelText("Title");
    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(screen.getByText("Enter a title.")).toBeInTheDocument();
    // The error belongs to the title: read with it, not announced on its own.
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("Enter a title.");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await waitFor(() => expect(input).toHaveFocus());
    expect(patch).not.toHaveBeenCalled();
    expect(onUpdate).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("puts a 422 title refusal under the Title field and focuses it", async () => {
    patch.mockRejectedValue(new APIError("Titles cannot be longer than 300 characters.", "VALIDATION_ERROR", 422));
    const { onClose } = renderPanel();
    const input = screen.getByLabelText("Title");
    fireEvent.change(input, { target: { value: "New title" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(input).toHaveAttribute("aria-invalid", "true"));
    expect(input).toHaveAccessibleDescription("Titles cannot be longer than 300 characters.");
    await waitFor(() => expect(input).toHaveFocus());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("clears the title error once the title is edited", () => {
    renderPanel();
    const input = screen.getByLabelText("Title");
    fireEvent.change(input, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(input).toHaveAttribute("aria-invalid", "true");
    fireEvent.change(input, { target: { value: "A" } });
    expect(input).not.toHaveAttribute("aria-invalid");
    expect(screen.queryByText("Enter a title.")).not.toBeInTheDocument();
  });

  it("keeps the panel open on a failed save", async () => {
    patch.mockRejectedValue(new Error("network"));
    const { onUpdate, onClose } = renderPanel();
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "New title" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not save this title. Try again.");
    expect(screen.getByLabelText("Title")).not.toHaveAttribute("aria-invalid");
    expect(onUpdate).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });
});

function linkedinCampaign(): RoadmapCampaignSummary {
  return { ...blogCampaign(), id: "l1", campaign_type: "linkedin", platform_hint: "linkedin", blog_title: null };
}

function renderLinkedIn(postText: string, charLimit = 3000) {
  const onUpdate = vi.fn();
  const onClose = vi.fn();
  render(
    <PostEditPanel
      campaign={linkedinCampaign()}
      charLimit={charLimit}
      postText={postText}
      platformLabel="LinkedIn"
      onClose={onClose}
      onUpdate={onUpdate}
    />
  );
  return { onUpdate, onClose };
}

describe("PostEditPanel post text", () => {
  beforeEach(() => {
    patch.mockReset();
    upload.mockReset();
  });

  it("labels the text visibly and links the counter", () => {
    renderLinkedIn("Hello");
    const textarea = screen.getByLabelText("LinkedIn post");
    expect(textarea.tagName).toBe("TEXTAREA");
    expect(textarea).toHaveAccessibleDescription("5 / 3,000");
  });

  it("turns the counter danger at 95% and says how far over the limit", () => {
    renderLinkedIn("x".repeat(2212), 2200);
    const counter = screen.getByText("12 characters over");
    expect(counter.className).toContain("text-danger");
  });

  it("puts a 422 under the post text and focuses it", async () => {
    patch.mockRejectedValue(new APIError("Post text is too long for LinkedIn.", "VALIDATION_ERROR", 422));
    renderLinkedIn("Hello");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    const textarea = screen.getByLabelText("LinkedIn post");
    await waitFor(() => expect(textarea).toHaveAttribute("aria-invalid", "true"));
    expect(textarea).toHaveAccessibleDescription(/Post text is too long for LinkedIn\./);
    await waitFor(() => expect(textarea).toHaveFocus());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("clears the post text error once the text is edited", async () => {
    patch.mockRejectedValue(new APIError("Post text is too long for LinkedIn.", "VALIDATION_ERROR", 422));
    renderLinkedIn("Hello");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    const textarea = screen.getByLabelText("LinkedIn post");
    await waitFor(() => expect(textarea).toHaveAttribute("aria-invalid", "true"));
    fireEvent.change(textarea, { target: { value: "Hello again" } });
    expect(textarea).not.toHaveAttribute("aria-invalid");
    expect(screen.queryByText("Post text is too long for LinkedIn.")).not.toBeInTheDocument();
  });

  it("shows friendly copy, not the raw message, when the save fails without an API error", async () => {
    patch.mockRejectedValue(new Error("network"));
    const { onClose } = renderLinkedIn("Hello");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We could not save this post. Try again.");
    expect(alert).not.toHaveTextContent("network");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("shows the server message when the API refuses the save", async () => {
    patch.mockRejectedValue(new APIError("Your trial has ended.", "TRIAL_EXPIRED", 403));
    renderLinkedIn("Hello");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your trial has ended.");
  });

  it("ties a failed upload to the upload button and moves focus to it", async () => {
    upload.mockRejectedValue(new Error("network"));
    const createObjectURL = vi.fn(() => "blob:preview");
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    renderLinkedIn("Hello");
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File(["x"], "photo.png", { type: "image/png" });
    fireEvent.change(fileInput, { target: { files: [file] } });
    const button = await screen.findByRole("button", { name: "Upload your own image" });
    await waitFor(() => expect(button).toHaveAccessibleDescription("The image did not upload. Try again."));
    expect(button).not.toHaveAttribute("aria-invalid");
    await waitFor(() => expect(button).toHaveFocus());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("ties an oversized image error to the upload button", async () => {
    renderLinkedIn("Hello");
    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const big = new File(["x"], "big.png", { type: "image/png" });
    Object.defineProperty(big, "size", { value: 6 * 1024 * 1024 });
    fireEvent.change(fileInput, { target: { files: [big] } });
    const button = screen.getByRole("button", { name: "Upload your own image" });
    expect(button).toHaveAccessibleDescription("Choose an image under 5 MB.");
    expect(button).not.toHaveAttribute("aria-invalid");
    await waitFor(() => expect(button).toHaveFocus());
  });
});
