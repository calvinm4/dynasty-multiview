"""Grab one current video frame from a live Twitch or YouTube channel.

A channel key is a Twitch login, or "yt." plus a YouTube channel ID.

streamlink resolves the channel's HLS playlist; ffmpeg decodes the first frame of
its newest segment. The playlist says when that segment was broadcast, so every
frame comes with its broadcast time. The viewer page uses it to never show a
score before the viewer's own player has reached that moment.
"""
from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import requests

from streamlink import Streamlink
from streamlink.exceptions import StreamlinkError

# Lowest quality that keeps the score bug readable. Names vary per channel.
QUALITIES = ("720p60", "720p", "720p30", "936p60", "1080p60", "1080p", "best")

# One session per site. The Twitch plugin leaves its own Referer and Origin headers
# on a session, and YouTube refuses requests that carry them.
_sessions: dict[str, Streamlink] = {}


def _session(site: str) -> Streamlink:
    if site not in _sessions:
        _sessions[site] = Streamlink()
        _sessions[site].set_option("stream-timeout", 20)
    return _sessions[site]


def stream_url(login: str) -> str | None:
    """HLS playlist URL for a live channel, or None when offline."""
    try:
        if login.startswith("yt."):
            streams = _session("youtube").streams(f"https://www.youtube.com/channel/{login[3:]}/live")
        else:
            streams = _session("twitch").streams(f"https://www.twitch.tv/{login}")
    except StreamlinkError:
        return None
    for q in QUALITIES:
        if q in streams:
            return streams[q].url
    return None


def newest_segment(url: str) -> tuple[str, float] | None:
    """Address and broadcast time (epoch seconds) of the newest full segment in an HLS playlist.

    #EXT-X-PROGRAM-DATE-TIME gives the time of the segment after it; later
    segments add their durations. None when the playlist has no such time.
    """
    try:
        r = requests.get(url, timeout=8)
        r.raise_for_status()
    except requests.RequestException:
        return None
    clock, dur, newest = None, 0.0, None
    for line in r.text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            try:
                clock = datetime.fromisoformat(line.split(":", 1)[1].replace("Z", "+00:00")).timestamp()
            except ValueError:
                clock = None
        elif line.startswith("#EXTINF:"):
            m = re.match(r"#EXTINF:([\d.]+)", line)
            dur = float(m.group(1)) if m else 0.0
        elif line and not line.startswith("#"):
            if clock is not None:
                newest = (urljoin(url, line), clock)
                clock += dur
            dur = 0.0
    return newest


def _decode(source: str, out: Path, timeout: int, extra: tuple[str, ...] = ()) -> bool:
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *extra, "-i", source, "-frames:v", "1", "-q:v", "3", str(out)]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0 and out.exists() and out.stat().st_size > 0


def grab_frame(login: str, out: Path, url: str | None = None, timeout: int = 30) -> tuple[bool, float | None]:
    """Write one JPEG frame for `login` to `out`.

    Returns (success, broadcast time of the frame in epoch seconds). The time is
    None when the playlist does not carry one.
    """
    url = url or stream_url(login)
    if not url:
        return False, None
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    seg = newest_segment(url)
    if seg and _decode(seg[0], out, timeout):
        return True, seg[1]
    # No timed segment: take the newest frame the playlist offers, time unknown.
    return _decode(url, out, timeout, ("-live_start_index", "-1")), None


if __name__ == "__main__":
    here = Path(__file__).parent / "frames"
    for name in sys.argv[1:]:
        dest = here / f"{name}.jpg"
        ok, at = grab_frame(name, dest)
        print(f"{name}: {'saved ' + str(dest) if ok else 'offline or failed'}" + (f", broadcast {at:.1f}" if at else ""))
