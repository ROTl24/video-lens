"""Compact visual evidence for a single short window. All processing stays in memory."""
from itertools import combinations
import math

import cv2
import numpy as np

from analysis import engine


def panel_times(scan, anchors=()):
    """Keep scene coverage, then spend spare panels on short-lived states near changes."""
    scenes = scan["scenes"]
    times = [s["frame"] for s in scenes]
    limit = 15
    if len(times) >= limit:
        return [times[i] for i in np.linspace(0, len(times) - 1, limit, dtype=int)]

    # A representative frame may fall well after a cut, missing a transient overlay.
    jumps = [s["start"] for s in scenes if s["kind"] == "jump"]
    # Don't pad a quiet shot with minor peaks from the same pan. Keep scene
    # representatives and both sides of cuts regardless of their strength.
    changes = sorted(scan["changes"], key=lambda p: -p["change"])
    peaks = [p["time"] for p in changes if p["change"] >= 0.4 * changes[0]["change"]]
    candidates = [scan["highlight"]] if "highlight" in scan else []
    candidates.extend(t + 0.15 for t in jumps)
    candidates.extend(t - 0.15 for t in jumps + peaks)
    candidates.extend(t + 0.15 for t in peaks)
    for t in candidates:
        if scan["start"] <= t < scan["end"] and min(abs(t - x) for x in times) > 0.22:
            times.append(t)
            if len(times) == limit:
                break
    # A slow dissolve need not produce a single strong frame-to-frame peak.
    # Use up to two spare slots for visually distinct, otherwise uncovered spans.
    for _ in range(min(2, limit - len(times))):
        gaps = [(t, thumb) for t, thumb in anchors
                if min(abs(t - x) for x in times) >= 4 and thumb.std() >= 8]
        if not gaps:
            break
        covered = [min(anchors, key=lambda pair: abs(pair[0] - x))[1] for x in times]
        delta, t = max((min(cv2.absdiff(thumb, ref).mean() for ref in covered), t)
                       for t, thumb in gaps)
        if delta < 18:
            break
        times.append(t)
    return sorted(times)


def text_strips(image):
    return _text_regions(image, zoom=False)[0]


def _text_regions(image, *, zoom):
    """Detect at preview scale, then crop prominent lines from the original pixels."""
    h, w = image.shape[:2]
    scale = min(1, 640 / max(w, h))
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    reader = engine()
    boxes, _ = reader(small, use_rec=False)
    if not boxes:
        return [], None
    # Cap the contribution of width so a wall of fine print doesn't crowd out labels.
    boxes = np.float32(boxes)
    widths, heights = np.ptp(boxes, axis=1).T
    area = heights * np.minimum(widths, 6 * heights)
    # A logo in a corner often scores above a thin full-width subtitle.
    x, y = (boxes.mean(axis=1) / small.shape[1::-1]).T
    area[(widths > heights) & (abs(x - 0.5) > 0.25) & (abs(y - 0.5) > 0.27)] *= 0.3
    area[(abs(x - 0.5) < 0.15) & (widths > 4 * heights)] *= 2
    # A cut-off line is a poor hint even if it spans the full frame.
    inside = (boxes.min(axis=1) > 1).all(axis=1) & (
        boxes.max(axis=1) < np.array(small.shape[1::-1]) - 2).all(axis=1)
    order = np.argsort(-area)
    picks = boxes[order[inside[order]][:2]]
    ratio = (w / small.shape[1], h / small.shape[0])
    picks *= ratio
    block = None
    if zoom:
        # Keep the surrounding lines of a dense passage as one image. Don't
        # transcribe them all or splice together lines from different frames.
        rows = np.flatnonzero(inside & (widths > 4 * heights) & (widths > small.shape[1] / 4))
        rows = rows[np.argsort(y[rows])]
        if len(rows) >= 3:
            gaps = np.diff(y[rows]) * small.shape[0]
            groups = np.split(rows, np.flatnonzero(gaps > 2 * heights[rows[:-1]]) + 1)
            for group in groups:
                weight = (widths[group] / heights[group]).sum()
                if len(group) < 3 or weight < 48 or (block and weight <= block[0]):
                    continue
                points = boxes[group].reshape(-1, 2) * ratio
                left, top = np.maximum(0, points.min(axis=0).astype(int) - 4)
                right, bottom = points.max(axis=0).astype(int) + 5
                block = weight, image[top:bottom, left:right]
    return reader.get_crop_img_list(image, picks), block


def timeline_text(samples):
    """Detect once per frame; keep one candidate enlargement per batch."""
    strips, best = [], None
    for time, image in samples:
        lines, block = _text_regions(image, zoom=True)
        strips.extend((time, crop) for crop in lines)
        if block and (not best or block[0] > best[0]):
            best = block[0], time, block[1]
    return read_labels(strips), best


def place_tile(sheet, x, y, time, tile):
    height, width = tile.shape[:2]
    cv2.putText(sheet, f"{time:.3f}s", (x + 5, y + 15), cv2.FONT_HERSHEY_SIMPLEX,
                0.48, (240, 240, 240), 1, cv2.LINE_AA)
    sheet[y+20:y+20+height, x:x+width] = tile


def detail_pair(sheet, lines):
    """Show both originals for one near-match, without deciding which text is right."""
    for (a, left), (b, right) in combinations(lines.items(), 2):
        if left[0] == right[0] or len(a) < 6 or len(a) != len(b):
            continue
        if sum(c != d for c, d in zip(a, b)) != 1:
            continue
        width = sheet.shape[1] // 2
        strip = np.full((72, sheet.shape[1], 3), 26, np.uint8)
        for x, (time, crop) in zip((0, width), (left, right)):
            h, w = crop.shape[:2]
            scale = min(1, width / w, 52 / h)
            size = max(1, round(w * scale)), max(1, round(h * scale))
            place_tile(strip, x, 0, time, cv2.resize(crop, size, interpolation=cv2.INTER_AREA))
        return np.vstack((sheet, strip))
    return sheet


def read_labels(strips):
    """Recognize one batch, keeping the crop and time for visual verification."""
    if not strips:
        return []
    readings, _ = engine().text_rec([crop for _, crop in strips])
    labels = []
    for (time, crop), (text, score) in zip(strips, readings, strict=True):
        key = "".join(text.split())
        if score >= .92 and key and not key.startswith(("抖音号", "@")):
            labels.append((time, key, text, crop))
    return labels


def merge_labels(labels):
    """Keep each line at its earliest actual appearance, regardless of batch order."""
    hints, lines = {}, {}
    for time, key, text, crop in sorted(labels, key=lambda row: row[0]):
        if key not in lines:
            lines[key] = time, crop
            hints.setdefault(time, []).append(text)
    return hints, lines


def overview(samples, *, ocr, count=None, pixels=850_000, recognized=None, zoom=None):
    """Return the same timestamps on the sheet and in the machine-readable results."""
    tiles, strips, stamps = [], [], []
    cells = count or 1
    across = down = 0
    for time, image in samples:
        h, w = image.shape[:2]
        if zoom and not tiles:
            # Reserve a corner of the same grid: about one detail cell per
            # four frames. A full-width footer wastes pixels on either side.
            crop = zoom[2]
            aspect = crop.shape[1] / crop.shape[0] * h / w
            extra = math.ceil(cells / 4)
            across = min(extra, max(1, round(math.sqrt(extra * aspect))))
            down = max(1, round(extra / across))
            cells += across * down
        # Keep the sources for OCR at full resolution. Size the visual summary
        # by pixel area, not JPEG bytes: a sparse board can afford larger tiles.
        scale = min(1, 512 / max(w, h), math.sqrt(pixels / (cells * w * h)))
        tile = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        tiles.append(tile)
        stamps.append(time)
        if ocr and recognized is None:
            strips.extend((time, crop) for crop in text_strips(image))

    # Keep labels outside the pixels: subtitles, shortcuts and controls sit at the edges.
    height, width = tiles[0].shape[:2]
    # Prefer a near-square grid, penalizing empty cells at the end of a row.
    total = len(tiles) + across * down

    def layout_cost(cols):
        rows = math.ceil(total / cols)
        return rows * cols + abs(math.log(cols * (width + 4) / (rows * (height + 20))))

    cols = min(range(max(1, across), total // max(1, down) + 1), key=layout_cost)
    rows = math.ceil(total / cols)
    sheet = np.full((rows * (height + 20), cols * (width + 4), 3), 26, np.uint8)
    slots = ((x, y) for y in range(rows) for x in range(cols)
             if x < cols - across or y < rows - down)
    for (x, y), time, tile in zip(slots, stamps, tiles):
        place_tile(sheet, x * (width + 4) + 2, y * (height + 20), time, tile)
    if zoom:
        _, time, crop = zoom
        h, w = crop.shape[:2]
        scale = min(1, (across * (width + 4) - 4) / w, (down * (height + 20) - 20) / h)
        enlarged = cv2.resize(crop, (max(1, round(w * scale)), max(1, round(h * scale))),
                              interpolation=cv2.INTER_AREA)
        place_tile(sheet, (cols - across) * (width + 4) + 2, (rows - down) * (height + 20), time, enlarged)
    hints, lines = recognized if recognized is not None else merge_labels(read_labels(strips))
    if lines:
        sheet = detail_pair(sheet, lines)
    _, jpg = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 91])
    return dict(times=stamps, ocr_hints=hints), jpg.tobytes()
