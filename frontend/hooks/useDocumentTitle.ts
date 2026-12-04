"use client";

import { useEffect } from "react";

/**
 * Names the browser tab "{title} | PersonnaPress" from a client component, for
 * pages whose title is only known on the client (route metadata cannot read
 * the API). Pass null or an empty string to leave the route's title alone.
 * On unmount or change, the previous title comes back only if the tab still
 * shows the one set here, so a newer page's title is never overwritten.
 */
export function useDocumentTitle(title: string | null | undefined): void {
  useEffect(() => {
    if (!title) return;
    const previous = document.title;
    const next = `${title} | PersonnaPress`;
    document.title = next;
    return () => {
      if (document.title === next) document.title = previous;
    };
  }, [title]);
}
