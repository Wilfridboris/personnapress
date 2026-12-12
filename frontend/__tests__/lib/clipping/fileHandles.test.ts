import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { accountApi } from "@/lib/api";
import {
  canRememberFiles,
  currentOwnerKey,
  resetOwnerKey,
  forgetFileHandle,
  getFileHandle,
  pickFileWithHandle,
  rememberFileHandle,
  reopenFile,
} from "@/lib/clipping/fileHandles";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, accountApi: { ...actual.accountApi, getMe: vi.fn() } };
});

function signIn(email: string) {
  resetOwnerKey();
  vi.mocked(accountApi.getMe).mockResolvedValue({ email, has_password: true });
}

// ── A small in-memory IndexedDB: open, one store, get, put, delete ─────────

type Req = { result: unknown; onsuccess: (() => void) | null; onerror: (() => void) | null };

function fakeIndexedDb() {
  const stores = new Map<string, Map<string, unknown>>();
  const opened: string[] = [];
  const request = (): Req => ({ result: undefined, onsuccess: null, onerror: null });

  function database() {
    return {
      objectStoreNames: { contains: (name: string) => stores.has(name) },
      createObjectStore: (name: string) => stores.set(name, new Map()),
      close: () => {},
      transaction(name: string) {
        const store = stores.get(name)!;
        const tx: { oncomplete: (() => void) | null; onerror: (() => void) | null; onabort: (() => void) | null } = {
          oncomplete: null,
          onerror: null,
          onabort: null,
        };
        const run = (fn: () => unknown) => {
          const r = request();
          setTimeout(() => {
            r.result = fn();
            r.onsuccess?.();
            tx.oncomplete?.();
          });
          return r;
        };
        return Object.assign(tx, {
          objectStore: () => ({
            get: (key: string) => run(() => store.get(key)),
            put: (value: unknown, key: string) => run(() => store.set(key, value)),
            delete: (key: string) => run(() => store.delete(key)),
          }),
        });
      },
    };
  }

  return {
    stores,
    opened,
    open(name: string) {
      opened.push(name);
      const r = request() as Req & { onupgradeneeded: (() => void) | null; onblocked: (() => void) | null };
      r.onupgradeneeded = null;
      r.onblocked = null;
      setTimeout(() => {
        r.result = database();
        if (!stores.has("handles")) r.onupgradeneeded?.();
        r.onsuccess?.();
      });
      return r;
    },
  };
}

function handle(name: string, opts: { query?: PermissionState; request?: PermissionState; gone?: boolean } = {}) {
  return {
    kind: "file",
    name,
    getFile: vi.fn(async () => {
      if (opts.gone) throw new DOMException("missing", "NotFoundError");
      return new File(["x"], name);
    }),
    queryPermission: vi.fn(async () => opts.query ?? "granted"),
    requestPermission: vi.fn(async () => opts.request ?? "granted"),
  } as unknown as FileSystemFileHandle & {
    queryPermission: ReturnType<typeof vi.fn>;
    requestPermission: ReturnType<typeof vi.fn>;
  };
}

let idb: ReturnType<typeof fakeIndexedDb>;

beforeEach(() => {
  idb = fakeIndexedDb();
  vi.stubGlobal("indexedDB", idb);
  signIn("ana@example.com");
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as unknown as { showOpenFilePicker?: unknown }).showOpenFilePicker;
});

describe("file handle store", () => {
  it("remembers only the handle per recording in pp-clipping/handles, and forgets it", async () => {
    const h = handle("talk.mp4");
    await rememberFileHandle("r1", h);
    expect(idb.opened).toContain("pp-clipping");
    expect([...idb.stores.keys()]).toEqual(["handles"]);
    // The key is the user's hashed email plus the recording id, never the email itself.
    const owner = await currentOwnerKey();
    expect(owner).toMatch(/^[0-9a-f]{64}$/);
    expect([...idb.stores.get("handles")!.keys()]).toEqual([`${owner}:r1`]);
    expect(idb.stores.get("handles")!.get(`${owner}:r1`)).toBe(h);
    expect(await getFileHandle("r1")).toBe(h);
    expect(await getFileHandle("r2")).toBeNull();
    await forgetFileHandle("r1");
    expect(await getFileHandle("r1")).toBeNull();
  });

  it("reopens a remembered file after asking for read permission", async () => {
    const h = handle("talk.mp4", { query: "prompt", request: "granted" });
    await rememberFileHandle("r1", h);
    const result = await reopenFile("r1");
    expect(h.queryPermission).toHaveBeenCalledWith({ mode: "read" });
    expect(h.requestPermission).toHaveBeenCalledWith({ mode: "read" });
    expect(result.status).toBe("opened");
    if (result.status === "opened") expect(result.file.name).toBe("talk.mp4");
  });

  it("does not ask again when permission is already granted", async () => {
    const h = handle("talk.mp4");
    await rememberFileHandle("r1", h);
    expect((await reopenFile("r1")).status).toBe("opened");
    expect(h.requestPermission).not.toHaveBeenCalled();
  });

  it("reports denied permission, a missing handle and a file that is gone", async () => {
    await rememberFileHandle("denied", handle("a.mp4", { query: "prompt", request: "denied" }));
    expect(await reopenFile("denied")).toEqual({ status: "denied" });
    expect(await reopenFile("nothing")).toEqual({ status: "none" });
    await rememberFileHandle("gone", handle("b.mp4", { gone: true }));
    expect(await reopenFile("gone")).toEqual({ status: "gone" });
    expect(await getFileHandle("gone")).toBeNull(); // forgotten
  });

  it("reads as nothing remembered without IndexedDB", async () => {
    vi.stubGlobal("indexedDB", undefined);
    await rememberFileHandle("r1", handle("talk.mp4"));
    expect(await getFileHandle("r1")).toBeNull();
    expect(await reopenFile("r1")).toEqual({ status: "none" });
  });

  it("picks with showOpenFilePicker where it exists, and says when it does not", async () => {
    expect(canRememberFiles()).toBe(false);
    expect(await pickFileWithHandle()).toEqual({ status: "unsupported" });

    const h = handle("talk.mp4");
    const picker = vi.fn(async () => [h]);
    (window as unknown as { showOpenFilePicker: unknown }).showOpenFilePicker = picker;
    expect(canRememberFiles()).toBe(true);
    const picked = await pickFileWithHandle();
    expect(picked.status).toBe("picked");
    expect(picker).toHaveBeenCalledWith(expect.objectContaining({ multiple: false }));

    (window as unknown as { showOpenFilePicker: unknown }).showOpenFilePicker = vi.fn(async () => {
      throw new DOMException("closed", "AbortError");
    });
    expect(await pickFileWithHandle()).toEqual({ status: "cancelled" });
  });

  it("never offers another user's remembered file", async () => {
    await rememberFileHandle("r1", handle("ana.mp4"));
    signIn("ben@example.com");
    expect(await getFileHandle("r1")).toBeNull();
    expect(await reopenFile("r1")).toEqual({ status: "none" });
    await forgetFileHandle("r1"); // Ben cannot remove Ana's entry either
    expect(idb.stores.get("handles")!.size).toBe(1);
    signIn("ANA@example.com "); // the same account, written differently
    expect((await getFileHandle("r1"))?.name).toBe("ana.mp4");
  });

  it("remembers nothing when the signed-in user cannot be read", async () => {
    resetOwnerKey();
    vi.mocked(accountApi.getMe).mockRejectedValue(new Error("401"));
    await rememberFileHandle("r1", handle("talk.mp4"));
    expect(idb.stores.get("handles")?.size ?? 0).toBe(0);
    expect(await getFileHandle("r1")).toBeNull();
  });

  it("closes a connection that opens after the open was blocked", async () => {
    const close = vi.fn();
    vi.stubGlobal("indexedDB", {
      open() {
        const r: Record<string, unknown> = {};
        setTimeout(() => {
          (r.onblocked as () => void)();
          r.result = { close };
          (r.onsuccess as () => void)();
        });
        return r;
      },
    });
    expect(await getFileHandle("r1")).toBeNull();
    await new Promise((done) => setTimeout(done));
    expect(close).toHaveBeenCalledTimes(1);
  });
});
