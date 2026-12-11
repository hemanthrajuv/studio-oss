// SPDX-License-Identifier: AGPL-3.0-or-later
"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { SignedUrl } from "@/lib/api/types";

// Signed URLs last an hour; keep each for 50 minutes so a page left open re-signs before expiry.
const cache = new Map<string, { url: string; until: number }>();
const pending = new Map<string, Promise<string>>();

function signed(id: string): Promise<string> {
  const hit = cache.get(id);
  if (hit && hit.until > Date.now()) return Promise.resolve(hit.url);
  let p = pending.get(id);
  if (!p) {
    p = api
      .get<SignedUrl>(`/assets/${encodeURIComponent(id)}/url`)
      .then((r) => {
        cache.set(id, { url: r.url, until: Date.now() + 50 * 60_000 });
        return r.url;
      })
      .finally(() => pending.delete(id));
    pending.set(id, p);
  }
  return p;
}

/** A stored picture (generation output, reference, plate) by its media id, through a signed URL. */
export function MediaImg({ id, alt, placeholder }: { id: string | null | undefined; alt: string; placeholder?: string }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    setUrl(null);
    if (id) signed(id).then((u) => live && setUrl(u), () => live && setUrl(null));
    return () => {
      live = false;
    };
  }, [id]);
  if (!url) return <span className="ph">{placeholder ?? ""}</span>;
  // eslint-disable-next-line @next/next/no-img-element -- signed same-origin media, not a static asset
  return <img src={url} alt={alt} />;
}
