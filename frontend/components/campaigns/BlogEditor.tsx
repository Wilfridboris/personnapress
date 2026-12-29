"use client";

import { forwardRef, useId, useImperativeHandle, useState, useEffect, useRef, useCallback } from "react";
import { useEditor, EditorContent, useEditorState, type Editor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import Image from "@tiptap/extension-image";
import type { Config } from "dompurify";
import { Bold, Italic, Heading2, ImagePlus, Link2, Loader2, PenLine, Quote, RotateCcw, Trash2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { campaignsApi, imagesApi } from "@/lib/api";
import { useUIStore } from "@/lib/stores/useUIStore";
import { Modal } from "@/components/ui/Modal";
import { FieldError } from "@/components/ui/FieldError";
import { useAutosave } from "@/hooks/useAutosave";
import type { Campaign } from "@/lib/types";

export interface BlogEditorHandle {
  getCurrentHtml: () => string;
  /** Shows another version of the article. Not an edit: nothing is saved, and Undo does not bring the old one back. */
  setHtml: (html: string) => void;
  isDirty: boolean;
}

/**
 * The editor while it can be used. TipTap ends an editor whose first render
 * React did not keep, and one whose page was left; any use of it then throws.
 */
function usable(editor: Editor | null): Editor | null {
  return editor && !editor.isDestroyed ? editor : null;
}

/** Nothing to read or see: no words and no image (the server's rule for what can be published). */
function isBodyEmpty(editor: Editor): boolean {
  if (editor.isEmpty) return true;
  if (editor.getText().trim() !== "") return false;
  let hasImage = false;
  editor.state.doc.descendants((node) => {
    if (node.type.name === "image") hasImage = true;
    return !hasImage;
  });
  return !hasImage;
}

interface BlogEditorProps {
  initialHtml: string;
  /**
   * The Campaign whose article this is. When set (and not read-only), every
   * edit autosaves to its `blog_html` (s22). Empty for an editor whose page
   * saves the html itself (the article editor).
   */
  campaignId: string;
  /** Client ID required for image uploads. */
  clientId: string;
  readOnly?: boolean;
  /** Told after each edit (and whether the article is now empty), for a page that saves the html itself. */
  onContentChange?: (empty: boolean) => void;
  /** Told after an autosave to the Campaign, with the Campaign the server returned. */
  onSaved?: (campaign: Campaign) => void;
}

const PLACEHOLDER = "Write your article here.";

// Allowed tags/attrs mirror the backend _ALLOWED_TAGS / _ALLOWED_ATTRS in html_sanitize.py.
// Keep these two lists in sync whenever the backend allowlist changes.
// Note: widening ALLOWED_TAGS here only prevents the save-sanitizer from double-stripping
// API-authored content; it does NOT make these elements authorable in the Tiptap editor
// (table, h5, h6, hr, s are not enabled as Tiptap extensions — that is a separate follow-up).
// DATA-LOSS RISK: If a user opens an API-authored article containing <table> (or other
// Tiptap-unregistered nodes) in this editor, Tiptap serialises its prosemirror document on
// save — which has no table node schema — and the table content will be silently lost.
// A guard preventing the editor from clobbering API-authored tables is tracked in
// deferred-work.md and must ship as a near-term follow-up to this story.
export const _DOMPURIFY_CONFIG: Config = {
  ALLOWED_TAGS: [
    "h1", "h2", "h3", "h4", "h5", "h6",
    "p", "ul", "ol", "li", "strong", "em", "a", "br", "blockquote", "code", "pre",
    "img", "figure", "figcaption",
    // Table family
    "table", "thead", "tbody", "tr", "td", "th", "caption",
    // Inline semantics
    "s", "del",
    // Section separator
    "hr",
  ],
  ALLOWED_ATTR: ["href", "title", "rel", "target", "src", "alt", "width", "height",
    // Table cell attributes
    "colspan", "rowspan", "align", "scope",
  ],
  FORBID_ATTR: ["style", "srcset", "onerror", "onload", "onclick"],
};

const _SAFE_URL_PREFIXES = ["http://", "https://", "mailto:", "/", "#", "./", "../"];
function isValidLinkUrl(url: string): boolean {
  const t = url.trim();
  return t.length > 0 && _SAFE_URL_PREFIXES.some((p) => t.startsWith(p));
}

// ── Image dialog state ────────────────────────────────────────────────────────

type ImageDialogMode = "insert" | "replace" | "edit-alt";

interface ImageDialogState {
  open: boolean;
  mode: ImageDialogMode;
  file: File | null;
  altText: string;
  caption: string;
  isUploading: boolean;
}

const CLOSED_DIALOG: ImageDialogState = {
  open: false,
  mode: "insert",
  file: null,
  altText: "",
  caption: "",
  isUploading: false,
};

// ── Link dialog state ─────────────────────────────────────────────────────────

interface LinkDialogState {
  open: boolean;
  url: string;
  nofollow: boolean;
}

const CLOSED_LINK_DIALOG: LinkDialogState = { open: false, url: "", nofollow: true };

const BlogEditor = forwardRef<BlogEditorHandle, BlogEditorProps>(
  ({ initialHtml, campaignId, clientId, readOnly = false, onContentChange, onSaved }, ref) => {
    // Each edit bumps the revision; the saved revision is the last one stored.
    const [revision, setRevision] = useState(0);
    const [savedRevision, setSavedRevision] = useState(0);
    const isDirty = revision !== savedRevision;
    // An emptied article is not saved (and is not a failed save): it asks for text.
    const [empty, setEmpty] = useState(false);
    const emptyMessageId = useId();
    // Read by the editor's update handler, which is created once.
    const onContentChangeRef = useRef(onContentChange);
    useEffect(() => {
      onContentChangeRef.current = onContentChange;
    });
    const [dialog, setDialog] = useState<ImageDialogState>(CLOSED_DIALOG);
    const addToast = useUIStore((s) => s.addToast);
    const fileInputRef = useRef<HTMLInputElement>(null);
    const fileInputModeRef = useRef<ImageDialogMode>("insert");
    const altInputRef = useRef<HTMLInputElement>(null);
    const confirmBtnRef = useRef<HTMLButtonElement>(null);
    const linkUrlInputRef = useRef<HTMLInputElement>(null);
    const [linkDialog, setLinkDialog] = useState<LinkDialogState>(CLOSED_LINK_DIALOG);

    const editor = useEditor({
      immediatelyRender: true,
      extensions: [
        StarterKit.configure({
          horizontalRule: false,
          strike: false,
          link: { openOnClick: false, HTMLAttributes: { class: "underline" } },
        }),
        Image.configure({ inline: false, allowBase64: false }),
      ],
      content: initialHtml,
      editable: !readOnly,
      editorProps: {
        attributes: {
          role: "textbox",
          "aria-multiline": "true",
          "aria-label": "Edit article content",
          "aria-placeholder": PLACEHOLDER,
          class: cn(
            "prose prose-sm max-w-none",
            "prose-headings:font-display prose-headings:text-ink prose-headings:font-bold",
            "prose-a:text-ink prose-a:underline",
            "prose-strong:text-ink prose-blockquote:border-l-ink prose-blockquote:text-graphite",
            "prose-img:border prose-img:border-border prose-img:my-4",
            "max-md:prose-table:block max-md:prose-table:overflow-x-auto max-md:break-words",
            "focus:outline-none min-h-[300px] max-md:min-h-[200px] max-md:text-base px-6 py-6",
          ),
        },
        handlePaste(_, event) {
          const items = event.clipboardData?.items;
          if (!items) return false;
          const imageItems = Array.from(items).filter((item) => item.type.startsWith("image/"));
          if (imageItems.length === 0) return false;
          event.preventDefault();
          if (imageItems.length > 1) {
            addToast("Only the first image was inserted; paste one at a time.", "info");
          }
          const file = imageItems[0].getAsFile();
          if (file) openImageDialog("insert", file);
          return true;
        },
        handleDrop(_, event) {
          const files = event.dataTransfer?.files;
          if (!files || files.length === 0) return false;
          const file = files[0];
          if (!file || !file.type.startsWith("image/")) return false;
          event.preventDefault();
          if (files.length > 1) {
            addToast("Only the first image was inserted; drop one at a time.", "info");
          }
          openImageDialog("insert", file);
          return true;
        },
      },
      onUpdate: ({ editor: updated }) => {
        const isEmpty = isBodyEmpty(updated);
        setEmpty(isEmpty);
        setRevision((r) => r + 1);
        onContentChangeRef.current?.(isEmpty);
      },
    });

    // A text to show that came while there was no usable editor: the next one takes it.
    const waitingHtml = useRef<string | null>(null);
    const showHtml = (target: Editor, html: string) => {
      waitingHtml.current = null;
      target.chain().setMeta("addToHistory", false).setContent(html, { emitUpdate: false }).run();
    };
    useEffect(() => {
      const target = usable(editor);
      if (target && waitingHtml.current !== null) showHtml(target, waitingHtml.current);
    }, [editor]);

    useImperativeHandle(ref, () => ({
      getCurrentHtml: () => waitingHtml.current ?? usable(editor)?.getHTML() ?? "",
      setHtml: (html) => {
        const target = usable(editor);
        if (target) showHtml(target, html);
        else waitingHtml.current = html;
      },
      isDirty,
    }));

    const editorState = useEditorState({
      editor,
      selector: (ctx) => {
        const live = usable(ctx.editor);
        return {
          isBold:       live?.isActive("bold") ?? false,
          isItalic:     live?.isActive("italic") ?? false,
          isLink:       live?.isActive("link") ?? false,
          isH2:         live?.isActive("heading", { level: 2 }) ?? false,
          isH3:         live?.isActive("heading", { level: 3 }) ?? false,
          isBlockquote: live?.isActive("blockquote") ?? false,
          isImage:      live?.isActive("image") ?? false,
          canUndo:      live?.can().undo() ?? false,
          isBlank:      live?.isEmpty ?? false,
        };
      },
    });

    /** Starts a formatting command where the cursor is; undefined when there is no usable editor. */
    const command = () => usable(editor)?.chain().focus();

    // ── Image dialog helpers ───────────────────────────────────────────────────

    const openImageDialog = useCallback((mode: ImageDialogMode, file: File | null = null) => {
      let currentAlt = "";
      const live = usable(editor);
      if (mode === "edit-alt" && live) {
        // getAttributes is safe at any cursor position; nodeAt(selection.from) can return null at node boundaries.
        currentAlt = (live.getAttributes("image").alt as string | undefined) ?? "";
      }
      setDialog({
        open: true,
        mode,
        file,
        altText: currentAlt,
        caption: "",
        isUploading: false,
      });
    }, [editor]);

    const closeDialog = useCallback(() => {
      setDialog(CLOSED_DIALOG);
    }, []);

    const handleImageConfirm = useCallback(async () => {
      if (!usable(editor)) return;

      if (dialog.mode === "edit-alt") {
        // Just update alt attribute on the selected node
        usable(editor)?.chain().focus().updateAttributes("image", { alt: dialog.altText }).run();
        closeDialog();
        return;
      }

      if (!dialog.file) return;

      setDialog((d) => ({ ...d, isUploading: true }));
      try {
        const { url } = await imagesApi.upload(clientId, dialog.file);
        if (dialog.mode === "replace") {
          // Update the currently selected image node
          usable(editor)?.chain().focus().updateAttributes("image", { src: url, alt: dialog.altText }).run();
        } else {
          // Insert new image (with optional figure+figcaption)
          if (dialog.caption.trim()) {
            usable(editor)?.chain().focus().insertContent(
              `<figure><img src="${url}" alt="${dialog.altText.replace(/"/g, "&quot;")}"><figcaption>${dialog.caption.replace(/</g, "&lt;").replace(/>/g, "&gt;")}</figcaption></figure>`
            ).run();
          } else {
            usable(editor)?.chain().focus().setImage({ src: url, alt: dialog.altText }).run();
          }
        }
        closeDialog();
      } catch (err) {
        addToast(err instanceof Error ? err.message : "Image upload failed.", "error");
        closeDialog();
      }
    }, [editor, dialog, clientId, addToast, closeDialog]);

    const handleFilePickerChange = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      if (!file) return;
      // Reset input so the same file can be picked again
      e.target.value = "";
      // Use the mode captured at button-click time, not re-evaluated here
      openImageDialog(fileInputModeRef.current, file);
    }, [openImageDialog]);

    const handleInsertImageClick = useCallback(() => {
      fileInputModeRef.current = "insert";
      fileInputRef.current?.click();
    }, []);

    const handleReplaceImageClick = useCallback(() => {
      fileInputModeRef.current = "replace";
      fileInputRef.current?.click();
    }, []);

    // ── Link dialog helpers ───────────────────────────────────────────────────

    const openLinkDialog = useCallback(() => {
      const live = usable(editor);
      if (!live) return;
      const attrs = live.getAttributes("link");
      const currentRel = (attrs.rel as string | undefined) ?? "";
      setLinkDialog({
        open: true,
        url: (attrs.href as string | undefined) ?? "",
        nofollow: !currentRel || currentRel.includes("nofollow"),
      });
    }, [editor]);

    const closeLinkDialog = useCallback(() => {
      setLinkDialog(CLOSED_LINK_DIALOG);
    }, []);

    const handleLinkConfirm = useCallback(() => {
      const live = usable(editor);
      if (!live || !isValidLinkUrl(linkDialog.url)) return;
      live.chain().focus().extendMarkRange("link").setLink({
        href: linkDialog.url.trim(),
        rel: linkDialog.nofollow ? "nofollow noopener noreferrer" : "noopener noreferrer",
        target: linkDialog.nofollow ? "_blank" : undefined,
      }).run();
      closeLinkDialog();
    }, [editor, linkDialog, closeLinkDialog]);

    // ── Autosave (s22) ───────────────────────────────────────────────────────

    /** Saves the html to the Campaign; an empty article is never sent. */
    async function saveToCampaign(): Promise<boolean> {
      // Not reached while empty (autosave waits for text); nothing to send.
      const live = usable(editor);
      if (!live || live.isEmpty) return true;
      const html = live.getHTML();
      const sent = revision;
      let sanitized = html;
      try {
        const { default: DOMPurify } = await import("dompurify");
        sanitized = DOMPurify.sanitize(html, _DOMPURIFY_CONFIG);
      } catch {
        // DOMPurify not available; the server sanitizes the html again anyway.
        sanitized = html;
      }
      const campaign = await campaignsApi.patch(campaignId, { blog_html: sanitized });
      setSavedRevision(sent);
      onSaved?.(campaign);
      return true;
    }

    // Only a Campaign's article saves here; the article editor saves its own.
    const savesHere = !!campaignId;
    const showEmptyMessage = savesHere && !readOnly && isDirty && empty;
    const { flush: flushArticle } = useAutosave({
      id: "campaign-article",
      enabled: !readOnly,
      dirty: savesHere && isDirty && !empty,
      version: revision,
      save: saveToCampaign,
    });

    const isImageActive = editorState?.isImage ?? false;

    return (
      <div>
        {/* Hidden file input for image picker */}
        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          className="sr-only"
          aria-hidden="true"
          tabIndex={-1}
          onChange={handleFilePickerChange}
        />

        {!readOnly && editor && (
          <div
            // data-editor-toolbar: a mobile scroll box around the editor measures
            // this bar into --editor-toolbar-height for its scroll padding. The
            // toolbar's own buttons are moved out of that band by the same amount,
            // so focusing one never scrolls the box (WCAG 2.4.11).
            // On phones each button is 44 px and the bar wraps, so none is out of view.
            data-editor-toolbar=""
            className="flex items-center gap-1 px-4 py-2 border-b border-border max-md:flex-wrap max-md:gap-0 max-md:p-1 max-md:[&_button]:inline-flex max-md:[&_button]:size-11 max-md:[&_button]:items-center max-md:[&_button]:justify-center max-md:sticky max-md:top-0 max-md:z-10 max-md:bg-paper max-md:[&_*]:scroll-mt-[calc(var(--editor-toolbar-height,0px)*-1)] max-md:[&_*]:scroll-mb-[var(--editor-toolbar-height,0px)]"
            role="toolbar"
            aria-label="Text formatting"
          >
            <button
              type="button"
              aria-label="Toggle bold"
              onClick={() => command()?.toggleBold().run()}
              className={cn(
                "p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink",
                editorState?.isBold && "bg-highlighter",
              )}
            >
              <Bold size={16} aria-hidden="true" />
            </button>
            <button
              type="button"
              aria-label="Toggle italic"
              onClick={() => command()?.toggleItalic().run()}
              className={cn(
                "p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink",
                editorState?.isItalic && "bg-highlighter",
              )}
            >
              <Italic size={16} aria-hidden="true" />
            </button>
            <button
              type="button"
              aria-label="Insert or edit link"
              onClick={openLinkDialog}
              className={cn(
                "p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink",
                editorState?.isLink && "bg-highlighter",
              )}
            >
              <Link2 size={16} aria-hidden="true" />
            </button>
            <button
              type="button"
              aria-label="Toggle heading 2"
              onClick={() => command()?.toggleHeading({ level: 2 }).run()}
              className={cn(
                "p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink",
                editorState?.isH2 && "bg-highlighter",
              )}
            >
              <Heading2 size={16} aria-hidden="true" />
            </button>
            <button
              type="button"
              aria-label="Toggle heading 3"
              onClick={() =>
                command()?.toggleHeading({ level: 3 }).run()
              }
              className={cn(
                "p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink",
                editorState?.isH3 && "bg-highlighter",
              )}
            >
              <span className="text-xs font-bold">H3</span>
            </button>
            <button
              type="button"
              aria-label="Toggle blockquote"
              onClick={() => command()?.toggleBlockquote().run()}
              className={cn(
                "p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink",
                editorState?.isBlockquote && "bg-highlighter",
              )}
            >
              <Quote size={16} aria-hidden="true" />
            </button>
            <button
              type="button"
              aria-label="Undo"
              onClick={() => command()?.undo().run()}
              disabled={!editorState?.canUndo}
              className="p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink disabled:opacity-40"
            >
              <RotateCcw size={16} aria-hidden="true" />
            </button>

            {/* Image toolbar section */}
            <div className="ml-1 pl-1 border-l border-border flex items-center gap-1 max-md:ml-0 max-md:gap-0 max-md:border-l-0 max-md:pl-0">
              <button
                type="button"
                aria-label="Insert image"
                onClick={handleInsertImageClick}
                className={cn(
                  "p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink",
                  isImageActive && "bg-highlighter",
                )}
              >
                <ImagePlus size={16} aria-hidden="true" />
              </button>

              {/* Selected-image actions — only visible when an image node is selected */}
              {isImageActive && (
                <>
                  <button
                    type="button"
                    aria-label="Replace image"
                    onClick={handleReplaceImageClick}
                    className="p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink"
                  >
                    <ImagePlus size={16} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    aria-label="Edit alt text"
                    onClick={() => openImageDialog("edit-alt", null)}
                    className="p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink"
                  >
                    <PenLine size={16} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    aria-label="Remove image"
                    onClick={() => command()?.deleteSelection().run()}
                    className="p-1.5 text-sm font-mono hover:bg-border transition-colors focus-visible:ring-2 focus-visible:ring-ink"
                  >
                    <Trash2 size={16} aria-hidden="true" />
                  </button>
                </>
              )}
            </div>
          </div>
        )}

        {/* Leaving the article saves it at once (kit 4.13), not after the 800 ms wait. */}
        <div className="relative" onBlur={savesHere ? () => void flushArticle() : undefined}>
          {!readOnly && editorState?.isBlank && (
            // On the first line of the text (the editor's own padding).
            <p aria-hidden="true" className="pointer-events-none absolute left-6 top-6 text-sm text-graphite max-md:text-base">
              {PLACEHOLDER}
            </p>
          )}
          <EditorContent editor={editor} />
        </div>
        {showEmptyMessage && <FieldError id={emptyMessageId} className="px-6">Add article text to save it.</FieldError>}

        {/* Image upload / alt-text dialog */}
        <Modal
          isOpen={dialog.open}
          onClose={closeDialog}
          title={
            dialog.mode === "edit-alt"
              ? "Edit alt text"
              : dialog.mode === "replace"
              ? "Replace image"
              : "Insert image"
          }
          initialFocusRef={altInputRef}
        >
          <div className="space-y-4">
            {dialog.mode !== "edit-alt" && dialog.file && (
              <p className="text-sm text-[#555555] font-mono truncate">{dialog.file.name}</p>
            )}

            <div className="space-y-1.5">
              <label htmlFor="image-alt" className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]">
                Alt text
              </label>
              <input
                ref={altInputRef}
                id="image-alt"
                type="text"
                value={dialog.altText}
                onChange={(e) => setDialog((d) => ({ ...d, altText: e.target.value }))}
                placeholder="Describes the image for screen readers and search engines."
                className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 transition-[border-color] duration-150 placeholder:text-graphite"
              />
              <p className="text-[11px] text-graphite">Describes the image for screen readers and search engines.</p>
            </div>

            {dialog.mode === "insert" && (
              <div className="space-y-1.5">
                <label htmlFor="image-caption" className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]">
                  Caption <span className="normal-case font-normal text-graphite">optional</span>
                </label>
                <input
                  id="image-caption"
                  type="text"
                  value={dialog.caption}
                  onChange={(e) => setDialog((d) => ({ ...d, caption: e.target.value }))}
                  placeholder="Image caption…"
                  className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 transition-[border-color] duration-150 placeholder:text-graphite"
                />
              </div>
            )}

            <div data-modal-actions className="flex items-center justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={closeDialog}
                disabled={dialog.isUploading}
                className="px-4 py-2 text-sm font-medium text-[#555555] hover:text-[#111111] transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 disabled:opacity-40 min-h-[44px]"
              >
                Cancel
              </button>
              <button
                ref={confirmBtnRef}
                type="button"
                onClick={handleImageConfirm}
                disabled={!dialog.altText.trim() || dialog.isUploading}
                className={cn(
                  "inline-flex items-center gap-2 px-4 py-2 bg-[#111111] text-white text-sm font-medium",
                  "shadow-[4px_4px_0px_0px_#111111] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all",
                  "focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2",
                  "disabled:opacity-40 disabled:shadow-none disabled:cursor-not-allowed min-h-[44px]",
                )}
              >
                {dialog.isUploading && <Loader2 size={14} className="animate-spin" aria-hidden="true" />}
                {dialog.mode === "edit-alt" ? "Update alt text" : dialog.mode === "replace" ? "Replace image" : "Insert image"}
              </button>
            </div>
          </div>
        </Modal>

        {/* Link insert / edit dialog */}
        <Modal
          isOpen={linkDialog.open}
          onClose={closeLinkDialog}
          title={editorState?.isLink ? "Edit link" : "Insert link"}
          initialFocusRef={linkUrlInputRef}
        >
          <div className="space-y-4">
            <div className="space-y-1.5">
              <label
                htmlFor="link-url"
                className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]"
              >
                URL
              </label>
              <input
                ref={linkUrlInputRef}
                id="link-url"
                type="url"
                value={linkDialog.url}
                onChange={(e) => setLinkDialog((d) => ({ ...d, url: e.target.value }))}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && isValidLinkUrl(e.currentTarget.value)) handleLinkConfirm();
                }}
                placeholder="https://example.com"
                className="w-full text-sm text-[#111111] bg-transparent border-b border-[#E5E5E5] focus:border-[#111111] focus:outline-none py-1.5 transition-[border-color] duration-150 placeholder:text-graphite"
              />
            </div>

            <div className="space-y-1.5">
              <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[#555555]">
                Link type
              </span>
              <div className="flex border border-[#E5E5E5]" role="group" aria-label="Link type">
                <button
                  type="button"
                  aria-pressed={linkDialog.nofollow}
                  onClick={() => setLinkDialog((d) => ({ ...d, nofollow: true }))}
                  className={cn(
                    "flex-1 py-2 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2",
                    linkDialog.nofollow
                      ? "bg-[#111111] text-white"
                      : "text-[#555555] hover:text-[#111111]",
                  )}
                >
                  Nofollow
                </button>
                <button
                  type="button"
                  aria-pressed={!linkDialog.nofollow}
                  onClick={() => setLinkDialog((d) => ({ ...d, nofollow: false }))}
                  className={cn(
                    "flex-1 py-2 text-sm font-medium border-l border-[#E5E5E5] transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2",
                    !linkDialog.nofollow
                      ? "bg-[#111111] text-white"
                      : "text-[#555555] hover:text-[#111111]",
                  )}
                >
                  Dofollow
                </button>
              </div>
              <p className="text-[11px] text-graphite">
                {linkDialog.nofollow
                  ? "Does not pass SEO ranking authority to the linked page."
                  : "Passes SEO ranking authority to the linked page."}
              </p>
            </div>

            <div data-modal-actions className="flex items-center justify-between pt-2">
              {editorState?.isLink && (
                <button
                  type="button"
                  onClick={() => {
                    command()?.unsetLink().run();
                    closeLinkDialog();
                  }}
                  className="px-3 py-2 text-sm font-medium text-[#555555] hover:text-[#111111] transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 min-h-[44px]"
                >
                  Remove link
                </button>
              )}
              <div
                className={cn(
                  "flex items-center gap-3 max-md:[&>button]:flex-1 max-md:[&>button]:justify-center",
                  !editorState?.isLink && "ml-auto",
                )}
              >
                <button
                  type="button"
                  onClick={closeLinkDialog}
                  className="px-4 py-2 text-sm font-medium text-[#555555] hover:text-[#111111] transition-colors focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2 min-h-[44px]"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleLinkConfirm}
                  disabled={!isValidLinkUrl(linkDialog.url)}
                  className={cn(
                    "inline-flex items-center gap-2 px-4 py-2 bg-[#111111] text-white text-sm font-medium",
                    "shadow-[4px_4px_0px_0px_#111111] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all",
                    "focus-visible:ring-2 focus-visible:ring-[#111111] focus-visible:ring-offset-2",
                    "disabled:opacity-40 disabled:shadow-none disabled:cursor-not-allowed min-h-[44px]",
                  )}
                >
                  {editorState?.isLink ? "Update link" : "Insert link"}
                </button>
              </div>
            </div>
          </div>
        </Modal>
      </div>
    );
  },
);

BlogEditor.displayName = "BlogEditor";

export { BlogEditor };
