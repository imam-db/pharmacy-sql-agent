// Who may ask, and how often (docs/specs/live-demo.md §4.3). No Workers APIs here: every outside
// thing (the clock, the counters, the Turnstile call) is passed in, so this file is tested in Node.

export const MAX_BODY_BYTES = 4096;
export const MAX_QUESTION_CHARS = 300;
export const TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify";

export type RefusalCode =
  | "closed"
  | "bad_request"
  | "empty"
  | "too_long"
  | "challenge_failed"
  | "visitor_limit"
  | "daily_budget"
  | "busy"
  | "unavailable";

export interface Limits {
  perVisitor: number;
  total: number;
}

const MESSAGES: Record<RefusalCode, (limits: Limits) => string> = {
  closed: () => "The live demo is switched off right now. The recorded runs below show how it answers.",
  bad_request: () => "That request could not be read.",
  empty: () => "Type a question first.",
  too_long: () => `That question is too long. Keep it under ${MAX_QUESTION_CHARS} characters.`,
  challenge_failed: () => "The check that you are not a bot did not pass. Reload the page and try again.",
  visitor_limit: (l) => `You have asked your ${l.perVisitor} questions for today. Come back tomorrow.`,
  daily_budget: (l) => `The demo has answered its ${l.total} questions for today. It opens again tomorrow.`,
  busy: () => "The demo is answering other questions. Try again in a few seconds.",
  unavailable: () => "The demo could not start. Try again in a minute.",
};

export interface Refusal {
  refused: RefusalCode;
  message: string;
}

export function refusal(code: RefusalCode, limits: Limits): Refusal {
  return { refused: code, message: MESSAGES[code](limits) };
}

export function readLimits(env: { PER_VISITOR_PER_DAY?: string; TOTAL_PER_DAY?: string }): Limits {
  const number = (raw: string | undefined, fallback: number) => {
    const value = Number.parseInt(raw ?? "", 10);
    return Number.isFinite(value) && value >= 0 ? value : fallback;
  };
  return { perVisitor: number(env.PER_VISITOR_PER_DAY, 5), total: number(env.TOTAL_PER_DAY, 100) };
}

/** The kill switch. Only the exact string "true" opens the demo, so a typo or a missing variable closes it. */
export function isOpen(env: { DEMO_OPEN?: string }): boolean {
  return env.DEMO_OPEN === "true";
}

export interface Ask {
  question: string;
  token: string;
}

/** The request body, or the reason it is refused. Checked before the challenge so a bad body costs nothing. */
export function parseAsk(raw: string): Ask | RefusalCode {
  if (raw.length > MAX_BODY_BYTES) return "bad_request";
  let body: unknown;
  try {
    body = JSON.parse(raw);
  } catch {
    return "bad_request";
  }
  if (typeof body !== "object" || body === null || Array.isArray(body)) return "bad_request";
  const { question, token } = body as Record<string, unknown>;
  if (typeof question !== "string" || question.trim() === "") return "empty";
  const flat = question.split(/\s+/).filter(Boolean).join(" ");
  if (flat.length > MAX_QUESTION_CHARS) return "too_long";
  if (typeof token !== "string" || token === "" || token.length > 2048) return "challenge_failed";
  return { question: flat, token };
}

/** Ask Turnstile whether the token is good. Any failure, including Turnstile being down, is a no. */
export async function verifyTurnstile(
  token: string,
  secret: string,
  ip: string | null,
  fetcher: typeof fetch,
): Promise<boolean> {
  try {
    const form = new URLSearchParams({ secret, response: token });
    if (ip) form.set("remoteip", ip);
    const response = await fetcher(TURNSTILE_VERIFY_URL, { method: "POST", body: form });
    if (!response.ok) return false;
    const result = (await response.json()) as { success?: unknown };
    return result.success === true;
  } catch {
    return false;
  }
}

/** The demo's day runs on Jakarta time (UTC+7, no daylight saving). */
export function dayOf(now: Date): string {
  return new Date(now.getTime() + 7 * 3600 * 1000).toISOString().slice(0, 10);
}

/** A visitor for one day: a hash, so no address is kept, and a different one tomorrow. */
export async function visitorKey(ip: string, day: string): Promise<string> {
  const bytes = new TextEncoder().encode(`${day}|${ip}`);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 32);
}

export interface Counters {
  get(day: string, key: string): number;
  add(day: string, key: string): void;
  dropBefore(day: string): void;
}

export const TOTAL_KEY = "*";

/** Count this question against the visitor and the day, or say which limit is spent. Must not be interleaved. */
export function admit(counters: Counters, visitor: string, day: string, limits: Limits): RefusalCode | null {
  counters.dropBefore(day);
  if (counters.get(day, TOTAL_KEY) >= limits.total) return "daily_budget";
  if (counters.get(day, visitor) >= limits.perVisitor) return "visitor_limit";
  counters.add(day, TOTAL_KEY);
  counters.add(day, visitor);
  return null;
}

export function corsHeaders(allowedOrigin: string): Record<string, string> {
  return {
    "Access-Control-Allow-Origin": allowedOrigin,
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400",
    Vary: "Origin",
  };
}
