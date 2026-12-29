"use client";

import { useState, useRef, useCallback, useEffect } from "react";
import { Check, Copy, Eye, History, ImageOff, Loader2, RotateCcw } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { articlesApi, imagesApi } from "@/lib/api";
import { APIError } from "@/lib/api";
import { copyArticle } from "@/lib/copyArticle";
import { failureText } from "@/lib/failureText";
import { refreshContent } from "@/lib/refreshContent";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Modal } from "@/components/ui/Modal";
import { ConfirmModal } from "@/components/ui/ConfirmModal";
import { BlogEditor, BlogEditorHandle, _DOMPURIFY_CONFIG } from "@/components/campaigns/BlogEditor";
import { cn } from "@/lib/utils";
import type { Article, RevisionListItem, RevisionDetail, TextVersion } from "@/lib/types";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { InlineAlert } from "@/components/ui/InlineAlert";
import { FieldError } from "@/components/ui/FieldError";
import { useDocumentTitle } from "@/hooks/useDocumentTitle";
import { useAutosave } from "@/hooks/useAutosave";
import { SaveStatus } from "@/components/ui/SaveStatus";
import { SaveTracker, useLeavePrompt } from "@/lib/saveTracker";
import { Skeleton, SkeletonGroup, SkeletonHeader } from "@/components/ui/Skeleton";
import { articleDisplayStatus } from "@/lib/status";
import { asUtcDate } from "@/lib/utcDate";
import { cancelArticleReads, clashingFields, mergeArticle, pickFields, withAnswer } from "./articleCache";
import { PublishingCard, articlePollDelay } from "./publishing-card";

const BACK_TO_BLOG = { href: "/articles", label: "Back to Blog" };

const META_MAX = 160;
const HISTORY_VISIBLE = 5;

const EMPTY_FIELDS: ArticleFields = {
  title: "",
  excerpt: "",
  metaDescription: "",
  tagsInput: "",
  category: "",
  author: "",
  featuredImageAlt: "",
};

interface ArticleEditorProps {
  articleId: string;
}

// ── helpers ──────────────────────────────────────────────────────────────────

export function relativeDate(iso: string): string {
  const diff = Date.now() - asUtcDate(iso).getTime();
  const minutes = Math.round(diff / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  return `${days}d ago`;
}

/** How a revision came about, in words: "Revision 5, edited". */
export function revisionSourceLabel(source: string): string {
  return { initial: "first version", edit: "edited", restore: "restored" }[source] ?? source;
}

/** "Revision 5, edited". */
export function revisionTitle(revisionNumber: number, source: string): string {
  return `Revision ${revisionNumber}, ${revisionSourceLabel(source)}`;
}

function sourceBadge(source: string) {
  const cls = {
    initial: "bg-transparent border border-[#E5E5E5] text-[#555555]",
    edit: "bg-transparent border border-[#111111] text-[#111111]",
    restore: "bg-[#FFF1B8] border border-[#111111] text-[#111111]",
  }[source] ?? "bg-transparent border border-[#E5E5E5] text-[#555555]";
  return (
    <span className={cn("px-1.5 py-0.5 text-[11px] font-medium first-letter:uppercase inline-block", cls)}>
      {revisionSourceLabel(source)}
    </span>
  );
}

/** True when the html has something to read or see: words, or an image (the server's rule for publishing). */
export function hasContent(html: string): boolean {
  return /<img\b/i.test(html) || html.replace(/<[^>]*>/g, "").replace(/&nbsp;|&#160;/g, " ").trim() !== "";
}

/** The comma-separated tags as a list. */
function parseTags(input: string): string[] {
  return input
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
}

export interface ArticleFields {
  title: string;
  excerpt: string;
  metaDescription: string;
  tagsInput: string;
  category: string;
  author: string;
  featuredImageAlt: string;
}

/** The fields as the article stores them, with their names in a sentence. */
const TEXT_NAMES: Partial<Record<keyof Article, string>> = {
  title: "the title",
  html: "the article text",
  excerpt: "the excerpt",
  meta_description: "the meta description",
  tags: "the tags",
  category: "the category",
  author: "the author",
  featured_image_alt: "the image alt text",
};

/** "the title, the excerpt and the tags" */
function nameFields(keys: readonly (keyof Article)[]): string {
  const names = keys.map((key) => TEXT_NAMES[key] ?? key);
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : (names[0] ?? "");
}

const FIELD_OF: Partial<Record<keyof Article, keyof ArticleFields>> = {
  title: "title",
  excerpt: "excerpt",
  meta_description: "metaDescription",
  tags: "tagsInput",
  category: "category",
  author: "author",
  featured_image_alt: "featuredImageAlt",
};

/** Text changed here and somewhere else: `keys` wait for the user's choice, `stored` is the other version. */
interface Conflict {
  stored: Article;
  keys: (keyof Article)[];
}

/** There is no such article: deleted, or an address that never was one. */
const isMissing = (err: unknown) => err instanceof APIError && (err.status === 404 || err.status === 422);

const isChangedElsewhere = (err: unknown) => err instanceof APIError && err.code === "ARTICLE_CHANGED_ELSEWHERE";

/** The saved article as the fields show it. */
function fieldsOf(article: Article): ArticleFields {
  return {
    title: article.title ?? "",
    excerpt: article.excerpt ?? "",
    metaDescription: article.meta_description ?? "",
    tagsInput: Array.isArray(article.tags) ? article.tags.join(", ") : "",
    category: article.category ?? "",
    author: article.author ?? "",
    featuredImageAlt: article.featured_image_alt ?? "",
  };
}

/**
 * The fields after a newer version of the article was read. `base` is the
 * version they were filled from: a field the user changed since then keeps
 * what they typed, every other one follows the new version.
 */
export function followArticle(fields: ArticleFields, base: Article, next: Article): ArticleFields {
  const before = fieldsOf(base);
  const after = fieldsOf(next);
  const out = { ...fields };
  for (const key of Object.keys(after) as (keyof ArticleFields)[]) {
    const typed = fields[key].trim() !== before[key].trim();
    if (!typed && after[key].trim() !== before[key].trim()) out[key] = after[key];
  }
  return out;
}

/** What an answer to a save can change besides the fields that were sent. */
const SAVE_STAMPS = ["updated_at", "reading_time_minutes"] as const satisfies readonly (keyof Article)[];

/**
 * What the fields change on the saved article (every field but the slug,
 * which asks first). Values are trimmed. An emptied field is sent cleared
 * ("" or no tags), except the title, which an article always keeps.
 */
export function articleChanges(fields: ArticleFields, article: Article): Record<string, unknown> {
  const changes: Record<string, unknown> = {};
  const text: [string, string, string | null | undefined][] = [
    ["title", fields.title, article.title],
    ["excerpt", fields.excerpt, article.excerpt],
    ["meta_description", fields.metaDescription, article.meta_description],
    ["category", fields.category, article.category],
    ["author", fields.author, article.author],
    ["featured_image_alt", fields.featuredImageAlt, article.featured_image_alt],
  ];
  for (const [key, value, saved] of text) {
    const next = value.trim();
    if (!next && key === "title") continue;
    if (next !== (saved ?? "").trim()) changes[key] = next;
  }
  const tags = parseTags(fields.tagsInput);
  const savedTags = Array.isArray(article.tags) ? article.tags : [];
  if (tags.join("\n") !== savedTags.join("\n")) changes.tags = tags;
  return changes;
}

/** The fields a save sent cleared that the saved article still holds. */
export function unclearedFields(patch: Record<string, unknown>, saved: Article): string[] {
  return Object.keys(patch).filter((key) => {
    const sent = patch[key];
    const kept = (saved as unknown as Record<string, unknown>)[key];
    if (sent === "") return typeof kept === "string" && kept.trim() !== "";
    if (Array.isArray(sent) && sent.length === 0) return Array.isArray(kept) && kept.length > 0;
    return false;
  });
}

// ── main component ────────────────────────────────────────────────────────────

export function ArticleEditor({ articleId }: ArticleEditorProps) {
  const addToast = useUIStore((s) => s.addToast);
  const qc = useQueryClient();

  // Set once it was deleted here: the page is on its way to the Blog list, so it is not read again.
  const [isDeleted, setIsDeleted] = useState(false);
  // Deleted in another tab or by an agent while it is open here: the text on screen is the only copy left.
  const [isGone, setIsGone] = useState(false);

  // ── fetch article ──────────────────────────────────────────────────────────
  const {
    data: article,
    isLoading,
    isError,
    error: loadError,
    refetch: refetchArticle,
    isFetching: isFetchingArticle,
    dataUpdatedAt: articleReadAt,
  } = useQuery<Article>({
    queryKey: ["article", articleId],
    queryFn: () => articlesApi.get(articleId),
    staleTime: 30_000,
    // A scheduled article goes out while the page is open: ask when its time comes.
    refetchInterval: (query) => articlePollDelay(query.state.data),
    // Its text and its state can change in another tab: coming back always asks.
    refetchOnWindowFocus: "always",
    // An article that is not there stays away: say so at once.
    retry: (count, err) => !isMissing(err) && count < 3,
    enabled: !isDeleted && !isGone,
  });
  if (article && isError && isMissing(loadError) && !isGone && !isDeleted) setIsGone(true);

  // ── fetch revisions ────────────────────────────────────────────────────────
  const { data: revisionsData } = useQuery({
    queryKey: ["article-revisions", articleId],
    queryFn: () => articlesApi.listRevisions(articleId),
    staleTime: 30_000,
    enabled: !!article && !isGone,
  });

  const revisions = revisionsData?.items ?? [];
  const maxRevNum = revisions.length > 0 ? revisions[0].revision_number : 0;

  const [imageJustReplaced, setImageJustReplaced] = useState(false);

  // ── local form state ──────────────────────────────────────────────────────
  const [fields, setFields] = useState<ArticleFields>(EMPTY_FIELDS);
  const { title, excerpt, metaDescription, tagsInput, category, author, featuredImageAlt } = fields;
  const setField = (key: keyof ArticleFields) => (value: string) => setFields((f) => ({ ...f, [key]: value }));
  const setFeaturedImageAlt = setField("featuredImageAlt");
  const [slug, setSlug] = useState("");
  const [htmlRevision, setHtmlRevision] = useState(0);
  const [savedHtmlRevision, setSavedHtmlRevision] = useState(0);
  // An emptied body is not saved: the article asks for text instead.
  const [bodyEmpty, setBodyEmpty] = useState(false);
  const htmlDirty = htmlRevision !== savedHtmlRevision;

  // ── editor ref ─────────────────────────────────────────────────────────────
  const editorRef = useRef<BlogEditorHandle>(null);
  /** A version of the text the editor has to show; a new object each time. */
  const [bodyToShow, setBodyToShow] = useState<{ html: string } | null>(null);
  useEffect(() => {
    if (bodyToShow) editorRef.current?.setHtml(bodyToShow.html);
  }, [bodyToShow]);

  // ── follow the server ─────────────────────────────────────────────────────
  // `base` is the version the form was filled from. Autosave compares with it,
  // never with the last read: a value changed somewhere else is taken over
  // (or, for text being written here, asked about) and not written back.
  const [base, setBase] = useState<Article | null>(null);
  const [seen, setSeen] = useState<Article | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [conflict, setConflict] = useState<Conflict | null>(null);
  // The version of the text the form is based on, sent with every save of it.
  // Our own save writes it at once: the next save can start before the page renders.
  const textVersion = useRef<TextVersion | null | undefined>(undefined);
  useEffect(() => {
    textVersion.current = base?.text_version;
  }, [base]);

  // The lists still show it, and the button that was pressed may be gone with its card.
  const goneRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!isGone) return;
    refreshContent(qc);
    if (!document.activeElement || document.activeElement === document.body) goneRef.current?.focus();
  }, [isGone, qc]);
  /** An answer that says the article is not there any more. */
  const noteMissing = useCallback((err: unknown): boolean => {
    const missing = err instanceof APIError && err.status === 404;
    if (missing) setIsGone(true);
    return missing;
  }, []);
  // The text that was copied, so leaving the page does not warn about it.
  const [copied, setCopied] = useState<{ version: string; ok: boolean } | null>(null);

  /** Fills the whole form, and the editor, from one version of the article. */
  const showVersion = (version: Article) => {
    setBase(version);
    setFields(fieldsOf(version));
    setSlug(version.slug ?? "");
    setBodyToShow({ html: version.html });
    setSavedHtmlRevision(htmlRevision);
    setBodyEmpty(false);
    setConflict(null);
  };

  // A read during a save can hold the article from before or after it: it
  // waits until the save has its answer.
  if (article && article !== seen && !isSaving) {
    setSeen(article);
    if (!base || base.id !== article.id) {
      showVersion(article);
    } else {
      setFields(followArticle(fields, base, article));
      if (slug.trim() === base.slug && article.slug !== base.slug) setSlug(article.slug);
      const keys = clashingFields(articleChanges(fields, base), base, article);
      if (article.html !== base.html) {
        if (htmlDirty) keys.unshift("html");
        else setBodyToShow({ html: article.html });
      }
      // What clashes stays based on the old version until the user chose.
      setBase({ ...article, ...pickFields(base, keys) });
      setConflict(keys.length > 0 ? { stored: article, keys } : null);
    }
  }

  // ── featured image ─────────────────────────────────────────────────────────
  const [isUploadingFeatured, setIsUploadingFeatured] = useState(false);
  const featuredFileRef = useRef<HTMLInputElement>(null);

  const handleFeaturedImageChange = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !article) return;
    e.target.value = "";
    setIsUploadingFeatured(true);
    try {
      const { url } = await imagesApi.upload(article.client_id, file);
      const answer = await articlesApi.patch(articleId, { featured_image_url: url });
      await cancelArticleReads(qc, articleId);
      mergeArticle(qc, articleId, { ...answer, featured_image_url: url }, ["featured_image_url", "updated_at"]);
      setImageJustReplaced(true);
      addToast("Featured image updated.", "success");
    } catch (err) {
      if (!noteMissing(err)) addToast(err instanceof APIError ? err.message : "Failed to update featured image.", "error");
    } finally {
      setIsUploadingFeatured(false);
    }
  }, [article, articleId, qc, addToast, noteMissing]);

  // ── revision history collapse ──────────────────────────────────────────────
  const [historyExpanded, setHistoryExpanded] = useState(false);
  useEffect(() => { setHistoryExpanded(false); }, [articleId]);

  // ── slug-change dialog ─────────────────────────────────────────────────────
  const [showSlugDialog, setShowSlugDialog] = useState(false);
  const slugInputRef = useRef<HTMLInputElement>(null);

  // ── autosave (s22) ─────────────────────────────────────────────────────────
  // Every field but the slug saves 800 ms after typing stops, and on blur.
  const [tracker] = useState(() => new SaveTracker());
  useLeavePrompt(tracker);
  const [saveError, setSaveError] = useState<string | null>(null);
  // While the article is being deleted nothing is saved; a delete that failed
  // counts up, so what was waiting is saved after all.
  const discardSaves = useRef(false);
  const [discardCount, setDiscardCount] = useState(0);
  const isOpen = useRef(true);
  useEffect(() => {
    isOpen.current = true;
    return () => {
      isOpen.current = false;
    };
  }, []);

  // Text that was changed somewhere else too waits for the user's choice.
  const waits = (key: string) => conflict?.keys.some((k) => k === key) ?? false;
  const changes = Object.fromEntries(
    Object.entries(base ? articleChanges(fields, base) : {}).filter(([key]) => !waits(key)),
  );
  const htmlToSave = htmlDirty && !bodyEmpty && !waits("html");

  /** Ends the conflict: the form keeps its own text, or takes the other one. */
  const settleConflict = (use: "mine" | "other") => {
    if (!conflict) return;
    const { stored, keys } = conflict;
    setBase((prev) => prev && { ...prev, ...pickFields(stored, keys) });
    setConflict(null);
    if (use === "mine") return;
    const other = fieldsOf(stored);
    const names = keys.flatMap((key) => FIELD_OF[key] ?? []);
    setFields((f) => ({ ...f, ...Object.fromEntries(names.map((name) => [name, other[name]])) }));
    if (keys.includes("html")) {
      setBodyToShow({ html: stored.html });
      setSavedHtmlRevision(htmlRevision);
      setBodyEmpty(false);
    }
  };

  /**
   * Takes over the saved fields of an answer, and only those: the rest of it
   * is not on screen yet. Reads that started before it are dropped.
   */
  const takeSaved = async (updated: Article, sent: readonly (keyof Article)[]) => {
    await cancelArticleReads(qc, articleId);
    const keys = [...sent, ...SAVE_STAMPS];
    setBase((prev) => prev && withAnswer(prev, updated, keys));
    mergeArticle(qc, articleId, updated, keys);
    void qc.invalidateQueries({ queryKey: ["article-revisions", articleId] });
    void qc.invalidateQueries({ queryKey: ["articles"] });
  };

  /** Runs one write to the article; a read that it interrupts is made again after it. */
  async function whileSaving<T>(write: () => Promise<T>): Promise<T> {
    const readAgain = qc.isFetching({ queryKey: ["article", articleId] }) > 0;
    setIsSaving(true);
    await cancelArticleReads(qc, articleId);
    try {
      return await write();
    } finally {
      setIsSaving(false);
      if (readAgain && !discardSaves.current) void qc.invalidateQueries({ queryKey: ["article", articleId] });
    }
  }

  /**
   * Saves changes of the text on top of the version they were made on. When
   * another text is stored by now, it is read: changes that go together with
   * it are saved on top of it, and the page takes over the rest. Null when
   * both changed the same: nothing is saved, and the user is asked.
   */
  async function saveText(patch: Record<string, unknown>): Promise<Article | null> {
    const sent = Object.keys(patch) as (keyof Article)[];
    let version = textVersion.current;
    let stored: Article | null = null;
    for (let attempt = 1; ; attempt += 1) {
      try {
        const answer = await articlesApi.patch(articleId, {
          ...patch,
          ...(version != null ? { base_text_version: version } : {}),
        });
        if (stored) {
          // It holds text the form does not show yet. The form follows it next, and only then its version counts.
          await cancelArticleReads(qc, articleId);
          setBase((prev) => prev && { ...prev, ...pickFields(answer, sent) });
          qc.setQueryData(["article", articleId], answer);
          void qc.invalidateQueries({ queryKey: ["article-revisions", articleId] });
          void qc.invalidateQueries({ queryKey: ["articles"] });
          return answer;
        }
        await takeSaved(answer, sent);
        // The next save can start before the page renders. The cache took the version only if it holds the same text.
        const taken = qc.getQueryData<Article>(["article", articleId])?.text_version;
        if (version != null && taken === answer.text_version) textVersion.current = taken;
        return answer;
      } catch (err) {
        if (!base || !isChangedElsewhere(err) || attempt === 3) throw err;
        stored = await articlesApi.get(articleId);
        if (clashingFields(patch, base, stored).length > 0) {
          await cancelArticleReads(qc, articleId);
          qc.setQueryData(["article", articleId], stored);
          return null;
        }
        version = stored.text_version;
      }
    }
  }

  async function saveArticle(): Promise<boolean> {
    if (!article || discardSaves.current) return true;
    const sentRevision = htmlRevision;
    const patch: Record<string, unknown> = { ...changes };
    if (htmlToSave) {
      const html = editorRef.current?.getCurrentHtml() ?? "";
      // DOMPurify sanitization before sending (mirrors BlogEditor's autosave)
      let sanitizedHtml = html;
      if (html) {
        try {
          const { default: DOMPurify } = await import("dompurify");
          sanitizedHtml = DOMPurify.sanitize(html, _DOMPURIFY_CONFIG);
        } catch {
          // DOMPurify not available on server; server will re-sanitize anyway
          sanitizedHtml = html;
        }
      }
      if (sanitizedHtml) patch.html = sanitizedHtml;
    }
    const sentHtml = "html" in patch;
    if (Object.keys(patch).length === 0) return true;
    try {
      const updated = await whileSaving(async () => {
        const answer = await saveText(patch);
        if (answer && sentHtml) setSavedHtmlRevision(sentRevision);
        return answer;
      });
      if (!updated) {
        // The alert at the top asks which text to keep; after leaving the page nobody sees it.
        setSaveError(null);
        if (!isOpen.current) {
          addToast("Your last changes were not saved. The article was changed somewhere else.", "error");
        }
        return false;
      }
      setImageJustReplaced(false);
      // A cleared field the article still holds was not saved.
      if (unclearedFields(patch, updated).length > 0) {
        setSaveError("A cleared field was not saved. Try again.");
        return false;
      }
      setSaveError(null);
      return true;
    } catch (err) {
      setSaveError(noteMissing(err) ? null : failureText(err, "This article was not saved. Check your connection."));
      return false;
    }
  }

  const textOnScreen = `${JSON.stringify(fields)}|${htmlRevision}`;
  const isCopied = isGone && !!copied?.ok && copied.version === textOnScreen;
  const copyText = async () => {
    const ok = await copyArticle(title, editorRef.current?.getCurrentHtml() ?? "");
    setCopied({ version: textOnScreen, ok });
  };

  useAutosave({
    id: "article",
    tracker,
    enabled: !!article && !isGone,
    dirty: (Object.keys(changes).length > 0 || htmlToSave) && !isCopied,
    version: `${JSON.stringify(changes)}|${htmlRevision}|${discardCount}|${base?.text_version ?? ""}`,
    save: saveArticle,
  });
  // The text that waits for a choice counts as not saved: leaving the page
  // asks first, and publishing does not go ahead without it.
  useAutosave({ id: "article-body", tracker, enabled: false, dirty: conflict !== null && !isCopied, version: conflict, save: saveArticle });

  // ── slug: asks first, then saves ───────────────────────────────────────────
  const slugMutation = useMutation({
    mutationFn: (nextSlug: string) =>
      whileSaving(async () => {
        const answer = await articlesApi.patch(articleId, { slug: nextSlug });
        await takeSaved(answer, ["slug"]);
        return answer;
      }),
    onSuccess: (updated) => {
      setSlug(updated.slug);
      addToast("Slug changed.", "success");
    },
    onError: (err) => {
      if (!noteMissing(err)) addToast(err instanceof APIError ? err.message : "The slug was not changed.", "error");
    },
  });

  /** Leaving the slug field with a new slug asks before it is saved. */
  const slugSaving = slugMutation.isPending;
  const savedSlug = base?.slug ?? "";
  const handleSlugBlur = () => {
    if (slugSaving || isGone) return;
    const next = slug.trim();
    if (!next || next === savedSlug) {
      if (!next) setSlug(savedSlug);
      return;
    }
    setShowSlugDialog(true);
  };

  // ── revision preview ───────────────────────────────────────────────────────
  const [previewRevNum, setPreviewRevNum] = useState<number | null>(null);
  const [previewData, setPreviewData] = useState<RevisionDetail | null>(null);
  const [isLoadingPreview, setIsLoadingPreview] = useState(false);
  const [showRestoreDialog, setShowRestoreDialog] = useState(false);
  const [restoreRevNum, setRestoreRevNum] = useState<number | null>(null);

  const openPreview = useCallback(async (revNum: number) => {
    setPreviewRevNum(revNum);
    setIsLoadingPreview(true);
    try {
      const data = await articlesApi.getRevision(articleId, revNum);
      // Sanitize revision HTML client-side before rendering (belt-and-suspenders)
      let safeHtml = data.html;
      try {
        const { default: DOMPurify } = await import("dompurify");
        safeHtml = DOMPurify.sanitize(data.html, _DOMPURIFY_CONFIG);
      } catch {
        // DOMPurify unavailable (SSR) — server-sanitized content is still safe
      }
      setPreviewData({ ...data, html: safeHtml });
    } catch {
      addToast("Failed to load revision preview.", "error");
      setPreviewRevNum(null);
    } finally {
      setIsLoadingPreview(false);
    }
  }, [articleId, addToast]);

  // ── restore mutation ───────────────────────────────────────────────────────
  const restoreMutation = useMutation({
    mutationFn: async (revNum: number) => {
      // What is still being typed goes into the history first.
      await tracker.flushAll();
      return whileSaving(async () => {
        const answer = await articlesApi.restoreRevision(articleId, revNum);
        await cancelArticleReads(qc, articleId);
        showVersion(answer);
        setSeen(answer);
        qc.setQueryData(["article", articleId], answer);
        return answer;
      });
    },
    onSuccess: (_updated, revNum) => {
      void qc.invalidateQueries({ queryKey: ["article-revisions", articleId] });
      void qc.invalidateQueries({ queryKey: ["articles"] });
      // Determine new highest revision
      const newRevisions = qc.getQueryData<{ items: RevisionListItem[] }>(["article-revisions", articleId]);
      const newMax = newRevisions?.items?.[0]?.revision_number ?? revNum;
      addToast(`Restored to revision ${revNum}. Saved as revision ${newMax}.`, "success");
      setPreviewRevNum(null);
      setPreviewData(null);
      setRestoreRevNum(null);
    },
    onError: (err) => {
      if (!noteMissing(err)) addToast(err instanceof APIError ? err.message : "Restore failed.", "error");
    },
  });

  // ── derived state ──────────────────────────────────────────────────────────
  const publishingHeadingRef = useRef<HTMLHeadingElement>(null);
  // The H1 and the tab name show the saved title, not the one being typed.
  const savedTitle = article?.title?.trim() || "Untitled article";

  // The route's metadata cannot read the API (server components must not), so name the tab here.
  useDocumentTitle(article ? savedTitle : null);

  /** Ready to delete: a save under way has ended, and nothing waiting is saved after it. */
  const dropSaves = async () => {
    discardSaves.current = true;
    await tracker.flushAll();
  };
  const resumeSaves = () => {
    discardSaves.current = false;
    setDiscardCount((n) => n + 1);
  };

  // ── loading / error states ────────────────────────────────────────────────
  if (isLoading || isDeleted) {
    return (
      <SkeletonGroup label="Article">
        <SkeletonHeader back />
        <Skeleton className="h-64 w-full" />
      </SkeletonGroup>
    );
  }

  // A later read that fails keeps the editor and what is typed in it, also
  // when the article was deleted by now (`isGone`).
  if (!article) {
    if (isError && isMissing(loadError)) {
      return (
        <div>
          <PageHeader title="This article was not found." back={BACK_TO_BLOG} />
        </div>
      );
    }
    return (
      <div>
        <PageHeader title="Article" back={BACK_TO_BLOG} />
        <InlineAlert
          tone="danger"
          action={{
            children: "Try again",
            onClick: () => void refetchArticle(),
            loading: isFetchingArticle,
            loadingLabel: "Trying again",
          }}
        >
          This article did not load. Check your connection and try again.
        </InlineAlert>
      </div>
    );
  }

  return (
    <div>
      <PageHeader
        title={savedTitle}
        back={BACK_TO_BLOG}
        status={
          isGone ? undefined : (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <StatusBadge domain="article" status={articleDisplayStatus(article).key} />
              <SaveStatus tracker={tracker} />
            </div>
          )
        }
        actions={
          // Below lg the card sits under the whole article.
          isGone ? undefined : (
            <Button
              type="button"
              variant="secondary"
              className="lg:hidden"
              onClick={() => {
                publishingHeadingRef.current?.scrollIntoView({ block: "start" });
                publishingHeadingRef.current?.focus({ preventScroll: true });
              }}
            >
              Publishing options
            </Button>
          )
        }
      />

      {isGone ? (
        <div ref={goneRef} tabIndex={-1} className="mb-6 focus:outline-none">
          <InlineAlert
            tone="act"
            live
            title="This article was deleted somewhere else."
            action={{
              type: "button",
              iconStart: isCopied ? Check : Copy,
              onClick: () => void copyText(),
              children: isCopied ? "Copied" : "Copy the text",
            }}
          >
            {copied && !copied.ok
              ? "Your browser did not allow copying. Select the text below and copy it yourself."
              : isCopied
                ? "The title and the text are copied. You can paste them into a new article."
                : "Nothing is saved here any more. To keep the text, copy it and paste it into a new article."}
          </InlineAlert>
        </div>
      ) : null}

      {saveError && !isGone ? (
        <InlineAlert tone="danger" live={false} className="mb-6">
          {saveError}
        </InlineAlert>
      ) : null}

      {conflict && !isGone ? (
        <InlineAlert tone="act" live title="This article was changed somewhere else." className="mb-6">
          <p>
            {conflict.keys.some((key) => key !== "html")
              ? `Changed in both places: ${nameFields(conflict.keys)}. `
              : null}
            Your text is not saved yet, so nothing was replaced. Which one do you want to keep?
          </p>
          <div className="mt-3 flex flex-wrap gap-3">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => settleConflict("mine")}
            >
              Keep my text
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => settleConflict("other")}
            >
              Load the other text
            </Button>
          </div>
        </InlineAlert>
      ) : null}

      {/* Two-column layout. Leaving a field saves it at once (kit 4.13). */}
      <div className="flex flex-col lg:flex-row gap-8" onBlur={() => void tracker.flushAll()}>
        {/* Main column */}
        <div className="flex-1 min-w-0">
          {/* Title input */}
          <div className="mb-4">
            <input
              type="text"
              value={title}
              onChange={(e) => setField("title")(e.target.value)}
              aria-label="Article title"
              placeholder="Article title"
              className="w-full text-2xl font-semibold text-[#111111] bg-transparent border-0 border-b border-transparent focus:border-b focus:border-[#111111] focus:outline-none py-2 transition-[border-color] duration-150 placeholder:text-graphite"
            />
          </div>

          {/* Blog editor */}
          <div className="border border-[#111111]">
            <BlogEditor
              ref={editorRef}
              initialHtml={article.html}
              campaignId=""
              clientId={article.client_id}
              readOnly={false}
              onContentChange={(empty) => {
                setBodyEmpty(empty);
                setHtmlRevision((r) => r + 1);
              }}
            />
          </div>
          {htmlDirty && bodyEmpty ? <FieldError id="article-body-empty">Add article text to save it.</FieldError> : null}
        </div>

        {/* Right rail */}
        <div className="lg:w-80 shrink-0 space-y-4">
          {isGone ? null : (
            <PublishingCard
              article={article}
              readAt={articleReadAt}
              hasContent={htmlDirty ? !bodyEmpty : hasContent(article.html)}
              tracker={tracker}
              headingRef={publishingHeadingRef}
              onRetryRead={() => void refetchArticle()}
              dropSaves={dropSaves}
              resumeSaves={resumeSaves}
              onDeleted={() => setIsDeleted(true)}
            />
          )}

          {/* Featured image card */}
          <div hidden={isGone} className="border border-[#111111] p-4 space-y-3">
            <h2 className="font-display text-base font-bold text-ink">
              Featured image
            </h2>
            {/* Hidden file input */}
            <input
              ref={featuredFileRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="sr-only"
              aria-hidden="true"
              tabIndex={-1}
              onChange={handleFeaturedImageChange}
            />
            {article.featured_image_url ? (
              <img
                src={article.featured_image_url}
                alt="Current featured image"
                className="w-full aspect-video object-cover border border-[#111111]"
              />
            ) : (
              <div className="w-full aspect-video border border-[#E5E5E5] flex flex-col items-center justify-center gap-2">
                <ImageOff className="size-6 text-[#BBBBBB]" aria-hidden="true" />
                <span className="text-[11px] text-graphite">No featured image</span>
              </div>
            )}
            {/* Alt text input */}
            <div className="space-y-1.5">
              <label
                htmlFor="article-featured-alt"
                className="text-label text-graphite"
              >
                Image alt text
              </label>
              <input
                id="article-featured-alt"
                type="text"
                value={featuredImageAlt}
                onChange={(e) => {
                  setFeaturedImageAlt(e.target.value);
                  setImageJustReplaced(false);
                }}
                placeholder="Describe what the image shows…"
                className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 max-md:min-h-11 transition-[border-color] duration-150 placeholder:text-graphite"
                maxLength={500}
              />
              {imageJustReplaced && (
                <p className="text-[11px] italic text-[#8B4513]">
                  Update after replacing image.
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => featuredFileRef.current?.click()}
              disabled={isUploadingFeatured}
              className={cn(
                "w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 text-sm font-medium",
                "border border-[#111111] hover:bg-[#111111] hover:text-white transition-colors",
                "focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2",
                "disabled:opacity-40 disabled:cursor-not-allowed min-h-[44px]",
              )}
            >
              {isUploadingFeatured && <Loader2 className="size-4 animate-spin" aria-hidden="true" />}
              {isUploadingFeatured
                ? "Uploading..."
                : article.featured_image_url
                  ? "Replace"
                  : "Upload image"}
            </button>
          </div>

          {/* Details card */}
          <div className="border border-[#111111] p-4 space-y-4">
            <h2 className="font-display text-base font-bold text-ink">
              Details
            </h2>

            {/* Slug */}
            <div className="space-y-1.5">
              <label htmlFor="article-slug" className="text-label text-graphite">
                Slug
              </label>
              <input
                ref={slugInputRef}
                id="article-slug"
                type="text"
                value={slug}
                onChange={(e) => setSlug(e.target.value.toLowerCase())}
                onBlur={handleSlugBlur}
                placeholder="article-slug"
                className="w-full font-mono text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 max-md:min-h-11 transition-[border-color] duration-150 placeholder:text-graphite"
              />
            </div>

            {/* Excerpt */}
            <div className="space-y-1.5">
              <label htmlFor="article-excerpt" className="text-label text-graphite">
                Excerpt
              </label>
              <textarea
                id="article-excerpt"
                rows={2}
                value={excerpt}
                onChange={(e) => setField("excerpt")(e.target.value)}
                placeholder="Short summary…"
                className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 resize-none transition-[border-color] duration-150 placeholder:text-graphite"
              />
            </div>

            {/* Meta description with char counter */}
            <div className="space-y-1.5">
              <div className="flex items-baseline justify-between">
                <label htmlFor="article-meta" className="text-label text-graphite">
                  Search description
                </label>
                <span
                  id="article-meta-counter"
                  className={cn(
                    "font-mono text-[11px]",
                    metaDescription.length > META_MAX ? "text-[#8B0000]" : "text-[#555555]",
                  )}
                  aria-live="polite"
                >
                  {metaDescription.length} / {META_MAX}
                </span>
              </div>
              <textarea
                id="article-meta"
                rows={2}
                value={metaDescription}
                onChange={(e) => setField("metaDescription")(e.target.value)}
                aria-describedby="article-meta-counter"
                placeholder="The summary search engines show…"
                className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 resize-none transition-[border-color] duration-150 placeholder:text-graphite"
              />
            </div>

            {/* Tags */}
            <div className="space-y-1.5">
              <label htmlFor="article-tags" className="text-label text-graphite">
                Tags
                <span className="ml-1 font-normal">comma-separated</span>
              </label>
              <input
                id="article-tags"
                type="text"
                value={tagsInput}
                onChange={(e) => setField("tagsInput")(e.target.value)}
                placeholder="seo, marketing, tips"
                className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 max-md:min-h-11 transition-[border-color] duration-150 placeholder:text-graphite"
              />
              {tagsInput && (
                <div className="flex flex-wrap gap-1.5 mt-1.5">
                  {tagsInput.split(",").map((t) => t.trim()).filter(Boolean).map((tag) => (
                    <span key={tag} className="px-2 py-0.5 border border-[#111111] text-[11px] font-medium text-[#111111]">
                      {tag}
                    </span>
                  ))}
                </div>
              )}
            </div>

            {/* Category */}
            <div className="space-y-1.5">
              <label htmlFor="article-category" className="text-label text-graphite">
                Category
              </label>
              <input
                id="article-category"
                type="text"
                value={category}
                onChange={(e) => setField("category")(e.target.value)}
                placeholder="e.g. Marketing"
                className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 max-md:min-h-11 transition-[border-color] duration-150 placeholder:text-graphite"
              />
            </div>

            {/* Author */}
            <div className="space-y-1.5">
              <label htmlFor="article-author" className="text-label text-graphite">
                Author
              </label>
              <input
                id="article-author"
                type="text"
                value={author}
                onChange={(e) => setField("author")(e.target.value)}
                placeholder="e.g. Jane Smith"
                className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 max-md:min-h-11 transition-[border-color] duration-150 placeholder:text-graphite"
              />
            </div>
          </div>

          {/* History card */}
          <div hidden={isGone} className="border border-[#111111] p-4 space-y-3">
            <div className="flex items-center gap-2">
              <History className="size-4 text-[#111111]" aria-hidden="true" />
              <h2 className="font-display text-base font-bold text-ink">
                History
              </h2>
            </div>

            {revisions.length === 0 && (
              <p className="text-[13px] text-[#555555]">No revisions yet.</p>
            )}

            {/* Visible revisions: always show 5 most recent */}
            <div>
              {revisions.slice(0, HISTORY_VISIBLE).map((rev) => {
                const isCurrent = rev.revision_number === maxRevNum;
                return (
                  <div
                    key={rev.revision_number}
                    className="flex items-center gap-2 min-h-[44px]"
                  >
                    <History className="size-3.5 text-[#555555] shrink-0" aria-hidden="true" />
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-[13px] font-semibold text-[#111111]">
                          Rev {rev.revision_number}
                        </span>
                        {sourceBadge(rev.source)}
                      </div>
                      <p className="font-mono text-[11px] text-[#555555]">
                        {relativeDate(rev.created_at)}
                      </p>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        aria-label={`Preview revision ${rev.revision_number}`}
                        onClick={() => openPreview(rev.revision_number)}
                        className="p-1.5 max-md:inline-flex max-md:size-11 max-md:items-center max-md:justify-center text-[#555555] hover:text-[#111111] transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 focus-visible:outline-none"
                      >
                        <Eye className="size-4" aria-hidden="true" />
                      </button>
                      {isCurrent ? (
                        <span className="text-[11px] font-medium text-[#2E4F2E] px-1.5 py-0.5 border border-[#2E4F2E]">
                          Current
                        </span>
                      ) : (
                        <button
                          type="button"
                          aria-label={`Restore revision ${rev.revision_number}`}
                          onClick={() => { setRestoreRevNum(rev.revision_number); setShowRestoreDialog(true); }}
                          disabled={restoreMutation.isPending}
                          className="p-1.5 max-md:inline-flex max-md:size-11 max-md:items-center max-md:justify-center text-[#555555] hover:text-[#111111] transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 focus-visible:outline-none disabled:opacity-40"
                        >
                          <RotateCcw className="size-4" aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Expanded overflow: scrollable area for older revisions */}
            {historyExpanded && revisions.length > HISTORY_VISIBLE && (
              <div className="max-h-[260px] overflow-y-auto border-t border-[#E5E5E5] pt-3 mt-1">
                {revisions.slice(HISTORY_VISIBLE).map((rev) => {
                  const isCurrent = rev.revision_number === maxRevNum;
                  return (
                    <div
                      key={rev.revision_number}
                      className="flex items-center gap-2 min-h-[44px]"
                    >
                      <History className="size-3.5 text-[#555555] shrink-0" aria-hidden="true" />
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="text-[13px] font-semibold text-[#111111]">
                            Rev {rev.revision_number}
                          </span>
                          {sourceBadge(rev.source)}
                        </div>
                        <p className="font-mono text-[11px] text-[#555555]">
                          {relativeDate(rev.created_at)}
                        </p>
                      </div>
                      <div className="flex items-center gap-1 shrink-0">
                        <button
                          type="button"
                          aria-label={`Preview revision ${rev.revision_number}`}
                          onClick={() => openPreview(rev.revision_number)}
                          className="p-1.5 max-md:inline-flex max-md:size-11 max-md:items-center max-md:justify-center text-[#555555] hover:text-[#111111] transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 focus-visible:outline-none"
                        >
                          <Eye className="size-4" aria-hidden="true" />
                        </button>
                        {isCurrent ? (
                          <span className="text-[11px] font-medium text-[#2E4F2E] px-1.5 py-0.5 border border-[#2E4F2E]">
                            Current
                          </span>
                        ) : (
                          <button
                            type="button"
                            aria-label={`Restore revision ${rev.revision_number}`}
                            onClick={() => { setRestoreRevNum(rev.revision_number); setShowRestoreDialog(true); }}
                            disabled={restoreMutation.isPending}
                            className="p-1.5 max-md:inline-flex max-md:size-11 max-md:items-center max-md:justify-center text-[#555555] hover:text-[#111111] transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 focus-visible:outline-none disabled:opacity-40"
                          >
                            <RotateCcw className="size-4" aria-hidden="true" />
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Toggle link */}
            {revisions.length > HISTORY_VISIBLE && (
              <button
                type="button"
                aria-expanded={historyExpanded}
                onClick={() => setHistoryExpanded((v) => !v)}
                className="text-[12px] text-[#555555] hover:text-[#111111] transition-colors underline underline-offset-2 mt-1 max-md:min-h-11 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-1"
              >
                {historyExpanded ? "Show less" : `Show all ${revisions.length} revisions`}
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Slug change confirmation dialog */}
      <ConfirmModal
        isOpen={showSlugDialog && !isGone}
        onClose={() => { setShowSlugDialog(false); setSlug(savedSlug); }}
        onConfirm={() => {
          setShowSlugDialog(false);
          slugMutation.mutate(slug.trim());
        }}
        title="Change the article slug?"
        description={`Existing links to "/${savedSlug}" will break. Customer sites fetching by the old slug will receive a 404. Are you sure you want to change it?`}
        confirmLabel="Change slug"
        confirmVariant="danger"
        triggerRef={slugInputRef}
      />

      {/* Revision preview modal */}
      <Modal
        isOpen={previewRevNum !== null && !isGone}
        onClose={() => { setPreviewRevNum(null); setPreviewData(null); }}
        title={previewData ? revisionTitle(previewData.revision_number, previewData.source) : "Loading revision"}
        className="max-w-3xl"
      >
        {isLoadingPreview && (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="size-6 animate-spin text-[#555555]" aria-hidden="true" />
          </div>
        )}
        {previewData && !isLoadingPreview && (
          <div className="space-y-4">
            <div className="flex items-center gap-3 pb-3 border-b border-[#E5E5E5]">
              {sourceBadge(previewData.source)}
              <span className="font-mono text-[11px] text-[#555555]">
                {new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" }).format(
                  asUtcDate(previewData.created_at),
                )}
              </span>
            </div>
            <h3 className="font-display text-lg font-bold text-[#111111]">{previewData.title}</h3>
            {/* Sanitized preview */}
            <div
              className="prose prose-sm max-w-none prose-headings:font-display prose-headings:text-ink prose-a:text-ink border border-[#E5E5E5] p-4 max-h-[400px] overflow-y-auto"
              // eslint-disable-next-line react/no-danger
              dangerouslySetInnerHTML={{ __html: previewData.html }}
            />
            {previewRevNum !== null && previewRevNum !== maxRevNum && (
              <div data-modal-actions className="flex justify-end pt-2">
                <button
                  type="button"
                  onClick={() => {
                    setShowRestoreDialog(true);
                    setRestoreRevNum(previewRevNum);
                    setPreviewRevNum(null);
                    setPreviewData(null);
                  }}
                  className={cn(
                    "inline-flex items-center gap-2 px-5 py-2.5 bg-[#111111] text-white text-sm font-medium",
                    "shadow-[4px_4px_0px_0px_#111111] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all",
                    "focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2",
                  )}
                >
                  Restore this version
                </button>
              </div>
            )}
          </div>
        )}
      </Modal>

      {/* Restore confirmation dialog */}
      <ConfirmModal
        isOpen={showRestoreDialog && !isGone}
        onClose={() => { setShowRestoreDialog(false); setRestoreRevNum(null); }}
        onConfirm={() => {
          if (restoreRevNum !== null) restoreMutation.mutate(restoreRevNum);
          setShowRestoreDialog(false);
        }}
        title="Restore this revision?"
        description={`This will create a new revision with the content from revision ${restoreRevNum}. The current version will be preserved in history.`}
        confirmLabel="Restore"
        confirmVariant="primary"
        isLoading={restoreMutation.isPending}
      />
    </div>
  );
}
