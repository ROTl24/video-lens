"""Prefetch independent fragment headers; FFmpeg still owns the index and timestamps."""
import re
from urllib.parse import urljoin

import httpx
from yt_dlp.networking.exceptions import RequestError

from source import Unavailable, public_url


def fragment_index(pages, formats, track):
    """An optional, same-site text index for a single, already selected MP4.

    Never pass a playlist to the decoder or request its media URIs. Ignore an
    unavailable or mismatched hint; the direct track remains authoritative.
    """
    if not track.get("height") or not track.get("filesize"):
        return ()
    candidates = [f["url"] for f in formats if f.get("url") and f.get("protocol") == "m3u8_native"
                  and f.get("height") == track["height"] and not f.get("has_drm")]
    if len(candidates) != 1:
        return ()
    try:
        url = public_url(candidates[0])
        if (url.host not in pages.hosts or not url.path.endswith(".m3u8")
                or url.host != public_url(track["url"]).host):
            return ()
        with pages.urlopen(str(url)) as response:
            if response.headers.get_content_type() not in ("application/vnd.apple.mpegurl", "application/x-mpegurl"):
                return ()
            base = response.url
            lines = response.read().decode("utf-8").strip().splitlines()
        if not lines or lines[0] != "#EXTM3U" or lines[-1] != "#EXT-X-ENDLIST":
            return ()
        offsets = []
        for i, row in enumerate(lines):
            if not row.startswith("#EXT-X-BYTERANGE:"):
                continue
            match = re.fullmatch(r"#EXT-X-BYTERANGE:(\d{1,18})@(\d{1,18})", row)
            if not match or urljoin(base, lines[i + 1]) != track["url"]:
                return ()
            size, start = map(int, match.groups())
            if not size or (offsets and offsets[-1] != start):
                return ()
            if not offsets:
                offsets.append(start)
            offsets.append(start + size)
        return offsets if offsets and offsets[-1] == track["filesize"] else ()
    except (RequestError, httpx.HTTPError, httpx.InvalidURL, Unavailable, ValueError):
        return ()


def prefetch_headers(source, offsets):
    """Avoid a sequential HTTP round trip per fragment during FFmpeg probing."""
    head = source.blocks.get(32, b"")
    first = offsets[0] - 32
    if (offsets[-1] != source.total or first < 0 or b"mvex" not in head[:first]
            or head[first + 4:first + 8] not in (b"sidx", b"moof")):
        return
    # Each small header can straddle two blocks. Reserve half the remaining
    # allowance for actual pictures and rechecks, including on stale indexes.
    tail = min(48 * 1024, source.total // 128)
    if 4 * len(offsets) * source.block_size + 2 * tail > source.limit - source.used:
        return
    # FFmpeg reads the end index as a run, not just the last byte.
    source.prefetch([(start, 4096) for start in offsets[:-1]] + [(source.total - tail, tail)])
