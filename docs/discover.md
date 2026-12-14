# lp-discover

See what you have and how it connects: who played, produced and wrote each album, which labels and decades your library leans on, and the artists outside your library worth hearing next.

It reads your tags; it never writes to your music files.

## How it fits together

- **The API** (`python -m lpdiscover serve`) runs on the machine with the music. It indexes the library into a SQLite database, fetches credits from MusicBrainz in the background, and serves JSON and covers under `/api/`.
- **The web UI** (`lpdiscover/web/`) is static files that only talk to `/api/`. Any web server can host it, as long as it forwards `/api/` to the API.

For development, `make discover` runs both in one process.

## Where credits come from

1. **Tags.** Every album gets the credits its tags carry: performers, composers, lyricists, producers, engineers, mixers and the rest, in the names Picard writes. That needs no network.
2. **MusicBrainz.** Albums tagged with a MusicBrainz release id get the full credit list for that release: release, recording and work level (so songwriters too). Requests are spaced over one per second, as MusicBrainz asks, and each answer is cached, so a release is fetched once. When MusicBrainz has credits for an album they replace the tag ones.

A full library takes a while the first time (about 3 seconds a release, so roughly half an hour for 600 albums). After that only new albums are fetched. A release MusicBrainz does not know is not asked about again; a failed request is retried within the hour.

## Discover: artists you do not have yet

The API also looks beyond the library, on a thread of its own (`lpdiscover/outside.py`). Every artist it finds is ranked by how many of your artists point at it and how much you play those, and held back by how famous it is, so the list leans to what you have probably not heard. Artists already in the library never appear. Four sources:

- **Similar artists** from ListenBrainz (what people listen to in the same sessions) for each artist in the library.
- **Touring mates**: acts that shared a bill with one of your artists (MusicBrainz events). A bill of a few acts (a tour, a support slot) counts a lot; a festival counts a little; a whole tour together counts more than one show, but not thirty times more.
- **Side projects**: the other bands of your bands' members (MusicBrainz).
- **Listeners** from ListenBrainz, for the fame penalty and the "Lesser known" tab.

For the best of them it fetches what the library's own artists get (MusicBrainz, Wikipedia, a photo), their albums and EPs, and where to listen (Bandcamp, YouTube, YouTube Music, their own site). With a ListenBrainz token, "Start here" is the artist's most played album; without one it is their most rated.

**What you play.** With a ListenBrainz token, the scout copies your listens (all of them the first time, then only new ones) and weights each library artist by them, so recommendations follow what you play, not what you own. Plays fade with a 90 day half-life, so what you played this month counts most, and a little of the all-time count stays for old favourites. An artist you never play counts a tenth as much as one you played once. Without a token, an artist counts by how many of their albums you hold.

**What you rate.** Rate any album 0 to 10 on its page (tap the same number again to take it back); Albums sorts by rating. An artist's weight is then multiplied by the mean of their ratings: 5 changes nothing, 10 counts four times, 0 a quarter. Ratings are kept by release group (or folder, for albums without one), so a rescan never loses them.

The first pass takes about half an hour. It runs again every 6 hours and after a scan, fetching only what is missing; answers are refreshed after 30 days, and a failed refresh keeps the answer it had.

## The same vibe: matching by sound

Genre tags cannot tell two progressive metal records apart, so lp-discover also listens (`lpdiscover/vibe.py`, on a thread of its own). An album page then shows **Same vibe, not yet yours** (albums beyond the library that sound like it, one per artist) and an artist page **Bands you may like** (bands you have none of that sound like that artist's records, each with the one of their albums it is closest to).

**Hearing an album.** Up to five tracks spread over the record (intros and interludes skipped), three 30 second clips of each, at a quarter, half and three quarters. Each clip goes through Discogs-EffNet, Essentia's model trained on four million records, which describes its sound in 1280 numbers (texture, weight, density, movement); a small model on top scores 56 moods and themes, used only to put words to a match. The album is the mean of its clips. Library albums are heard from their files, the first time in about half an hour. Albums beyond it are heard from Bandcamp's streams, fetching only the bytes of the clips, or from YouTube when an artist has no Bandcamp. Only the numbers are kept.

**Where candidates come from.** Each library album is looked for on Bandcamp through its artist's MusicBrainz links, the ones you like best first, and its "fans also bought" list is kept. Those albums are heard, and the ones that sound like what you love are followed further, up to three steps from the library. The artists the rest of discover finds (similar, members, shows) are heard too, from their "start here" album. Bandcamp is asked one page at a time, two seconds apart; at most 400 albums are heard a day (`vibe: daily`).

**Your lens.** Albums are compared in a space made from the library itself: the 48 directions in which your albums differ most from each other, so a difference that never comes up in your collection counts for nothing. Directions that your ratings and plays follow are stretched, so a difference you care about counts more than one you do not. A match is ranked by how close it is to the album (or the artist's records, the ones you like more weighing more) and, for 30 percent, by how close it is to your most loved albums (the top 15 percent by rating and plays). Rating more albums sharpens it.

It needs `pip install -r requirements-vibe.txt` (essentia, onnxruntime); without them the rest of lp-discover runs as before. The models (Essentia's, CC BY-NC-SA 4.0, for personal use) are downloaded into `vibe: models_dir` on first start, about 20 MB.

Inside the library, the Discover page also finds paths of people between any two of your artists, the people who link the most of them, and what was released this week in other years.

## Install as an app

The web UI is a PWA: Chrome, Edge and Android offer to install it, and Safari adds it to the home screen. Its service worker keeps the app, covers and photos, and the pages you visited, so it opens with no network.

## Config

`~/.config/lp-discover/config.yml` (or `--config PATH`, or `LP_DISCOVER_CONFIG`):

```yaml
music_path: ~/Music
data_dir: ~/.local/share/lp-discover   # database and cover cache
host: 127.0.0.1                         # 0.0.0.0 to let another machine reach the API
port: 8420
musicbrainz:
  fetch: true                           # credits, and looking beyond the library
listenbrainz:
  token: ""                             # optional: listenbrainz.org/settings; weights by your listens
vibe:
  enabled: true                         # match by sound; needs requirements-vibe.txt
  models_dir: ~/.cache/lp-discover/models
  daily: 400                            # albums beyond the library heard per day, at most
  youtube: true                         # hear an album on YouTube when Bandcamp has no stream
  threads: 4                            # CPU threads for the models
```

## Commands

| Command | What it does |
|---|---|
| `make discover` | API and web UI on one port, for development |
| `make discover-scan` | index the library now (`ARGS=--full` rereads every file) |
| `make discover-fetch` | fetch missing MusicBrainz credits in the foreground, with progress |
| `make discover-install` | install the API as a systemd user service |
| `make discover-ship` | build the web UI image and deploy it to Kubernetes with Helm (`discover-build`, `discover-deploy` separately) |
| `make test-discover` | its tests |

The scan runs when the API starts, every 12 hours while it serves, and after `POST /api/scan`; only folders whose files changed are read again.

## Running it on a server

1. On the machine with the music: `make discover-install`. The first run writes a starter config; set `music_path` (and `host: 0.0.0.0` if the UI runs elsewhere) and run it again. It installs `lp-discover.service` as a user service pointing at this checkout. To keep it running while you are logged out, enable lingering for your user (`loginctl enable-linger`, which may need root).
2. For the UI on Kubernetes: copy `deploy/discover/local.env.example` to `deploy/discover/local.env` (gitignored) and fill in the namespace, hostname, TLS secret, the API's address as the cluster sees it, the kube context and the image registry. `make discover-build` builds an nginx image (unprivileged, read-only root) with the UI baked in (`deploy/discover/Dockerfile`), tags it with the date and commit (`-dirty` for uncommitted work) and pushes it; `make discover-deploy` installs the Helm chart in `deploy/discover/helm/lp-discover` as release `lp-discover` with that image; `make discover-ship` does both. nginx's config, with the API address, is a ConfigMap in the chart. `discover-template` renders the chart, and `discover-status`, `discover-logs` and `discover-undeploy` do what they say.

### Watching it

The API writes one line to its log (stderr, so the journal under systemd) every 5 minutes, in logfmt, for any log-based monitor to alert on:

```
status ok=1 scan_age_s=3600 albums=500 tracks=5000 artists=150 credits=20000 people=1500 described=1200 vibe_library=500 vibe_outside=300 vibe_today=12 vibe_cap=400 degraded=
pipeline_error stage=scout error="listens: RuntimeError('listens: HTTP 0')"
pipeline_recovered stage=scout
```

- No `status` line for a while: the service is down or stuck. `status_failed` means the status could not be read.
- `degraded` lists the pipelines failing now (`scan`, `musicbrainz`, `scout`, `vibe`). A pipeline is failing when a whole step fails: the listens sync, a round that ended in an exception, or a vibe round in which every outside album failed. One album or lookup that fails is only in `/api/status`'s `last_error`.
- `pipeline_error` and `pipeline_recovered` come once, when a pipeline starts or stops failing.
- `scan_age_s` above a day means the rescans have stopped.
- `vibe_today` counts outside albums heard today against the daily cap `vibe_cap`. At 0 all day, nothing was heard: either nothing is left to hear, or the sources are out of reach (then `degraded` includes `vibe`).

## API

| Endpoint | Returns |
|---|---|
| `GET /api/status` | counts, last scan, MusicBrainz, scout and vibe progress |
| `POST /api/scan` | starts a scan |
| `GET /api/artists` | album artists with album counts |
| `GET /api/albums[?artist=&sort=artist\|year\|added\|title\|rating]` | albums |
| `GET /api/albums/{id}` | one album: facts, credits grouped (Musicians, Production, Writing, Artwork, Other) with the tracks each covers, and the tracklist with per-track credits |
| `GET /api/albums/{id}/cover` | the cover image |
| `PUT /api/albums/{id}/rating` | rate an album: `{"rating": 0..10}`, or `null` to take it back |
| `GET /api/stats` | most credited people, labels, decades, release types |
| `GET /api/people/{key}` | an artist or credited person: albums, credits, who they work with, connected artists |
| `GET /api/discover` | paths of people between artists, the people who link the most, released this week |
| `GET /api/path?a=&b=` | the shortest chain of people between two artists |
| `GET /api/recommended[?lesser=&genre=&source=shows\|members]` | artists outside the library, best first |
| `GET /api/outside/{mbid}` | one of them: who they are, why they came up, albums, shared bills, where to listen |
| `GET /api/images/rg/{mbid}` | a release group's cover from the Cover Art Archive, cached |
| `GET /api/vibe/album/{id}` | albums beyond the library that sound like this one, with the mood words they share |
| `GET /api/vibe/artist?key=` | bands not in the library that sound like this artist, each with the closest of the artist's albums |
| `GET /api/images/bc/{art}` | a Bandcamp album's art, cached |
