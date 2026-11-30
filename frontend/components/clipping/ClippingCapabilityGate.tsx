"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  checkFailedSupport,
  createBrowserCodecEnvironment,
  decideClippingSupport,
  detectClippingCapabilities,
  type ClippingSupport,
} from "@/lib/clipping/capabilities";
import { ClippingCapabilityMessage } from "./ClippingCapabilityMessage";

/** Runs the browser capability check. Injected in tests. */
export type DetectClippingSupport = () => Promise<ClippingSupport>;

/**
 * Default check against the real browser globals. `capabilities.ts` is small
 * and pure (no Mediabunny); this component itself must only be imported from
 * the Clips area (enforced by the boundary test).
 */
export const detectBrowserClippingSupport: DetectClippingSupport = async () => {
  const capabilities = await detectClippingCapabilities(createBrowserCodecEnvironment());
  return decideClippingSupport(capabilities);
};

interface ClippingCapabilityGateProps {
  /** Rendered only when editing is possible (full or cloud-only export). */
  children: (support: Exclude<ClippingSupport, { status: "unsupported" }>) => ReactNode;
  /** Read once per check; a new function on each render does not re-run it. */
  detect?: DetectClippingSupport;
}

type GateState =
  | { phase: "checking" }
  | { phase: "done"; support: ClippingSupport };

/**
 * Guards the clip editor (Story 31.1, D-5). While checking it shows a bounded
 * status line; on an unsupported browser or device it shows the capability
 * message and never renders the editor.
 */
export function ClippingCapabilityGate({
  children,
  detect = detectBrowserClippingSupport,
}: ClippingCapabilityGateProps) {
  const [state, setState] = useState<GateState>({ phase: "checking" });
  const [attempt, setAttempt] = useState(0);
  const detectRef = useRef(detect);

  useEffect(() => {
    detectRef.current = detect;
  });

  useEffect(() => {
    let active = true;
    detectRef
      .current()
      .catch(() => checkFailedSupport())
      .then((support) => {
        if (active) setState({ phase: "done", support });
      });
    return () => {
      active = false;
    };
  }, [attempt]);

  if (state.phase === "checking") {
    return (
      <p role="status" aria-live="polite" className="font-mono text-sm text-graphite">
        Checking this browser for video editing support.
      </p>
    );
  }

  const { support } = state;
  if (support.status === "unsupported") {
    return (
      <ClippingCapabilityMessage
        support={support}
        focusOnMount={attempt > 0}
        onRetry={() => {
          setState({ phase: "checking" });
          setAttempt((n) => n + 1);
        }}
      />
    );
  }
  return <>{children(support)}</>;
}
