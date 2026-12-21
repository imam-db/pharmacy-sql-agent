// The front door of the live demo (docs/specs/live-demo.md §4.3).
//
// The Worker says no cheaply: kill switch, origin, body, Turnstile. The Durable Object `Demo` holds the
// day's counters and owns the container that runs the Python service; nothing else can reach that container.
import { DurableObject } from "cloudflare:workers";
import {
  type Counters,
  type Limits,
  type RefusalCode,
  admit,
  corsHeaders,
  dayOf,
  isOpen,
  parseAsk,
  readLimits,
  refusal,
  verifyTurnstile,
  visitorKey,
} from "./gate";

interface Env {
  DEMO: DurableObjectNamespace<Demo>;
  DEMO_OPEN?: string;
  ALLOWED_ORIGIN: string;
  PER_VISITOR_PER_DAY?: string;
  TOTAL_PER_DAY?: string;
  TURNSTILE_SECRET: string;
  LLM_BASE_URL: string;
  LLM_API_KEY: string;
  LLM_MODEL: string;
}

const PORT = 8080;
const INACTIVITY_TIMEOUT_MS = 2 * 60 * 1000;
const SECRET_HEADER = "X-Demo-Secret";

function json(body: unknown, status: number, headers: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...headers, "Content-Type": "application/json", "Cache-Control": "no-store" },
  });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const limits = readLimits(env);
    const cors = corsHeaders(env.ALLOWED_ORIGIN);
    // A refusal is a normal response with a reason the page can show (spec §4.3).
    const refuse = (code: RefusalCode) => json(refusal(code, limits), 200, cors);

    if (request.method === "GET" && url.pathname === "/status") {
      return json({ open: isOpen(env) }, 200, cors);
    }
    if (url.pathname !== "/ask") return json({ error: "not_found" }, 404, {});
    if (request.headers.get("Origin") !== env.ALLOWED_ORIGIN) return json({ error: "forbidden" }, 403, {});
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405, cors);

    if (!isOpen(env)) return refuse("closed");
    const ask = parseAsk(await request.text());
    if (typeof ask === "string") return refuse(ask);
    const ip = request.headers.get("CF-Connecting-IP");
    if (!(await verifyTurnstile(ask.token, env.TURNSTILE_SECRET, ip, fetch))) return refuse("challenge_failed");

    const day = dayOf(new Date());
    const visitor = await visitorKey(ip ?? "unknown", day);
    let response: Response;
    try {
      response = await env.DEMO.getByName("demo").fetch("http://demo/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Visitor": visitor, "X-Day": day },
        body: JSON.stringify({ question: ask.question }),
      });
    } catch {
      return refuse("unavailable");
    }
    const headers = new Headers(response.headers);
    for (const [name, value] of Object.entries(cors)) headers.set(name, value);
    return new Response(response.body, { status: response.status, headers });
  },
} satisfies ExportedHandler<Env>;

// The container API on a Durable Object's state. Declared here so the file does not depend on which
// version of the runtime types is installed.
interface ContainerHandle {
  readonly running: boolean;
  readonly images: Record<string, unknown>;
  start(options: { image: unknown; instance: string; enableInternet: boolean; env: Record<string, string> }): void;
  setInactivityTimeout(durationMs: number): Promise<void>;
  getTcpPort(port: number): { fetch(input: string | Request, init?: RequestInit): Promise<Response> };
  monitor(): Promise<void>;
}

export class Demo extends DurableObject<Env> {
  private starting: Promise<void> | undefined;
  private monitoring: Promise<void> | undefined;
  private readonly counters: Counters;

  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    const sql = ctx.storage.sql;
    sql.exec("CREATE TABLE IF NOT EXISTS asked (day TEXT, key TEXT, n INTEGER NOT NULL, PRIMARY KEY (day, key))");
    sql.exec("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)");
    this.counters = {
      get: (day, key) => {
        const rows = sql.exec("SELECT n FROM asked WHERE day = ? AND key = ?", day, key).toArray();
        return rows.length ? Number(rows[0].n) : 0;
      },
      add: (day, key) => {
        sql.exec("INSERT INTO asked (day, key, n) VALUES (?, ?, 1) ON CONFLICT DO UPDATE SET n = n + 1", day, key);
      },
      dropBefore: (day) => {
        sql.exec("DELETE FROM asked WHERE day < ?", day);
      },
    };
    const container = this.container;
    if (container?.running) {
      void ctx.blockConcurrencyWhile(() => container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS));
      this.observeExit();
    }
  }

  private get container(): ContainerHandle {
    return (this.ctx as unknown as { container: ContainerHandle }).container;
  }

  async fetch(request: Request): Promise<Response> {
    const limits: Limits = readLimits(this.env);
    const refuse = (code: RefusalCode) =>
      new Response(JSON.stringify(refusal(code, limits)), {
        headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
      });

    const visitor = request.headers.get("X-Visitor") ?? "";
    const day = request.headers.get("X-Day") ?? "";
    const body = await request.text();
    // No await between here and the counting: one question is checked and counted at a time.
    const refused = admit(this.counters, visitor, day, limits);
    if (refused) return refuse(refused);

    try {
      this.starting ??= this.startAndWaitForPort().finally(() => {
        this.starting = undefined;
      });
      await this.starting;
    } catch (error) {
      console.error("container did not start:", error instanceof Error ? error.message : "unknown");
      return refuse("unavailable");
    }

    const response = await this.container.getTcpPort(PORT).fetch("http://container/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json", [SECRET_HEADER]: this.secret() },
      body,
    });
    if (response.status === 429) return refuse("busy");
    if (!response.ok) {
      await response.body?.cancel();
      return refuse("unavailable");
    }
    return response; // text/event-stream, passed through as it arrives
  }

  /** The secret the service asks for. Made here, new for every container start; nobody has to manage it. */
  private secret(): string {
    const rows = this.ctx.storage.sql.exec("SELECT v FROM meta WHERE k = 'secret'").toArray();
    return rows.length ? String(rows[0].v) : "";
  }

  private async startAndWaitForPort(): Promise<void> {
    const container = this.container;
    if (!container.running) {
      const secret = crypto.randomUUID() + crypto.randomUUID();
      this.ctx.storage.sql.exec("INSERT OR REPLACE INTO meta (k, v) VALUES ('secret', ?)", secret);
      container.start({
        image: container.images.service,
        instance: "basic",
        enableInternet: true, // the service calls the model provider
        env: {
          LLM_BASE_URL: this.env.LLM_BASE_URL,
          LLM_API_KEY: this.env.LLM_API_KEY,
          LLM_MODEL: this.env.LLM_MODEL,
          LLM_TEMPERATURE: "0",
          DEMO_SHARED_SECRET: secret,
          PORT: String(PORT),
        },
      });
    }
    this.observeExit();
    await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS);

    const port = container.getTcpPort(PORT);
    for (let attempt = 0; attempt < 100; attempt++) {
      try {
        const response = await port.fetch("http://container/health", { signal: AbortSignal.timeout(1000) });
        await response.body?.cancel();
        if (response.ok) return;
      } catch {
        // Not listening yet.
      }
      await scheduler.wait(200);
    }
    throw new Error("the service did not become ready");
  }

  private observeExit(): void {
    if (this.monitoring) return;
    this.monitoring = this.container
      .monitor()
      .then(() => console.log("container exited"))
      .catch((error: unknown) => console.error("container failed:", error instanceof Error ? error.message : "unknown"))
      .finally(() => {
        this.monitoring = undefined;
      });
    this.ctx.waitUntil(this.monitoring);
  }
}
