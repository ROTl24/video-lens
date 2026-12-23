"""Select one trusted reader: local file, Douyin, platform page, or HTTPS video."""
from ipaddress import ip_address
from pathlib import Path
import re
import socket

import httpx

from source import PAGE, UA, Ranges, Unavailable, public_url, resolve, share_url


VIDEO_SUFFIXES = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".flv"}


def input_key(text):
    """Canonical session key. Never treat arbitrary text as a search or a playlist."""
    text = text.strip().strip("\"'")
    links = set()
    for url in re.findall(r"""https?://[^\s<>"'，。！？、）】\]]+""", text, re.I):
        if url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        links.add(url)
    if len(links) > 1:
        raise Unavailable("一次只提供一个视频链接。")
    if links:
        link = public_url(links.pop())
        if any(link.host == d or link.host.endswith("." + d) for d in PAGE):
            return share_url(str(link))
        return str(link.copy_with(fragment=None))
    path = Path(text)
    if (path.suffix.lower() not in VIDEO_SUFFIXES or text.replace("\\", "/").startswith("//")
            or ":" in text[len(path.drive):] or "\x00" in text):
        raise Unavailable("请提供一个公开 HTTPS 视频链接或本地视频路径。")
    return path.absolute()


class PublicTransport(httpx.BaseTransport):
    """Pin each public host for this session. Keep Host and TLS verification on its DNS name."""
    def __init__(self):
        self.routes = {}

    def handle_request(self, request):
        host = request.url.raw_host.decode("ascii")
        if host not in self.routes:
            try:
                records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            except OSError:
                raise Unavailable("无法解析视频地址。请检查网络，或改用本地视频文件。") from None
            addresses = [ip_address(r[4][0]) for r in records]
            if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
                raise Unavailable("只允许访问公网视频地址。如果开着代理软件，请关闭虚拟网卡（TUN）模式，"
                                  "或改用本地视频文件。")
            # Pools are separated by original hostname, including on shared CDNs.
            self.routes[host] = str(min(addresses, key=lambda x: x.version)), httpx.HTTPTransport()
        ip, pool = self.routes[host]
        pinned = httpx.Request(request.method, request.url.copy_with(host=ip),
                               headers=request.headers, stream=request.stream,
                               extensions={**request.extensions, "sni_hostname": host})
        return pool.handle_request(pinned)

    def close(self):
        for _, pool in self.routes.values():
            pool.close()
        self.routes.clear()


class LocalFile:
    """Provide the same seekable decoder input without a network budget or a media copy."""
    used = 0
    failure = None

    def __init__(self, path):
        if not path.is_file():
            raise Unavailable("本地视频不存在或不是普通文件。请提供服务器所在电脑上的视频路径。")
        self.total = path.stat().st_size
        self.file = path.open("rb")
        self.read = self.file.read
        self.seek = self.file.seek
        self.tell = self.file.tell

    def finish_prefix(self):
        pass

    def close(self):
        self.file.close()

    def stats(self):
        return dict(read_mode="local", media_bytes=0, track_bytes=self.total, byte_limit=None,
                    range_requests=0, fraction=0, expanded=False)


def _public(stack, transport):
    return stack.enter_context(httpx.Client(timeout=httpx.Timeout(15, connect=5),
                                            transport=transport or PublicTransport()))


def open_voice(stack, url, headers, *, transport):
    """A separate audio track, read in order. The caller sets how much of it may be used."""
    return Ranges(_public(stack, transport), url, prefix=True, domains=None, headers=headers, etags=False)


def open_media(stack, key, *, transport, prefix, allow_full, auto=False):
    if isinstance(key, Path):
        meta = dict(platform="local", id="local", title=key.name, author="", page_duration=None)
        return meta, LocalFile(key)

    link = httpx.URL(key)
    if link.host in ("v.douyin.com", "www.iesdouyin.com"):
        client = stack.enter_context(httpx.Client(headers={"User-Agent": UA}, timeout=httpx.Timeout(12, connect=5),
                                                  transport=transport))
        meta, url = resolve(client, key)
        meta["platform"] = "douyin"
        return meta, Ranges(client, url, prefix=prefix, allow_full=allow_full)

    meta = dict(platform="direct", id="direct", title="", author="", page_duration=None)
    url, headers = key, {}
    if link.path.startswith("/wiki/") or Path(link.path).suffix.lower() not in VIDEO_SUFFIXES:
        import platforms
        if platforms.is_platform(link.host):
            meta, url, headers = platforms.extract(key, prefetch=True) if auto else platforms.extract(key)
    client = _public(stack, transport)
    # Bilibili's stores tag one file differently, by how each copy was uploaded.
    # Its URLs name a fixed encode, so the length check is the usable one there.
    return meta, Ranges(client, url, prefix=prefix, allow_full=allow_full, domains=None, headers=headers,
                        etags=meta["platform"] != "BiliBili")


def container_format(source):
    # No ffmpeg autodetection: a playlist disguised as a movie must not open secondary URLs/files.
    head = source.read(32)
    if head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide", b"free", b"styp", b"skip"):
        return "mp4"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "matroska"
    if head.startswith(b"RIFF") and head[8:12] == b"AVI ":
        return "avi"
    if head.startswith(b"FLV"):
        return "flv"
    raise Unavailable("无法识别视频容器。支持 MP4、MOV、WebM、MKV、AVI 和 FLV，不接受播放列表。")
