# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

FastAPI redirect service for VRChat video players. `GET /` and `GET /video` take `url` (repeatable), plus `interval` / `loop` for image slideshows, `p` for Bilibili page index, `audio` (SoundCloud audio-only), and `effect` (SoundCloud overlay: `wave` / `spectrum` / `circle` / `volume`).

Public examples use `https://s.cympfh.cc/video?url=...` (https, not http).

## Architecture

- **Main server**: `video-server.py`. `convert()` is async. Video / random / random-live paths `await convert()`.
- **Utility modules** in `util/` (classes are re-exported from `util/__init__.py`):
  - `sites/youtube.py` - YouTube Data API search and thumbnails. Needs `YOUTUBE_API_KEY`.
  - `streaming/image_stream.py` - Image and slideshow streaming, plus still image + audio HLS (`get_with_audio`, used for SoundCloud)
  - `streaming/effects.py` - `effect=` names (`parse_effect`), the ffmpeg `-filter_complex` per effect, and the `remap` coordinate maps for `circle`
  - `streaming/artwork.py` - Composes a 960x540 still frame from cover art (centered, blurred cover background, black fallback)
  - `streaming/uploads.py` - Saved image uploads and retention (newest 10, and uploaded within 7 days)
  - `random/videos.py` - Date-seeded pick from a public gist of video URLs
  - `random/live.py` - Date/hour-seeded walk of a secret gist of YouTube channel IDs or `@handle`s, first currently-live wins
  - `sites/x_video.py` - `X` class. Resolves a public status URL to a `video.twimg.com` mp4, or to the post's photos (`XMedia` via `resolve()`; `resolve_mp4()` stays video-only)
  - `sites/cloud_drive.py` - `Dropbox` and `GoogleDrive` classes. `is_file()` detects a public file share link; `direct_url()` rewrites it to the URL that serves the file itself (`dl.dropboxusercontent.com` with the same path and query minus `dl`/`raw`; `drive.usercontent.google.com/download?id=...&export=download&confirm=t`, keeping `resourcekey`)
  - `sites/soundcloud.py` - `SoundCloud` class. `resolve()` returns a `SoundCloudTrack` (HLS stream URL, artwork URL upgraded from `-large` to `-t500x500`, duration); `resolve_stream()` returns only the stream URL. Resolves a public track URL to its HLS (m3u8) stream via api-v2 with a client_id scraped from soundcloud.com assets (cached; re-scraped on 401/403). Tracks only (`/{user}/{slug}`); playlists/profiles pass through
- **Static**: `/video/stream` (HLS), `/video/uploads/{name}` (stored upload bytes). `.ts` segments are served as `video/mp2t` (the host mime database otherwise calls them Qt Linguist files). `.m3u8` stays `application/vnd.apple.mpegurl`.

### URL processing

`UrlType.from_url()` then `convert()`:

- **NicoNico** (`nicovideo.jp/watch/sm...`): rewrite to `https://www.nicovideo.life/watch?v={id}`.
- **Bilibili**: wrap with `https://biliplayer.91vrchat.com/player/?url=`. Optional query `p` (1-based) is appended as `&p=N`. Do not put `p` inside the raw video URL; the top-level query parser strips it.
- **iwara** (`iwara.tv/video/`): `https://nicovrc.net/?url={url}`.
- **X / Twitter** (`x.com` or `twitter.com` `/status/{id}`): the route calls `util.X.resolve()` once and branches: video → 307 to the mp4; photos only → `ImageStream` slideshow (single photo → still image). Video wins when a status mixes both. `convert()` still uses video-only `resolve_mp4()`. No nicovrc.
- **Dropbox / Google Drive**: public file share links are redirected to the direct file URL from `util.Dropbox` / `util.GoogleDrive` (no network call in `convert()`, no proxying, no yt-dlp). The share pages return preview HTML, so `UrlType.from_url()` does not HEAD the share link; it probes the rewritten URL with a `Range: bytes=0-0` GET (Dropbox answers HEAD on direct URLs with `application/json`). An image by extension or by `image/*` Content-Type goes to the image stream, which downloads from the direct file URL (`_direct_file_url()`, also applied to each slideshow URL), not the share page; the image and slideshow wait loops return 502 if ffmpeg exits before the playlist exists, and kill ffmpeg and return 504 if no playlist appears within `IMAGE_PLAYLIST_TIMEOUT` (30 s; with `-loop 1`, ffmpeg 7.1 keeps retrying an undecodable image instead of exiting). Everything else is treated as video and redirected, so audio files play as-is. Folders, Google Docs, and non-public files are not supported (the latter end up as the service's 404 page in the player).
- **SoundCloud** (`soundcloud.com/{user}/{track}`): by default the route builds a video. `soundcloud_video()` resolves the track (`util.SoundCloud.resolve()`), and `ImageStream.get_with_audio()` downloads the artwork (track `artwork_url` only; missing or failed download means a black frame), composes a 960x540 PNG with Pillow (`util/streaming/artwork.py`), and runs ffmpeg: `-loop 1 -framerate 8` still + the SoundCloud HLS audio, libx264 `ultrafast` `-tune stillimage` crf 30, GOP/keyframe every 4s, aac 128k 44.1kHz stereo, `-shortest` plus `-t duration+1`, HLS 4s segments, `-hls_list_size 0 -hls_playlist_type event`. No `-re`: a 4-minute track finishes in about 4-5s, and the redirect happens as soon as the first segment is in the playlist (about 1.7s warm, 2.6s with a cold client_id). The redirect target is `/video/stream/{key}/start.m3u8`, a route that serves ffmpeg's `index.m3u8` with `#EXT-X-START:TIME-OFFSET=0,PRECISE=YES` added so players treat the still-growing EVENT playlist from the start, not the live edge; segments stay relative and come from StaticFiles. The cache key is the track URL without query (signed stream URLs change every time), so a cached or in-progress stream redirects before any SoundCloud API call. A per-track asyncio lock keeps simultaneous requests on one ffmpeg. An unfinished playlist with no ffmpeg behind it (server restart) is discarded and rebuilt; ffmpeg failure before the first segment is 502. ffmpeg's log goes to `$TMPDIR/ffmpeg-{key}.log`, not the served directory, because it contains the signed URL. `UrlType.from_url()` skips the HEAD probe for SoundCloud tracks. `?audio=1` (and `convert()`, used by random) keeps the old behavior: resolve to the HLS m3u8 stream URL via `util.SoundCloud.resolve_stream()` and redirect. Stream URLs are CloudFront-signed (~12h); redirect, no proxying.
- **SoundCloud `effect=`**: checked first in `root()` by `parse_effect()` (empty or `off`, case-insensitive and trimmed, means no effect, the same as omitting it; unsupported name is 400 for any URL), ignored for other sites and with `audio=1`. Filters must exist in ffmpeg 5.1 (production): `showwaves` (`wave`, and `circle` via a mirrored strip bent by `remap` with PGM maps in `stream/_maps/`), `showcqt` weighted by `sqrt(a_weighting(f))` with `bar_g=4`, averaged into 64 blocky bars (`spectrum`); `wave`/`spectrum`/`circle` color a `geq` rainbow (one frame, `loop`ed) through the shape with `alphamerge`, plus a cheap glow (blur at 1/4 size), `showvolume` (`volume`: not `m=r`, which in ffmpeg 5.x skips the sqrt and follows within a few samples; instead `aeval` squares the audio, `lowpass=f=4:p=2` averages it, and `m=p` shows that mean square. With `ds=log` it is drawn tall and cropped to RMS -36..0 dB, colored by height since the `c` expression is a per-position LUT. Checked with a 1 kHz sine on 5.1.1 and 7.1: same heights, red from -6 dB); `wave`/`spectrum` are faded to `OVERLAY_OPACITY` (0.7). Band heights and gains (`WAVE_*`, `SPECTRUM_*`) are picked so loud tracks do not clip at the band's top edge. Effect mode is 15 fps, `-preset veryfast` (much smaller than ultrafast, filters dominate the speed), no `-tune stillimage`. The effect is part of the cache key and lock; no effect keeps the old key and command.
- **random**: gist list, shuffle seeded by UTC `YYYY/MM/DD`, index `hour % len`. Same day and hour returns the same video.
- **random-live**: same time seed, then walk the list until a channel is live. `?url=random-live` must be matched before the `random` prefix. Gist: secret `https://gist.github.com/cympfh/e8ee500adacbc1bbfc717ca7cbb2a9b4` (`random-live-users`, one `@handle` or channel ID per line). 404 if nobody is live.
- **Images**: single image, or 2+ `url=` values as a slideshow (`interval`, `loop`).
- **Uploaded images**: `POST /video/upload` (multipart field `file`) saves a real image under `uploads/` (`UPLOAD_DIR`) and returns `url` (`/video?url=...`, same shape as a remote image) plus `path` (`/video/uploads/{name}`). Names are random. Pillow work and the disk write run in a threadpool so a large upload does not block other requests. Caps: 20MB, 50 million pixels per frame, 200 frames, and 1 billion pixels across frames. Images larger than 1920×1080 are scaled down to fit that box, keeping aspect ratio: the browser does it before upload, and the server does it again so a direct API upload is stored within Full HD too. Stored files are re-encoded without EXIF/metadata; animations that pass the frame cap keep their frames. Each new upload keeps only generated files that are among the newest 10 and were uploaded within 7 days, then deletes those files and their `index.json` entries so old URLs 404. Other files in the directory are not removed. Trusted upload URLs are streamed from disk via ImageStream; they are not fetched back over HTTP. The form at `/video` accepts a drop on the existing URL box and fills that same convert/copy flow. The browser fits the drop in 1920×1080, then re-encodes (JPEG, then a smaller size) until the file is about 900KB or less so a 1MB proxy limit still accepts it. A file that is already that small, including an animated GIF, is uploaded unchanged. An animation that does not fit is sent as its first frame. If the browser cannot get under the limit, the page says so and does not upload. Failed uploads name the cause: 413 (too large, including an HTML body from nginx), 400 (the server's `detail` when it has one), 5xx, or a network error. The JSON `url` is always `{PUBLIC_BASE_URL}/video?url=...`. That variable defaults to `https://s.cympfh.cc` and is not taken from `Host`, `X-Forwarded-Host`, or `X-Forwarded-Proto`. Set it to `http://127.0.0.1:8095` (or another origin) for local playback. There is no auth or rate limit on the upload route. Files live on the container filesystem: the Dockerfile has no `VOLUME`, and `make run` is `docker run --rm` without `-v`, so uploads disappear when the container is recreated. That is acceptable because this storage is temporary.
- **YouTube search**: `y!{keyword}` image grid, `y!{keyword}!{index}` direct watch URL.

## External dependencies (what actually breaks playback)

These were checked 2026-09-08 against the README samples.

- **X does not use nicovrc.** Old code sent `x.com` to `nicovrc.net/proxy/?`, which 302s to `nicovrc.net/video/?url=...mp4`. That `/video/` player page hung (0 bytes, timeout) from more than one host. The twimg mp4 itself was fine (~97s, h264 1280x720).
- **X syndication** (`https://cdn.syndication.twimg.com/tweet-result?id=&token=`): public embed JSON, not the paid API. No post, search, or auth. Returns tweet text, user, and `mediaDetails[].video_info.variants`. We pick the highest-bitrate `video/mp4`. Token is `((id / 1e15) * pi)` with zeros and the decimal point stripped. Works for public status URLs that include video. Protected accounts are not returned. `possibly_sensitive` is not specially blocked; if the JSON has an mp4 we redirect, otherwise 502. Not verified against adult tweets.
- **NicoNico is indirectly nicovrc.** We only rewrite to `nicovideo.life`. That host 302s to `https://nicovrc.net/?url={original}?site=nicovideo.life_video`, and `https://www.nicovideo.life/` itself 302s to `https://nicovrc.net`. For the README sample that nicovrc URL returned `200` `application/vnd.apple.mpegurl` immediately. That is a different path from the hanging `/video/` player used by the old X proxy.
- **iwara** calls `nicovrc.net/?url=` directly (the current nicovrc form; old `/proxy/?` still works but is the path they asked callers to leave). If nicovrc is down, iwara breaks. X no longer does.
- **Bilibili** depends on `biliplayer.91vrchat.com`, not nicovrc. README sample BV was replaced with `BV16P4y1M7AR` after the previous sample disappeared (PR #8).

## Recent changes

- PR #6 / `c3c3471`: `random-live`.
- PR #7: README `random-live` copy aligned with random; service URLs switched to https; English README links `README.ja.md`.
- PR #8: Bilibili sample URL `BV16P4y1M7AR`.
- PR #11 / `60d7def`: X status URLs resolve to twimg mp4 via syndication. Deployed on s.cympfh.cc. Confirmed `307` to `video.twimg.com`, no nicovrc hop.
- Closed PR #9: an earlier attempt that still used nicovrc `/proxy/` only to peel the Location mp4. Dropped because it still depended on nicovrc.

## Development

```bash
uv sync
uv run fastapi run video-server.py --host 0.0.0.0 --port 8080
```

Docker: `make build` then `make run` (needs `YOUTUBE_API_KEY`).

## Environment

- **YOUTUBE_API_KEY**: YouTube search and `random-live` live checks (`eventType=live` after resolving `@handle` via `forHandle`).
- **PUBLIC_BASE_URL**: Origin used in `POST /video/upload`'s `url`. Default `https://s.cympfh.cc`. Example for a local player: `http://127.0.0.1:8095`.

## Testing

`convert()` docstring examples use `asyncio.run(convert(...))` because `convert` is async. They do not cover X resolution (that hits the network).

SoundCloud video pieces have offline doctests (no network): artwork URL upgrade in `util/sites/soundcloud.py`, frame composition in `util/streaming/artwork.py`, the ffmpeg command / `EXT-X-START` insertion / lock in `util/streaming/image_stream.py`, effect names and filtergraphs in `util/streaming/effects.py` (its doctest also runs every effect on a 1 s mono and stereo sine, so it needs ffmpeg), and the `start.m3u8` route plus the SoundCloud `from_url` shortcut in `video-server.py`:

```bash
uv run python -m doctest util/sites/soundcloud.py util/streaming/artwork.py util/streaming/image_stream.py util/streaming/effects.py video-server.py
```

Dropbox / Google Drive detection and rewriting are offline doctests in `util/sites/cloud_drive.py`; `video-server.py` also checks that Dropbox / Google Drive images reach the image stream through the direct file URL:

```bash
uv run python -m doctest util/sites/cloud_drive.py
```

Upload retention lives in `util/streaming/uploads.py`:

```bash
uv run python -m doctest util/streaming/uploads.py
```

Local check that matched production for X:

```
GET /video?url=https://x.com/pa_draws/status/1849228056537497835
-> 307 https://video.twimg.com/ext_tw_video/.../1280x720/....mp4
```

ffprobe: h264 1280x720, aac, duration ~96.9s, size 7173565.
