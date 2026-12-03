"use client";

import { useId } from "react";
import { Info } from "lucide-react";
import {
  cloudExportAvailability,
  localExportUnavailableCopy,
  type ExportTargetAvailability,
  type LocalExportUnavailableSupport,
} from "@/lib/clipping/export/target";

interface ClipExportNoticeProps {
  support: LocalExportUnavailableSupport;
  /** From `cloudExportAvailability`; injected in tests. */
  cloud?: ExportTargetAvailability;
}

/**
 * Shown as soon as the capability check finds that this computer cannot
 * export clips, so the user knows before editing (UX review 2026-12-02).
 * The wording follows `cloudExportAvailability`.
 */
export function ClipExportNotice({ support, cloud = cloudExportAvailability() }: ClipExportNoticeProps) {
  const titleId = useId();
  const { title, body } = localExportUnavailableCopy(support, cloud);
  return (
    <section aria-labelledby={titleId} className="mb-6 max-w-xl border-[1.5px] border-ink bg-white p-4 sm:p-6">
      <div className="flex items-start gap-4">
        <Info className="size-6 shrink-0 text-ink mt-0.5" aria-hidden="true" />
        <div className="min-w-0">
          <h2 id={titleId} className="text-lg font-semibold tracking-tight text-ink text-balance">
            {title}
          </h2>
          <p className="mt-2 text-sm text-graphite text-pretty">{body}</p>
        </div>
      </div>
    </section>
  );
}
