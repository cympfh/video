import logging
import mimetypes
import os
from pathlib import Path
from enum import Enum
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import util
from util.streaming.effects import parse_effect
from util.streaming.uploads import (
    UploadStore,
    content_type_for,
    default_upload_dir,
    ImageTooLarge,
    detect_image,
    downscale_image,
    public_stream_url,
    resolve_stored_upload,
    MAX_UPLOAD_BYTES,
)

logger = logging.getLogger("uvicorn")


def register_hls_media_types() -> None:
    """Map ``.ts`` to MPEG-TS instead of a Qt Linguist translation.

    Debian and Ubuntu register ``.ts`` as ``text/vnd.trolltech.linguist``.
    HLS segments under ``/video/stream`` are MPEG transport streams, so
    players need ``video/mp2t``. Playlists stay ``application/vnd.apple.mpegurl``.

    Examples
    --------
    >>> register_hls_media_types()
    >>> mimetypes.guess_type("seg_00000.ts")[0]
    'video/mp2t'
    >>> mimetypes.guess_type("index.m3u8")[0]
    'application/vnd.apple.mpegurl'
    >>> mimetypes.guess_type("still.png")[0]
    'image/png'
    >>> mimetypes.guess_type("clip.mp4")[0]
    'video/mp4'
    """
    mimetypes.add_type("video/mp2t", ".ts")


register_hls_media_types()
istream = util.ImageStream()
upload_store = UploadStore(default_upload_dir())
upload_store.ensure()
app = FastAPI(title="video")


IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")


class UrlType(Enum):
    Image = "image"
    Video = "video"
    YouTubeSearch = "youtube_search"
    Random = "random"
    RandomLive = "random-live"

    @classmethod
    async def from_url(cls, url: str) -> "UrlType":
        """URL種別を判定する

        >>> import asyncio
        >>> asyncio.run(UrlType.from_url("https://soundcloud.com/forss/flickermood"))
        <UrlType.Video: 'video'>
        >>> asyncio.run(UrlType.from_url("https://example.com/a.png"))
        <UrlType.Image: 'image'>
        """
        # Prefer random-live over random (longer alias first)
        if url.startswith("random-live") or (
            url.startswith("random-") and "random-live".startswith(url)
        ):
            return cls.RandomLive
        if "random".startswith(url):
            return cls.Random

        # YouTube検索? (y!{keyword})
        if url.startswith("y!"):
            return cls.YouTubeSearch

        # Invalid URL
        if not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="Invalid URL")

        # SoundCloud のトラックは画像ではない。HEAD を省いて最初のセグメントを早める
        if util.SoundCloud().is_track(url):
            return cls.Video

        # Dropbox / Google Drive の共有リンクはプレビュー用の HTML を返すので、
        # HEAD ではなく convert() で書き換えた先を見る
        for drive in (util.Dropbox(), util.GoogleDrive()):
            if drive.is_file(url):
                return await cls._from_direct_file(drive.direct_url(url))

        return await cls._probe(url)

    @classmethod
    async def _from_direct_file(cls, direct: str) -> "UrlType":
        """書き換え済みの Dropbox / Google Drive のファイル URL の種別

        拡張子で画像と分かるものは画像。それ以外は Range つき GET で Content-Type を見る
        (Dropbox は HEAD に application/json を返す)。分からなければ動画と見做す。
        """
        path = direct.split("?", 1)[0].lower()
        if path.endswith(IMAGE_EXTENSIONS):
            return cls.Image
        async with httpx.AsyncClient(follow_redirects=True) as client:
            try:
                async with client.stream(
                    "GET",
                    direct,
                    headers={"Accept": "*/*", "Range": "bytes=0-0"},
                    timeout=5.0,
                ) as response:
                    content_type = response.headers.get("content-type", "")
            except httpx.RequestError:
                logger.warning(f"Failed to fetch URL header: {direct}")
                return cls.Video
        if content_type.startswith("image/"):
            return cls.Image
        return cls.Video

    @classmethod
    async def _probe(cls, url: str) -> "UrlType":
        # 画像?
        if url.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
            return cls.Image
        async with httpx.AsyncClient() as client:
            try:
                response = await client.head(
                    url, headers={"Accept": "*/*"}, timeout=2.0
                )
                content_type = response.headers.get("content-type", "")
                if content_type.startswith("image/"):
                    return cls.Image
            except httpx.RequestError:
                logger.warning(f"Failed to fetch URL header: {url}")
                raise HTTPException(
                    status_code=400, detail="Failed to fetch URL header"
                )

        # その他は動画と見做す
        return cls.Video


INDEX_HTML = Path(__file__).parent / "static" / "index.html"
FAVICON_ICO = Path(__file__).parent / "static" / "favicon.ico"
FAVICON_PNG = Path(__file__).parent / "static" / "favicon.png"


def index_page() -> FileResponse:
    return FileResponse(INDEX_HTML)


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/video/favicon.ico", include_in_schema=False)
async def favicon_ico():
    return FileResponse(FAVICON_ICO)


@app.get("/favicon.png", include_in_schema=False)
@app.get("/video/favicon.png", include_in_schema=False)
async def favicon_png():
    return FileResponse(FAVICON_PNG)


def _trusted_upload_hosts(request: Request) -> set[str]:
    hosts = {"s.cympfh.cc", "localhost", "127.0.0.1"}
    if request.url.hostname:
        hosts.add(request.url.hostname.lower())
    return hosts


def _direct_file_url(url: str) -> str:
    """Dropbox / Google Drive の共有リンクならファイル本体の URL、それ以外はそのまま

    >>> _direct_file_url("https://www.dropbox.com/scl/fi/abc/a.jpg?rlkey=xyz&dl=0")
    'https://dl.dropboxusercontent.com/scl/fi/abc/a.jpg?rlkey=xyz'
    >>> _direct_file_url("https://drive.google.com/file/d/abc/view?usp=sharing")
    'https://drive.usercontent.google.com/download?id=abc&export=download&confirm=t'
    >>> _direct_file_url("https://example.com/a.jpg")
    'https://example.com/a.jpg'
    """
    for drive in (util.Dropbox(), util.GoogleDrive()):
        if drive.is_file(url):
            return drive.direct_url(url)
    return url


def _local_upload(url: str, request: Request) -> Path | None:
    """Local file for a trusted upload URL, or None when ``url`` is not one."""
    try:
        return resolve_stored_upload(
            url,
            upload_store.directory,
            trusted_hosts=_trusted_upload_hosts(request),
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Uploaded image not found")


@app.get("/")
async def root(
    request: Request,
    url: list[str] | None = Query(None),
    interval: int = Query(8, ge=1, le=30),
    loop: int = Query(100, ge=1),
    p: int | None = Query(None, ge=1),
    audio: bool = Query(False),
    effect: str | None = Query(None),
):
    """Redirect API

    Parameters
    ----------
    url
        画像/動画のURL（複数指定可能）
        2つ以上の場合はスライドショーモード
    interval
        スライドショーの画像切り替え間隔（秒）
    loop
        スライドショーのループ回数（デフォルト: 100）
    p
        ビリビリ動画のページ番号（シリーズの何本目か、1始まり）
    audio
        SoundCloud を音だけの HLS にリダイレクトする（既定はアートワーク付きの映像）
    effect
        SoundCloud の映像に重ねる演出 (wave / spectrum / circle / volume)。
        省略・空・``off`` は演出なし。知らない名前は 400。``audio=1`` のときと SoundCloud 以外では無視する
    """
    if not url:
        return index_page()
    try:
        effect = parse_effect(effect)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # スライドショーモード判定
    if len(url) >= 2:
        logger.info(
            f"Slideshow mode: {len(url)} images, duration={interval}s, loop={loop}"
        )
        local_paths = {}
        for item in url:
            local = _local_upload(item, request)
            if local is not None:
                local_paths[item] = str(local)
        # Dropbox / Google Drive の共有リンクは、ファイル本体の URL から画像を取る
        urls = [_direct_file_url(item) for item in url]
        local_paths = {_direct_file_url(k): v for k, v in local_paths.items()}
        return await istream.get_slideshow(
            urls=urls,
            duration=interval,
            loop_count=loop,
            local_paths=local_paths or None,
        )

    # 単一URL（既存の動作）
    url: str = url[0]
    url_type = await UrlType.from_url(url)
    logger.info(f"Accepted {url_type}({url})")

    match url_type:
        case UrlType.Video:
            # X のステータスは動画とは限らない。動画があればリダイレクト、
            # 画像だけならスライドショー(1枚なら通常の画像ストリーム)にする
            x = util.X()
            if x.is_status(url):
                try:
                    media = await x.resolve(url)
                except (LookupError, httpx.HTTPError, ValueError) as e:
                    logger.warning(f"Failed to resolve X status: {url}: {e}")
                    raise HTTPException(
                        status_code=502, detail="Failed to resolve X status"
                    )
                if media.mp4:
                    logger.info(f"X video: {url} -> {media.mp4}")
                    return RedirectResponse(media.mp4)
                logger.info(f"X photos: {url} -> {len(media.photos)} images")
                if len(media.photos) == 1:
                    return await istream.get(url=media.photos[0])
                return await istream.get_slideshow(
                    urls=media.photos, duration=interval, loop_count=loop
                )
            # SoundCloud はアートワークの静止画に音を重ねた HLS にする。
            # ?audio=1 なら従来どおり音だけの HLS へリダイレクト (convert)
            sc = util.SoundCloud()
            if sc.is_track(url) and not audio:
                return await soundcloud_video(url, effect)
            converted_url = await convert(url, p=p)
            logger.info(f"Video URL converted: {url} -> {converted_url}")
            return RedirectResponse(converted_url)

        case UrlType.Random:
            video_url = await util.Random().get()
            converted_url = await convert(video_url)
            logger.info(f"A random video chosen: {converted_url}")
            return RedirectResponse(converted_url)

        case UrlType.RandomLive:
            try:
                live_url = await util.RandomLive().get()
            except LookupError as e:
                raise HTTPException(status_code=404, detail=str(e))
            converted_url = await convert(live_url)
            logger.info(f"A random live stream chosen: {converted_url}")
            return RedirectResponse(converted_url)

        case UrlType.Image:
            local = _local_upload(url, request)
            if local is not None:
                logger.info(f"Streaming an uploaded image: {local.name}")
                return await istream.get(path=str(local))
            # Dropbox / Google Drive の共有リンクはプレビュー用 HTML なので、
            # ファイル本体の URL から画像を取る
            image_url = _direct_file_url(url)
            logger.info(f"Streaming an image: {image_url}")
            return await istream.get(url=image_url)

        case UrlType.YouTubeSearch:
            url_part = url[2:]  # y! の後の部分を取得

            # y!{keyword}!{index} の場合は特定の動画を取得
            if "!" in url_part:
                parts = url_part.split("!")
                keyword = parts[0]
                try:
                    index = int(parts[1])
                    youtube = util.YouTube()
                    video_info = await youtube.get_from_search(keyword, index)
                    logger.info(f"Redirecting to YouTube video: {video_info['url']}")
                    return RedirectResponse(video_info["url"])
                except (ValueError, IndexError):
                    # インデックスが無効な場合は検索結果画像を表示
                    pass

            # y!{keyword} の場合は検索結果画像を表示
            keyword = url_part.split("!")[0]  # !があっても最初の部分をキーワードとする
            logger.info(f"YouTube search for keyword: {keyword}")
            image_path = await util.YouTube().search_result(keyword)
            return await istream.get(path=image_path)


@app.get("/video")
async def video(
    request: Request,
    url: list[str] | None = Query(None),
    interval: int = Query(8, ge=1, le=30),
    loop: int = Query(100, ge=1),
    p: int | None = Query(None, ge=1),
    audio: bool = Query(False),
    effect: str | None = Query(None),
):
    if not url:
        return index_page()
    return await root(request, url, interval, loop, p, audio, effect)


async def soundcloud_video(url: str, effect: str | None = None):
    """SoundCloud トラックを、アートワーク + 音声 の HLS (h264 + aac) で返す

    ``effect`` は ``parse_effect`` 済みの演出名 (None なら静止画だけ)
    """
    key = url.split("?")[0].split("#")[0].rstrip("/")
    # 同じトラック (と演出) の同時リクエストは 1 本の ffmpeg を待ち合わせる
    async with istream.audio_lock(key, effect):
        return await _soundcloud_video_locked(url, key, effect)


async def _soundcloud_video_locked(url: str, key: str, effect: str | None = None):
    cached = await istream.cached_audio_stream(key, effect=effect)
    if cached is not None:
        return cached
    try:
        track = await util.SoundCloud().resolve(url)
    except (LookupError, httpx.HTTPError, ValueError) as e:
        logger.warning(f"Failed to resolve SoundCloud track: {url}: {e}")
        raise HTTPException(
            status_code=502, detail="Failed to resolve SoundCloud track"
        )
    logger.info(
        f"SoundCloud video: {url} ({track.duration}s, artwork={track.artwork_url},"
        f" effect={effect})"
    )
    return await istream.get_with_audio(
        key=key,
        audio_url=track.stream_url,
        artwork_url=track.artwork_url,
        duration=track.duration,
        effect=effect,
    )


async def convert(url: str, p: int | None = None) -> str:
    """一部動画URLを専用URLに変換する

    Parameters
    ----------
    url
        変換対象の動画URL
    p
        ビリビリ動画のページ番号（シリーズの何本目か、1始まり）

    Examples
    --------
    ニコニコ動画
    >>> import asyncio
    >>> asyncio.run(convert("https://www.nicovideo.jp/watch/sm44886216"))
    'https://www.nicovideo.life/watch?v=sm44886216'

    >>> asyncio.run(convert("https://www.nicovideo.jp/watch/sm44886216?hoge=fuga"))
    'https://www.nicovideo.life/watch?v=sm44886216'

    ビリビリ動画
    >>> asyncio.run(convert("https://www.bilibili.com/video/BV1smLczPEa5/?spm_id_from=333.1007.tianma.1-1-1.click"))
    'https://biliplayer.91vrchat.com/player/?url=https://www.bilibili.com/video/BV1smLczPEa5/?spm_id_from=333.1007.tianma.1-1-1.click'

    >>> asyncio.run(convert("https://www.bilibili.com/video/BV1y13462ESA", p=4))
    'https://biliplayer.91vrchat.com/player/?url=https://www.bilibili.com/video/BV1y13462ESA&p=4'

    iwara
    >>> asyncio.run(convert("https://www.iwara.tv/video/rdcIORhbbfaf15"))
    'https://nicovrc.net/?url=https://www.iwara.tv/video/rdcIORhbbfaf15'

    Dropbox / Google Drive の公開共有リンクはファイル本体の URL にする
    >>> asyncio.run(convert("https://www.dropbox.com/scl/fi/abc123/a.mp4?rlkey=xyz&dl=0"))
    'https://dl.dropboxusercontent.com/scl/fi/abc123/a.mp4?rlkey=xyz'

    >>> asyncio.run(convert("https://drive.google.com/file/d/abc123/view?usp=sharing"))
    'https://drive.usercontent.google.com/download?id=abc123&export=download&confirm=t'

    それ以外はそのまま返す
    >>> asyncio.run(convert("https://www.youtube.com/watch?v=abcd"))
    'https://www.youtube.com/watch?v=abcd'
    """

    # ニコニコ動画
    if "nicovideo.jp/watch/" in url:
        video_id = url.split("/")[-1].split("?")[0]
        return f"https://www.nicovideo.life/watch?v={video_id}"

    # ビリビリ動画
    if "bilibili.com/video/" in url:
        result = f"https://biliplayer.91vrchat.com/player/?url={url}"
        if p is not None:
            result += f"&p={p}"
        return result

    # iwara
    if "iwara.tv/video/" in url:
        return f"https://nicovrc.net/?url={url}"

    # hanimeone / hanime1: CDN は Referer がないと囮の m3u8 を返す。
    # 署名付き mp4 をこちらで中継する。
    hanime = util.Hanime()
    if hanime.is_watch(url):
        try:
            media = await hanime.resolve(url)
        except (LookupError, httpx.HTTPError, ValueError) as e:
            logger.warning(f"Failed to resolve hanime video: {url}: {e}")
            raise HTTPException(
                status_code=502, detail="Failed to resolve hanime video"
            )
        logger.info(
            f"Hanime {media.video_id} resolved at {media.quality}p via {media.referer}"
        )
        return hanime.proxy_path(url)

    # X (Twitter): syndication で mp4 を直接返す。nicovrc は使わない。
    x = util.X()
    if x.is_status(url):
        try:
            return await x.resolve_mp4(url)
        except (LookupError, httpx.HTTPError, ValueError) as e:
            logger.warning(f"Failed to resolve X video: {url}: {e}")
            raise HTTPException(status_code=502, detail="Failed to resolve X video")

    # SoundCloud: api-v2 で HLS (m3u8) のストリーム URL に解決する
    sc = util.SoundCloud()
    if sc.is_track(url):
        try:
            return await sc.resolve_stream(url)
        except (LookupError, httpx.HTTPError, ValueError) as e:
            logger.warning(f"Failed to resolve SoundCloud track: {url}: {e}")
            raise HTTPException(
                status_code=502, detail="Failed to resolve SoundCloud track"
            )

    # Dropbox / Google Drive: 公開共有リンクを、ファイル本体を返す URL に書き換える
    dropbox = util.Dropbox()
    if dropbox.is_file(url):
        direct = dropbox.direct_url(url)
        logger.info(f"Dropbox file: {url} -> {direct}")
        return direct
    gdrive = util.GoogleDrive()
    if gdrive.is_file(url):
        direct = gdrive.direct_url(url)
        logger.info(f"Google Drive file: {url} -> {direct}")
        return direct

    # それ以外はそのまま返す
    return url


@app.api_route(
    "/video/hanime/{video_id}",
    methods=["GET", "HEAD"],
    include_in_schema=False,
)
async def hanime_media(video_id: str, request: Request):
    if not video_id.isdigit():
        raise HTTPException(status_code=400, detail="Invalid hanime id")

    hanime = util.Hanime()
    try:
        media = hanime.cached(video_id) or await hanime.resolve(
            f"https://hanimeone.me/watch?v={video_id}"
        )
    except (LookupError, httpx.HTTPError, ValueError) as e:
        logger.warning(f"Failed to resolve hanime video: {video_id}: {e}")
        raise HTTPException(status_code=502, detail="Failed to resolve hanime video")

    range_header = None if request.method == "HEAD" else request.headers.get("range")
    headers = hanime.upstream_headers(media, range_header)
    timeout = httpx.Timeout(20.0, read=120.0)
    client = httpx.AsyncClient(follow_redirects=True, timeout=timeout)
    try:
        upstream = await client.send(
            client.build_request(request.method, media.media_url, headers=headers),
            stream=True,
        )
    except httpx.HTTPError as e:
        await client.aclose()
        hanime.invalidate(video_id)
        logger.warning(f"Failed to fetch hanime video: {video_id}: {e}")
        raise HTTPException(status_code=502, detail="Failed to resolve hanime video")

    content_type = upstream.headers.get("content-type", "")
    if upstream.status_code not in (200, 206) or "mpegurl" in content_type:
        await upstream.aclose()
        await client.aclose()
        hanime.invalidate(video_id)
        logger.warning(
            f"Hanime upstream rejected: {video_id}: "
            f"{upstream.status_code} {content_type}"
        )
        raise HTTPException(status_code=502, detail="Failed to resolve hanime video")

    out_headers: dict[str, str] = {"content-type": "video/mp4"}
    for key in (
        "content-length",
        "content-range",
        "accept-ranges",
        "etag",
        "last-modified",
    ):
        value = upstream.headers.get(key)
        if value:
            out_headers[key] = value
    out_headers.setdefault("accept-ranges", "bytes")

    if request.method == "HEAD":
        await upstream.aclose()
        await client.aclose()
        return Response(status_code=upstream.status_code, headers=out_headers)

    async def body():
        try:
            async for chunk in upstream.aiter_bytes(64 * 1024):
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        body(), status_code=upstream.status_code, headers=out_headers
    )


DEFAULT_PUBLIC_BASE_URL = "https://s.cympfh.cc"


def public_base_url(raw: str | None = None) -> str:
    """Origin prefixed onto upload stream URLs.

    Empty means ``https://s.cympfh.cc``. A local server can set
    ``PUBLIC_BASE_URL`` to something like ``http://127.0.0.1:8095``.
    Request headers are not consulted.

    Examples
    --------
    >>> public_base_url(None)
    'https://s.cympfh.cc'
    >>> public_base_url("  ")
    'https://s.cympfh.cc'
    >>> public_base_url("https://s.cympfh.cc/")
    'https://s.cympfh.cc'
    >>> public_base_url("http://127.0.0.1:8095/")
    'http://127.0.0.1:8095'
    >>> public_base_url("ftp://s.cympfh.cc")
    Traceback (most recent call last):
    ...
    ValueError: PUBLIC_BASE_URL must be an absolute http(s) origin
    """
    value = (raw or "").strip() or DEFAULT_PUBLIC_BASE_URL
    parsed = urlparse(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or parsed.username
    ):
        raise ValueError("PUBLIC_BASE_URL must be an absolute http(s) origin")
    return f"{parsed.scheme}://{parsed.netloc}"


def configured_public_base() -> str:
    return public_base_url(os.environ.get("PUBLIC_BASE_URL"))


def _posted_upload_url(
    headers: dict[str, str] | None = None,
    public_base: str | None = None,
) -> str:
    """POST a tiny PNG and return the stream URL the handler built.

    ``public_base`` is written to ``PUBLIC_BASE_URL`` for the request.
    ``None`` clears that variable so the default origin is used. Spoofed
    forwarding headers must not change the result.

    Examples
    --------
    >>> spoofed = {
    ...     "x-forwarded-proto": "http",
    ...     "x-forwarded-host": "evil.example",
    ...     "host": "evil.example",
    ... }
    >>> url = _posted_upload_url(spoofed)
    >>> url.startswith("https://s.cympfh.cc/video?url=")
    True
    >>> "https%3A%2F%2Fs.cympfh.cc%2Fvideo%2Fuploads%2F" in url
    True
    >>> "evil.example" not in url
    True
    >>> local = _posted_upload_url(spoofed, "http://127.0.0.1:8095")
    >>> local.startswith("http://127.0.0.1:8095/video?url=")
    True
    >>> "http%3A%2F%2F127.0.0.1%3A8095%2Fvideo%2Fuploads%2F" in local
    True
    >>> "evil.example" not in local
    True
    """
    import io
    import tempfile
    from pathlib import Path

    from fastapi.testclient import TestClient
    from PIL import Image

    from util.streaming.uploads import UploadStore

    global upload_store
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), (9, 9, 9)).save(buffer, format="PNG")
    payload = buffer.getvalue()
    previous = upload_store
    saved = os.environ.get("PUBLIC_BASE_URL")
    if public_base is None:
        os.environ.pop("PUBLIC_BASE_URL", None)
    else:
        os.environ["PUBLIC_BASE_URL"] = public_base
    with tempfile.TemporaryDirectory() as tmp:
        upload_store = UploadStore(Path(tmp))
        upload_store.ensure()
        try:
            with TestClient(app) as client:
                response = client.post(
                    "/video/upload",
                    files={"file": ("dot.png", payload, "image/png")},
                    headers=headers or {},
                )
        finally:
            upload_store = previous
            if saved is None:
                os.environ.pop("PUBLIC_BASE_URL", None)
            else:
                os.environ["PUBLIC_BASE_URL"] = saved
    response.raise_for_status()
    return response.json()["url"]


def _accept_upload(data: bytes, kind: str):
    """Decode, downscale, and store. Runs off the event loop."""
    fitted = downscale_image(data, kind)
    record = upload_store.add(fitted, kind)
    logger.info(f"Stored upload {record.name} ({len(fitted)} bytes)")
    return record


async def _read_upload(upload: UploadFile) -> bytes:
    buffer = bytearray()
    while True:
        chunk = await upload.read(1024 * 1024)
        if not chunk:
            break
        if len(buffer) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Image exceeds 20MB")
        buffer.extend(chunk)
    return bytes(buffer)


@app.post("/video/upload")
async def upload_image(request: Request, file: UploadFile = File(...)):
    """Save an image and return a URL that ImageStream can play.

    ``url`` is a ``/video?url=...`` link, the same kind of URL the form builds
    for a remote image. ``path`` is the stored file, used to fill that form.
    """
    data = await _read_upload(file)
    kind = detect_image(data, file.content_type)
    if kind is None:
        raise HTTPException(status_code=400, detail="Only image files are accepted")
    try:
        record = await run_in_threadpool(_accept_upload, data, kind)
    except ImageTooLarge as exc:
        logger.warning(f"Rejected oversized upload: {exc}")
        raise HTTPException(status_code=400, detail="Image is too large")
    except (OSError, ValueError) as exc:
        logger.warning(f"Failed to downscale upload: {exc}")
        raise HTTPException(status_code=400, detail="Only image files are accepted")
    base = configured_public_base()
    logger.info(
        f"Upload {record.name} received {len(data)} bytes "
        f"(content-length {request.headers.get('content-length')})"
    )
    return {
        "url": public_stream_url(base, record.name),
        "path": f"/video/uploads/{record.name}",
    }


@app.get("/video/uploads/{name}")
async def uploaded_image(name: str):
    path = upload_store.get(name)
    if path is None:
        raise HTTPException(status_code=404, detail="Uploaded image not found")
    return FileResponse(
        path,
        media_type=content_type_for(name),
        headers={"x-content-type-options": "nosniff"},
    )


def _stream_content_types() -> tuple[str, str, str, str]:
    """Content-Type headers for files served from ``/video/stream``.

    Examples
    --------
    >>> _stream_content_types()
    ('video/mp2t', 'application/vnd.apple.mpegurl', 'image/png', 'video/mp4')
    """
    import shutil
    import tempfile

    from fastapi.testclient import TestClient

    directory = Path(tempfile.mkdtemp(prefix="ctype-", dir="stream"))
    try:
        (directory / "seg.ts").write_bytes(b"\x47" * 188)
        (directory / "index.m3u8").write_text("#EXTM3U\n", encoding="utf-8")
        (directory / "still.png").write_bytes(
            bytes.fromhex(
                "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753"
                "de0000000c4944415408d763f8ffff3f0005fe02fea2c3e61a0000000049454e"
                "44ae426082"
            )
        )
        (directory / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
        prefix = "/video/stream/" + directory.name
        with TestClient(app) as client:
            segment = client.get(prefix + "/seg.ts")
            playlist = client.get(prefix + "/index.m3u8")
            image = client.get(prefix + "/still.png")
            video = client.get(prefix + "/clip.mp4")
        for response in (segment, playlist, image, video):
            response.raise_for_status()
        return (
            segment.headers["content-type"],
            playlist.headers["content-type"],
            image.headers["content-type"],
            video.headers["content-type"],
        )
    finally:
        shutil.rmtree(directory, ignore_errors=True)


@app.get(f"/video/stream/{{stream_key}}/{util.ImageStream.EVENT_PLAYLIST}")
async def event_playlist(stream_key: str):
    """音声つきストリーム (SoundCloud) のプレイリスト

    ffmpeg が書く ``index.m3u8`` に ``#EXT-X-START`` を足して返す。
    セグメントは相対パスなので、従来どおり下の StaticFiles から配る。
    """
    if not (len(stream_key) == 64 and all(c in "0123456789abcdef" for c in stream_key)):
        raise HTTPException(status_code=404, detail="Not Found")
    path = Path("stream") / stream_key / "index.m3u8"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Not Found")
    return Response(
        content=util.ImageStream.with_start_at_beginning(text),
        media_type="application/vnd.apple.mpegurl",
        headers={"cache-control": "no-cache"},
    )


def _event_playlist_response() -> tuple[int, str, str, int]:
    """``start.m3u8`` が index.m3u8 に EXT-X-START を足して返すこと

    Examples
    --------
    >>> status, ctype, first_lines, missing = _event_playlist_response()
    >>> status, ctype
    (200, 'application/vnd.apple.mpegurl')
    >>> print(first_lines)
    #EXTM3U
    #EXT-X-START:TIME-OFFSET=0,PRECISE=YES
    #EXT-X-PLAYLIST-TYPE:EVENT
    >>> missing
    404
    """
    import shutil

    from fastapi.testclient import TestClient

    key = "f" * 63 + "0"
    directory = Path("stream") / key
    directory.mkdir(parents=True, exist_ok=True)
    try:
        (directory / "index.m3u8").write_text(
            "#EXTM3U\n#EXT-X-PLAYLIST-TYPE:EVENT\n#EXTINF:4.0,\nseg_00000.ts\n",
            encoding="utf-8",
        )
        with TestClient(app) as client:
            ok = client.get(f"/video/stream/{key}/start.m3u8")
            missing = client.get(f"/video/stream/{'e' * 64}/start.m3u8")
        return (
            ok.status_code,
            ok.headers["content-type"],
            "\n".join(ok.text.splitlines()[:3]),
            missing.status_code,
        )
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _unknown_effect_response() -> tuple[int, str]:
    """知らない ``effect`` は、URL を見に行く前に 400 で断る

    >>> _unknown_effect_response()
    (400, "Unknown effect 'sparkle'. Choose one of: off, wave, spectrum, circle, volume")
    """
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        r = client.get(
            "/video",
            params={
                "url": "https://soundcloud.com/forss/flickermood",
                "effect": "sparkle",
            },
        )
    return r.status_code, r.json()["detail"]


def _effect_off_reaches_soundcloud() -> list:
    """``effect`` の省略・空・``off`` はどれも演出なし (None) で SoundCloud の映像を作る

    >>> _effect_off_reaches_soundcloud()
    [None, None, None, None, None, 'wave']
    """
    from fastapi.testclient import TestClient

    global soundcloud_video
    seen = []
    original = soundcloud_video

    async def fake(url: str, effect: str | None = None):
        seen.append(effect)
        return Response(status_code=204)

    soundcloud_video = fake
    try:
        with TestClient(app) as client:
            base = {"url": "https://soundcloud.com/forss/flickermood"}
            client.get("/video", params=base)
            for value in ("", "  ", "off", " OFF ", "wave"):
                client.get("/video", params={**base, "effect": value})
    finally:
        soundcloud_video = original
    return seen


def _drive_image_uses_direct_url() -> list:
    """Dropbox / Google Drive の画像共有リンクは、ファイル本体の URL を画像ストリームに渡す

    >>> _drive_image_uses_direct_url()
    ['https://dl.dropboxusercontent.com/scl/fi/abc/a.png?rlkey=xyz', 'https://dl.dropboxusercontent.com/scl/fi/abc/a.png?rlkey=xyz', 'https://drive.usercontent.google.com/download?id=abc&export=download&confirm=t', ['https://dl.dropboxusercontent.com/scl/fi/abc/a.png?rlkey=xyz', 'https://drive.usercontent.google.com/download?id=def&export=download&confirm=t'], 307]
    """
    from fastapi.testclient import TestClient

    seen = []
    original_get, original_slideshow = istream.get, istream.get_slideshow
    original_probe = UrlType._from_direct_file

    async def fake_get(path=None, url=None):
        seen.append(url)
        return Response(status_code=204)

    async def fake_slideshow(urls, duration, loop_count, local_paths=None):
        seen.append(urls)
        return Response(status_code=204)

    async def fake_probe(cls, direct):
        return cls.Image

    istream.get, istream.get_slideshow = fake_get, fake_slideshow
    UrlType._from_direct_file = classmethod(fake_probe)
    try:
        with TestClient(app) as client:
            dbx = "https://www.dropbox.com/scl/fi/abc/a.png?rlkey=xyz&dl=0"
            gd = "https://drive.google.com/open?id=abc"
            client.get("/video", params={"url": dbx})
            client.get(
                "/video",
                params={"url": "https://dl.dropboxusercontent.com/scl/fi/abc/a.png?rlkey=xyz"},
            )
            client.get("/video", params={"url": gd})
            client.get(
                "/video",
                params=[
                    ("url", dbx),
                    ("url", "https://drive.google.com/file/d/def/view"),
                ],
            )
            # 動画なら直接ファイルへリダイレクト
            async def fake_video(cls, direct):
                return cls.Video

            UrlType._from_direct_file = classmethod(fake_video)
            r = client.get("/video", params={"url": dbx}, follow_redirects=False)
            seen.append(r.status_code)
    finally:
        istream.get, istream.get_slideshow = original_get, original_slideshow
        UrlType._from_direct_file = original_probe
    return seen


# ImageStream
app.mount("/video/stream", StaticFiles(directory="stream/"), name="stream")
