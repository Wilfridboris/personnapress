"use client";

import { useContext, useEffect, useId, useRef, useState } from "react";
import { notifyManager } from "@tanstack/react-query";
import { PostMediaSavedContext } from "@/components/campaigns/DestinationCardMedia";
import { POST_TEXTAREA_CLASS, PostTextarea, SHORT_TEXTAREA_CLASS } from "@/components/campaigns/PostTextFields";
import { VideoFormatPreview } from "@/components/campaigns/VideoFormatPreview";
import { ChoiceGroup, type ChoiceOption } from "@/components/ui/ChoiceGroup";
import { Disclosure } from "@/components/ui/Disclosure";
import { Field } from "@/components/ui/Field";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { useSaveShort } from "@/hooks/useSaveShort";
import { APIError } from "@/lib/api";
import { SHORT_DESCRIPTION_MAX_BYTES, SHORT_DESCRIPTION_NEAR_BYTES, SHORT_TITLE_MAX, countChars, utf8Bytes } from "@/lib/platformLimits";
import type { FieldErrors, PostDraft } from "@/lib/postDrafts";
import { postToastKey } from "@/lib/publishReadiness";
import { useSaveTracker } from "@/lib/saveTracker";
import { useUIStore } from "@/lib/stores/useUIStore";
import {
  ADD_TITLE,
  DESCRIPTION_TOO_LONG,
  VISIBILITY_LABELS,
  VISIBILITY_LINES,
  answerForKids,
  madeForKidsLine,
  shortContent,
  type ChannelAnswer,
} from "@/lib/shortPost";
import type { CampaignPostFormatState, ShortContent, ShortVisibility } from "@/lib/types";
import { cn } from "@/lib/utils";

const VISIBILITY_OPTIONS = (Object.keys(VISIBILITY_LABELS) as ShortVisibility[]).map((value) => ({
  value,
  label: VISIBILITY_LABELS[value],
}));
const KIDS_OPTIONS: ChoiceOption<"no" | "yes">[] = [
  { value: "no", label: "No" },
  { value: "yes", label: "Yes" },
];
const KEYBOARD_HELP = "Use the arrow keys to move between options, then press Enter or Space to choose.";
const NOT_SAVED = "Could not save the change. Try again.";

type Choices = Pick<ShortContent, "visibility" | "made_for_kids" | "altered_content">;
type Choice = keyof Choices;

const without = <T extends object>(record: T, key: keyof T): T => {
  const next = { ...record };
  delete next[key];
  return next;
};

/** The server's own sentence for a change that it refused; null when no answer came, or it broke. */
const refusal = (err: unknown) =>
  err instanceof APIError && err.status >= 400 && err.status < 500 ? err.message : null;

export interface YouTubePostFieldsProps {
  campaignId: string;
  state: CampaignPostFormatState;
  /** Texts not saved yet; autosaved with the page's other posts. */
  draft?: PostDraft;
  errors?: FieldErrors;
  onDraft: (patch: PostDraft, field?: string) => void;
  channelAnswer: ChannelAnswer;
}

/**
 * What a YouTube Short says and what YouTube must be told (Story 32-6): title
 * and description, who can watch it, the question about children, which is
 * never answered for the person, and the note on altered content. Each choice
 * saves at once, on its own.
 */
export function YouTubePostFields({
  campaignId,
  state,
  draft,
  errors = {},
  onDraft,
  channelAnswer,
}: YouTubePostFieldsProps) {
  const uid = useId();
  const saveShort = useSaveShort(campaignId);
  const tracker = useSaveTracker();
  const onSaved = useContext(PostMediaSavedContext);
  const addToast = useUIStore((s) => s.addToast);
  // The fields go away when the post is being sent, or its part of the page closes.
  const gone = useRef(false);
  useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
    };
  }, []);
  const saved = shortContent(state);
  const title = draft?.title ?? saved.title;
  const description = draft?.caption ?? saved.caption;

  const [leftTitle, setLeftTitle] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  // A choice shows at once while it saves, and goes back when the save fails.
  const [saving, setSaving] = useState<Partial<Choices>>({});
  const [failed, setFailed] = useState<Partial<Record<Choice, string>>>({});
  const [announcement, setAnnouncement] = useState("");
  const content: ShortContent = { ...saved, title, caption: description, ...saving };
  const madeForKids = answerForKids(content.made_for_kids, channelAnswer);

  async function choose(change: Partial<Choices>, message: string) {
    const key = Object.keys(change)[0] as Choice;
    if (key in saving) return;
    setAnnouncement("");
    setFailed((prev) => without(prev, key));
    setSaving((prev) => ({ ...prev, ...change }));
    const save = saveShort(change).then(
      (state) => {
        setAnnouncement(message);
        onSaved?.(state.platform, state.campaign_status ?? null);
        return true;
      },
      (err) => {
        const reason = refusal(err);
        if (gone.current) {
          // No field is left to say it at.
          addToast(["Your change to the YouTube post was not saved.", reason].filter(Boolean).join(" "), "error", {
            about: [postToastKey(campaignId, "youtube")],
          });
        } else {
          setFailed((prev) => ({ ...prev, [key]: reason ?? NOT_SAVED }));
        }
        return false;
      },
    );
    // Approve, publishing, and leaving the page wait for it.
    const id = `post-choice-youtube-${key}`;
    const flush = () => save;
    tracker.set(id, { status: "saving", flush });
    await save;
    // Only its own entry: a newer save of the same choice may have started.
    tracker.release(id, flush);
    // After the saved post reached the card, so the earlier choice never shows in between.
    notifyManager.schedule(() => setSaving((prev) => without(prev, key)));
  }

  const alertFor = (key: Choice) =>
    failed[key] ? (
      <InlineAlert tone="danger" className="mt-2">
        {failed[key]}
      </InlineAlert>
    ) : null;

  const bytes = utf8Bytes(description);
  const alteredBusy = "altered_content" in saving;

  return (
    <div className="space-y-6">
      <p className="sr-only" role="status" aria-live="polite">
        {announcement}
      </p>

      <Field
        id="youtube-short-title"
        label="Title"
        required
        error={errors.title ?? (leftTitle && !title.trim() ? ADD_TITLE : null)}
        counter={{ value: countChars("youtube", title), max: SHORT_TITLE_MAX }}
      >
        <PostTextarea
          rows={1}
          value={title}
          className={SHORT_TEXTAREA_CLASS}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.nativeEvent.isComposing) e.preventDefault();
          }}
          onChange={(e) => {
            const field = e.target;
            const line = field.value.replace(/\r\n|[\n\r\u2028\u2029]/g, " ");
            if (line !== field.value) {
              // Written here, so the cursor stays where the text was pasted.
              const at = field.selectionStart;
              field.value = line;
              field.setSelectionRange(at, at);
            }
            // "Add a title." waits until the person leaves the field again.
            setLeftTitle(false);
            onDraft({ title: line }, "title");
          }}
          onBlur={() => setLeftTitle(true)}
        />
      </Field>

      <Field
        id="youtube-short-description"
        label="Description"
        hint={
          bytes >= SHORT_DESCRIPTION_NEAR_BYTES && bytes <= SHORT_DESCRIPTION_MAX_BYTES
            ? "Almost at YouTube's limit."
            : "Optional. PersonPress adds nothing to it."
        }
        // There is no counter here, so the limit is said while typing.
        error={errors.caption ?? (bytes > SHORT_DESCRIPTION_MAX_BYTES ? DESCRIPTION_TOO_LONG : null)}
      >
        <PostTextarea
          value={description}
          className={POST_TEXTAREA_CLASS}
          onChange={(e) => onDraft({ caption: e.target.value }, "caption")}
        />
      </Field>

      {errors.general ? <InlineAlert tone="danger">{errors.general}</InlineAlert> : null}

      <div>
        <ChoiceGroup
          label="Visibility"
          labelSuffix="for YouTube"
          layout="segmented"
          options={VISIBILITY_OPTIONS}
          value={content.visibility}
          description={VISIBILITY_LINES[content.visibility]}
          instructions={KEYBOARD_HELP}
          disabled={"visibility" in saving}
          onChange={(visibility) => void choose({ visibility }, `Visibility saved: ${VISIBILITY_LABELS[visibility]}.`)}
        />
        {alertFor("visibility")}
      </div>

      <div>
        <ChoiceGroup
          label="Made for kids"
          labelSuffix="for YouTube"
          layout="segmented"
          options={KIDS_OPTIONS}
          value={madeForKids === null ? null : madeForKids ? "yes" : "no"}
          description={madeForKidsLine(content.made_for_kids, channelAnswer)}
          instructions={KEYBOARD_HELP}
          disabled={"made_for_kids" in saving}
          onChange={(answer) =>
            void choose({ made_for_kids: answer === "yes" }, `Made for kids saved: ${answer === "yes" ? "Yes" : "No"}.`)
          }
        />
        {alertFor("made_for_kids")}
      </div>

      {/* The two rows below are 44px tall for a finger, so they stand closer. */}
      <div className="-mt-2">
        <label
          className={cn("flex min-h-11 items-center gap-3 text-sm text-ink", alteredBusy ? "cursor-not-allowed" : "cursor-pointer")}
        >
          <input
            type="checkbox"
            checked={content.altered_content}
            // Not `disabled`: keyboard focus stays here while the change saves.
            aria-disabled={alteredBusy || undefined}
            aria-describedby={`${uid}-altered-hint`}
            onChange={(e) => {
              if (alteredBusy) return;
              const on = e.target.checked;
              void choose({ altered_content: on }, `Altered or synthetic content ${on ? "on" : "off"}.`);
            }}
            className={cn(
              "size-4 shrink-0 accent-ink focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
              alteredBusy && "opacity-40",
            )}
          />
          <span>
            Altered or synthetic content <span className="sr-only">for YouTube</span>
          </span>
        </label>
        <p id={`${uid}-altered-hint`} className="-mt-2 pl-7 text-xs text-graphite text-pretty">
          Tick this if the video shows something that looks real but was changed or made with AI. YouTube may show a label.
        </p>
        {alertFor("altered_content")}
      </div>

      {(state.media_refs ?? []).length > 0 ? (
        <Disclosure label="Preview" className="-mt-2" open={previewOpen} onOpenChange={setPreviewOpen} buttonClassName="-ml-2" panelClassName="pt-2">
          {/* Only while open, so a closed preview loads no video. */}
          {previewOpen ? (
            <VideoFormatPreview
              campaignId={campaignId}
              platform="youtube"
              platformLabel="YouTube"
              formatState={{ ...state, content }}
              madeForKids={madeForKids}
              checks="none"
            />
          ) : null}
        </Disclosure>
      ) : null}
    </div>
  );
}
