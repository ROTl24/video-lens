"""Timeline-wide storyboards and question-directed close-ups. No model calls here."""
from contextlib import nullcontext
from fractions import Fraction
import math

import cv2
import numpy as np

from lens import instant, seconds
from overview import overview
from source import Unavailable


def _representatives(times, thumbs, duration):
    """Reserve coverage across time, then spend spare tiles on visually distinct shots."""
    if not times:
        raise Unavailable("没有可用于全片分析的画面。")
    budget = min(40, math.ceil(duration / 3) + 12)
    if len(times) <= budget:
        return times
    stamps = np.asarray(times)
    features = np.asarray(thumbs, dtype=np.float32).reshape(len(times), -1)
    # Avoid blank transitions and single-frame flashes when settled frames exist.
    change = np.abs(np.diff(features, axis=0)).mean(axis=1)
    unstable = np.minimum(np.r_[change[0], change], np.r_[change, change[-1]])
    quality = np.minimum(features.std(axis=1), 18) - np.minimum(unstable, 24)
    selected = []
    groups = budget // 2
    step = duration / groups
    for g in range(groups):
        candidates = np.flatnonzero((stamps >= g * step) & (stamps < (g + 1) * step))
        if candidates.size:
            center = (g + .5) * step
            if g == 0:
                center = .15 * step
            elif g == groups - 1:
                center = duration - .15 * step
            distance = np.abs(stamps[candidates] - center) / step
            selected.append(candidates[np.argmax(quality[candidates] - 12 * distance)])

    distance = np.full(len(times), np.inf)
    separation = np.full(len(times), np.inf)
    for i in range(budget):
        if i == len(selected):
            # A long crossfade should not consume every spare tile.
            score = (distance + .45 * quality) * np.minimum(1, separation / (.45 * step))
            score[separation < min(.35, step / 4)] = -np.inf
            best = int(np.argmax(score))
            if not np.isfinite(score[best]) or distance[best] < 3:
                break
            selected.append(best)
        choice = selected[i]
        distance = np.minimum(distance, np.abs(features - features[choice]).mean(axis=1))
        separation = np.minimum(separation, np.abs(stamps - stamps[choice]))
    return [times[i] for i in sorted(selected)]


def _scan(lens):
    # Decode in presentation order. Keep only small descriptors, not all decoded frames.
    times, thumbs = [], []
    stride = max(.125, lens.stop / 1200)
    count = 0
    with lens.container() as media:
        for pts, frame in lens._interval(media, 0, lens.stop):
            count += 1
            t = seconds(pts)
            if times and t < times[-1] + stride:
                continue
            times.append(t)
            thumbs.append(frame.to_ndarray(width=32, height=18, format="bgr24"))
    return count, _representatives(times, thumbs, lens.stop)


def _bounded(frame):
    scale = min(1, 960 / max(frame.width, frame.height))
    return frame.to_ndarray(width=max(1, round(frame.width * scale)),
                            height=max(1, round(frame.height * scale)), format="bgr24")


def spread(duration, usual, spacing):
    """Keep short videos as they are. Beyond that, one sample per spacing seconds, up to 40."""
    return max(usual, min(40, math.ceil(duration / spacing)))


def _keyframes(lens):
    """A byte-limited source cannot be read end to end. Seek to actual sync samples."""
    source = lens.source
    frames = {}
    # Allow for the index, packet overhead, and variable keyframe sizes.
    slots = min(spread(lens.stop, 18, 20), max(3, (source.limit - source.used) // (3 * source.block_size)))
    with lens.container() as media:
        stream = media.streams.video[0]
        stream.cctx.thread_count = 1
        for target in np.linspace(0, max(0, lens.stop - .1), slots):
            if target:
                media.seek(int((Fraction(str(target)) + lens.origin) / stream.time_base),
                           stream=stream, backward=True)
            # Flush this one random access packet rather than decoding a whole GOP.
            for packet in media.demux(stream):
                if not packet.is_keyframe:
                    continue
                images = packet.decode() or stream.decode(None)
                if images and images[0].pts is not None:
                    frame = images[0]
                    t = seconds(instant(frame, lens.origin))
                    if 0 <= t < lens.stop and t not in frames:
                        frames[t] = _bounded(frame)
                break
    source.finish_prefix()
    if not frames or max(frames) < .75 * lens.stop:
        raise Unavailable("分段取样未能覆盖片尾。请提供本地文件，或授权读取整片（最多 32 MiB）。")
    return sorted(frames.items())


def _limited(source):
    limit = source.stats()["byte_limit"]
    return limit is not None and limit < source.total


def survey(lens, *, ocr):
    """Visit the entire timeline, explicitly distinguishing sampling from a dense scan."""
    sparse = _limited(lens.source)
    if sparse:
        samples = _keyframes(lens)
        count = len(samples)
        data, sheet = overview(samples, count=count, ocr=ocr, pixels=1_650_000)
    else:
        count, targets = _scan(lens)
        lens.source.finish_prefix()
        with lens.container() as media:
            data, sheet = overview(lens._panels(media, 0, lens.stop, targets), count=len(targets),
                                   ocr=ocr, pixels=1_650_000)
    return dict(start=0, end=lens.stop, count=count, coverage="keyframes" if sparse else "scan",
                **data), sheet


def _radius(duration):
    return min(7.5, max(1.5, duration / 40))


def focus_budget(lens, times):
    """Suggest how many windows fit at mean bitrate, reserving room to seek to a keyframe."""
    source = lens.source
    if not _limited(source):
        return 4
    seconds_left = (source.limit - source.used) * lens.stop / source.total
    span = 2 * _radius(lens.stop)
    # Sparse samples can be many seconds apart. A seek must decode from
    # the previous sync frame, even if only a very short window was requested.
    seek = (times[-1] - times[0]) / max(1, len(times) - 1)
    return max(1, min(4, int(seconds_left / (span + max(span, seek)))))


def focus_windows(lens, focus, *, ocr, previous=(), crop=None):
    """Revisit the question's anchors at original frame rate. Keep context either side."""
    if not (1 <= len(focus) <= 4 and all(0 <= t < lens.stop for t in focus)):
        raise Unavailable(f"请给出 1–4 个焦点，时间在 [0, {lens.stop:g}) 秒内。")
    radius = _radius(lens.stop)
    if previous:
        # A small review should not resend the first sheet. Always include
        # an explicitly requested instant even if it appeared at preview size.
        labels = {round(t, 3): t for t in previous}
        focus = [labels.get(t, t) for t in focus]
        radius = min(2, radius)
    if crop is not None:
        left, top, right, bottom = lens.crop_box(crop)

        def convert(frame):
            image = frame.to_ndarray(format="bgr24")[top:bottom, left:right]
            h, w = image.shape[:2]
            if max(h, w) <= 960:
                return image.copy()
            scale = 960 / max(h, w)
            return cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))),
                              interpolation=cv2.INTER_AREA)
    else:
        convert = _bounded
    windows = []
    for t in sorted(set(focus)):
        start, end = max(0, t - radius), min(lens.stop, t + radius)
        if windows and start <= windows[-1][1] and end - windows[-1][0] <= 16:
            windows[-1][1] = end
            windows[-1][2].append(t)
        else:
            windows.append([start, end, [t]])

    images, ranges = {}, []
    # Auto may still have a sparse cache even when the user authorized a
    # complete scan. Batch consecutive misses in either case.
    batch = lens.source.stats()["read_mode"] == "range"
    for start, end, anchors in windows:
        with lens.source.stream_window() if batch else nullcontext():
            scan = lens.scan(start, end)
        # Always include the semantic anchors; add the strongest nearby UI change,
        # then balance the rest between scene representatives and temporal context.
        desired = set(anchors)
        if scan["changes"]:
            peak = max(scan["changes"], key=lambda p: p["change"])["time"]
            desired.update(t for t in (peak - .1, peak, peak + .1) if start <= t < end)
        if "highlight" in scan:
            desired.add(scan["highlight"])
        candidates = set(lens.targets)
        candidates.update(np.linspace(start, end, 13, endpoint=False))
        while candidates and len(desired) < min(14, 7 * len(anchors)):
            best = max(candidates, key=lambda t: (min(abs(t - x) for x in desired), -t))
            desired.add(float(best))
            candidates.remove(best)
        with lens.container() as media:
            for stamp, image in lens._panels(media, start, end, sorted(desired), convert=convert):
                if crop or stamp not in previous or stamp in anchors:
                    images[stamp] = image
        ranges.append(dict(start=start, end=end, count=scan["count"]))
    if not images:
        raise Unavailable("所选位置没有可补充的画面。")
    pixels = 1_100_000 if previous else 1_900_000
    data, sheet = overview(sorted(images.items()), ocr=ocr, count=len(images), pixels=pixels)
    return dict(start=ranges[0]["start"], end=ranges[-1]["end"], windows=ranges,
                count=sum(r["count"] for r in ranges), coverage="focus", **data), sheet
