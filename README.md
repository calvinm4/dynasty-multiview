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
- **Copy link** puts the roster in the URL, so one link gives the whole league the same view.

Keys: `1`–`9` pick a game, `←` `→` step, `M` mute, `G` grid, `F` focus, `W` whip-around, `C` chat, `R` roster, `S` schedule, `T` top 25.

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
