import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { UnknownResultAlert, UnknownResultLine } from "@/components/campaigns/UnknownResult";
import { publishingApi } from "@/lib/api";

vi.mock("@/lib/api", () => ({ publishingApi: { listConnections: vi.fn() } }));

const HIDDEN = "A private or unlisted Short, or one that YouTube is still processing, shows only in YouTube Studio.";
const answers = { confirming: false, onConfirm: vi.fn(), onPostAgain: vi.fn() };
const OFFERED = { offered: true, note: "Posting again can create a second post." };
const LOCKED = { offered: false, note: "No retries are left, so it cannot be posted again from here." };

const hrefs = (el: HTMLElement) => within(el).queryAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")]);
const NEW_TAB = " (opens in a new tab)";
const STUDIO = [`Open YouTube Studio${NEW_TAB}`, "https://studio.youtube.com"];
const CHANNEL = { href: "https://www.youtube.com/channel/UC123", label: "Open Acme Studio on YouTube" };

function alert(over: Partial<React.ComponentProps<typeof UnknownResultAlert>>) {
  const { container } = render(
    <UnknownResultAlert platform="youtube" platformName="YouTube" account={CHANNEL} again={OFFERED} retrying={false} {...answers} {...over} />,
  );
  return container;
}

describe("Is this post live? in a card", () => {
  it.each([
    ["with Post again anyway", OFFERED, true],
    ["without Post again anyway", LOCKED, false],
  ])("sends people to YouTube Studio too, %s", (_, again, offered) => {
    const el = alert({ again });
    expect(within(el).getByText("Is this post live on YouTube?")).toBeInTheDocument();
    expect(el).toHaveTextContent(HIDDEN);
    expect(hrefs(el)).toEqual([[`Open Acme Studio on YouTube${NEW_TAB}`, CHANNEL.href], STUDIO]);
    const studio = within(el).getByRole("link", { name: /YouTube Studio/ });
    expect(studio).toHaveAttribute("target", "_blank");
    expect(studio).toHaveAttribute("rel", "noopener noreferrer");
    // Look first, then answer.
    const live = within(el).getByRole("button", { name: /^It is live/ });
    expect(studio.compareDocumentPosition(live) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(!!within(el).queryByRole("button", { name: /^Post again anyway/ })).toBe(offered);
  });

  it("leads to YouTube Studio when the channel is not known", () => {
    expect(hrefs(alert({ account: null }))).toEqual([STUDIO]);
  });

  it("says nothing about YouTube on another platform", () => {
    const el = alert({ platform: "x", platformName: "X", account: { href: "https://x.com/acme", label: "Open @acme on X" } });
    expect(hrefs(el)).toEqual([[`Open @acme on X${NEW_TAB}`, "https://x.com/acme"]]);
    expect(el).not.toHaveTextContent(/YouTube|Short/);
    expect(el.querySelectorAll("p")).toHaveLength(3); // the question, what happened, the risk
  });
});

describe("the same question in the publish bar", () => {
  beforeEach(() => {
    vi.mocked(publishingApi.listConnections).mockResolvedValue({
      items: [
        { platform: "youtube", connected: true, channel_id: "UC123", channel_title: "Acme Studio" },
        { platform: "wordpress", connected: true, account_identifier: "https://acme.example" },
      ],
    } as never);
  });

  function line(platform: string, platformName: string, attemptCount: number) {
    const { container } = render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <UnknownResultLine platform={platform} platformName={platformName} clientId="cl1" statusKey="failed" attemptCount={attemptCount} retrying={{}} {...answers} />
      </QueryClientProvider>,
    );
    return container;
  }

  it.each([
    ["with Post again anyway", 1, true],
    ["without Post again anyway", 3, false],
  ])("sends people to YouTube Studio too, %s", async (_, attempts, offered) => {
    const el = line("youtube", "YouTube", attempts);
    await screen.findByRole("link", { name: /Open Acme Studio on YouTube/ });
    expect(el).toHaveTextContent(HIDDEN);
    expect(hrefs(el)[1]).toEqual(STUDIO);
    expect(!!within(el).queryByRole("button", { name: /^Post again anyway/ })).toBe(offered);
  });

  it("says nothing about YouTube for WordPress", async () => {
    const el = line("wordpress", "WordPress", 1);
    await waitFor(() => expect(hrefs(el)).toEqual([[`Open your WordPress site${NEW_TAB}`, "https://acme.example"]]));
    expect(el).not.toHaveTextContent(/YouTube|Short/);
  });
});
