# Dynasty Multiview

Whip-around viewer for a league's Twitch streams. One static page, no build, no API key.

## Run

```sh
./start.command        # serves on http://localhost:8765 and opens it
```

Twitch embeds need an http(s) address. Opening `index.html` as a file does not work.

## Use

- **Roster**: starts with the CFB 27 Dynasty channels (`DEFAULT_ROSTER` in `index.html`). To change it, paste Twitch channel names, one per line. `name, Label` adds a display name. For a YouTube channel use the address with the channel ID: `youtube.com/channel/UC…, Label`.
- Live games go on screen on their own. Offline channels wait in the bottom strip.
- **Grid** shows equal tiles. **Focus** shows one big tile with the rest beside it.
- **Whip-around** rotates the big tile through every live game.
- One stream has audio at a time. Click the speaker on a tile.
- **Chat** opens a rail with two tabs: **League**, one room for everyone on the page, and **Stream**, the chat of the stream with audio.
- **Copy link** puts the roster in the URL, so one link gives the whole league the same view.

Keys: `1`–`9` pick a game, `←` `→` step, `M` mute, `G` grid, `F` focus, `W` whip-around, `C` chat, `R` roster, `S` schedule, `T` top 25. With a score feed: `A` auto focus.

## Schedule

**Schedule** (key `S`) lists the user games for each week: user vs user first, then user vs CPU, then byes. A team with a known channel has a button that puts that stream on screen. The page reads `schedule.json`; without that file the button stays hidden.

**Top 25** (key `T`) shows the poll with user teams marked, each team's move from last week's rank, and the teams that dropped out. The preseason poll has no last-week ranks, so moves start in week 1.

The game has no API for dynasty data. `schedule.json` is read from the game's own **Scores / Schedules** and **Top 25** screens over PS5 Remote Play. The text is read on the Mac with Apple's Vision framework. No model calls, no cost.

Refresh it (macOS, PS5 on the same network, the dynasty loaded):

```sh
python3 -m venv .venv-rp && .venv-rp/bin/pip install -r schedule/requirements.txt
.venv-rp/bin/pyremoteplay PS5_ADDRESS --register     # once: pairs with the console
.venv-rp/bin/python schedule/rp_server.py PS5_ADDRESS &
# On the console: dynasty hub > EA SPORTS Network > Scores / Schedules, filter NATIONAL.
cd schedule
../.venv-rp/bin/python week.py --out week.json                      # the week on screen, about 30 s
# On the console: Back, then open Top 25.
../.venv-rp/bin/python top25.py --out top25.json                    # the poll, about 10 s
../.venv-rp/bin/python build.py --season season.json --update week.json --top25 top25.json --teams teams.json --out ../schedule.json --year 2028
```

A new season needs the full read: start on the first week and run `week.py --season --out season.json` (about 10 minutes), then `build.py` without `--update`.

- `schedule/teams.json` names the user teams and their channels (a Twitch name, or `yt.` + YouTube channel ID).
- `week.py` presses only D-pad up and down and L2 (next week); `top25.py` presses only D-pad up and down. It checks the screen before every press and stops if the expected screen is not showing. Nothing on those screens changes the league.
- `rp_server.py` listens on localhost only and needs a token header, so no web page can press buttons. It disconnects after 30 minutes.
- `build.py` fixes misread team names and reports any team that shows up twice in one week.

## How live detection works

Twitch serves a preview image for a live channel and redirects to a placeholder for an
offline one. The page fetches a 2 KB preview per channel each minute. The player's own
online/offline events correct the tiles already on screen.

YouTube has no such address, and a page cannot read YouTube's own pages. So each minute the
page starts a muted, off-screen YouTube player on the channel's live-streams playlist
(`UULV` + channel ID, newest first) and asks it whether the first video is live. That takes a
few seconds and does not hold up the Twitch answers. A browser does not start a player in a
hidden tab, so the check waits until the tab is visible.

## Host it for the league

Any static HTTPS host works (GitHub Pages, Netlify, Cloudflare Pages). The page reads its
own hostname for Twitch's `parent` check, so it needs no change.

## Auto focus (optional)

A browser page cannot read the pixels of an embedded stream. So a small reader process reads
each live game's score bug and publishes a JSON feed, and the page follows the feed. With a feed,
each tile shows its game's score, and **Auto** (`A`) moves the big tile on its own:

| Key moment | Tag on the tile |
|---|---|
| 4th down with 3 yards or less to go, or 4th and goal | `4TH & 1`, `4TH & GOAL` |
| Goal to go | `GOAL TO GO` |
| Offense inside the opponent's 20 | `RED ZONE` |
| 3rd down with 8 yards or more to go | `3RD & 12` |

A game in a key moment takes the big tile within a few seconds. Close and late games rate higher;
a late blowout rates lower. When you pick a game by hand, Auto leaves it alone for one minute.
Without a feed the page works as before and the Auto button is hidden.

**No spoilers.** The reader sees a stream a few seconds before a viewer's player shows it, and that
gap differs per viewer. Every read carries the broadcast time of its video frame, taken from the
stream playlist. The page asks each player how far it is behind the broadcast and holds a read back
until that player has reached it. A tile never shows a score, clock or tag ahead of its video.
YouTube players do not report their delay, so the page assumes 40 seconds for them.

```sh
./autofocus.command        # macOS. Free: reads the screen with the system text reader, no account
```

How it works, one pass every 3 seconds (`producer/`):

1. `capture.py` grabs one frame per live channel, Twitch or YouTube (streamlink + ffmpeg).
2. `reader_ocr.py` reads the score bug with Apple's Vision text reader, about 0.2 s a frame: teams,
   score, quarter, clock, down and distance, ball position, possession.
3. `events.py` compares reads, ignores one-off misreads, names the key moment and rates the game.
4. `producer.py` serves the feed at `http://127.0.0.1:8770/feed.json`.

Tests: `.venv/bin/python -m unittest producer/test_events.py`

### One reader for the whole league

One person runs the reader; everyone's page reads the same feed. `feed-worker/` is a small
Cloudflare Worker (free plan) that holds the latest feed: the reader sends it with a key, any page
can read it.

```sh
cd feed-worker
npx wrangler deploy                      # prints https://dynasty-feed.<account>.workers.dev
npx wrangler secret put PUBLISH_KEY      # a long random string
```

Put the address in `PUBLIC_FEED` in `index.html` (`https://…/feed.json`). Put the same key in
`~/.config/dynasty-multiview/publish.key` on the reader's computer. `./autofocus.command` then
publishes on its own. The key is never stored in this repo.

A viewer can point the page at another feed in **Roster → Score feed address**. A page opened
from this folder reads the reader on the same computer.

## League chat

The **League** tab of the chat rail is one room for everyone who has the page open. Type a name
and a message. There are no accounts: a name is whatever someone types. The Chat button shows a
dot when a message arrives while the rail is closed.

The room runs in the same Cloudflare Worker as the score feed (`feed-worker/`, path `/chat`,
a WebSocket). What it does and keeps:

- Relays each message to everyone connected and keeps the last 200, so a newcomer sees recent talk.
- Plain text only, 300 characters a message, 5 messages in 10 seconds per person.
- Only pages listed in `ALLOWED_ORIGINS` (`wrangler.jsonc`) and pages on localhost may connect.
- Anyone who opens the page can read and write. To make the room private, set a league code:
  `npx wrangler secret put CHAT_KEY`. The page then asks each person for the code once.
- Wipe the history: `curl -X DELETE -H "Authorization: Bearer <PUBLISH_KEY>" https://…/chat`.

The room address is `PUBLIC_CHAT` in `index.html`.
