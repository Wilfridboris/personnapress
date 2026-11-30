import type { Viewport } from "next";
import { AppShell } from "@/components/layout/AppShell";
import { TrialBanner } from "@/components/layout/TrialBanner";

// Android Chrome: shrink the layout viewport (and dvh) above the virtual keyboard
// so the Brain Dump sticky submit area stays reachable. iOS Safari ignores this.
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  interactiveWidget: "resizes-content",
};

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      <TrialBanner />
      <AppShell>{children}</AppShell>
    </>
  );
}
