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

For the best of them it fetches what the library's own artists get (MusicBrainz, Wikipedia, a photo), their albums and EPs, and where to listen (Bandcamp, streaming services, YouTube). With a ListenBrainz token, "Start here" is the artist's most played album; without one it is their most rated.

**What you play.** With a ListenBrainz token, the scout copies your listens (all of them the first time, then only new ones) and weights each library artist by them, so recommendations follow what you play, not what you own. Plays fade with a 90 day half-life, so what you played this month counts most, and a little of the all-time count stays for old favourites. An artist you never play counts a tenth as much as one you played once. Without a token, an artist counts by how many of their albums you hold.

**What you rate.** Rate any album 0 to 10 on its page (tap the same number again to take it back); Albums sorts by rating. An artist's weight is then multiplied by the mean of their ratings: 5 changes nothing, 10 counts four times, 0 a quarter. Ratings are kept by release group (or folder, for albums without one), so a rescan never loses them.

The first pass takes about half an hour. It runs again every 6 hours and after a scan, fetching only what is missing; answers are refreshed after 30 days, and a failed refresh keeps the answer it had.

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

The scan runs when the API starts and after `POST /api/scan`; only folders whose files changed are read again.

## Running it on a server

1. On the machine with the music: `make discover-install`. The first run writes a starter config; set `music_path` (and `host: 0.0.0.0` if the UI runs elsewhere) and run it again. It installs `lp-discover.service` as a user service pointing at this checkout. To keep it running while you are logged out, enable lingering for your user (`loginctl enable-linger`, which may need root).
2. For the UI on Kubernetes: copy `deploy/discover/local.env.example` to `deploy/discover/local.env` (gitignored) and fill in the namespace, hostname, TLS secret, the API's address as the cluster sees it, the kube context and the image registry. `make discover-build` builds an nginx image (unprivileged, read-only root) with the UI baked in (`deploy/discover/Dockerfile`), tags it with the date and commit (`-dirty` for uncommitted work) and pushes it; `make discover-deploy` installs the Helm chart in `deploy/discover/helm/lp-discover` as release `lp-discover` with that image; `make discover-ship` does both. nginx's config, with the API address, is a ConfigMap in the chart. `discover-template` renders the chart, and `discover-status`, `discover-logs` and `discover-undeploy` do what they say.

## API

| Endpoint | Returns |
|---|---|
| `GET /api/status` | counts, last scan, MusicBrainz progress |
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
