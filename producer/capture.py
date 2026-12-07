"""Grab one current video frame from a live Twitch or YouTube channel.

A channel key is a Twitch login, or "yt." plus a YouTube channel ID.

streamlink resolves the channel's HLS playlist; ffmpeg decodes one frame from it.
Returns None when the channel is offline or the grab fails.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from streamlink import Streamlink
from streamlink.exceptions import StreamlinkError

# Lowest quality that keeps the score bug readable. Names vary per channel.
QUALITIES = ("720p60", "720p", "720p30", "936p60", "1080p60", "1080p", "best")

_session = Streamlink()
_session.set_option("stream-timeout", 20)


def stream_url(login: str) -> str | None:
    """HLS playlist URL for a live channel, or None when offline."""
    try:
        page = f"https://www.youtube.com/channel/{login[3:]}/live" if login.startswith("yt.") else f"https://www.twitch.tv/{login}"
        streams = _session.streams(page)
    except StreamlinkError:
        return None
    for q in QUALITIES:
        if q in streams:
            return streams[q].url
    return None


def grab_frame(login: str, out: Path, url: str | None = None, timeout: int = 30) -> bool:
    """Write one JPEG frame for `login` to `out`. True on success."""
    url = url or stream_url(login)
    if not url:
        return False
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-nostdin", "-loglevel", "error", "-y",
        "-live_start_index", "-1",          # newest segment; the default starts three segments back
        "-i", url, "-frames:v", "1", "-q:v", "3", str(out),
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0 and out.exists() and out.stat().st_size > 0


if __name__ == "__main__":
    here = Path(__file__).parent / "frames"
    for name in sys.argv[1:]:
        dest = here / f"{name}.jpg"
        ok = grab_frame(name, dest)
        print(f"{name}: {'saved ' + str(dest) if ok else 'offline or failed'}")
