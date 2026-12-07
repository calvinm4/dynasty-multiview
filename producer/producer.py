"""Read the score bug of each live league stream and publish the game states as a feed.

Each cycle: find live channels, grab one frame per channel, read the score bug,
name the key moment (red zone, 4th and short, 3rd and long), rate the game, and
serve the result as JSON at http://HOST:PORT/feed.json for the viewer page.

    .venv/bin/python producer/producer.py
    .venv/bin/python producer/producer.py --no-publish      # this computer only

macOS only: the reader uses Apple's Vision text reader.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

import capture
from events import Tracker, in_red_zone, situation, title
from reader_ocr import read_ocr

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "out"
FRAMES = Path(__file__).resolve().parent / "frames"
PREVIEW = "https://static-cdn.jtvnw.net/previews-ttv/live_user_{}-{}x46.jpg"
STALE_AFTER = 90          # seconds without a readable bug before a game is marked stale
LIVE_CHECK_EVERY = 30     # seconds between checks of who is live
KEY_FILE = Path.home() / ".config" / "dynasty-multiview" / "publish.key"


def roster_from_page() -> list[str]:
    """Channel keys from DEFAULT_ROSTER and ADDED_LATER in index.html, the single source of truth."""
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    m = re.search(r"const DEFAULT_ROSTER = \[(.*?)\]", html, re.S)
    if not m:
        raise SystemExit("DEFAULT_ROSTER not found in index.html; pass --channels")
    logins = re.findall(r"'([a-z0-9_]{2,25})'", m.group(1))
    # Channels added later sit in ADDED_LATER; YouTube ones are "yt." + channel ID.
    later = re.search(r"const ADDED_LATER = \[(.*?)\];", html, re.S)
    if later:
        logins += re.findall(r"login: '((?:yt\.UC[A-Za-z0-9_-]{22})|[a-z0-9_]{2,25})'", later.group(1))
    return logins


def is_live(login: str) -> bool:
    """Twitch serves a preview for a live channel and redirects for an offline one.

    The CDN caches an "offline" answer for 15 minutes per image address. The
    address changes every 30 s and repeats only after 30 min, so each read is fresh.
    """
    if login.startswith("yt."):
        return capture.stream_url(login) is not None      # YouTube: live when a stream resolves
    width = 80 + 2 * (int(time.time() // 30) % 60)
    try:
        r = requests.get(PREVIEW.format(login, width), allow_redirects=False, timeout=8, stream=True)
        r.close()
        return r.status_code == 200
    except requests.RequestException:
        return False


class Producer:
    def __init__(self, logins: list[str], publish: str | None = None, key: str | None = None):
        self.logins = logins
        self.publish, self.key = publish, key
        self.publish_ok: bool | None = None
        self.trackers = {login: Tracker(login) for login in logins}
        self.urls: dict[str, str] = {}
        self.errors: dict[str, str] = {}
        self.frame_at: dict[str, float | None] = {}    # broadcast time of each channel's newest frame
        self.live: list[str] = []
        self.live_checked = 0.0
        self.feed = json.dumps({"v": 1, "updated": 0, "games": {}})
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=8)
        self.http = requests.Session()

    # ---- frames and reads ------------------------------------------------------
    def _grab(self, login: str) -> tuple[Path | None, float | None]:
        """One frame and its broadcast time (None when the stream does not say)."""
        out = FRAMES / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', login)}.jpg"
        for attempt in (0, 1):
            url = self.urls.get(login) or capture.stream_url(login)
            if url:
                ok, at = capture.grab_frame(login, out, url=url)
                if ok:
                    self.urls[login] = url
                    return out, at
            self.urls.pop(login, None)      # the cached playlist may have expired: resolve once more
        return None, None

    def _read(self, login: str) -> tuple[str, dict | None, str | None, float | None]:
        frame, at = self._grab(login)
        if not frame:
            return login, None, "no frame", None
        try:
            return login, read_ocr(frame), None, at
        except Exception as e:  # one bad read must not stop the loop
            return login, None, f"read failed: {str(e)[:120]}", None

    # ---- one pass over the league ---------------------------------------------
    def cycle(self) -> None:
        now = time.time()
        if now - self.live_checked >= LIVE_CHECK_EVERY:
            self.live = [l for l, ok in zip(self.logins, self.pool.map(is_live, self.logins)) if ok]
            self.live_checked = now
        live = self.live
        for login, state, err, at in self.pool.map(self._read, live):
            if err:
                if self.errors.get(login) != err:       # say it once, not every cycle
                    print(f"  {login}: {err}", flush=True)
                self.errors[login] = err
                continue
            self.errors.pop(login, None)
            self.frame_at[login] = at
            for ev in self.trackers[login].update(state, now):
                print(f"  {login}: {ev['type']} | {ev['away']} {ev['away_score']}-{ev['home_score']} {ev['home']}", flush=True)

        games = {}
        for login in live:
            t = self.trackers[login]
            s = t.state
            if not s:
                continue
            games[login] = {
                "away": title(s["away_team"]), "home": title(s["home_team"]),
                "away_rank": s.get("away_rank"), "home_rank": s.get("home_rank"),
                "away_score": s["away_score"], "home_score": s["home_score"],
                "quarter": s.get("quarter"), "clock": s.get("clock"),
                "down": s.get("down"), "distance": s.get("distance"),
                "ball_on": s.get("ball_on"), "ball_arrow": s.get("ball_arrow"),
                "possession": s.get("possession"),
                "red_zone": in_red_zone(s),
                "situation": situation(s)[0],
                "excitement": t.excitement(),
                "stale": now - t.last_seen > STALE_AFTER,
                # When this was on air (ms). The page waits until the viewer's player gets there.
                "at": int(self.frame_at[login] * 1000) if self.frame_at.get(login) else None,
            }
        feed = json.dumps({"v": 1, "updated": int(now * 1000), "games": games})
        with self.lock:
            self.feed = feed
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "feed.json").write_text(feed)
        self._push(feed)

        summary = ", ".join(
            f"{l}: {g['away']} {g['away_score']}-{g['home_score']} {g['home']} {g['quarter']} {g['clock']} x{g['excitement']}"
            + (f" [{g['situation']}]" if g["situation"] else "")
            for l, g in games.items()
        )
        print(f"[{time.strftime('%H:%M:%S')}] live={len(live)} {time.time() - now:.1f}s | {summary}", flush=True)

    def _push(self, feed: str) -> None:
        """Send the feed to the public address, so viewers on other computers get it."""
        if not self.publish:
            return
        try:
            r = self.http.put(self.publish, data=feed.encode(), timeout=5,
                              headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            ok, why = r.status_code == 200, f"HTTP {r.status_code}"
        except requests.RequestException as e:
            ok, why = False, type(e).__name__
        if ok != self.publish_ok:                      # say it once when the state changes
            print(f"  publish: {'ok' if ok else 'failed, ' + why}", flush=True)
            self.publish_ok = ok


def serve(producer: Producer, host: str, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes = b"", ctype: str = "text/plain"):
            self.send_response(code)
            self.send_header("Access-Control-Allow-Origin", "*")
            # Lets an https page read a feed served from this machine (Chrome local-network check).
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self._send(204)

        def do_GET(self):
            if self.path.split("?")[0] != "/feed.json":
                return self._send(404, b"not found")
            with producer.lock:
                body = producer.feed
            # "now" lets the page correct for a wrong clock on the viewer's computer.
            body = ('{"now": %d, ' % int(time.time() * 1000) + body[1:]).encode()
            self._send(200, body, "application/json")

        def log_message(self, *args):  # keep the console for the game log
            pass

    srv = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"feed: http://{host}:{port}/feed.json", flush=True)


def public_feed_from_page() -> str | None:
    """The league's shared feed address, PUBLIC_FEED in index.html."""
    m = re.search(r"const PUBLIC_FEED = '([^']*)'", (ROOT / "index.html").read_text(encoding="utf-8"))
    return (m.group(1) or None) if m else None


def publish_key() -> str | None:
    key = os.environ.get("FEED_PUBLISH_KEY") or (KEY_FILE.read_text().strip() if KEY_FILE.exists() else "")
    return key or None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--interval", type=int, default=3, help="seconds between cycles")
    ap.add_argument("--channels", help="comma-separated channel keys; default is the page roster")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--publish", help="public feed address to send each update to. Default: the page's "
                                      f"PUBLIC_FEED, when a key is set in FEED_PUBLISH_KEY or {KEY_FILE}")
    ap.add_argument("--no-publish", action="store_true", help="serve the feed on this computer only")
    ap.add_argument("--cycles", type=int, default=0, help="stop after N cycles (0 = run until stopped)")
    ap.add_argument("--data-dir", help="folder for frames and the feed file; set it to run a second producer")
    args = ap.parse_args()

    if args.data_dir:
        global OUT, FRAMES
        base = Path(args.data_dir).resolve()
        OUT, FRAMES = base / "out", base / "frames"
    key = None if args.no_publish else publish_key()
    if args.publish and not key:
        raise SystemExit(f"--publish needs a key: set FEED_PUBLISH_KEY or write it to {KEY_FILE}")
    if key and not args.publish:
        args.publish = public_feed_from_page()     # the holder of the key feeds the whole league

    logins = [c.strip() for c in args.channels.split(",")] if args.channels else roster_from_page()
    producer = Producer(logins, args.publish, key)
    serve(producer, args.host, args.port)
    print(f"watching {len(logins)} channels every {args.interval}s"
          + (f", publishing to {args.publish}" if args.publish else ""), flush=True)
    n = 0
    while True:
        started = time.time()
        try:
            producer.cycle()
        except Exception as e:  # keep the feed alive through one bad cycle
            print(f"cycle error: {e}", flush=True)
        n += 1
        if args.cycles and n >= args.cycles:
            break
        time.sleep(max(1.0, args.interval - (time.time() - started)))


if __name__ == "__main__":
    main()
