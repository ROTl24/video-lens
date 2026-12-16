"""Observations from public playback frames. No network or video-file access."""
from functools import cache
from itertools import pairwise
import math
import unicodedata

import cv2
import numpy as np


def scene_list(start, end, rows):
    """Split at isolated jumps or prominent activity peaks, not every animation frame."""
    t, mean, local, coverage, sharpness, flash = np.asarray(rows).T
    # A returning one-frame flash has two large adjacent differences.
    signal = mean + 0.12 * local
    signal[flash > 0] = 0
    # Average over a time window, rather than assuming a particular frame rate.
    lo = np.searchsorted(t, t - 0.055)
    hi = np.searchsorted(t, t + 0.055, side="right")
    cumulative = np.r_[0, signal.cumsum()]
    activity = (cumulative[hi] - cumulative[lo]) / (hi - lo)
    boundaries = {0: "start"}
    for i in range(1, len(t)):
        if mean[i] < 24 or coverage[i] < 0.32 or flash[i]:
            continue
        neighbors = mean[max(0, i - 2):i].tolist() + mean[i + 1:i + 3].tolist()
        if mean[i] > 2.5 * max(neighbors):
            boundaries[i] = "jump"

    # A smooth zoom or scroll can still delimit two useful storyboard panels.
    for i in np.argsort(-activity):
        if activity[i] < 6:
            break
        if t[i] - start < 0.45 or end - t[i] < 0.45:
            continue
        if any(abs(t[i] - t[b]) < 0.5 for b in boundaries):
            continue
        left, right = np.searchsorted(t, [t[i] - 0.5, t[i] + 0.5])
        valley = max(activity[left:i+1].min(), activity[i:right].min())
        if valley < 0.72 * activity[i] and activity[i] == activity[left:right].max():
            peak = lo[i] + signal[lo[i]:hi[i]].argmax()
            boundaries[peak] = "beat"

    panels = []
    indices = sorted(boundaries) + [len(t)]
    for a, b in zip(indices, indices[1:]):
        # Prefer legible, settled frames. Don't choose the boundary by default.
        span = slice(a, b)
        center = (t[a] + t[b-1]) / 2
        distance = np.abs(t[span] - center) / max(0.1, t[b-1] - t[a])
        quality = np.log1p(sharpness[span]) - np.log1p(activity[span]) - distance
        quality[flash[span] > 0] = -np.inf
        best = a + np.argmax(quality)
        panels.append(dict(start=start if a == 0 else float(t[a]),
                           end=end if b == len(t) else float(t[b]),
                           kind=boundaries[a], frame=float(t[best])))
    return panels


def track(previous, current):
    """Fit one dominant 2D similarity transform; reject sparse or localized matches."""
    points = cv2.goodFeaturesToTrack(previous, 300, 0.012, 6)
    if points is None or len(points) < 10:
        return None
    moved, found, error = cv2.calcOpticalFlowPyrLK(previous, current, points, None)
    good = (found.ravel() == 1) & (error.ravel() < 24)
    if good.sum() < 10:
        return None
    src, dst = points[good, 0], moved[good, 0]
    transform, mask = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=1.8)
    if transform is None:
        return None
    support = src[mask.ravel() == 1]
    ratio = len(support) / len(points)
    h, w = previous.shape
    if len(support) < 10 or ratio < 0.35 or np.prod(np.ptp(support, axis=0)) < 0.08 * h * w:
        return None
    return transform, len(support), round(ratio, 3)


def displacement(transform, shape):
    # Displacement at frame center separates centered zoom from translation.
    h, w = shape
    dx, dy = transform @ [w/2, h/2, 1] - [w/2, h/2]
    a, b = transform[:, 0]
    return dict(dx_pct=round(100 * float(dx) / w, 3), dy_pct=round(100 * float(dy) / h, 3),
                scale=round(math.hypot(a, b), 5), degrees=round(math.degrees(math.atan2(b, a)), 3))


def trajectory(samples):
    """Compose transforms within each uninterrupted run; never bridge a failed fit."""
    trace, spans = [], []
    total = None
    for (start, previous), (end, current) in pairwise(samples):
        pair = dict(start=start, end=end, fit=None)
        trace.append(pair)
        result = track(previous, current)
        if result is None:
            total = None
            continue
        transform, inliers, support = result
        pair["fit"] = dict(**displacement(transform, previous.shape), inliers=inliers, support=support)
        if total is None:
            total = np.eye(3)
            spans.append(dict(start=start))
        total[:2] = transform @ total
        spans[-1].update(end=end, **displacement(total[:2], previous.shape))
    return dict(pairs=len(trace), tracked=sum(p["fit"] is not None for p in trace),
                spans=spans, trace=trace)


@cache
def engine():
    # Initialize bundled CPU models on first OCR, not on every MCP startup.
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=4, inter_op_num_threads=1, use_cls=False,
                    det_limit_side_len=736, det_limit_type="max")


def recognize(jpeg):
    image = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    lines, _ = engine()(image)
    result = []
    for points, text, score in lines or []:
        xy = np.clip(np.asarray(points) / image.shape[1::-1], 0, 1)
        box = np.r_[xy.min(axis=0), xy.max(axis=0)].round(4).tolist()
        result.append(dict(text=text, score=round(float(score), 4), box=box))
    return result


def merge_lines(observations):
    """Only count distinct presentation frames. Never complete text across missing frames."""
    groups = {}
    for time, lines in sorted(observations.items()):
        for line in lines:
            key = "".join(unicodedata.normalize("NFC", line["text"]).split())
            group = groups.setdefault(key, dict(seen=[]))
            if not group["seen"] or group["seen"][-1] != time:
                group["seen"].append(time)
            if line["score"] > group.get("score", -1):
                group.update(**line, best_at=time)
    return list(groups.values())
