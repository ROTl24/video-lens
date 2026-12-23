"""Resolve one public platform page. yt-dlp never downloads or merges media."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import logging
from urllib.parse import urljoin

import httpx
from yt_dlp import YoutubeDL
from yt_dlp.extractor import get_info_extractor
from yt_dlp.extractor.bilibili import BiliBiliIE
from yt_dlp.globals import plugin_dirs
from yt_dlp.networking import Request, Response
from yt_dlp.networking.exceptions import HTTPError, TransportError
from yt_dlp.utils import ExtractorError, YoutubeDLError, determine_ext

from source import ATTEMPTS, Unavailable, public_url
from speech import cues


# Only the matching single-video extractor is enabled. An extractor's ancillary
# requests (including redirects) stay on that site's known page/API hosts.
_PAGES = {
    "BiliBili": ("bilibili.com", "www.bilibili.com", "m.bilibili.com", "b23.tv"),
    "Youtube": ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"),
    "TikTok": ("www.tiktok.com", "tiktok.com", "vm.tiktok.com", "vt.tiktok.com"),
    "XiaoHongShu": ("www.xiaohongshu.com", "xiaohongshu.com", "xhslink.com"),
    "Ixigua": ("www.ixigua.com", "ixigua.com"),
    "Vimeo": ("vimeo.com", "www.vimeo.com", "player.vimeo.com"),
    "Streamable": ("streamable.com",),
    "Wikimedia": ("commons.wikimedia.org",),
    "PeerTube": ("framatube.org",),
    "ArchiveOrg": ("archive.org", "www.archive.org"),
    "TedTalk": ("www.ted.com", "ted.com"),
    "Twitter": ("x.com", "www.x.com", "twitter.com", "www.twitter.com"),
    "Reddit": ("reddit.com", "www.reddit.com", "old.reddit.com"),
}
_API = {
    "BiliBili": ("api.bilibili.com",),
    "TikTok": ("www.tiktokv.com",),
    "Vimeo": ("api.vimeo.com",),
    "Streamable": ("ajax.streamable.com",),
    "TedTalk": ("hls.ted.com",),
    "Twitter": ("api.x.com", "cdn.syndication.twimg.com"),
    "Reddit": ("v.redd.it",),
}
_HOSTS = {host: key for key, hosts in _PAGES.items() for host in hosts}
_SHORT = {"b23.tv", "xhslink.com", "vm.tiktok.com", "vt.tiktok.com"}


def is_platform(host: str) -> bool:
    return host.lower() in _HOSTS


class _BiliBiliIE(BiliBiliIE):
    """Add the page player's muxed MP4 to the silent DASH tracks; _rank prefers it."""

    def _download_playinfo(self, bvid, cid, headers=None, query=None, fatal=True):
        info = super()._download_playinfo(bvid, cid, headers, query, fatal)
        if info and info.get("dash"):
            for track in (info["dash"].get("video") or []) + (info["dash"].get("audio") or []):
                # Edge nodes on odd ports are listed first, the main CDN as a backup.
                main = next((u for u in track.get("backupUrl") or () if httpx.URL(u).port is None), None)
                if main:
                    track["baseUrl"] = main
            muxed = {**(query or {}), "platform": "html5", "fnval": 1, "qn": 64, "high_quality": 1}
            try:
                extra = super()._download_playinfo(bvid, cid, headers, muxed, fatal=False)
            except ExtractorError:
                extra = None  # An undocumented endpoint. DASH is still playable without it.
            if extra and extra.get("durl"):
                info = {**info, "durl": extra["durl"], "quality": extra["quality"]}
        return info


class _Pages(YoutubeDL):
    """Keep yt-dlp's page traffic separate from the byte-budgeted media reader."""

    def __init__(self, key):
        # Only use the extractors pinned in this MCP environment, not user plugins.
        plugin_dirs.value = []
        # Even errors from yt-dlp can include signed URLs; never log them to stdio.
        super().__init__(dict(quiet=True, logger=logging.Logger("extract", level=logging.CRITICAL),
                              noplaylist=True, skip_download=True, cachedir=False,
                              geo_bypass=False, js_runtimes={}, extractor_retries=0,
                              extractor_args={"youtube": {"skip": ["dash", "hls"]}}),
                         auto_init=False)
        self.add_info_extractor(_BiliBiliIE() if key == "BiliBili" else get_info_extractor(key))
        self.hosts = _PAGES[key] + _API.get(key, ())
        self.http = httpx.Client(headers=dict(self.params["http_headers"]),
                                 cookies=self.cookiejar, timeout=httpx.Timeout(12, connect=5))
        self.add_close_hook(self.http.close)

    def urlopen(self, req):
        for attempt in range(1, ATTEMPTS + 1):
            try:
                return self._send(req)
            except httpx.TransportError:
                if attempt == ATTEMPTS:
                    raise

    def _send(self, req):
        if isinstance(req, str):
            req = Request(req)
        request = self.http.build_request(req.method, req.url, headers=dict(req.headers), content=req.data)
        request.headers["Accept-Encoding"] = "identity"
        for _ in range(5):
            if public_url(request.url).host not in self.hosts:
                raise TransportError("Unsupported metadata host")
            with closing(self.http.send(request, stream=True)) as response:
                if response.next_request:
                    request = response.next_request
                    continue
                # Some extractors attempt a GET to probe a media URL. Do not
                # consume a single byte of that body outside the range reader.
                if response.headers.get("content-type", "").lower().startswith(
                        ("video/", "audio/", "application/octet-stream")):
                    raise TransportError("Not metadata")
                body = BytesIO()
                for chunk in response.iter_bytes(65536):
                    if body.tell() + len(chunk) > 8 * 1024 * 1024:
                        raise TransportError("Metadata too large")
                    body.write(chunk)
                body.seek(0)
                result = Response(body, str(response.url), response.headers, response.status_code)
                if response.is_error:
                    raise HTTPError(result)
                return result
        raise TransportError("Too many redirects")

    def page(self, target, key):
        if target.host in _SHORT or (key == "TikTok" and target.path.startswith("/t/")):
            with self.http.stream("GET", target) as response:
                if not response.next_request:
                    raise Unavailable("短链接未指向公开视频，请提供完整作品页。")
                target = public_url(response.next_request.url)
                if target.host not in _PAGES[key]:
                    raise Unavailable("短链接跳转到了其他平台。")
        if target.host in ("m.bilibili.com", "xiaohongshu.com", "ixigua.com", "ted.com", "tiktok.com"):
            target = target.copy_with(host="www." + target.host.removeprefix("m."))
        # process=False prevents following URL results or iterating playlists.
        return self.extract_info(str(target.copy_with(fragment=None)), download=False, process=False)


def _direct(fmt, *kinds):
    url = fmt.get("url") or ""
    ext = determine_ext(url, default_ext="").lower()
    return (url.startswith("https://") and fmt.get("protocol") in (None, "https")
            and not fmt.get("has_drm") and not fmt.get("fragments") and ext not in ("mpd", "m3u8")
            and (fmt.get("ext") or ext).lower() in kinds)


def _playable(fmt):
    return fmt.get("vcodec") != "none" and _direct(fmt, "mp4", "webm")


def _voice(info):
    """The smallest separate audio track. Speech does not need a higher bitrate."""
    tracks = [f for f in info.get("formats") or ()
              if f.get("vcodec") == "none" and f.get("acodec") != "none" and _direct(f, "m4a", "mp4", "webm")]
    return min(tracks, key=lambda f: f.get("tbr") or f.get("abr") or 10**6, default=None)


def _captions(info):
    """Published subtitles first, then the site's own transcript of the original speech."""
    spoken = (info.get("language") or "").lower().split("-")[0]
    written = {k: v for k, v in (info.get("subtitles") or {}).items() if k not in ("danmaku", "live_chat")}
    machine = {k: v for k, v in (info.get("automatic_captions") or {}).items()
               if k.endswith("-orig") or (spoken and k.lower() == spoken)}
    for kind, tracks in (("subtitles", written), ("auto_captions", machine)):
        def preference(key):
            base = key.lower().split("-")[0]
            return base != spoken, base != "zh", base != "en"
        for language in sorted(tracks, key=preference):
            for item in tracks[language]:
                if item.get("ext") in ("vtt", "srt") and (item.get("url") or item.get("data")):
                    return dict(kind=kind, language=language, url=item.get("url"), data=item.get("data"))
    return None


def read_captions(key, track):
    """Download one caption file through the same host list as the page itself."""
    if track["data"]:
        return cues(track["data"])
    with _Pages(key) as pages:
        def read(url):
            return pages.urlopen(url).read().decode("utf8", "replace")

        try:
            text = read(track["url"])
            if not text.startswith("#EXTM3U"):
                return cues(text)
            # One file per half minute. Times match the MP4, which lacks the playlist's intro.
            parts = [urljoin(track["url"], line) for line in text.splitlines() if line and line[0] != "#"]
            with ThreadPoolExecutor(6) as pool:
                texts = pool.map(read, parts)
                # A line that spans two files appears in both.
                return list(dict.fromkeys(cue for text in texts for cue in cues(text)))
        except (YoutubeDLError, HTTPError, TransportError, httpx.HTTPError, Unavailable):
            return []  # The audio track can still be transcribed.


def _rank(fmt):
    # Prefer a combined track; 720p keeps the preview useful without 4K overhead.
    height = fmt.get("height") or 0
    return (fmt.get("acodec") != "none", min(height, 720), -height,
            (fmt.get("vcodec") or "").startswith(("avc", "h264")), fmt.get("tbr") or 0)


def _track(info):
    if not info or info.get("_type", "video") != "video":
        raise Unavailable("请提供单条视频，不支持合集、播放列表或跨站跳转。")
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise Unavailable("不支持直播或待播内容，请使用已发布的点播视频。")
    if info.get("has_drm") or info.get("availability") in (
            "private", "needs_auth", "premium_only", "subscriber_only"):
        raise Unavailable("不支持受保护或需要登录的视频。")
    track = max(filter(_playable, info.get("formats") or [info]), key=_rank, default=None)
    if not track:
        raise Unavailable("未找到可分段读取的 HTTPS MP4/WebM 视频轨，请改用直链或本地文件。")
    return track


def extract(url: str, *, prefetch=False):
    target = public_url(url)
    key = _HOSTS.get(target.host)
    if not key:
        raise Unavailable("不支持该平台，请改用视频直链或本地文件。")
    hints = ()
    try:
        with _Pages(key) as pages:
            info = pages.page(target, key)
            agent = pages.params["http_headers"]["User-Agent"]
            track = _track(info)
            if prefetch and key == "PeerTube":
                from fragments import fragment_index
                hints = fragment_index(pages, info.get("formats") or (), track)
    except (YoutubeDLError, httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
        if "not a bot" in str(error):
            raise Unavailable("YouTube 要求登录以确认不是机器人，本工具不会绕过。链接本身没有问题，"
                              "请换个网络或过段时间再试，也可以改用本地视频文件。") from None
        if isinstance(error, httpx.TransportError):
            raise Unavailable("连接视频网站超时或中断，请检查网络后重试，或改用本地视频文件。") from None
        raise Unavailable("无法解析公开作品页，请确认无需登录即可观看，或改用直链或本地文件。") from None
    meta = dict(id=str(info["id"]), author=info.get("uploader") or "", title=info.get("title") or "",
                page_duration=info.get("duration") or track.get("duration"), platform=key)
    if hints:
        meta["_fragment_index"] = hints
    if captions := _captions(info):
        meta["_captions"] = captions
    if voice := _voice(info):
        meta["_voice"] = voice["url"], _headers(agent, info, voice)
    return meta, track["url"], _headers(agent, info, track)


def _headers(agent, *sources):
    headers = {"User-Agent": agent}
    for item in sources:
        for name, value in (item.get("http_headers") or {}).items():
            if name.lower() == "user-agent":
                headers["User-Agent"] = value
            elif name.lower() in ("referer", "origin"):
                # Never forward a page's tokens to a different host.
                path = "/" if name.lower() == "referer" else ""
                headers[name.title()] = str(public_url(value).copy_with(path=path, query=None, fragment=None))
    return headers
