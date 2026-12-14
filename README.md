# 🎬 s.cympfh.cc/video

[日本語](README.ja.md)

Multi-media service for VRChat video players. Converts video URLs, streams images, and provides YouTube search functionality.

## 🚀 Usage

All features use the same endpoint:
```
https://s.cympfh.cc/video?url={URL}
```

### 📹 Video Platforms

**YouTube**
```
https://s.cympfh.cc/video?url=https://www.youtube.com/watch?v=-fRA1CvuPXM
```
Note: VRChat supports YouTube directly, so conversion may not be needed.

**Bilibili**
```
https://s.cympfh.cc/video?url=https://www.bilibili.com/video/BV16P4y1M7AR
```
Wraps URLs for VRChat compatibility.

**NicoNico**
```
https://s.cympfh.cc/video?url=https://www.nicovideo.jp/watch/sm45154842
```
Converts to VRChat-compatible format.

**X (Twitter)**
```
https://s.cympfh.cc/video?url=https://x.com/pa_draws/status/1849228056537497835
```
Proxies video content for VRChat playback. Posts without a video but with photos are shown as an image slideshow (a single photo becomes a still image).

**SoundCloud**
```
https://s.cympfh.cc/video?url=https://soundcloud.com/forss/flickermood
```
Plays public tracks as a video: the track artwork (centered, with a blurred copy filling the 16:9 frame; black when the track has no artwork) stays on screen while the audio plays. It is an HLS stream (h264 + aac) that starts after the first few seconds are encoded, so VRChat players do not time out. No API key needed. Playlists and profiles are not supported.

Add `&effect=` to draw something that moves with the music on top of the artwork:

| `effect` | Looks like |
|---|---|
| (none), empty, or `off` | Artwork only, as above |
| `wave` | A glowing rainbow waveform across the bottom of the frame, its colors slowly flowing; the artwork shows through a little |
| `spectrum` | Glowing block bars along the bottom, bass in red on the left to treble in purple on the right; the artwork shows through a little |
| `circle` | The artwork cut into a circle, with a glowing rainbow waveform ring around it |
| `volume` | Left/right loudness meters at the right edge: green, yellow near loud, red only at the loudest |

```
https://s.cympfh.cc/video?url=https://soundcloud.com/forss/flickermood&effect=circle
```
`effect=` (empty) and `effect=off` (any case) are the same as leaving `effect` out. An unsupported name is a 400 for any URL, SoundCloud or not. A supported `effect` is ignored for other sites and with `&audio=1`. Playback still starts within a few seconds with an effect.

Add `&audio=1` for the previous audio-only behavior (a redirect to SoundCloud's own HLS audio stream):
```
https://s.cympfh.cc/video?url=https://soundcloud.com/forss/flickermood&audio=1
```

**Dropbox**
```
https://s.cympfh.cc/video?url=https://www.dropbox.com/scl/fi/gpossgymiiapbn491lefk/GeoPatterns.mp4?rlkey=uptyd4uv0boay4ltjwsebju3d%26dl=0
```
Publicly shared files (`/s/...` and `/scl/fi/...?rlkey=...`) are redirected to the file itself on `dl.dropboxusercontent.com`, which supports Range requests. The `rlkey` must stay in the URL. Audio files work the same way; image files are shown as a still image. Folders (`/sh/`, `/scl/fo/`) are not supported. If the share link contains `&`, percent-encode it as `%26` (and `?` as `%3F`) when putting it in `url=`; otherwise the rest of the link is read as separate query parameters of `/video`.

**Google Drive**
```
https://s.cympfh.cc/video?url=https://drive.google.com/file/d/1NAcyYvzOOUINBYuFLtCiRMN5Kk61n-or/view?usp=sharing
```
Publicly shared files (`/file/d/<id>/view`, `open?id=<id>`, `uc?id=<id>`) are redirected to `drive.usercontent.google.com/download`, which serves the file itself with Range support. Audio files work the same way; image files are shown as a still image. Folders and Google Docs files are not supported, and a file that is not shared publicly cannot be played.

### 🖼️ Images

**Single Image:**
```
https://s.cympfh.cc/video?url={IMAGE_URL}
```
Converts images to live streams. Supports PNG, JPG, JPEG, GIF, WebP formats and URLs returning image content.

**Image Slideshow:**
```
https://s.cympfh.cc/video?url={IMAGE_URL_1}&url={IMAGE_URL_2}&url={IMAGE_URL_3}&interval={SECONDS}
```
Creates a slideshow from multiple images (2-10 images). Each image displays for the specified interval (default: 5 seconds). The slideshow loops 10 times by default.

Example:
```
https://s.cympfh.cc/video?url=https://example.com/cat1.jpg&url=https://example.com/cat2.jpg&interval=10
```

**Upload:** `POST /video/upload` (multipart field `file`) stores an image and returns `url`, a stream link of the same shape. That link is always under `PUBLIC_BASE_URL`, which defaults to `https://s.cympfh.cc`. It does not follow `Host` or `X-Forwarded-*`. For a local player, set `PUBLIC_BASE_URL=http://127.0.0.1:8095`.

### 🔍 YouTube Search

**Search results as image:**
```
https://s.cympfh.cc/video?url=y!cats
```

**Direct video access:**
```
https://s.cympfh.cc/video?url=y!cats!0    # First result
https://s.cympfh.cc/video?url=y!cats!1    # Second result
```

### 🎲 Random Videos

```
https://s.cympfh.cc/video?url=random
```
Returns random video from curated list (updated hourly).

### 🔴 Random Live

```
https://s.cympfh.cc/video?url=random-live
```
Returns random live broadcast from curated list (updated hourly).
