import { describe, it, expect } from "vitest";
import { deleteClientConsequences, deletedClientToast } from "@/components/clients/deleteClient";
import { endsAccessBesideOtherClient } from "@/lib/connectionCard";

describe("deleteClientConsequences", () => {
  it("uses singular forms for one of each", () => {
    expect(deleteClientConsequences({ campaigns: 1, hasBrandVoice: true, samples: 1, connections: 1 })).toEqual([
      "1 Campaign and its posts",
      "The brand voice and its 1 sample",
      "1 connection and its token",
      "Uploaded files and images",
    ]);
  });

  it("leaves out what is not there", () => {
    expect(deleteClientConsequences({ campaigns: 0, hasBrandVoice: false, samples: 0, connections: 0 })).toEqual([
      "Uploaded files and images",
    ]);
  });

  it("names samples kept without a brand voice, and a brand voice without samples", () => {
    expect(deleteClientConsequences({ campaigns: 0, hasBrandVoice: false, samples: 2, connections: 0 })[0]).toBe(
      "2 writing samples",
    );
    expect(deleteClientConsequences({ campaigns: 0, hasBrandVoice: true, samples: 0, connections: 0 })[0]).toBe(
      "The brand voice",
    );
  });
});

describe("the YouTube of another Client", () => {
  const LINE = "If another client uses the same Google account, its YouTube connection may need reconnecting.";
  const youtube = { platform: "youtube", connected: true, youtube_on_other_client: true, channel_shared: false } as const;

  it("is named last, only when it may need reconnecting", () => {
    const counts = { campaigns: 0, hasBrandVoice: false, samples: 0, connections: 1 };
    expect(deleteClientConsequences({ ...counts, otherYouTubeMayReconnect: true }).at(-1)).toBe(LINE);
    expect(deleteClientConsequences(counts)).not.toContain(LINE);
  });

  it("may need it when the access ends and another Client has YouTube", () => {
    expect(endsAccessBesideOtherClient(youtube)).toBe(true);
    expect(endsAccessBesideOtherClient({ ...youtube, channel_shared: true })).toBe(false);
    expect(endsAccessBesideOtherClient({ ...youtube, youtube_on_other_client: false })).toBe(false);
    expect(endsAccessBesideOtherClient({ ...youtube, connected: false })).toBe(false);
  });
});

describe("deletedClientToast", () => {
  it("names the next active Client, or asks for one", () => {
    expect(deletedClientToast("Acme", true, "Beta Co")).toBe("Deleted Acme. Beta Co is now your active Client.");
    expect(deletedClientToast("Acme", true, null)).toBe("Deleted Acme. Add a Client to keep going.");
    expect(deletedClientToast("Acme", false, "Beta Co")).toBe("Deleted Acme.");
  });
});
