// The league's shared score feed.
//   PUT /feed.json   the reader sends the latest feed. Needs "Authorization: Bearer <PUBLISH_KEY>".
//   GET /feed.json   any viewer page reads it.
// One Durable Object keeps the latest feed. Nothing else is stored.
import { DurableObject } from "cloudflare:workers";

const MAX_BYTES = 64 * 1024;
const EMPTY = '{"v":1,"updated":0,"games":{}}';
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, OPTIONS",
  "Cache-Control": "no-store",
};

export class Feed extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.body = null;
    ctx.blockConcurrencyWhile(async () => { this.body = (await ctx.storage.get("feed")) ?? null; });
  }
  async write(body) {
    this.body = body;
    await this.ctx.storage.put("feed", body);
  }
  read() {
    return this.body;
  }
}

// A viewer asks every few seconds: answer from memory for 2 s before asking the object again.
let cached = { at: 0, body: EMPTY };

async function sameKey(given, expected) {
  const enc = new TextEncoder();
  const [a, b] = await Promise.all([given, expected].map((v) => crypto.subtle.digest("SHA-256", enc.encode(v))));
  return crypto.subtle.timingSafeEqual(a, b);
}

const reply = (status, body, type = "application/json") =>
  new Response(body, { status, headers: { ...CORS, "Content-Type": type } });

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== "/feed.json") return reply(404, "not found", "text/plain");
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    const feed = env.FEED.getByName("league");

    if (request.method === "GET") {
      if (Date.now() - cached.at > 2000) cached = { at: Date.now(), body: (await feed.read()) || EMPTY };
      // "now" lets the page correct for a wrong clock on the viewer's computer.
      return reply(200, `{"now":${Date.now()},` + cached.body.slice(1));
    }

    if (request.method === "PUT") {
      const given = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
      if (!env.PUBLISH_KEY || !given || !(await sameKey(given, env.PUBLISH_KEY))) return reply(401, "unauthorized", "text/plain");
      const text = await request.text();
      if (text.length > MAX_BYTES) return reply(413, "too large", "text/plain");
      let data;
      try { data = JSON.parse(text); } catch { return reply(400, "not JSON", "text/plain"); }
      if (!data || data.v !== 1 || typeof data.games !== "object" || data.games === null || Array.isArray(data.games)) {
        return reply(400, "not a feed", "text/plain");
      }
      // Stamp the time here, so a wrong clock on the reader's computer does not matter.
      const body = JSON.stringify({ v: 1, updated: Date.now(), games: data.games });
      await feed.write(body);
      cached = { at: Date.now(), body };
      return reply(200, '{"ok":true}');
    }
    return reply(405, "method not allowed", "text/plain");
  },
};
