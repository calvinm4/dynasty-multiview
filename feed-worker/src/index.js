// The league's shared score feed and chat room.
//   PUT /feed.json   the reader sends the latest feed. Needs "Authorization: Bearer <PUBLISH_KEY>".
//   GET /feed.json   any viewer page reads it.
//   GET /chat        WebSocket: one chat room for everyone on the page.
//   DELETE /chat     wipes the chat history. Needs the same Authorization header.
// One Durable Object keeps the latest feed. Another runs the chat and keeps its last messages.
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

const KEEP = 200;            // chat messages kept and sent to a newcomer
const MAX_SOCKETS = 200;     // people in the room at once
const MAX_TEXT = 300, MAX_NAME = 20;
const BURST = 5, BURST_MS = 10000;   // at most 5 messages in 10 s per connection

// Plain text only: no control characters, no runs of spaces.
const clean = (v, max) => String(v ?? "").replace(/[\u0000-\u001f\u007f\u200b-\u200f\u2028-\u202e]/g, " ").replace(/\s+/g, " ").trim().slice(0, max);

export class Chat extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec("CREATE TABLE IF NOT EXISTS msgs (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL)");
    // Keep-alive pings are answered without waking the room.
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  // The Worker has already checked the origin. It marks a visitor without the league code.
  async fetch(request) {
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    this.ctx.acceptWebSocket(server);
    if (request.headers.get("X-Chat-Denied")) {
      server.send(JSON.stringify({ t: "err", why: "code" }));
      server.close(4001, "league code needed");
    } else if (this.ctx.getWebSockets().length > MAX_SOCKETS) {
      server.send(JSON.stringify({ t: "err", why: "full" }));
      server.close(4002, "room is full");
    } else {
      server.serializeAttachment({ times: [] });
      const msgs = this.sql.exec("SELECT id, ts, name, text FROM msgs ORDER BY id DESC LIMIT ?", KEEP).toArray().reverse();
      server.send(JSON.stringify({ t: "init", msgs, online: this.ctx.getWebSockets().length }));
      this.broadcast({ t: "online", n: this.ctx.getWebSockets().length }, server);
    }
    return new Response(null, { status: 101, webSocket: client });
  }

  broadcast(obj, except) {
    const text = JSON.stringify(obj);
    for (const ws of this.ctx.getWebSockets()) {
      if (ws === except) continue;
      try { ws.send(text); } catch { /* that one is gone */ }
    }
  }

  webSocketMessage(ws, raw) {
    if (typeof raw !== "string" || raw.length > 2000) return;
    let m;
    try { m = JSON.parse(raw); } catch { return; }
    if (!m || m.t !== "msg") return;
    const name = clean(m.name, MAX_NAME), text = clean(m.text, MAX_TEXT);
    if (!name || !text) return;
    const a = ws.deserializeAttachment() || { times: [] };
    const now = Date.now();
    a.times = a.times.filter((t) => now - t < BURST_MS);
    if (a.times.length >= BURST) { ws.send(JSON.stringify({ t: "err", why: "slow" })); return; }
    a.times.push(now);
    ws.serializeAttachment(a);
    const { id } = this.sql.exec("INSERT INTO msgs (ts, name, text) VALUES (?, ?, ?) RETURNING id", now, name, text).one();
    this.sql.exec("DELETE FROM msgs WHERE id <= ?", id - KEEP);
    this.broadcast({ t: "msg", id, ts: now, name, text });
  }

  webSocketClose(ws, code) {
    try { ws.close(code === 1005 || code === 1006 ? 1000 : code, "bye"); } catch { /* already closed */ }
    this.broadcast({ t: "online", n: this.ctx.getWebSockets().filter((s) => s !== ws).length }, ws);
  }
  webSocketError(ws) { this.webSocketClose(ws, 1011); }

  clear() {
    this.sql.exec("DELETE FROM msgs");
    this.broadcast({ t: "init", msgs: [], online: this.ctx.getWebSockets().length });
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

const bearer = (request) => (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");

function originAllowed(origin, env) {
  if (/^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin)) return true;
  return String(env.ALLOWED_ORIGINS || "").split(",").map((o) => o.trim()).filter(Boolean).includes(origin);
}

async function chat(request, env, url) {
  const room = env.CHAT.getByName("league");
  if (request.method === "DELETE") {
    const given = bearer(request);
    if (!env.PUBLISH_KEY || !given || !(await sameKey(given, env.PUBLISH_KEY))) return reply(401, "unauthorized", "text/plain");
    await room.clear();
    return reply(200, '{"ok":true}');
  }
  if (request.method !== "GET" || (request.headers.get("Upgrade") || "").toLowerCase() !== "websocket") {
    return reply(426, "open this address as a WebSocket", "text/plain");
  }
  if (!originAllowed(request.headers.get("Origin") || "", env)) return reply(403, "this page may not use the chat", "text/plain");
  // Optional league code: set the secret CHAT_KEY to make the room private.
  const headers = new Headers(request.headers);
  headers.delete("X-Chat-Denied");
  if (env.CHAT_KEY && !(await sameKey(url.searchParams.get("k") || "", env.CHAT_KEY))) headers.set("X-Chat-Denied", "1");
  return room.fetch(new Request(request, { headers }));
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/chat") return chat(request, env, url);
    if (url.pathname !== "/feed.json") return reply(404, "not found", "text/plain");
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    const feed = env.FEED.getByName("league");

    if (request.method === "GET") {
      if (Date.now() - cached.at > 2000) cached = { at: Date.now(), body: (await feed.read()) || EMPTY };
      // "now" lets the page correct for a wrong clock on the viewer's computer.
      return reply(200, `{"now":${Date.now()},` + cached.body.slice(1));
    }

    if (request.method === "PUT") {
      const given = bearer(request);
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
