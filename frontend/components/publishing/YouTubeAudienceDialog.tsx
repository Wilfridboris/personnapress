"use client";

import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/Button";
import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { Modal } from "@/components/ui/Modal";
import { APIError, publishingApi } from "@/lib/api";
import { connectionAccountLine } from "@/lib/connectionCard";
import { GOOGLE_PERMISSIONS_URL, YOUTUBE_AUDIENCE_HELP_URL } from "@/lib/youtube";
import type { PlatformConnectionsResponse, PlatformConnectionStatus } from "@/lib/types";

type Answer = "no" | "yes";

/** Neither is a default: the answer is a legal statement only the person can make. */
const OPTIONS: ChoiceOption<Answer>[] = [
  { value: "no", label: "No, not made for kids", hint: "Children are not the main audience." },
  {
    value: "yes",
    label: "Yes, made for kids",
    hint: "Children are the main audience. YouTube turns off some features, such as comments.",
  },
];

function knownAnswer({ made_for_kids: known }: PlatformConnectionStatus): Answer | null {
  return known == null ? null : known ? "yes" : "no";
}

/** The answer being given for one channel, and saving it. `onSaving` hears when a save starts and ends. */
function useAudienceAnswer(
  clientId: string,
  connection: PlatformConnectionStatus,
  nothingChosen: string,
  onSaving: (saving: boolean) => void,
) {
  const queryClient = useQueryClient();
  const groupRef = useRef<HTMLDivElement>(null);
  const [value, setValue] = useState(() => knownAnswer(connection));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSavingState] = useState(false);
  // Another channel is another question: the choice made for the last one goes.
  // An error stays, because it can be the one that says the channel changed.
  const [askedAbout, setAskedAbout] = useState(connection.channel_id);
  if (askedAbout !== connection.channel_id) {
    setAskedAbout(connection.channel_id);
    setValue(knownAnswer(connection));
  }

  function setSaving(next: boolean) {
    setSavingState(next);
    onSaving(next);
  }

  function choose(next: Answer) {
    setValue(next);
    setError(null);
  }

  /** True once the server has the answer. */
  async function save(): Promise<boolean> {
    if (value === null) {
      setError(nothingChosen);
      focusChoice(groupRef.current);
      return false;
    }
    setSaving(true);
    setError(null);
    const queryKey = ["platform-connections", clientId];
    try {
      const saved = await publishingApi.saveYouTubeMadeForKids(clientId, value === "yes", connection.channel_id);
      // Shown at once; the list is read again behind it.
      queryClient.setQueryData<PlatformConnectionsResponse>(queryKey, (list) =>
        list && {
          ...list,
          items: list.items.map((item) =>
            item.platform === "youtube" && item.channel_id === connection.channel_id
              ? { ...item, made_for_kids: saved.made_for_kids }
              : item,
          ),
        },
      );
      return true;
    } catch (e: unknown) {
      setError(
        e instanceof APIError && e.code.startsWith("YOUTUBE_") && e.message
          ? e.message
          : "Could not save your answer. Try again.",
      );
      return false;
    } finally {
      setSaving(false);
      void queryClient.invalidateQueries({ queryKey }).catch(() => {});
    }
  }

  return { groupRef, value, choose, error, saving, save };
}

/** Focus on the group's one tab stop: the chosen option, or the first. */
function focusChoice(group: HTMLElement | null) {
  group?.querySelector<HTMLElement>('button[aria-checked][tabindex="0"]')?.focus();
}

function AudienceOptions({
  groupRef,
  value,
  choose,
  error,
  saving,
}: Omit<ReturnType<typeof useAudienceAnswer>, "save">) {
  // The question opens with the focus on its options, in the dialog and on the card.
  useEffect(() => focusChoice(groupRef.current), [groupRef]);
  return (
    <div ref={groupRef} className="space-y-3">
      <ChoiceGroup
        label="Made for kids"
        layout="cards"
        options={OPTIONS}
        value={value}
        onChange={choose}
        disabled={saving}
      />
      {error && <InlineAlert tone="danger">{error}</InlineAlert>}
    </div>
  );
}

interface DialogProps {
  isOpen: boolean;
  clientId: string;
  connection: PlatformConnectionStatus;
  /** Another channel than the one connected before. */
  channelChanged: boolean;
  /** Answered, "Answer later", Esc or the close button: the visit goes on in each case. */
  onDone: () => void;
  /** Where the focus goes when the person stays on the page. */
  triggerRef: RefObject<HTMLElement | null>;
  /** False when the visit goes on to another page. */
  returnFocus: boolean;
}

/** Asked once, straight after connecting a channel that has no answer yet. */
export function YouTubeAudienceDialog({ isOpen, onDone, triggerRef, returnFocus, ...question }: DialogProps) {
  const channelLineId = useId();
  const [saving, setSaving] = useState(false);
  return (
    <Modal
      isOpen={isOpen}
      onClose={onDone}
      dismissible={!saving}
      title="Is this channel made for kids?"
      descriptionId={channelLineId}
      triggerRef={triggerRef}
      returnFocus={returnFocus}
    >
      <DialogQuestion {...question} channelLineId={channelLineId} onDone={onDone} onSaving={setSaving} />
    </Modal>
  );
}

function DialogQuestion({
  clientId,
  connection,
  channelChanged,
  channelLineId,
  onDone,
  onSaving,
}: Pick<DialogProps, "clientId" | "connection" | "channelChanged" | "onDone"> & {
  channelLineId: string;
  onSaving: (saving: boolean) => void;
}) {
  const { save, ...answer } = useAudienceAnswer(
    clientId,
    connection,
    "Choose No or Yes, or choose Answer later.",
    onSaving,
  );
  const channel = connectionAccountLine(connection);
  return (
    <>
      <div className="mb-5 space-y-3 text-sm">
        <p id={channelLineId} className="font-medium text-ink [overflow-wrap:anywhere]">
          {channelChanged
            ? `Connected to a different channel: ${channel}. Scheduled Shorts will go there.`
            : `Connected: ${channel}`}
        </p>
        {channelChanged && (
          // PersonPress keeps the old access: ending it could end the new one, when both are of one Google account.
          <p className="text-graphite text-pretty">
            If no client uses the old channel any more, you can remove its access in your Google account.{" "}
            <NewTabLink
              href={GOOGLE_PERMISSIONS_URL}
              className="max-md:flex max-md:w-fit max-md:min-h-11 max-md:items-center"
            >
              Open Google account
            </NewTabLink>
          </p>
        )}
        <p className="text-graphite text-pretty">
          YouTube needs an answer for every video. This answer is used for the Shorts you post to this channel. You can
          change it on each post.
        </p>
      </div>
      <AudienceOptions {...answer} />
      <p className="mt-3 mb-5 text-sm">
        <NewTabLink href={YOUTUBE_AUDIENCE_HELP_URL} className="inline-flex min-h-11 items-center">
          How to decide, on YouTube Help
        </NewTabLink>
      </p>
      <div data-modal-actions className="flex justify-end gap-3">
        <Button variant="secondary" onClick={onDone} disabled={answer.saving}>
          Answer later
        </Button>
        <Button
          onClick={async () => {
            if (await save()) onDone();
          }}
          loading={answer.saving}
          loadingLabel="Saving answer"
        >
          Save answer
        </Button>
      </div>
    </>
  );
}

/** The same question on the card, behind "Change" or "Answer now". */
export function YouTubeAudienceInline({
  id,
  clientId,
  connection,
  onSaved,
  onCancel,
  onSaving,
}: {
  id: string;
  clientId: string;
  connection: PlatformConnectionStatus;
  onSaved: () => void;
  onCancel: () => void;
  onSaving: (saving: boolean) => void;
}) {
  const { save, ...answer } = useAudienceAnswer(
    clientId,
    connection,
    "Choose No or Yes, or choose Cancel.",
    onSaving,
  );
  return (
    <div id={id} className="mt-4 space-y-3 border-t border-border pt-4">
      <AudienceOptions {...answer} />
      <p className="text-sm text-graphite text-pretty">
        Shorts already on YouTube do not change. Posts where you chose an answer keep it.
      </p>
      <div className="flex gap-3 pt-1">
        <Button
          size="sm"
          onClick={async () => {
            if (await save()) onSaved();
          }}
          loading={answer.saving}
          loadingLabel="Saving answer"
        >
          Save answer
        </Button>
        <Button variant="secondary" size="sm" onClick={onCancel} disabled={answer.saving}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

/** An underlined text link to another page or website, in a new tab. */
export function NewTabLink({ href, className, children }: { href: string; className?: string; children: ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className={`text-ink underline underline-offset-2 hover:no-underline ${className ?? ""}`}
    >
      {children}
      <span className="sr-only">, opens in a new tab</span>
    </a>
  );
}
