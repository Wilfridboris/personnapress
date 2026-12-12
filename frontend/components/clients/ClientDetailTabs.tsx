"use client";

import { useState, type ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import { Tabs, TabPanel, type TabItem } from "@/components/ui/Tabs";

/** The Client tabs (kit section 3, D9). The value is also the `?tab=` key. */
export type ClientTab = "profile" | "voice" | "connections";

const TABS: readonly TabItem<ClientTab>[] = [
  { value: "profile", label: "Profile" },
  { value: "voice", label: "Brand voice" },
  { value: "connections", label: "Connections" },
];

const ID_BASE = "client";

/** The tab a `?tab=` value names, or Profile for anything else. */
export function parseClientTab(raw: string | null | undefined): ClientTab {
  return raw === "voice" || raw === "connections" ? raw : "profile";
}

/** The Client page, opened on one tab: `/clients/{id}?tab=connections`. */
export function clientTabHref(clientId: string, tab: ClientTab): string {
  const base = `/clients/${encodeURIComponent(clientId)}`;
  return tab === "profile" ? base : `${base}?tab=${tab}`;
}

interface Props {
  profileContent: ReactNode;
  voiceContent: ReactNode;
  connectionsContent: ReactNode;
}

/**
 * Three kit tabs (Profile, Brand voice, Connections). The selected tab follows
 * `?tab=`, so a link can open any of them; a click rewrites only that value in
 * the address (other params stay) without a server round trip. Panels stay
 * mounted, so a half-edited form survives a switch.
 */
export function ClientDetailTabs({ profileContent, voiceContent, connectionsContent }: Props) {
  const searchParams = useSearchParams();
  const paramTab = parseClientTab(searchParams?.get("tab"));

  const [active, setActive] = useState<ClientTab>(paramTab);
  // A navigation that changes `?tab=` (a link, back and forward) selects that
  // tab; adjusted during render rather than in an effect.
  const [seenParam, setSeenParam] = useState<ClientTab>(paramTab);
  if (seenParam !== paramTab) {
    setSeenParam(paramTab);
    setActive(paramTab);
  }

  function handleChange(next: ClientTab) {
    setActive(next);
    const url = new URL(window.location.href);
    if (next === "profile") url.searchParams.delete("tab");
    else url.searchParams.set("tab", next);
    // The native history API syncs with useSearchParams and does not refetch the page.
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
  }

  return (
    <div>
      <Tabs label="Client" tabs={TABS} value={active} onChange={handleChange} idBase={ID_BASE} className="mb-8" />
      <TabPanel idBase={ID_BASE} value="profile" selected={active === "profile"}>
        {profileContent}
      </TabPanel>
      <TabPanel idBase={ID_BASE} value="voice" selected={active === "voice"}>
        {voiceContent}
      </TabPanel>
      <TabPanel idBase={ID_BASE} value="connections" selected={active === "connections"}>
        {connectionsContent}
      </TabPanel>
    </div>
  );
}
