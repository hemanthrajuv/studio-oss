// SPDX-License-Identifier: AGPL-3.0-or-later
// What never leaves the web server in telemetry: the same deny list as the API (apps/api/studio/telemetry/scrub.py).
// - keys naming a secret or personal detail (password, token, cookie, authorization, email, ...) lose their value;
// - HTTP header attributes are dropped whole; URLs lose their query string and token-like path segments
//   (invitation, share and reset links carry their token in the path);
// - any text value is cleaned of bearer tokens, Studio API tokens (`stu_...`), vendor keys (`sk-...`) and emails.

export const REDACTED = "[redacted]";
const DENY_KEY = /pass(word|wd)?|secret|token|cookie|authori[sz]ation|api[_-]?key|session|csrf|e-?mail|credential|private[_-]?key|dsn/i;
const DROP_PREFIXES = ["http.request.header.", "http.response.header."];
const URL_KEYS = new Set(["http.url", "url.full", "http.target", "url.path", "url.query", "http.request.uri", "next.route", "next.rsc"]);
// keys that only name things, never hold them (OTel semantic conventions)
const SAFE_KEYS = new Set(["http.route", "db.system", "db.name", "db.operation", "rpc.method"]);

const PATTERNS: [RegExp, string][] = [
  [/\bbearer\s+[A-Za-z0-9._~+/=-]+/gi, `Bearer ${REDACTED}`],
  [/\bstu_[A-Za-z0-9_-]{8,}/g, REDACTED],
  [/\bsk-[A-Za-z0-9_-]{8,}/g, REDACTED],
  [/\b[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b/g, REDACTED],
];
const TOKENISH = /^[A-Za-z0-9_-]{20,}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function redactText(text: string): string {
  return PATTERNS.reduce((t, [rx, repl]) => t.replace(rx, repl), text);
}

/** A URL or path without its query string, fragment and token-like segments. */
export function cleanUrl(url: string): string {
  const base = url.split("?", 1)[0].split("#", 1)[0];
  return redactText(
    base
      .split("/")
      .map((p) => (TOKENISH.test(p) && !UUID.test(p) ? REDACTED : p))
      .join("/"),
  );
}

export const denied = (key: string) => !SAFE_KEYS.has(key) && DENY_KEY.test(key);

type Value = unknown;
export function cleanValue(key: string, value: Value): Value {
  if (denied(key)) return REDACTED;
  if (typeof value === "string") return URL_KEYS.has(key) ? cleanUrl(value) : cleanText(value);
  if (Array.isArray(value)) return value.map((v) => (typeof v === "string" ? cleanText(v) : v));
  return value;
}

export function cleanAttributes<T extends Record<string, Value>>(attrs: T | undefined): T {
  const out: Record<string, Value> = {};
  for (const [k, v] of Object.entries(attrs ?? {})) {
    if (DROP_PREFIXES.some((p) => k.startsWith(p))) continue;
    out[k] = cleanValue(k, v);
  }
  return out as T;
}

/** Free text can embed a path ("GET /share/<token>?x=1" in a span name, a URL in an error message):
 *  every path-like word loses its query string and token-like segments; the rest is redacted as text. */
export function cleanText(text: string): string {
  // redact the whole string first: some patterns span words ("Bearer <token>")
  return redactText(text)
    .split(/(\s+)/)
    .map((w) => (w.includes("/") || w.includes("?") ? cleanUrl(w) : w))
    .join("");
}

export const cleanSpanName = cleanText;
