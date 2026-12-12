import { describe, it, expect } from "vitest";
import { deleteClientConsequences, deletedClientToast } from "@/components/clients/deleteClient";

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

describe("deletedClientToast", () => {
  it("names the next active Client, or asks for one", () => {
    expect(deletedClientToast("Acme", true, "Beta Co")).toBe("Deleted Acme. Beta Co is now your active Client.");
    expect(deletedClientToast("Acme", true, null)).toBe("Deleted Acme. Add a Client to keep going.");
    expect(deletedClientToast("Acme", false, "Beta Co")).toBe("Deleted Acme.");
  });
});
