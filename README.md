# Dynasty Multiview

Whip-around viewer for a league's Twitch streams. One static page, no build, no API key.

## Run

```sh
./start.command        # serves on http://localhost:8765 and opens it
```

Twitch embeds need an http(s) address. Opening `index.html` as a file does not work.

## Use

- **Roster**: starts with the CFB 27 Dynasty channels (`DEFAULT_ROSTER` in `index.html`). To change it, paste Twitch channel names, one per line. `name, Label` adds a display name.
- Live games go on screen on their own. Offline channels wait in the bottom strip.
- **Grid** shows equal tiles. **Focus** shows one big tile with the rest beside it.
- **Whip-around** rotates the big tile through every live game.
- One stream has audio at a time. Click the speaker on a tile.
- **Copy link** puts the roster in the URL, so one link gives the whole league the same view.

Keys: `1`–`9` pick a game, `←` `→` step, `M` mute, `G` grid, `F` focus, `W` whip-around, `C` chat, `R` roster.

## How live detection works

Twitch serves a preview image for a live channel and redirects to a placeholder for an
offline one. The page fetches a 2 KB preview per channel each minute. The player's own
online/offline events correct the tiles already on screen.

## Host it for the league

Any static HTTPS host works (GitHub Pages, Netlify, Cloudflare Pages). The page reads its
own hostname for Twitch's `parent` check, so it needs no change.
