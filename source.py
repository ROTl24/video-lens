"""Public Douyin share page -> identity-checked playback track -> bounded Range reads."""
import json
import re
from contextlib import contextmanager
from urllib.parse import urljoin, urlsplit

import httpx


class Unavailable(RuntimeError):
    """Public reason only. Never expose signed media URLs through the tool."""


PAGE = ("douyin.com", "iesdouyin.com")
MEDIA = ("aweme.snssdk.com", "douyinvod.com", "douyin.com", "iesdouyin.com")
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1")
MAX_BYTES = 32 * 1024 * 1024


def share_url(text):
    matches = re.findall(
        r"https://(?:v\.douyin\.com/[\w-]+/?|(?:www\.)?(?:ies)?douyin\.com/"
        r"(?:share/)?video/\d+/?)(?=[?#\s)\]，。]|$)", text
    )
    if len(set(matches)) != 1:
        raise Unavailable("请提供一条抖音视频分享链接。")
    url = matches[0]
    if urlsplit(url).hostname == "v.douyin.com":
        return url
    return "https://www.iesdouyin.com/share/video/" + url.rstrip("/").split("/")[-1] + "/"


@contextmanager
def fetch(client, url, domains, headers=None, *, refresh=None):
    for _ in range(5):
        target = httpx.URL(url)
        if target.scheme != "https" or target.userinfo or target.port not in (443, None):
            raise Unavailable("页面或媒体跳转到了不支持的地址。")
        if not any(target.host == d or target.host.endswith("." + d) for d in domains):
            # Never contact an off-list host. Resolve the same byte range once more
            # at the original entry, within the existing five-hop limit.
            if not refresh or url == refresh:
                raise Unavailable("页面或媒体跳转到了不支持的地址。")
            url, refresh = refresh, None
            continue
        with client.stream("GET", target, headers=headers) as response:
            if response.is_redirect and "location" in response.headers:
                url = urljoin(str(target), response.headers["location"])
                continue
            if response.status_code >= 400:
                raise Unavailable(f"平台返回 HTTP {response.status_code}，未改用整片下载。")
            yield response
            return
    raise Unavailable("链接跳转过多。")


def resolve(client, url):
    with fetch(client, url, PAGE) as response:
        match = re.search(r"/(?:share/)?video/(\d+)/?$", response.url.path)
        if not match or response.status_code != 200:
            raise Unavailable("未找到公开作品页，可能需要在抖音确认访问权限。")
        work_id = match[1]
        if urlsplit(url).hostname != "v.douyin.com" and work_id != url.rstrip("/").split("/")[-1]:
            raise Unavailable("跳转后的作品编号与原链接不一致。")
        buf = bytearray()
        for chunk in response.iter_bytes(65536):
            buf.extend(chunk)
            if len(buf) > 2_000_000:
                raise Unavailable("分享页面过大。")
    html = buf.decode("utf-8", "replace")
    marker = re.search(r"window\._ROUTER_DATA\s*=\s*", html)
    if not marker:
        raise Unavailable("分享页未提供作品信息；不分析推荐或登录页面。")
    data, _ = json.JSONDecoder().raw_decode(html, marker.end())
    for page in data["loaderData"].values():
        if not page:
            continue
        for item in page.get("videoInfoRes", {}).get("item_list", []):
            if str(item["aweme_id"]) != work_id:
                continue
            video = item["video"]
            meta = dict(id=work_id, author=item["author"]["nickname"],
                        title=item["desc"], page_duration=video["duration"] / 1000)
            return meta, video["play_addr"]["url_list"][0]
    raise Unavailable("未找到与作品编号一致的播放源。")


class Ranges:
    """Seekable file for FFmpeg. No filesystem fallback; blocks live for one session."""
    def __init__(self, client, url, *, prefix=False, allow_full=False):
        self.client = client
        self.entry = self.url = url
        self.pos = self.used = self.requests = 0
        self.failure = None
        self.total = self.etag = None
        self.limit = 32
        self.blocks = {0: b"".join(self._chunks(0, 31))}
        self.limit = min(MAX_BYTES, self.total if allow_full else self.total * 45 // 100)
        self.block_size = min(1024 * 1024, max(4096, self.total // 24))
        self.stream = None
        if prefix:
            # Decode a prefix from one validated response. Pull only as far as FFmpeg
            # needs; replay the same cached bytes when rendering the contact sheet.
            self.block_size = min(self.block_size, 65536)
            self.stream = self._chunks(32, self.limit - 1, self.block_size)

    def finish_prefix(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def close(self):
        self.finish_prefix()
        self.blocks.clear()
        self.entry = self.url = ""

    def _chunks(self, start, end, chunk_size=65536):
        count = end - start + 1
        if self.used + count > self.limit:
            raise self._limit_error()
        headers = {"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity",
                   "Referer": "https://www.iesdouyin.com/"}
        if self.etag:
            headers["If-Range"] = self.etag
        # After the initial probe only refresh a route under the same strong ETag.
        refresh = self.entry if self.total is None or self.etag else None
        with fetch(self.client, self.url, MEDIA, headers, refresh=refresh) as r:
            if r.status_code != 206:
                raise Unavailable("源未遵守 Range 请求，未读取响应体。")
            interval = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", r.headers.get("content-range", ""))
            if not interval or r.headers.get("content-encoding", "identity") != "identity":
                raise Unavailable("分段响应缺少可验证的范围。")
            lo, hi, total = map(int, interval.groups())
            if ((lo, hi) != (start, end) or total <= hi or total < 1024
                    or int(r.headers.get("content-length", count)) != count):
                raise Unavailable("分段范围或长度不符。")
            tag = r.headers.get("etag")
            if self.total is None:
                self.total = total
                self.etag = tag if tag and not tag.startswith("W/") else None
            elif total != self.total or (self.etag and tag != self.etag):
                raise Unavailable("媒体版本改变，停止拼接。请勿重试取帧，改用用户提供的本地文件。")
            self.url = str(r.url)
            self.requests += 1
            received = 0
            for part in r.iter_raw(chunk_size):
                self.used += len(part)
                received += len(part)
                if received > count:
                    raise Unavailable("分段实际长度超过声明。")
                if received < count and len(part) < chunk_size:
                    raise Unavailable("分段传输不完整。")
                yield part
            if received != count:
                raise Unavailable("分段传输不完整。")

    def _limit_error(self):
        advice = "请缩小区间。"
        if self.limit < min(MAX_BYTES, self.total):
            advice = "请缩小区间，或先征得用户同意再用 video_inspect(allow_full=True) 扩读。"
        return Unavailable("继续读取会超出会话字节上限，请勿重开会话或反复取帧。" + advice)

    def _block(self, start):
        if self.stream is not None:
            if start == self.used:
                block = next(self.stream, None)
                if block is None:
                    raise self._limit_error()
                return block
            # A tail index or a seek needs random access, not a skipped prefix.
            self.finish_prefix()
        end = min(start + self.block_size, self.total) - 1
        return b"".join(self._chunks(start, end))

    def seek(self, offset, whence=0):
        position = (0, self.pos, self.total)[whence] + offset
        if position < 0:
            raise ValueError("negative file offset")
        self.pos = position
        return position

    def tell(self):
        return self.pos

    def read(self, size):
        if not size or self.pos >= self.total or self.failure:
            return b""
        start = 0 if self.pos < 32 else 32 + (self.pos - 32) // self.block_size * self.block_size
        if start not in self.blocks:
            # FFmpeg may probe again or treat a callback exception as EOF.
            # Let the owner raise it outside the C callback, even after a partial decode.
            try:
                self.blocks[start] = self._block(start)
            except (Unavailable, httpx.HTTPError) as exc:
                self.failure = exc
                return b""
        offset = self.pos - start
        block = self.blocks[start]
        if offset >= len(block):
            # A short final prefix block is a budget stop, not the video's EOF.
            self.failure = self._limit_error()
            return b""
        out = block[offset:offset + size]
        self.pos += len(out)
        return out

    def stats(self):
        return dict(media_bytes=self.used, track_bytes=self.total, byte_limit=self.limit,
                    fraction=round(self.used / self.total, 6), range_requests=self.requests,
                    expanded=self.used > self.total * 45 // 100)
