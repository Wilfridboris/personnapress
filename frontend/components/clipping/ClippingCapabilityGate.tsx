"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  checkFailedSupport,
  createBrowserCodecEnvironment,
  decideClippingSupport,
  detectClippingCapabilities,
  type ClippingSupport,
} from "@/lib/clipping/capabilities";
import { cloudExportAvailability, type ExportTargetAvailability } from "@/lib/clipping/export/target";
import { ClipExportNotice } from "./ClipExportNotice";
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
  /**
   * Rendered only when editing is possible: `full`, or `local_export_unavailable`
   * (editing works but this computer cannot export; `ClipExportNotice` is shown
   * above the children).
   */
  children: (support: Exclude<ClippingSupport, { status: "unsupported" }>) => ReactNode;
  /** Read once per check; a new function on each render does not re-run it. */
  detect?: DetectClippingSupport;
  /**
   * Shown under the capability message on an unsupported browser or phone
   * (Story 31.12: read-only information such as the transcript stays usable).
   */
  renderUnsupported?: (support: Extract<ClippingSupport, { status: "unsupported" }>) => ReactNode;
  /** From `cloudExportAvailability`; injected in tests. */
  cloud?: ExportTargetAvailability;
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
  renderUnsupported,
  cloud = cloudExportAvailability(),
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

  // One live region that stays mounted through the whole check, so the result
  // that replaces the checking line is announced too (31.7 deferral): screen
  // readers do not announce a live region that is inserted with its text.
  const checking = state.phase === "checking";
  const unsupported = state.phase === "done" && state.support.status === "unsupported" ? state.support : null;
  const noLocalExport =
    state.phase === "done" && state.support.status === "local_export_unavailable" ? state.support : null;
  const live = (
    <p role="status" aria-live="polite" className={checking ? "font-mono text-sm text-graphite" : "sr-only"}>
      {checking
        ? "Checking this browser for video editing support."
        : unsupported
          ? "Check finished: video editing is not available here. The reason is below."
          : noLocalExport
            ? cloud.available
              ? "Check finished: clips will be exported in the cloud. The reason is below."
              : "Check finished: you can edit clips here, but not export them. The reason is below."
            : ""}
    </p>
  );

  if (checking) return <>{live}</>;

  if (unsupported) {
    return (
      <>
        {live}
        <ClippingCapabilityMessage
          support={unsupported}
          focusOnMount={attempt > 0}
          onRetry={() => {
            setState({ phase: "checking" });
            setAttempt((n) => n + 1);
          }}
        />
        {renderUnsupported?.(unsupported)}
      </>
    );
  }
  if (state.phase !== "done" || state.support.status === "unsupported") return <>{live}</>;
  const support = state.support;
  return (
    <>
      {live}
      {noLocalExport && <ClipExportNotice support={noLocalExport} cloud={cloud} />}
      {children(support)}
    </>
  );
}
