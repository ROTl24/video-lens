"""Build one timeline of visual evidence, without interpreting the user's task."""
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
import math

import cv2
import numpy as np

import overview
from lens import instant, seconds
from longform import _bounded, _keyframes, _scan, spread
from source import Unavailable


def _bursts(keys, stream):
    """Index-only hints: abrupt bursts or sustained acceleration between sync frames."""
    entries = [(e.timestamp, e.size) for e in stream.index_entries if not e.is_keyframe]
    if not entries:
        return {}
    ticks, sizes = np.asarray(entries).T
    clock = float(stream.time_base)
    scores = {}
    for i, ((a, *_), (b, *_)) in enumerate(zip(keys, keys[1:])):
        duration = (b - a) * clock
        if not 1 <= duration <= 16:
            continue
        left, right = np.searchsorted(ticks, [a, b])
        volume = sizes[left:right]
        if len(volume) < 4:
            continue
        # Compare packet sizes only within the same run. Never read a time
        # or infer the presence of an object from the compression signal.
        spike = volume.max() / max(1, np.median(volume))
        if spike > 12:
            scores[i] = float(spike / 12)
        if duration >= 3:
            mid = np.searchsorted(ticks, b - 1.5 / clock)
            before = sizes[left:mid].sum() / (duration - 1.5)
            after = sizes[mid:right].sum() / 1.5
            if before > 0 and after > 1.25 * before:
                scores[i] = max(scores.get(i, 0), min(1, float(after / before - 1)))
    return scores


def _thumbnail(image):
    return cv2.resize(image, (64, 36), interpolation=cv2.INTER_AREA)


def _distance(left, right):
    """Both cuts and small local changes (e.g. new lettering) are useful."""
    diff = cv2.absdiff(left, right)
    return float(diff.mean() + .3 * diff.reshape(6, 6, 8, 8, 3).mean(axis=(1, 3, 4)).max())


def _contrast(a, b):
    return _distance(_thumbnail(a), _thumbnail(b))


def _windows(lens, samples, keys, stream):
    """Rank uncovered stretches, then admit only affordable, independent runs."""
    source = lens.source
    available = source.limit - source.used
    # A couple of runs cover a short clip. A long one needs them further apart.
    usual = 2 if lens.stop <= 180 else 4
    budget = min(available * 3 // 5, source.total // 4, usual * 2 * 1024**2)
    clock = float(stream.time_base)
    starts = [t * clock - float(lens.origin) for t, _, _ in keys]
    bursts = _bursts(keys, stream) if lens.format == "mp4" else {}
    candidates = []
    seen = sorted(samples)
    for n, i in enumerate(seen):
        t, frame = samples[i]
        if n + 1 < len(seen):
            j = seen[n + 1]
            following, image = samples[j]
            change = _contrast(frame, image)
        else:
            j, following, change = len(keys), lens.stop, 0
        gap = following - t
        if gap < 1 and not bursts.get(i):
            continue
        # If several sync packets were skipped, inspect one in the gap
        # instead of spending a whole long interval's worth of bytes.
        middle = (t + following) / 2
        index = max(range(i, j), key=lambda k: bursts.get(k, 0) -
                    abs(starts[k] - middle) / gap)
        start = samples[index][0] if index in samples else max(0, starts[index])
        pos = keys[index][1]
        end, stop = lens.stop, source.total
        if index + 1 < len(keys):
            end, stop = starts[index + 1], keys[index + 1][1]
        duration = end - start
        size = stop - pos
        if not .5 <= duration <= 16 or size <= 0:
            continue
        # Preserve closing context even when the final sync packet is right at EOF.
        tail = (lens.stop - end < min(5, .05 * lens.stop) and size <= source.total // 10
                and size / duration >= .25 * source.total / lens.stop)
        activity = bursts.get(index, 0)
        if not tail and not activity and change < 10 and j == i + 1:
            continue
        score = change / 100 + min(1, gap / 12) + activity
        if tail:
            score += 4
        # If the following sync frame was not sampled, the decoder still
        # needs to cross that boundary to flush reordered frames.
        pad = keys[index + 1][2] if index + 1 < len(keys) and index + 1 not in samples else 0
        candidates.append((score, j == i + 1, start, end, pos, size, pad))
    chosen = []
    for score, adjacent, start, end, pos, size, pad in sorted(candidates, reverse=True):
        # Most clips need only a couple of runs. Admit more only at sharp
        # discontinuities, without increasing the byte or output tile budgets.
        if len(chosen) >= usual and (not adjacent or score < 2.5):
            continue
        # A long high-bitrate GOP can consume the entire refinement budget.
        # Stop early only if the next sync sample still covers the far side
        # within one review radius. Never cut off the end of the track.
        cap = 768 * 1024
        if adjacent and lens.format == "mp4" and size > cap and end < lens.stop:
            entries = stream.index_entries
            cut = bisect_left(entries, pos + cap, key=lambda e: e.pos)
            if cut < len(entries):
                packet = entries[cut]
                boundary = packet.timestamp * clock - float(lens.origin)
                if max(start + .5, end - 2) <= boundary < end:
                    end, size = boundary, packet.pos - pos
                    pad = min(stop - packet.pos, 2 * source.block_size)
        # Account for alignment and decoder lookahead. Leave the rest of
        # the session for the caller's own review, even with full consent.
        cost = size + pad + 3 * source.block_size
        if cost > budget:
            continue
        chosen.append((start, end, pos, size + pad))
        budget -= cost
        if len(chosen) == 4:
            break
    source.prefetch([(pos, size) for _, _, pos, size in chosen])
    return sorted((start, end) for start, end, _, _ in chosen)


def _samples(lens, media):
    """Spend seek requests on distinct sync samples, not repeated seeks into one GOP."""
    source = lens.source
    stream = media.streams.video[0]
    stream.cctx.thread_count = 1
    # Seeking once loads the end-of-file cue table on WebM.
    clusters = lens.format == "matroska"
    if clusters:
        media.seek(int((min(1, lens.stop / 2) + lens.origin) / stream.time_base), stream=stream)
    keys = [(e.timestamp, e.pos, e.size) for e in stream.index_entries
            if e.is_keyframe and not e.is_discard and e.pos >= 0]
    if len(keys) < 2:
        return None

    # WebM cues point at whole clusters, not specific packet sizes. Prefer a
    # few short windows with context rather than many small HTTP requests.
    slots = (spread(lens.stop, 7, 60) if clusters else
             spread(lens.stop, min(16, max(6, math.ceil(math.sqrt(lens.stop) * 1.6))), 20))
    available = source.limit - source.used
    # On a modest index, skipping every other sync packet can erase
    # entire transient states. Keep them if the range budget allows it.
    if not clusters and len(keys) <= 24 and sum(size for _, _, size in keys) < available // 4:
        slots = len(keys)
    slots = max(3, min(slots, available // (3 * source.block_size), len(keys)))
    if clusters:
        stamps = np.array([k[0] for k in keys])
        targets = np.linspace(0, lens.stop * (1 - .5 / slots), slots)
        choices = [max(0, np.searchsorted(stamps, (t + lens.origin) / stream.time_base, side="right") - 1)
                   for t in targets]
    else:
        # Use the index of the actual keyframes: a short scene may not be
        # reached by uniform video-time seeks.
        choices = np.linspace(0, len(keys) - 1, slots).round().astype(int)

    if clusters:
        source.prefetch([(keys[i][1], min(256 * 1024, source.total // 64)) for i in choices])
    else:
        source.prefetch([keys[i][1:] for i in choices])
    samples, frames = {}, {}
    for i in dict.fromkeys(choices):
        stamp, _, _ = keys[i]
        # MP4 index entries may contain DTS instead of PTS. Seek just
        # inside the GOP and label the image only with its decoded PTS.
        target = stamp
        if not clusters and i + 1 < len(keys):
            target += (keys[i + 1][0] - stamp) // 2
        elif not clusters:
            target = int((lens.stop + lens.origin) / stream.time_base) - 1
        media.seek(target, stream=stream, backward=True)
        first = None
        for packet in media.demux(stream):
            if first is None and not packet.is_keyframe:
                continue
            images = packet.decode()
            if not clusters and not images:
                images = stream.decode(None)
            if not images or images[0].pts is None:
                continue
            frame = images[0]
            t = seconds(instant(frame, lens.origin))
            if t >= lens.stop:
                break
            if t < 0:
                break
            if first is None:
                frames[t] = _bounded(frame)
                samples[i] = t, frames[t]
                first = t
                if not clusters:
                    break
            elif t >= first + min(1.5, lens.stop / 100):
                frames[t] = _bounded(frame)
                break
    return sorted(frames.items()), _windows(lens, samples, keys, stream)


def _complement(candidates, settled, anchors, limit):
    """Fill spare slots with new visual states, not just evenly spaced instants."""
    chosen = list(settled)
    thumbs = {t: _thumbnail(image) for t, image in candidates.items()}
    covered = {t: _thumbnail(image) for t, image in anchors.items()}
    covered.update((t, thumbs[t]) for t in chosen)

    def novelty(t):
        # A return to an earlier state can separate two identical actions.
        # Break visual ties by filling the largest uncovered time gap.
        return (min(_distance(thumbs[t], seen) for seen in covered.values()),
                min(abs(t - previous) for previous in covered))

    while len(chosen) < limit:
        best = max((t for t in thumbs if t not in chosen), key=novelty)
        chosen.append(best)
        covered[best] = thumbs[best]
    return {t: candidates[t] for t in sorted(chosen)}


def _refine(lens, frames, windows):
    """Use the same frame-by-frame change detector as a short explicit clip."""
    details = []
    for start, end in windows:
        seek = (start + end) / 2 if lens.source.stats()["read_mode"] == "range" else None
        scan = lens.scan(start, end, seek_to=seek)
        details.append(dict(start=start, end=end, count=scan["count"]))
        # Short-clip representatives already account for cuts, flashes,
        # localized changes and motion. Share one small pool of extra tiles.
        targets = [t for t in lens.targets if t not in frames]
        limit = min(12 // len(windows), max(2, math.ceil((end - start) * 2)))
        if not targets:
            continue
        # Keep each scene's sharpest representative before adding context.
        settled = [s["frame"] for s in scan["scenes"] if s["frame"] in targets]
        if len(settled) >= limit:
            picks = np.linspace(0, len(settled) - 1, limit).round().astype(int)
            targets = [settled[i] for i in picks]
        with lens.container() as media:
            panels = dict(lens._panels(media, start, end, targets, convert=_bounded, seek_to=seek))
        if len(panels) > limit:
            edges = {edge: frames[min(frames, key=lambda t: abs(t - edge))] for edge in (start, end)}
            panels = _complement(panels, [t for t in settled if t in panels], edges, limit)
        frames.update(panels)
    return details


def _different(samples, protected=()):
    """Thin bursts of similar frames without losing new text or either endpoint."""
    selected = []
    previous = None
    for i, (stamp, image) in enumerate(samples):
        thumb = _thumbnail(image)
        if previous is not None and i != len(samples) - 1 and stamp not in protected:
            diff = cv2.absdiff(previous, thumb)
            mean, peak = diff.mean(), diff.max()
            if (mean < 2 and peak < 36) or (stamp - selected[-1][0] < .8 and mean < 12
                    and peak < 160 and np.mean(diff > 50) < .05):
                # A small, high-contrast mark can disappear at overview scale.
                # Check only borderline duplicates, without another video read.
                a, b = (cv2.resize(f, (192, 108), interpolation=cv2.INTER_AREA)
                        for f in (selected[-1][1], image))
                if cv2.blur(cv2.absdiff(a, b), (3, 3)).max() < 64:
                    continue
        selected.append((stamp, image))
        previous = thumb
    return selected


def overview_auto(lens, *, ocr):
    source = lens.source
    if source.stats()["read_mode"] == "range":
        source.finish_prefix()
        with lens.container() as media:
            result = _samples(lens, media)
        samples, windows = result if result is not None else (_keyframes(lens), [])
        if not samples or samples[-1][0] < lens.stop * .75:
            raise Unavailable("抽样未能覆盖片尾，请用本地文件或授权整片扫描。")
        coverage = "samples"
        count = len(samples)
    else:
        # Local files (or an already received complete response) need no
        # network seeks. Scan once using the existing bounded descriptors.
        count, targets = _scan(lens)
        with lens.container() as media:
            samples = list(lens._panels(media, 0, lens.stop, targets, convert=_bounded))
        coverage = "scan"
        gaps = [(_contrast(a, b) * math.sqrt(u - t), t, u)
                for (t, a), (u, b) in zip(samples, samples[1:]) if u - t >= .6]
        windows = sorted((t, min(t + 4, u)) for score, t, u in sorted(gaps, reverse=True)[:2]
                         if score >= 10)

    frames = dict(samples)
    labels = []
    zoom = None
    if windows and ocr:
        # Only the main thread touches the decoder and byte cache. Read the
        # first batch of text while scanning the selected windows.
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(overview.timeline_text, samples)
            details = _refine(lens, frames, windows)
            labels, zoom = pending.result()
        initial = {t for t, _ in samples}
        extra, detail = overview.timeline_text((t, frame) for t, frame in frames.items() if t not in initial)
        labels.extend(extra)
        if detail and (not zoom or detail[0] > zoom[0]):
            zoom = detail
    else:
        details = _refine(lens, frames, windows)
        if ocr:
            labels, zoom = overview.timeline_text(samples)
    hints, lines = overview.merge_labels(labels)
    protected = {*hints, zoom[1]} if zoom else hints
    selected = _different(sorted(frames.items()), protected=protected)
    data, sheet = overview.overview(selected, count=len(selected), ocr=ocr,
                                    recognized=(hints, lines), zoom=zoom,
                                    pixels=max(1_000_000, min(2_000_000, 50_000 * len(selected)))
                                    if lens.stop > 180 else 1_000_000)
    edges = [0, *data["times"], lens.stop]
    gap = max(zip(edges, edges[1:]), key=lambda pair: pair[1] - pair[0])
    return dict(start=0, end=lens.stop, count=count, coverage=coverage,
                windows=details, largest_tile_gap=gap, **data), sheet
