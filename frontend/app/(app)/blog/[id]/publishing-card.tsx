"use client";

import { useEffect, useId, useRef, useState, useSyncExternalStore, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { Trash2 } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { APIError, articlesApi } from "@/lib/api";
import { SchedulePicker, getLocalDateTimeString } from "@/components/campaigns/SchedulePicker";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmModal } from "@/components/ui/ConfirmModal";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { useSubscriptionStatus } from "@/hooks/useSubscription";
import { articleGate, lostTimeText, nextLookDelay, timeState } from "@/lib/articleSchedule";
import { failureText } from "@/lib/failureText";
import { isPlanBlockedError, planBlockedReason } from "@/lib/plans/blocked";
import { refreshContent } from "@/lib/refreshContent";
import type { SaveTracker } from "@/lib/saveTracker";
import { articleDisplayStatus, formatScheduledDetail, timeZoneLabel } from "@/lib/status";
import { useUIStore } from "@/lib/stores/useUIStore";
import type { Article } from "@/lib/types";
import { asUtcDate } from "@/lib/utcDate";
import { cn } from "@/lib/utils";
import { STATE_FIELDS, cancelArticleReads, mergeArticle } from "./articleCache";

/** How long to wait before asking whether a scheduled article went out; false when nothing waits. */
export function articlePollDelay(
  article: Pick<Article, "status" | "scheduled_at"> | undefined,
  now: number = Date.now(),
): number | false {
  if (!article || articleDisplayStatus(article).key !== "scheduled") return false;
  return nextLookDelay(article.scheduled_at, now);
}

/** Text is not saved, so nothing was published or scheduled. */
class UnsavedError extends Error {}

type Action = { kind: "publish" } | { kind: "hide" } | { kind: "unschedule" } | { kind: "schedule"; at: string };

export interface PublishingCardProps {
  article: Article;
  /** When `article` was read, in ms: what "now" means for its scheduled time. */
  readAt: number;
  /** False while there is nothing to publish: no words and no image. */
  hasContent: boolean;
  /** The page's saves: publishing and scheduling wait for them. */
  tracker: SaveTracker;
  /** The card's heading: takes focus after an action and from "Publishing options". */
  headingRef: RefObject<HTMLHeadingElement | null>;
  /** Reads the article again, when the state of its Campaign is not known. */
  onRetryRead: () => void;
  /** Before a delete: ends a save under way and holds back the waiting ones. */
  dropSaves: () => Promise<void>;
  /** The delete failed: what was waiting is saved after all. */
  resumeSaves: () => void;
  onDeleted: () => void;
}

/**
 * Everything about when readers see this article, in one card: the state in
 * words, the actions the server allows in it, visibility once published, and
 * delete. The state sentence is one persistent live region, so each change is
 * read once; publish and schedule show no toast on top of it.
 */
export function PublishingCard({
  article,
  readAt,
  hasContent,
  tracker,
  headingRef,
  onRetryRead,
  dropSaves,
  resumeSaves,
  onDeleted,
}: PublishingCardProps) {
  const qc = useQueryClient();
  const router = useRouter();
  const uid = useId();
  const pickerId = `${uid}-picker`;
  const switchReasonId = `${uid}-switch-reason`;
  const addToast = useUIStore((s) => s.addToast);
  const showUpgradePrompt = useUIStore((s) => s.showUpgradePrompt);
  const planStatus = useSubscriptionStatus();
  const { savedCount } = useSyncExternalStore(tracker.subscribe, tracker.getSummary, tracker.getSummary);

  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerValue, setPickerValue] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const pickerButtonRef = useRef<HTMLButtonElement>(null);
  const deleteButtonRef = useRef<HTMLButtonElement>(null);

  const isPublished = article.status === "published";
  const isScheduled = articleDisplayStatus(article).key === "scheduled";
  const wasPublished = !!article.first_published_at;
  const when = isScheduled ? timeState(article.scheduled_at, readAt) : null;
  const isPast = when === "due" || when === "late";

  // What its Campaign allows, read together with the article. Like the server:
  // a Campaign in review holds the time and a first publication, a rejected one stops everything.
  const gate = isPublished ? "free" : articleGate(article);
  const isStopped = gate === "rejected";
  const needsApproval = gate === "needs_review" && !wasPublished;
  const isLate = when === "late" && gate === "free";

  // A new state (its time came, or it changed in another tab) closes the picker for the old one.
  const stateKey = `${article.status}|${article.scheduled_at ?? ""}`;
  const [pickerFor, setPickerFor] = useState(stateKey);
  if (pickerFor !== stateKey) {
    setPickerFor(stateKey);
    setPickerOpen(false);
  }

  const action = useMutation({
    mutationFn: async (next: Action): Promise<Article> => {
      if (next.kind === "publish" || next.kind === "schedule") {
        if (!(await tracker.flushAll())) throw new UnsavedError();
      }
      switch (next.kind) {
        case "publish":
          return articlesApi.publish(article.id);
        case "schedule":
          return articlesApi.schedule(article.id, next.at);
        case "unschedule":
          return articlesApi.unschedule(article.id);
        case "hide":
          return articlesApi.patch(article.id, { status: "hidden" });
      }
    },
    onSuccess: async (updated, next) => {
      // A read that started before the action must not bring the old state back.
      await cancelArticleReads(qc, article.id);
      mergeArticle(qc, article.id, updated, STATE_FIELDS);
      setPickerOpen(false);
      // The switch stays where it is; the buttons change with the state, so
      // focus goes to the card instead of falling back to the page. Not when
      // the person has gone on somewhere else, for example in the text.
      const keepsItsControl = next.kind === "hide" || (next.kind === "publish" && wasPublished && !isScheduled);
      const focused = document.activeElement;
      const card = headingRef.current?.closest("section");
      if (!keepsItsControl && (!focused || focused === document.body || card?.contains(focused))) {
        headingRef.current?.focus();
      }
    },
    onError: (err) => {
      if (isPlanBlockedError(err)) {
        showUpgradePrompt(err.message);
        void qc.invalidateQueries({ queryKey: ["subscription"] });
        return;
      }
      // It went out, was deleted or changed elsewhere: show what is true now.
      if (err instanceof APIError && (err.status === 404 || err.status === 409)) {
        refreshContent(qc, { campaignId: article.campaign_id, articleId: article.id });
      }
    },
  });
  const running = action.isPending ? action.variables.kind : null;

  // The lists follow every change of state, also one this page did not make
  // (the article went out while it was open).
  const { campaign_id: campaignId } = article;
  const shownState = useRef(stateKey);
  useEffect(() => {
    if (shownState.current === stateKey) return;
    shownState.current = stateKey;
    refreshContent(qc, { campaignId });
  }, [stateKey, qc, campaignId]);

  // An error belongs to the state it happened in: a save that worked or a new state ends it.
  const { isError: actionFailed, reset: clearError } = action;
  const errorScope = `${stateKey}|${gate}|${savedCount}`;
  const errorFor = useRef(errorScope);
  useEffect(() => {
    if (errorFor.current === errorScope) return;
    errorFor.current = errorScope;
    if (actionFailed) clearError();
  }, [errorScope, actionFailed, clearError]);

  // These callbacks sit here, not on mutate(): they run even when the card is gone.
  const remove = useMutation({
    mutationFn: async () => {
      await dropSaves();
      await articlesApi.delete(article.id);
    },
    onSuccess: () => {
      onDeleted();
      router.push("/articles");
      qc.removeQueries({ queryKey: ["article", article.id] });
      qc.removeQueries({ queryKey: ["article-revisions", article.id] });
      refreshContent(qc);
      addToast("Article deleted.", "success");
    },
    onError: (err) => {
      resumeSaves();
      if (err instanceof APIError && (err.status === 404 || err.status === 409)) {
        refreshContent(qc, { articleId: article.id });
      }
    },
  });
  // One thing at a time: everything else in the card waits, and looks like it.
  const isBusy = action.isPending || remove.isPending || remove.isSuccess;

  /** True (with the upgrade prompt open) when the plan does not allow publishing. */
  const stoppedByPlan = () => {
    const reason = planBlockedReason(planStatus, "long");
    if (reason) showUpgradePrompt(reason);
    return !!reason;
  };

  const run = (next: Action) => {
    if (isBusy) return;
    if ((next.kind === "publish" || next.kind === "schedule") && stoppedByPlan()) return;
    action.mutate(next);
  };

  const togglePicker = () => {
    if (isBusy) return;
    if (pickerOpen) {
      setPickerOpen(false);
      return;
    }
    if (stoppedByPlan()) return;
    if (action.isError) action.reset();
    setPickerValue(when === "ahead" ? getLocalDateTimeString(asUtcDate(article.scheduled_at!)) : "");
    setPickerOpen(true);
  };

  const time = formatScheduledDetail(article.scheduled_at);
  const zonedTime = `${time} ${timeZoneLabel(article.scheduled_at) ?? ""}`.trim();
  const state = isPublished
    ? "Published."
    : isScheduled
      ? !isPast
        ? `Scheduled for ${zonedTime}.`
        : gate !== "free"
          ? `This was due ${zonedTime}.`
          : isLate
            ? `This was due ${zonedTime} and has not gone out yet. We keep trying. You can publish it now.`
            : "Going out now. This can take a minute."
      : wasPublished
        ? "Hidden. Readers do not see it."
        : isStopped
          ? "Hidden."
          : "Hidden until you publish it.";

  const publishedOn = isPublished ? formatScheduledDetail(article.published_at) : undefined;
  const hint = isPublished
    ? `${publishedOn ? `Since ${publishedOn}. ` : ""}Edits reach readers as soon as they save.`
    : isScheduled && !hasContent
      ? "The text is empty, so the last saved text goes out."
      : when === "ahead" && gate === "free"
        ? "Edits save as you type. The latest text goes out."
        : null;
  // The rejection says it already.
  const lostTime = isPublished || isScheduled || isStopped ? null : lostTimeText(article.unscheduled_reason, "article");

  const noContent = hasContent ? undefined : "Write something first.";
  // Taken down after it was published: the switch puts it back.
  const showSwitch = isPublished || (wasPublished && !isScheduled);
  // Hiding always works; only showing it again can be refused.
  const switchBlocked = !isPublished && (isStopped || !hasContent);
  const canPublish = !isPublished && !showSwitch && !needsApproval && !isStopped;
  const canSchedule = !isPublished && !isStopped;
  const canDelete = article.origin !== "campaign" && !isPublished && !wasPublished;
  const campaignLink = { href: `/campaigns/${article.campaign_id}` };

  const error =
    action.isError && !isPlanBlockedError(action.error)
      ? action.error instanceof UnsavedError
        ? "Some changes are not saved. Look at the top of the page, then try again."
        : failureText(action.error)
      : null;

  const publishButton = (
    <Button
      type="button"
      variant={isLate || (!isScheduled && !pickerOpen) ? "primary" : "secondary"}
      disabledReason={noContent}
      disabled={isBusy}
      loading={running === "publish"}
      loadingLabel="Publishing"
      onClick={() => run({ kind: "publish" })}
    >
      Publish now
    </Button>
  );

  return (
    <Card as="section" aria-labelledby={`${uid}-heading`} className="border-ink">
      <h2
        ref={headingRef}
        id={`${uid}-heading`}
        tabIndex={-1}
        className="scroll-mt-4 font-display text-base font-bold text-ink"
      >
        Publishing
      </h2>

      <p role="status" className="mt-2 text-sm font-medium text-ink text-pretty">
        {state}
      </p>
      {hint && <p className="mt-1 text-xs text-graphite text-pretty">{hint}</p>}
      {lostTime && <p className="mt-1 text-sm text-ink text-pretty">{lostTime}</p>}

      {gate === "needs_review" && (isScheduled || needsApproval) && (
        <InlineAlert tone="act" className="mt-3" action={{ ...campaignLink, children: "Review the Campaign" }}>
          {!isScheduled
            ? "Its Campaign needs review. Approve it before you publish."
            : isPast
              ? "Its Campaign needs review. Approving it now does not publish this article: its time has passed. Choose a new time first."
              : "Its Campaign needs review. This article does not go out until you approve the Campaign."}
        </InlineAlert>
      )}
      {isStopped && (
        <InlineAlert tone="info" className="mt-3" action={{ ...campaignLink, children: "Open the Campaign" }}>
          Its Campaign was rejected, so this article cannot be published or scheduled.
        </InlineAlert>
      )}
      {gate === "unknown" && (
        <InlineAlert tone="danger" className="mt-3" action={{ children: "Try again", onClick: onRetryRead }}>
          We could not check whether its Campaign needs review.
        </InlineAlert>
      )}

      {error && (
        <InlineAlert tone="danger" className="mt-3">
          {error}
        </InlineAlert>
      )}

      {showSwitch && (
        <>
          <button
            type="button"
            role="switch"
            aria-checked={isPublished}
            aria-disabled={isBusy || switchBlocked || undefined}
            aria-describedby={switchBlocked && noContent ? switchReasonId : undefined}
            onClick={() => {
              if (!switchBlocked) run({ kind: isPublished ? "hide" : "publish" });
            }}
            className={cn(
              "mt-2 flex min-h-11 w-full items-center justify-between gap-3 text-left text-sm text-ink",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ink focus-visible:ring-offset-2",
              isBusy && "cursor-wait opacity-60",
              !isBusy && switchBlocked && "cursor-not-allowed opacity-40",
            )}
          >
            Visible to readers
            <span
              aria-hidden="true"
              className={cn(
                "relative inline-flex h-5 w-9 shrink-0 items-center border border-ink transition-colors duration-200",
                isPublished ? "bg-ink" : "bg-transparent",
              )}
            >
              <span
                className={cn(
                  "inline-block size-3 border border-ink transition-transform duration-200",
                  isPublished ? "translate-x-5 bg-white" : "translate-x-1 bg-ink",
                )}
              />
            </span>
          </button>
          {switchBlocked && noContent && (
            <p id={switchReasonId} className="text-xs text-graphite">
              {noContent}
            </p>
          )}
        </>
      )}

      {!isPublished && (canPublish || canSchedule || isScheduled) && (
        <div className="mt-4 flex flex-wrap items-start gap-3">
          {canPublish && (isLate || !isScheduled) && publishButton}
          {canSchedule && (
            <Button
              ref={pickerButtonRef}
              type="button"
              variant="secondary"
              disabledReason={noContent}
              disabled={isBusy}
              aria-expanded={pickerOpen}
              aria-controls={pickerOpen ? pickerId : undefined}
              onClick={togglePicker}
            >
              {isScheduled ? "Change time" : "Schedule"}
            </Button>
          )}
          {canPublish && isScheduled && !isLate && publishButton}
          {isScheduled && (
            <Button
              type="button"
              variant="quiet"
              // It wraps under the first button in the rail, so its label starts on the same edge.
              className="px-0 underline [&>span>span]:justify-start"
              disabled={isBusy}
              loading={running === "unschedule"}
              loadingLabel="Unscheduling"
              onClick={() => run({ kind: "unschedule" })}
            >
              Unschedule
            </Button>
          )}
        </div>
      )}

      {canSchedule && pickerOpen && (
        <div id={pickerId}>
          <SchedulePicker
            className="mt-4 px-0 pb-0"
            value={pickerValue}
            onChange={setPickerValue}
            onConfirm={() => run({ kind: "schedule", at: new Date(pickerValue).toISOString() })}
            onCancel={() => {
              setPickerOpen(false);
              pickerButtonRef.current?.focus();
            }}
            confirmLabel={isScheduled ? "Save time" : "Schedule article"}
            loadingLabel={isScheduled ? "Changing time" : "Scheduling"}
            isSubmitting={running === "schedule"}
            disabled={isBusy || !hasContent}
          />
        </div>
      )}

      {canDelete && (
        <div className="mt-4 border-t border-border pt-2">
          <Button
            ref={deleteButtonRef}
            type="button"
            variant="quiet"
            iconStart={Trash2}
            className="px-0 text-danger"
            disabled={isBusy}
            onClick={() => {
              remove.reset();
              setConfirmDelete(true);
            }}
          >
            Delete article
          </Button>
        </div>
      )}

      <ConfirmModal
        isOpen={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        onConfirm={() => {
          if (!isBusy) remove.mutate();
        }}
        title="Delete this article?"
        description={
          isScheduled
            ? "The article, its history and its scheduled time are removed."
            : "The article and its history are removed."
        }
        irreversible
        confirmLabel="Delete article"
        loadingLabel="Deleting"
        tone="danger"
        isLoading={remove.isPending || remove.isSuccess}
        triggerRef={deleteButtonRef}
        error={
          remove.isError
            ? failureText(remove.error, "The article was not deleted. Check your connection and try again.")
            : null
        }
      />
    </Card>
  );
}
