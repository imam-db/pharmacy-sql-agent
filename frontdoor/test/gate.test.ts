import { describe, expect, it } from "vitest";
import {
  type Counters,
  MAX_BODY_BYTES,
  TOTAL_KEY,
  admit,
  corsHeaders,
  dayOf,
  isOpen,
  parseAsk,
  readLimits,
  refusal,
  verifyTurnstile,
  visitorKey,
} from "../src/gate";

function memoryCounters(): Counters & { rows: Map<string, number> } {
  const rows = new Map<string, number>();
  return {
    rows,
    get: (day, key) => rows.get(`${day}|${key}`) ?? 0,
    add: (day, key) => void rows.set(`${day}|${key}`, (rows.get(`${day}|${key}`) ?? 0) + 1),
    dropBefore: (day) => {
      for (const key of rows.keys()) if (key.split("|")[0] < day) rows.delete(key);
    },
  };
}

const LIMITS = { perVisitor: 5, total: 100 };
const body = (value: unknown) => JSON.stringify(value);

describe("the kill switch", () => {
  it("opens only on the exact word", () => {
    expect(isOpen({ DEMO_OPEN: "true" })).toBe(true);
    for (const value of [undefined, "", "false", "True", "1", "yes", " true"]) {
      expect(isOpen({ DEMO_OPEN: value })).toBe(false);
    }
  });
});

describe("the request body", () => {
  it("accepts a question and a token, and flattens the question to one line", () => {
    expect(parseAsk(body({ question: "  Total\n\n sales?\tNow ", token: "t" }))).toEqual({
      question: "Total sales? Now",
      token: "t",
    });
  });

  it.each([
    ["not json", "bad_request"],
    ["[1]", "bad_request"],
    ["null", "bad_request"],
    [body({ token: "t" }), "empty"],
    [body({ question: "   ", token: "t" }), "empty"],
    [body({ question: 5, token: "t" }), "empty"],
    [body({ question: "x".repeat(301), token: "t" }), "too_long"],
    [body({ question: "ok" }), "challenge_failed"],
    [body({ question: "ok", token: "" }), "challenge_failed"],
    [body({ question: "ok", token: "t".repeat(2049) }), "challenge_failed"],
    ["x".repeat(MAX_BODY_BYTES + 1), "bad_request"],
  ])("refuses %s", (raw, code) => {
    expect(parseAsk(raw)).toBe(code);
  });

  it("takes a question of exactly the limit", () => {
    expect(parseAsk(body({ question: "x".repeat(300), token: "t" }))).not.toBeTypeOf("string");
  });
});

describe("the challenge", () => {
  const answering = (status: number, payload: unknown) => {
    const calls: { url: string; form: URLSearchParams }[] = [];
    const fetcher = (async (url: string, init: { body: URLSearchParams }) => {
      calls.push({ url, form: init.body });
      return new Response(JSON.stringify(payload), { status });
    }) as unknown as typeof fetch;
    return { fetcher, calls };
  };

  it("passes when Turnstile says so, and sends the secret, token and address", async () => {
    const { fetcher, calls } = answering(200, { success: true });
    expect(await verifyTurnstile("tok", "sec", "203.0.113.9", fetcher)).toBe(true);
    expect(calls[0].url).toBe("https://challenges.cloudflare.com/turnstile/v0/siteverify");
    expect(Object.fromEntries(calls[0].form)).toEqual({ secret: "sec", response: "tok", remoteip: "203.0.113.9" });
  });

  it.each([
    [200, { success: false }],
    [200, { success: "true" }],
    [200, {}],
    [500, { success: true }],
  ])("fails on %s %j", async (status, payload) => {
    expect(await verifyTurnstile("tok", "sec", null, answering(status, payload).fetcher)).toBe(false);
  });

  it("fails closed when Turnstile cannot be reached", async () => {
    const broken = (async () => {
      throw new Error("network");
    }) as unknown as typeof fetch;
    expect(await verifyTurnstile("tok", "sec", null, broken)).toBe(false);
  });
});

describe("the day and the visitor", () => {
  it("turns over at midnight in Jakarta", () => {
    expect(dayOf(new Date("2026-12-21T16:59:59Z"))).toBe("2026-12-21");
    expect(dayOf(new Date("2026-12-21T17:00:00Z"))).toBe("2026-12-22");
  });

  it("gives one address the same key within a day and another the next, without the address in it", async () => {
    const today = await visitorKey("203.0.113.9", "2026-12-21");
    expect(await visitorKey("203.0.113.9", "2026-12-21")).toBe(today);
    expect(await visitorKey("203.0.113.9", "2026-12-22")).not.toBe(today);
    expect(await visitorKey("203.0.113.10", "2026-12-21")).not.toBe(today);
    expect(today).toMatch(/^[0-9a-f]{32}$/);
  });
});

describe("the limits", () => {
  it("lets a visitor ask five times a day, then refuses, and starts over the next day", () => {
    const counters = memoryCounters();
    for (let i = 0; i < 5; i++) expect(admit(counters, "v1", "2026-12-21", LIMITS)).toBeNull();
    expect(admit(counters, "v1", "2026-12-21", LIMITS)).toBe("visitor_limit");
    expect(admit(counters, "v2", "2026-12-21", LIMITS)).toBeNull();
    expect(counters.get("2026-12-21", TOTAL_KEY)).toBe(6); // the refused one was not counted
    expect(admit(counters, "v1", "2026-12-22", LIMITS)).toBeNull();
    expect([...counters.rows.keys()].every((key) => key.startsWith("2026-12-22"))).toBe(true);
  });

  it("closes for everyone when the day's budget is spent", () => {
    const counters = memoryCounters();
    for (let i = 0; i < 100; i++) expect(admit(counters, `v${i}`, "2026-12-21", LIMITS)).toBeNull();
    expect(admit(counters, "new", "2026-12-21", LIMITS)).toBe("daily_budget");
    expect(admit(counters, "v0", "2026-12-21", LIMITS)).toBe("daily_budget");
    expect(counters.get("2026-12-21", TOTAL_KEY)).toBe(100);
    expect(admit(counters, "new", "2026-12-22", LIMITS)).toBeNull();
  });

  it("a budget of zero admits nobody", () => {
    expect(admit(memoryCounters(), "v", "2026-12-21", { perVisitor: 5, total: 0 })).toBe("daily_budget");
  });

  it("reads limits from the environment and falls back on nonsense", () => {
    expect(readLimits({ PER_VISITOR_PER_DAY: "3", TOTAL_PER_DAY: "40" })).toEqual({ perVisitor: 3, total: 40 });
    expect(readLimits({ PER_VISITOR_PER_DAY: "many", TOTAL_PER_DAY: "-1" })).toEqual(LIMITS);
    expect(readLimits({})).toEqual(LIMITS);
  });
});

describe("what the page is told", () => {
  it("names the limit in the message", () => {
    expect(refusal("daily_budget", LIMITS)).toEqual({
      refused: "daily_budget",
      message: "The demo has answered its 100 questions for today. It opens again tomorrow.",
    });
    expect(refusal("visitor_limit", { perVisitor: 3, total: 9 }).message).toContain("your 3 questions");
  });

  it("allows one origin only", () => {
    expect(corsHeaders("https://warehouse.vvizh.com")["Access-Control-Allow-Origin"]).toBe("https://warehouse.vvizh.com");
  });
});
