import { beforeEach, describe, expect, it } from "vitest";
import { postToastKey } from "@/lib/publishReadiness";
import { useUIStore } from "@/lib/stores/useUIStore";

const X = postToastKey("c1", "x");
const LI = postToastKey("c1", "linkedin");
const shown = () => useUIStore.getState().toasts.map((t) => t.message);
const { addToast } = useUIStore.getState();

describe("toasts about one post", () => {
  beforeEach(() => useUIStore.setState({ toasts: [] }));

  it("drops the earlier error once the post is marked as live", () => {
    addToast("Still being published.", "error", { about: [X] });
    addToast("Other trouble.", "error");
    addToast("LinkedIn trouble.", "error", { about: [LI] });
    addToast("The X post is marked as live.", "success", { about: [X] });
    expect(shown()).toEqual(["Other trouble.", "LinkedIn trouble.", "The X post is marked as live."]);
  });

  it("keeps a message about several posts until each is settled", () => {
    addToast("Some posts may already be live.", "error", { about: [X, LI] });
    addToast("This could not be saved.", "error", { about: [X] });
    addToast("X is live.", "success", { about: [X] });
    expect(shown()).toEqual(["Some posts may already be live.", "X is live."]);
    addToast("LinkedIn is live.", "success", { about: [LI] });
    expect(shown()).toEqual(["X is live.", "LinkedIn is live."]);
  });

  it("tells the same platform of two Campaigns apart", () => {
    addToast("Trouble.", "error", { about: [postToastKey("c2", "x")] });
    addToast("X is live.", "success", { about: [X] });
    expect(shown()).toEqual(["Trouble.", "X is live."]);
  });
});

describe("settleToasts", () => {
  const shown = () => useUIStore.getState().toasts.map((t) => t.message);
  beforeEach(() => useUIStore.setState({ toasts: [] }));

  it("takes away what asks for something that is done, also when it names a second post", () => {
    const { addToast, settleToasts } = useUIStore.getState();
    addToast("LinkedIn and X did not go out. Post them now.", "info", { duration: null, about: ["c:linkedin", "c:x"] });
    addToast("Threads did not go out. Post it now.", "info", { duration: null, about: ["c:threads"] });
    addToast("Nothing to save.", "info");
    settleToasts(["c:x"]);
    expect(shown()).toEqual(["Threads did not go out. Post it now.", "Nothing to save."]);
  });

  it("leaves errors and good news about the post", () => {
    const { addToast, settleToasts } = useUIStore.getState();
    addToast("LinkedIn refused the post.", "error", { about: ["c:x", "c:linkedin"] });
    addToast("The X post is marked as live.", "success", { about: ["c:x"] });
    const before = useUIStore.getState().toasts;
    settleToasts(["c:x"]);
    expect(shown()).toHaveLength(2);
    // Nothing went away: nothing renders again.
    expect(useUIStore.getState().toasts).toBe(before);
  });
});
