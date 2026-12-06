"""Hold one PS5 Remote Play session open and expose it on localhost.

    GET  /frame           newest video frame as JPEG
    POST /press?b=down    tap a button (optional: hold=0.1 seconds, n=1 repeats, gap=0.3 seconds)
    GET  /status
    POST /quit            disconnect and exit

Every request needs the header X-RP-Token with the token written to TOKEN_FILE.
A web page cannot send that header, so no site open in a browser can press buttons.

Needs a console paired with `pyremoteplay HOST --register`.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import os
import secrets
import time
import warnings
from pathlib import Path

warnings.simplefilter("ignore")

import av  # noqa: E402
from aiohttp import web  # noqa: E402
from pyremoteplay import RPDevice  # noqa: E402
from pyremoteplay.receiver import AVReceiver, QueueReceiver  # noqa: E402

BUTTONS = {"up", "down", "left", "right", "cross", "circle", "square", "triangle",
           "l1", "r1", "l2", "r2", "options", "ps", "touchpad"}


def _video_codec(codec_name: str):
    """The library's decoder setup, with the option names of current PyAV."""
    ctx = av.codec.Codec(codec_name, "r").create()
    if codec_name.startswith("h264"):
        ctx.options = AVReceiver.AV_CODEC_OPTIONS_H264
    elif codec_name.startswith("hevc"):
        ctx.options = AVReceiver.AV_CODEC_OPTIONS_HEVC
    ctx.pix_fmt = "yuv420p"
    flags, flags2 = av.codec.context.Flags, av.codec.context.Flags2
    ctx.flags = getattr(flags, "low_delay", None) or flags.LOW_DELAY
    ctx.flags2 = getattr(flags2, "fast", None) or flags2.FAST
    ctx.thread_type = "AUTO"
    return ctx


AVReceiver.video_codec = staticmethod(_video_codec)


class VideoOnly(QueueReceiver):
    """Video frames only. Audio is not needed, and its decoder setup fails on current PyAV."""

    def handle_audio(self, buf):  # noqa: D102
        return None


class Remote:
    def __init__(self, host: str, resolution: str):
        self.host, self.resolution = host, resolution
        self.device: RPDevice | None = None
        self.receiver = VideoOnly(max_frames=4)
        self.last_jpeg: bytes | None = None
        self.last_at = 0.0
        self.presses = 0

    async def connect(self) -> None:
        self.device = RPDevice(self.host)
        if not await self.device.async_get_status():
            raise SystemExit("console did not answer")
        users = self.device.get_users()
        if not users:
            raise SystemExit("no paired user for this console; run: pyremoteplay HOST --register")
        self.device.create_session(users[0], receiver=self.receiver, resolution=self.resolution,
                                   fps="low", quality="high")
        if not await self.device.connect():
            raise SystemExit(f"connect failed: {self.device.session.error}")
        if not await self.device.async_wait_for_session(timeout=20):
            raise SystemExit("session did not start")
        self.device.controller.start()

    def frame(self) -> bytes | None:
        f = self.receiver.get_latest_video_frame()
        if f is not None:
            buf = io.BytesIO()
            f.to_image().save(buf, format="JPEG", quality=90)
            self.last_jpeg, self.last_at = buf.getvalue(), time.time()
        return self.last_jpeg

    async def press(self, button: str, hold: float) -> None:
        await self.device.controller.async_button(button.upper(), "tap", hold)
        self.presses += 1

    def close(self) -> None:
        if self.device:
            self.device.controller.stop()
            self.device.disconnect()


def app_for(remote: Remote, token: str, stop: asyncio.Event) -> web.Application:
    @web.middleware
    async def auth(request, handler):
        if not secrets.compare_digest(request.headers.get("X-RP-Token", ""), token):
            return web.Response(status=403, text="forbidden")
        return await handler(request)

    async def frame(_):
        jpeg = remote.frame()
        if jpeg is None:
            return web.Response(status=503, text="no frame yet")
        return web.Response(body=jpeg, content_type="image/jpeg",
                            headers={"X-Frame-Age": f"{time.time() - remote.last_at:.2f}"})

    async def press(request):
        button = request.query.get("b", "").lower()
        if button not in BUTTONS:
            return web.Response(status=400, text=f"unknown button; one of {sorted(BUTTONS)}")
        hold = min(2.0, max(0.05, float(request.query.get("hold", 0.1))))
        n = min(20, max(1, int(request.query.get("n", 1))))
        gap = min(3.0, max(0.1, float(request.query.get("gap", 0.3))))
        for i in range(n):
            await remote.press(button, hold)
            if i < n - 1:
                await asyncio.sleep(gap)
        return web.json_response({"pressed": button, "times": n})

    async def status(_):
        return web.json_response({"connected": bool(remote.device and remote.device.connected),
                                  "presses": remote.presses,
                                  "frame_age": round(time.time() - remote.last_at, 2) if remote.last_at else None})

    async def quit_(_):
        stop.set()
        return web.Response(text="bye")

    app = web.Application(middlewares=[auth])
    app.add_routes([web.get("/frame", frame), web.post("/press", press),
                    web.get("/status", status), web.post("/quit", quit_)])
    return app


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("host", help="address of the PS5")
    ap.add_argument("--port", type=int, default=8793)
    ap.add_argument("--resolution", default="1080p")
    ap.add_argument("--token-file", default=str(Path.home() / ".pyremoteplay" / "rp_server.token"))
    ap.add_argument("--max-minutes", type=float, default=30, help="disconnect after this long")
    args = ap.parse_args()

    token = secrets.token_urlsafe(24)
    token_file = Path(args.token_file)
    token_file.parent.mkdir(parents=True, exist_ok=True)
    token_file.write_text(token)
    os.chmod(token_file, 0o600)

    remote, stop = Remote(args.host, args.resolution), asyncio.Event()
    await remote.connect()
    runner = web.AppRunner(app_for(remote, token, stop))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", args.port).start()
    print(f"ready on http://127.0.0.1:{args.port} (token in {token_file})", flush=True)
    try:
        await asyncio.wait_for(stop.wait(), timeout=args.max_minutes * 60)
    except asyncio.TimeoutError:
        print("time limit reached", flush=True)
    finally:
        remote.close()
        await runner.cleanup()
        token_file.unlink(missing_ok=True)
        await asyncio.sleep(1)
        print("disconnected", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
