"""Douyin's native resolver and bounded media reads shared by all web sources."""
import json
import re
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from copy import copy
from urllib.parse import urljoin, urlsplit

import httpx


class Unavailable(RuntimeError):
    """Public reason only. Never expose signed media URLs through the tool."""


PAGE = ("douyin.com", "iesdouyin.com")
MEDIA = ("aweme.snssdk.com", "douyinvod.com", "zjcdn.com", "douyin.com", "iesdouyin.com")
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1")
MAX_BYTES = 32 * 1024 * 1024
# Consecutive failures without a single new byte before giving up on a request.
ATTEMPTS = 3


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


def public_url(url):
    # Any port: CDNs serve media on 8082 or 4483. The transport or the domain
    # list, not the port number, is what keeps requests off private services.
    target = httpx.URL(url)
    if target.scheme != "https" or not target.host or target.userinfo or "%" in target.host:
        raise Unavailable("仅接受无账号密码的公开 HTTPS 地址。")
    return target


@contextmanager
def fetch(client, url, domains, headers=None, *, refresh=None):
    for _ in range(5):
        target = public_url(url)
        if domains and not any(target.host == d or target.host.endswith("." + d) for d in domains):
            # Never contact an off-list host. Resolve the same byte range once more
            # at the original entry, within the existing five-hop limit.
            if not refresh or url == refresh:
                raise Unavailable("页面或媒体跳转到了不支持的地址。请改用本地视频文件。")
            url, refresh = refresh, None
            continue
        with client.stream("GET", target, headers=headers) as response:
            if response.is_redirect and "location" in response.headers:
                url = urljoin(str(target), response.headers["location"])
                continue
            if response.status_code == 416 and headers and headers.get("Range") == "bytes=0-31":
                # A rejected first probe is not a failed seek or a version change.
                yield response
                return
            if response.status_code >= 400:
                raise Unavailable(f"视频源返回 HTTP {response.status_code}，请检查链接是否仍可公开访问，或改用本地视频文件。")
            yield response
            return
    raise Unavailable("链接跳转过多。请改用本地视频文件。")


def resolve(client, url):
    with fetch(client, url, PAGE) as response:
        match = re.search(r"/(?:share/)?video/(\d+)/?$", response.url.path)
        if not match or response.status_code != 200:
            raise Unavailable("未找到公开作品页，可能需要在抖音确认访问权限，或改用本地视频文件。")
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
        raise Unavailable("分享页未提供作品信息；不分析推荐或登录页面。请改用本地视频文件。")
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
    raise Unavailable("未找到与作品编号一致的播放源。请改用本地视频文件。")


class Ranges:
    """Seekable file for FFmpeg. No filesystem fallback; blocks live for one session."""
    def __init__(self, client, url, *, prefix=False, allow_full=False, domains=MEDIA, headers=None,
                 etags=True):
        self.client = client
        self.domains = domains
        self.headers = {"Referer": "https://www.iesdouyin.com/"} if headers is None else headers
        self.allow_full = allow_full
        self.etags = etags
        self.complete = False
        self.entry = self.url = url
        self.pos = self.used = self.requests = 0
        self.failure = None
        self.total = self.etag = None
        self.limit = 32
        self.blocks = {0: b"".join(self._chunks(0, 31))}
        self.limit = min(MAX_BYTES, self.total if allow_full else self.total * 45 // 100)
        self.block_size = min(1024 * 1024, max(4096, self.total // 24))
        self.stream = None
        self.sequential = prefix and not self.complete
        if self.sequential:
            self.block_size = min(self.block_size, 65536)
            self.next_offset = 32

    def _stop_stream(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def finish_prefix(self):
        self._stop_stream()
        self.sequential = False

    def prepare_samples(self):
        """Use fine cache blocks for scattered packets, coalescing them for HTTP."""
        self.finish_prefix()
        self.block_size = min(self.block_size, 8192)
        prefix = min(192 * 1024, self.total // 64)
        self.prefetch([(32, prefix)])
        # Fast-start MP4s can have a large index immediately after ftyp.
        # Fetch its remainder in one bounded range instead of one per block.
        head = self.blocks[0] + self.blocks.get(32, b"")
        offset = int.from_bytes(head[:4], "big")
        if head[4:8] == b"ftyp" and head[offset + 4:offset + 8] == b"moov":
            end = offset + int.from_bytes(head[offset:offset + 4], "big")
            if 32 + prefix < end <= self.total:
                self.prefetch([(32 + prefix, end - 32 - prefix + 96 * 1024)])

    def prefetch(self, packets):
        """Read disjoint, bounded ranges from one version of an indexed track."""
        step = self.block_size
        missing = set()
        remaining = self.limit - self.used
        for position, size in packets:
            if not 32 <= position < self.total or not 0 < size <= remaining:
                continue
            start = 32 + (position - 32) // step * step
            for offset in range(start, min(self.total, position + size), step):
                if offset not in self.blocks and offset not in missing:
                    missing.add(offset)
                    if len(missing) * step > remaining:
                        return  # Let normal demand reads enforce the limit instead.
        spans = []
        for offset in sorted(missing):
            if spans and offset == spans[-1][1]:
                spans[-1][1] += step
            else:
                spans.append([offset, offset + step])
        if not spans:
            return

        def fill(reader, start, stop):
            return list(reader._chunks(start, min(stop, self.total) - 1, step))

        if len(spans) == 1:
            start, stop = spans[0]
            for i, block in enumerate(fill(self, start, stop)):
                self.blocks[start + i * step] = block
            return

        # The HTTP pool is shared; redirect state and counters are private.
        # Admit only one wave at a time and account for failures before raising.
        # Long, fully indexed lists need more round trips than a few local seeks.
        width = 6 if len(spans) >= 8 else 3
        with ThreadPoolExecutor(max_workers=width) as pool:
            for index in range(0, len(spans), width):
                wave = spans[index:index + width]
                readers = [copy(self) for _ in wave]
                for reader in readers:
                    reader.used = reader.requests = 0
                jobs = [pool.submit(fill, reader, *span) for reader, span in zip(readers, wave)]
                wait(jobs)
                self.used += sum(r.used for r in readers)
                self.requests += sum(r.requests for r in readers)
                for job, (start, _) in zip(jobs, wave):
                    for i, block in enumerate(job.result()):
                        self.blocks[start + i * step] = block

    @contextmanager
    def stream_window(self):
        """Batch contiguous reads during a focused scan, still stopping at cached blocks."""
        self.sequential = True
        self.next_offset = self.pos
        try:
            yield
        finally:
            self.finish_prefix()

    def close(self):
        self.finish_prefix()
        self.blocks.clear()
        self.entry = self.url = ""
        self.headers = {}

    def _whole(self, response):
        # Only for a server ignoring Range on the very first request. Do not mix
        # an earlier partial track with a new copy, even with user consent.
        size = int(response.headers.get("content-length", 0))
        if (response.status_code != 200 or not 1024 <= size <= MAX_BYTES
                or response.headers.get("content-encoding", "identity") != "identity"):
            raise Unavailable("整片需有明确长度且不超过 32 MiB。请改用本地视频。")
        data = bytearray()
        for part in response.iter_raw(65536):
            if len(data) + len(part) > size:
                raise Unavailable("整片实际长度超过声明。")
            data.extend(part)
        if len(data) != size:
            raise Unavailable("整片传输不完整。")
        self.total = size
        self.complete = True
        return data

    def _chunks(self, start, end, chunk_size=65536):
        """Read one range in chunk_size pieces, resuming at the exact byte after a drop.

        A CDN may close the connection at a cache slice boundary every time, so
        repeating the same request cannot get past it."""
        buffer = bytearray()
        failures = 0
        while start <= end:
            try:
                for part in self._request(start, end):
                    failures = 0
                    start += len(part)
                    buffer += part
                    while len(buffer) >= chunk_size:
                        self.used += chunk_size
                        yield bytes(buffer[:chunk_size])
                        del buffer[:chunk_size]
            except httpx.TransportError:
                failures += 1
                # Without a known length this may be a whole-file read. Never repeat that.
                if failures == ATTEMPTS or (self.total is None and self.allow_full):
                    raise
        if buffer:
            self.used += len(buffer)
            yield bytes(buffer)

    def _request(self, start, end):
        count = end - start + 1
        if self.used + count > self.limit:
            raise self._limit_error()
        headers = {**self.headers, "Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
        strong_tag = self.etag and self.etag.startswith('"') and self.etag.endswith('"')
        if strong_tag:
            headers["If-Range"] = self.etag
        # After the initial probe only refresh a route under the same strong ETag.
        refresh = self.entry if self.total is None or strong_tag else None
        with fetch(self.client, self.url, self.domains, headers, refresh=refresh) as r:
            mime = r.headers.get("content-type", "").lower()
            if self.total is None and r.status_code != 416 and (mime.startswith("text/") or "mpegurl" in mime):
                raise Unavailable("这不是可直接读取的视频。请提供支持的平台作品页、视频直链或本地文件。")
            if self.total is None and r.status_code in (200, 416):
                if not self.allow_full:
                    raise Unavailable("视频源不支持分段，未读取视频正文。先征得用户同意，再单独调用 "
                                      "video_inspect(allow_full=True) 读取整片（最多 32 MiB），或提供本地文件。")
                self.requests += 1
                if r.status_code == 416:
                    r.close()
                    del headers["Range"]
                    with fetch(self.client, str(r.url), self.domains, headers) as full:
                        yield self._whole(full)
                else:
                    yield self._whole(r)
                return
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
                self.etag = tag if self.etags and tag and not tag.startswith("W/") else None
            elif total != self.total or (self.etag and tag != self.etag):
                raise Unavailable("媒体版本改变，停止拼接。请勿重试取帧，改用用户提供的本地文件。")
            self.url = str(r.url)
            self.requests += 1
            received = 0
            for part in r.iter_raw():
                received += len(part)
                if received > count:
                    raise Unavailable("分段实际长度超过声明。")
                yield part
            if received != count:
                raise Unavailable("分段传输不完整。")

    def _limit_error(self):
        advice = "请缩小区间。"
        if self.limit < min(MAX_BYTES, self.total):
            advice = "请缩小区间，或先征得用户同意再用 video_inspect(allow_full=True) 扩读。"
        return Unavailable("继续读取会超出会话字节上限，请勿重开会话或反复取帧。" + advice)

    def _block(self, start):
        if self.sequential:
            # Non-faststart MP4: jump to the tail index, then resume one streaming
            # request at the first missing prefix block. Never re-read cached bytes.
            if start != self.next_offset:
                self._stop_stream()
            if self.stream is None:
                stop = min(self.total, start + self.limit - self.used)
                stop = min((p for p in self.blocks if start < p < stop), default=stop)
                if stop <= start:
                    raise self._limit_error()
                self.stream = self._chunks(start, stop - 1, self.block_size)
            block = next(self.stream, None)
            if block is None:
                raise self._limit_error()
            self.next_offset = start + len(block)
            return block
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
        start = 0 if self.complete or self.pos < 32 else 32 + (self.pos - 32) // self.block_size * self.block_size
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
                    expanded=self.used > self.total * 45 // 100,
                    read_mode="full" if self.complete else "range")
