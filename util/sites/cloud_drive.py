"""Turn public Dropbox / Google Drive share links into direct file URLs.

Both services serve a publicly shared file as the file itself once the URL is
rewritten, with Range requests, so the route just redirects there.

- Dropbox: ``www.dropbox.com/s/<id>/<name>`` and ``/scl/fi/<id>/<name>?rlkey=...``
  are served by ``dl.dropboxusercontent.com`` with the same path and query.
  ``rlkey`` (and ``st``) must be kept; ``dl`` / ``raw`` are dropped.
- Google Drive: ``/file/d/<id>``, ``open?id=``, ``uc?id=`` become
  ``drive.usercontent.google.com/download?id=<id>&export=download&confirm=t``.
  ``resourcekey`` is kept when the share link has one.
"""

import re
import urllib.parse

_DROPBOX_HOSTS = {
    "dropbox.com",
    "www.dropbox.com",
    "dl.dropbox.com",
    "dl.dropboxusercontent.com",
}
# /s/<id>/<name>, /scl/fi/<id>/<name>, /e/scl/fi/<id>/<name>. Folders (/sh/, /scl/fo/) are not files
_DROPBOX_FILE_RE = re.compile(r"^/(?:e/)?(?:s|scl/fi)/[^/]+(?:/|$)")

_GDRIVE_HOSTS = {"drive.google.com", "drive.usercontent.google.com"}
_GDRIVE_PATH_ID_RE = re.compile(r"^/file/(?:u/\d+/)?d/([\w-]+)")
_GDRIVE_ID_RE = re.compile(r"^[\w-]+$")


def _query(url_parts: urllib.parse.SplitResult) -> list[tuple[str, str]]:
    return urllib.parse.parse_qsl(url_parts.query, keep_blank_values=True)


class Dropbox:
    """Public Dropbox file share links."""

    def is_file(self, url: str) -> bool:
        """
        >>> d = Dropbox()
        >>> d.is_file("https://www.dropbox.com/s/nelirfsxnmcfbfh/video.mp4?dl=0")
        True
        >>> d.is_file("https://www.dropbox.com/scl/fi/abc123/GeoPatterns.mp4?rlkey=xyz&dl=0")
        True
        >>> d.is_file("https://www.dropbox.com/e/scl/fi/abc123/a.mp4?rlkey=xyz")
        True
        >>> d.is_file("https://dl.dropboxusercontent.com/scl/fi/abc123/a.mp4?rlkey=xyz")
        True
        >>> d.is_file("https://www.dropbox.com/scl/fo/abc/def/folder?rlkey=xyz")  # フォルダ
        False
        >>> d.is_file("https://www.dropbox.com/sh/abc/def")  # フォルダ
        False
        >>> d.is_file("https://www.dropbox.com/")
        False
        >>> d.is_file("https://example.com/s/abc/a.mp4")
        False
        """
        parts = urllib.parse.urlsplit(url)
        if parts.netloc.lower() not in _DROPBOX_HOSTS:
            return False
        return _DROPBOX_FILE_RE.match(parts.path) is not None

    def direct_url(self, url: str) -> str:
        """共有リンクを、ファイル本体を返す URL にする

        >>> Dropbox().direct_url("https://www.dropbox.com/scl/fi/abc123/GeoPatterns.mp4?rlkey=xyz&st=s1&dl=0")
        'https://dl.dropboxusercontent.com/scl/fi/abc123/GeoPatterns.mp4?rlkey=xyz&st=s1'
        >>> Dropbox().direct_url("https://www.dropbox.com/s/nelirfsxnmcfbfh/video.mp4?dl=0")
        'https://dl.dropboxusercontent.com/s/nelirfsxnmcfbfh/video.mp4'
        >>> Dropbox().direct_url("https://www.dropbox.com/e/scl/fi/abc123/a.mp4?raw=1&rlkey=xyz")
        'https://dl.dropboxusercontent.com/scl/fi/abc123/a.mp4?rlkey=xyz'
        >>> Dropbox().direct_url("https://www.dropbox.com/s/abc/a%20b.mp4")
        'https://dl.dropboxusercontent.com/s/abc/a%20b.mp4'
        """
        parts = urllib.parse.urlsplit(url)
        path = parts.path
        if path.startswith("/e/"):
            path = path[2:]
        query = [(k, v) for k, v in _query(parts) if k not in ("dl", "raw")]
        return urllib.parse.urlunsplit(
            ("https", "dl.dropboxusercontent.com", path, urllib.parse.urlencode(query), "")
        )


class GoogleDrive:
    """Public Google Drive file share links."""

    def file_id(self, url: str) -> str | None:
        """共有リンクからファイル ID を取る。Drive のファイルでなければ None

        >>> g = GoogleDrive()
        >>> g.file_id("https://drive.google.com/file/d/1NAcyYvzOOUINBYuFLtCiRMN5Kk61n-or/view?usp=sharing")
        '1NAcyYvzOOUINBYuFLtCiRMN5Kk61n-or'
        >>> g.file_id("https://drive.google.com/file/u/0/d/abc-123_X/view")
        'abc-123_X'
        >>> g.file_id("https://drive.google.com/open?id=abc123")
        'abc123'
        >>> g.file_id("https://drive.google.com/uc?export=download&id=abc123")
        'abc123'
        >>> g.file_id("https://drive.usercontent.google.com/download?id=abc123&export=download")
        'abc123'
        >>> g.file_id("https://drive.google.com/drive/folders/abc123") is None  # フォルダ
        True
        >>> g.file_id("https://docs.google.com/document/d/abc123/edit") is None
        True
        >>> g.file_id("https://drive.google.com/open?id=") is None
        True
        """
        parts = urllib.parse.urlsplit(url)
        if parts.netloc.lower() not in _GDRIVE_HOSTS:
            return None
        match = _GDRIVE_PATH_ID_RE.match(parts.path)
        if match:
            return match.group(1)
        if parts.path.rstrip("/") in ("/open", "/uc", "/download"):
            for key, value in _query(parts):
                if key == "id" and _GDRIVE_ID_RE.match(value):
                    return value
        return None

    def is_file(self, url: str) -> bool:
        return self.file_id(url) is not None

    def direct_url(self, url: str) -> str:
        """共有リンクを、ファイル本体を返す URL にする

        >>> GoogleDrive().direct_url("https://drive.google.com/file/d/abc123/view?usp=sharing")
        'https://drive.usercontent.google.com/download?id=abc123&export=download&confirm=t'
        >>> GoogleDrive().direct_url("https://drive.google.com/open?id=abc123&resourcekey=0-key")
        'https://drive.usercontent.google.com/download?id=abc123&export=download&confirm=t&resourcekey=0-key'
        """
        file_id = self.file_id(url)
        if file_id is None:
            raise ValueError(f"Not a Google Drive file URL: {url}")
        query = [("id", file_id), ("export", "download"), ("confirm", "t")]
        for key, value in _query(urllib.parse.urlsplit(url)):
            if key == "resourcekey" and value:
                query.append((key, value))
        return "https://drive.usercontent.google.com/download?" + urllib.parse.urlencode(
            query
        )
