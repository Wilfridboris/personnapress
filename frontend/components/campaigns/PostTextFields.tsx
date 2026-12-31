"use client";

import { useEffect, useRef, useState, type TextareaHTMLAttributes } from "react";
import { Plus, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { HARD_LIMITS, countChars } from "@/lib/platformLimits";
import type { FieldErrors, PollDraft } from "@/lib/postDrafts";
import type { RemovedField } from "@/hooks/usePostFormatDrafts";
import type { PollLimitsInfo } from "@/lib/types";

export const POST_TEXTAREA_CLASS =
  "w-full resize-none bg-transparent border-b border-ink focus:border-b-2 focus:outline-none px-0 py-2 text-sm font-mono text-ink placeholder:text-graphite disabled:opacity-60 disabled:cursor-default [field-sizing:content] min-h-[6rem] max-h-[32rem] overflow-y-auto";
export const SHORT_TEXTAREA_CLASS = POST_TEXTAREA_CLASS.replace("min-h-[6rem]", "min-h-[3rem]");

/** Grows a textarea with its text where `field-sizing: content` is missing. */
function autoResize(el: HTMLTextAreaElement | null) {
  if (!el || typeof CSS === "undefined" || CSS.supports?.("field-sizing", "content")) return;
  el.style.height = "auto";
  el.style.height = `${el.scrollHeight}px`;
}

export function PostTextarea({ className, onInput, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => autoResize(ref.current), []);
  return (
    <textarea
      ref={ref}
      {...props}
      onInput={(e) => {
        autoResize(e.currentTarget);
        onInput?.(e);
      }}
      className={className ?? POST_TEXTAREA_CLASS}
    />
  );
}

export interface PostTextFieldProps {
  id: string;
  platform: string;
  /** The platform's name; the card heading already says it, so the field is "Post text". */
  platformName?: string;
  value: string;
  onChange: (value: string) => void;
  readOnly?: boolean;
  error?: string | null;
  /** A line under the field, linked to it for assistive technology. */
  hint?: string;
}

/** Kit 6.3 "Post text": the platform counter from lib/platformLimits.ts. */
export function PostTextField({ id, platform, value, onChange, readOnly = false, error, hint }: PostTextFieldProps) {
  const max = HARD_LIMITS[platform];
  return (
    <Field
      id={id}
      label="Post text"
      hint={hint}
      error={error}
      counter={!readOnly && max !== undefined ? { value: countChars(platform, value), max } : undefined}
    >
      <PostTextarea id={id} value={value} onChange={(e) => onChange(e.target.value)} disabled={readOnly} />
    </Field>
  );
}

function GeneralError({ message }: { message?: string }) {
  return message ? <InlineAlert tone="danger">{message}</InlineAlert> : null;
}

/**
 * Stable keys for a list of fields, so each field keeps its id and React
 * state when another is removed. Local adds and removes keep the keys in
 * step; a list replaced from outside is trimmed or extended to fit.
 */
function useStableKeys(count: number) {
  const [state, setState] = useState(() => ({ keys: Array.from({ length: count }, (_, i) => `k${i}`), next: count }));
  let current = state;
  if (state.keys.length !== count) {
    const keys = state.keys.slice(0, count);
    let next = state.next;
    while (keys.length < count) keys.push(`k${next++}`);
    current = { keys, next };
    setState(current);
  }
  return {
    keys: current.keys,
    /** Appends a key; returns it. */
    add: () => {
      const key = `k${current.next}`;
      setState({ keys: [...current.keys, key], next: current.next + 1 });
      return key;
    },
    /** Removes the key at `index`. */
    remove: (index: number) => setState({ keys: current.keys.filter((_, i) => i !== index), next: current.next }),
  };
}

/** Moves focus to the element with `id` once the next render lands (after Add or Remove). */
function useFocusLater() {
  const wanted = useRef<{ id: string; fallback: string } | null>(null);
  useEffect(() => {
    const target = wanted.current;
    if (!target) return;
    wanted.current = null;
    (document.getElementById(target.id) ?? document.getElementById(target.fallback))?.focus();
  });
  return (id: string, fallback: string) => {
    wanted.current = { id, fallback };
  };
}

/** The neighbour that takes focus after the field at `index` goes: the next one, else the one before. */
function neighbourKey(keys: string[], index: number): string | undefined {
  return keys[index + 1] ?? keys[index - 1];
}

export interface ThreadFieldsProps {
  idBase: string;
  platform: string;
  parts: string[];
  /** The most parts the platform takes, from `format_limits`; null or absent when there is no cap. */
  maxParts?: number | null;
  /** The new parts, the field the edit touched, and the part taken out. */
  onChange: (parts: string[], field?: string, removed?: RemovedField) => void;
  errors?: FieldErrors;
}

/** A Thread: one field per part, each with its counter, "Add part" and "Remove part". */
export function ThreadFields({ idBase, platform, parts, maxParts, onChange, errors = {} }: ThreadFieldsProps) {
  const max = HARD_LIMITS[platform];
  const { keys, add, remove } = useStableKeys(parts.length);
  const focusLater = useFocusLater();
  const addId = `${idBase}-add`;
  const atMax = typeof maxParts === "number" && parts.length >= maxParts;
  return (
    <div className="space-y-4">
      <ol className="space-y-4">
        {parts.map((text, index) => {
          const key = keys[index] ?? `i${index}`;
          const id = `${idBase}-${key}`;
          return (
            <li key={key} className="space-y-1">
              <Field
                id={id}
                label={`Part ${index + 1}`}
                error={errors[`part-${index}`]}
                counter={max !== undefined ? { value: countChars(platform, text), max } : undefined}
              >
                <PostTextarea
                  id={id}
                  value={text}
                  className={SHORT_TEXTAREA_CLASS}
                  onChange={(e) => onChange(parts.map((p, i) => (i === index ? e.target.value : p)), `part-${index}`)}
                />
              </Field>
              {parts.length > 1 ? (
                <Button
                  variant="quiet"
                  size="sm"
                  iconStart={X}
                  onClick={() => {
                    const neighbour = neighbourKey(keys, index);
                    focusLater(neighbour ? `${idBase}-${neighbour}` : addId, addId);
                    remove(index);
                    onChange(
                      parts.filter((_, i) => i !== index),
                      undefined,
                      { prefix: "part", index },
                    );
                  }}
                >
                  Remove part{" "}<span className="sr-only">{index + 1}</span>
                </Button>
              ) : null}
            </li>
          );
        })}
      </ol>
      <Button
        id={addId}
        variant="secondary"
        size="sm"
        iconStart={Plus}
        disabledReason={atMax ? `A Thread holds up to ${maxParts} parts.` : undefined}
        onClick={() => {
          const key = add();
          focusLater(`${idBase}-${key}`, addId);
          onChange([...parts, ""]);
        }}
      >
        Add part
      </Button>
      <GeneralError message={errors.general} />
    </div>
  );
}

export interface PollFieldsProps {
  idBase: string;
  platform: string;
  poll: PollDraft;
  /** The platform's poll rules from `format_limits`; absent while unknown. */
  limits?: PollLimitsInfo | null;
  onChange: (poll: PollDraft, field?: string, removed?: RemovedField) => void;
  errors?: FieldErrors;
}

/** A Poll: the question and two to four choices within the platform's poll rules. */
export function PollFields({ idBase, platform, poll, limits, onChange, errors = {} }: PollFieldsProps) {
  const count = poll.options.length;
  const atMax = !!limits && count >= limits.max_options;
  const canRemove = count > (limits?.min_options ?? 1);
  const { keys, add, remove } = useStableKeys(count);
  const focusLater = useFocusLater();
  const questionId = `${idBase}-question`;
  const choiceId = (key: string) => `${idBase}-choice-${key}`;
  const addId = `${idBase}-choice-add`;
  const setOption = (index: number, value: string) =>
    onChange({ ...poll, options: poll.options.map((o, i) => (i === index ? value : o)) }, `choice-${index}`);

  return (
    <div className="space-y-4">
      <Field
        id={questionId}
        label="Question"
        error={errors.question}
        counter={limits ? { value: countChars(platform, poll.question), max: limits.max_question_chars } : undefined}
      >
        <PostTextarea
          id={questionId}
          value={poll.question}
          className={SHORT_TEXTAREA_CLASS}
          onChange={(e) => onChange({ ...poll, question: e.target.value }, "question")}
        />
      </Field>
      <ol className="space-y-4">
        {poll.options.map((option, index) => {
          const key = keys[index] ?? `i${index}`;
          const id = choiceId(key);
          return (
            <li key={key} className="space-y-1">
              <Field
                id={id}
                label={`Choice ${index + 1}`}
                error={errors[`choice-${index}`]}
                counter={limits ? { value: countChars(platform, option), max: limits.max_option_chars } : undefined}
              >
                <input
                  id={id}
                  type="text"
                  value={option}
                  onChange={(e) => setOption(index, e.target.value)}
                  className="w-full min-h-11 bg-transparent border-b border-ink focus:border-b-2 focus:outline-none px-0 py-2 text-sm font-mono text-ink"
                />
              </Field>
              {canRemove ? (
                <Button
                  variant="quiet"
                  size="sm"
                  iconStart={X}
                  onClick={() => {
                    const neighbour = neighbourKey(keys, index);
                    focusLater(neighbour ? choiceId(neighbour) : addId, addId);
                    remove(index);
                    onChange(
                      { ...poll, options: poll.options.filter((_, i) => i !== index) },
                      undefined,
                      { prefix: "choice", index },
                    );
                  }}
                >
                  Remove choice{" "}<span className="sr-only">{index + 1}</span>
                </Button>
              ) : null}
            </li>
          );
        })}
      </ol>
      <Button
        id={addId}
        variant="secondary"
        size="sm"
        iconStart={Plus}
        disabledReason={atMax && limits ? `A poll holds up to ${limits.max_options} choices.` : undefined}
        onClick={() => {
          const key = add();
          focusLater(choiceId(key), addId);
          onChange({ ...poll, options: [...poll.options, ""] });
        }}
      >
        Add choice
      </Button>
      <GeneralError message={errors.general} />
    </div>
  );
}
