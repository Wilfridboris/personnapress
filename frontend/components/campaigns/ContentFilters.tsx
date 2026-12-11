"use client";

import { useEffect, useRef, useState } from "react";
import { Search } from "lucide-react";
import { ChoiceGroup } from "@/components/ui/ChoiceGroup";
import { Field } from "@/components/ui/Field";
import {
  FORMAT_FILTERS,
  PLATFORM_FILTERS,
  SOURCE_FILTERS,
  STATUS_FILTERS,
  type FilterOption,
} from "@/lib/contentList";

export type ContentFilterKey = "status" | "platform" | "post_format" | "source" | "q";

export interface ContentFilterValues {
  status: string;
  platform: string;
  postFormat: string;
  source: string;
  q: string;
}

export const SEARCH_DEBOUNCE_MS = 300;

const SELECT =
  "min-h-11 w-full rounded-none border border-ink bg-white px-3 font-body text-sm text-ink md:min-h-10";

interface SelectFilterProps {
  id: string;
  label: string;
  value: string;
  options: FilterOption[];
  onChange: (value: string) => void;
}

function SelectFilter({ id, label, value, options, onChange }: SelectFilterProps) {
  return (
    <Field id={id} label={label}>
      <select value={value} onChange={(e) => onChange(e.target.value)} className={SELECT}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </Field>
  );
}

export interface ContentFiltersProps {
  values: ContentFilterValues;
  /** Sets one filter in the URL; the list goes back to page 1. */
  onChange: (key: ContentFilterKey, value: string) => void;
  /** Bumped by the list when it clears every filter, so a pending search is dropped. */
  resetToken?: number;
}

/**
 * The Content filters (s26): status as segmented choices, then platform,
 * format and source as labelled selects, and a search field that updates the
 * URL 300 ms after typing stops.
 */
export function ContentFilters({ values, onChange, resetToken = 0 }: ContentFiltersProps) {
  const [search, setSearch] = useState(values.q);
  // The last search this field sent to the URL. A URL value that differs from
  // it came from elsewhere (Clear filters, back and forward), so the field follows.
  const [sentQ, setSentQ] = useState(values.q);
  const [prevQ, setPrevQ] = useState(values.q);
  const [prevReset, setPrevReset] = useState(resetToken);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The latest onChange, which builds the URL from the latest search params:
  // a select change or Back while a search waits is never reverted by it.
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  });

  if (prevQ !== values.q) {
    setPrevQ(values.q);
    if (values.q !== sentQ) {
      setSearch(values.q);
      setSentQ(values.q);
    }
  }
  if (prevReset !== resetToken) {
    setPrevReset(resetToken);
    setSearch(values.q);
    setSentQ(values.q);
  }

  useEffect(() => {
    // A cleared list drops any search still waiting to be sent.
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
  }, [resetToken]);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  function handleSearch(next: string) {
    setSearch(next);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      const trimmed = next.trim();
      setSentQ(trimmed);
      onChangeRef.current("q", trimmed);
    }, SEARCH_DEBOUNCE_MS);
  }

  return (
    <div className="mb-6 flex flex-col gap-4" role="search" aria-label="Filter Content">
      {/* Eight options do not fit a phone: the row scrolls instead of wrapping. */}
      <div className="-mx-1 overflow-x-auto px-1 pb-1">
        <ChoiceGroup
          label="Status"
          layout="segmented"
          options={STATUS_FILTERS}
          value={values.status}
          onChange={(v) => onChange("status", v)}
          className="min-w-max [&_[role=radiogroup]]:flex-nowrap [&_[role=radiogroup]>span]:flex-none"
        />
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <SelectFilter
          id="content-filter-platform"
          label="Platform"
          value={values.platform}
          options={PLATFORM_FILTERS}
          onChange={(v) => onChange("platform", v)}
        />
        <SelectFilter
          id="content-filter-format"
          label="Format"
          value={values.postFormat}
          options={FORMAT_FILTERS}
          onChange={(v) => onChange("post_format", v)}
        />
        <SelectFilter
          id="content-filter-source"
          label="Source"
          value={values.source}
          options={SOURCE_FILTERS}
          onChange={(v) => onChange("source", v)}
        />
        <div className="relative">
          <Field id="content-filter-search" label="Search">
            <input
              type="search"
              value={search}
              onChange={(e) => handleSearch(e.target.value)}
              autoComplete="off"
              maxLength={200}
              className={`${SELECT} pl-9`}
            />
          </Field>
          {/* Sits over the input: centred in its 44px (40px from md) height. */}
          <Search
            className="pointer-events-none absolute bottom-3.5 left-3 size-4 text-graphite md:bottom-3"
            aria-hidden="true"
          />
        </div>
      </div>
    </div>
  );
}
