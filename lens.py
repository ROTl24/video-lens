"""Decode the original presentation timeline. No temporary videos or transcodes."""
from collections import OrderedDict
from contextlib import ExitStack, contextmanager, nullcontext
from fractions import Fraction
from io import BytesIO
import math
from time import monotonic
import wave

import av
import cv2
import numpy as np

from analysis import merge_lines, recognize, scene_list, trajectory
from overview import overview, panel_times
from inputs import container_format, input_key, open_media, open_voice
from source import MAX_BYTES, Unavailable
import speech


def instant(frame, origin):
    return frame.pts * frame.time_base - origin


def seconds(pts):
    # Rounding up would cause a returned timestamp to select the next frame on replay.
    return math.floor(pts * 10**9) / 10**9


class Lens:
    def __init__(self, link, *, transport=None, prefix=False, allow_full=False, wide=False, auto=False):
        self.link = input_key(link)
        self.cache = OrderedDict()
        self.text_cache = OrderedDict()
        self.timeline = None
        self.targets = None
        self.preview = None
        self.auto_times = None
        self.cached_bytes = 0
        self.transport = transport
        self.sound = self.cues = None
        with ExitStack() as stack:
            self.meta, self.source = open_media(stack, self.link, transport=transport, prefix=prefix,
                                                allow_full=allow_full, auto=auto)
            stack.callback(self.source.close)
            hints = self.meta.pop("_fragment_index", ())
            self.captions = self.meta.pop("_captions", None)
            self.voice_track = self.meta.pop("_voice", None)
            self.format = container_format(self.source)
            self.sparse = auto and self.source.stats()["read_mode"] == "range"
            if self.sparse:
                self.source.prepare_samples()
                if hints and self.format == "mp4":
                    from fragments import prefetch_headers
                    prefetch_headers(self.source, hints)
            page_duration = self.meta["page_duration"]
            # On fragmented MP4, building the index up front can fetch one block
            # per fragment all the way to EOF. Only defer it for a prefix with
            # an independent duration: FFmpeg may report just fragment one.
            self.defer_index = False
            defer = not wide and page_duration and self.meta["platform"] != "douyin"
            # A dense survey already needs every byte. For fragmented MP4, fill
            # its in-memory range cache in order instead of seeking per fragment.
            prefill = wide and not auto and allow_full and self.source.stats()["byte_limit"] == self.source.total
            if prefix and self.format == "mp4" and (defer or prefill):
                fragmented = b"mvex" in self.source.read(65536)
                if fragmented and prefill:
                    while self.source.read(65536):
                        pass
                self.defer_index = fragmented and bool(defer)
                if self.source.failure:
                    raise self.source.failure
            with self.container(video_only=False) as media:
                if not media.streams.video:
                    raise Unavailable("文件中没有视频轨道。")
                v = media.streams.video[0]
                self.origin = Fraction(media.start_time or 0, av.time_base)
                total = media.duration / av.time_base if media.duration else None
                duration = float(v.duration * v.time_base) if v.duration else total or page_duration
                if self.defer_index:
                    duration, total = page_duration, None
                if not duration or duration <= 0:
                    raise Unavailable("无法确认视频时长，请提供带完整索引的文件。")
                # Site durations can be rounded down. A whole-timeline scan
                # should include the final frames of the selected video track.
                self.stop = duration if wide else min(duration, page_duration or duration)
                self.meta.update(width=v.cctx.width, height=v.cctx.height, video_duration=round(duration, 6),
                                 origin=str(self.origin),
                                 container_duration=total,
                                 analysis_end=self.stop, time_base=str(v.time_base),
                                 has_audio=bool(media.streams.audio))
            self.resources = stack.pop_all()

    def close(self):
        self.resources.close()
        self.cache.clear()
        self.text_cache.clear()
        self.timeline = None
        self.targets = None
        self.preview = None

    @contextmanager
    def container(self, *, video_only=True):
        self.source.seek(0)
        self.source.failure = None
        options = {"protocol_whitelist": "none"}
        if self.defer_index:
            options.update(use_mfra_for="0", fflags="+ignidx")
            # Preserve the audio/video clock origin during probing. Only the
            # visual passes can read packets in file order without seeking.
            if video_only:
                options["interleaved_read"] = "0"
        try:
            with av.open(self.source, format=self.format, options=options) as media:
                if self.sparse and video_only:
                    # Do not fetch the neighbouring audio packets on each video seek.
                    for stream in media.streams.audio:
                        stream.discard = av.stream.Discard.all
                yield media
        finally:
            if self.source.failure:
                raise self.source.failure from None

    def _window(self, start, end, maximum):
        if not (0 <= start < end <= self.stop and end - start <= maximum):
            raise Unavailable(f"请指定 0 到 {self.stop:g} 秒内、不超过 {maximum} 秒的区间。")

    def _video(self, media, start):
        stream = media.streams.video[0]
        stream.cctx.thread_type = "AUTO"
        if start > 0:
            media.seek(int((Fraction(str(start)) + self.origin) / stream.time_base),
                       stream=stream, backward=True, any_frame=False)
        for frame in media.decode(stream):
            if frame.pts is None:
                raise Unavailable("缺少显示时间戳，无法精准定位。")
            yield instant(frame, self.origin), frame

    def crop_box(self, crop):
        if not (len(crop) == 4 and 0 <= crop[0] < crop[2] <= 1 and 0 <= crop[1] < crop[3] <= 1):
            raise Unavailable("裁剪使用 0–1 的 [左, 上, 右, 下]。")
        box = tuple(round(x * self.meta[axis]) for x, axis in
                    zip(crop, ("width", "height", "width", "height")))
        if box[0] == box[2] or box[1] == box[3]:
            raise Unavailable("裁剪区域小于一个像素。")
        return box

    def frames(self, times, width=960, crop=None):
        """First frame at or after each request, in request order; crop uses normalized edges."""
        if not (1 <= len(times) <= 10 and all(0 <= t < self.stop for t in times)):
            raise Unavailable(f"一次提供 1–10 个时间点，范围 [0, {self.stop:g}) 秒。")
        if not 160 <= width <= 1920:
            raise Unavailable("输出宽度应在 160 到 1920 之间。")
        box = self.crop_box(crop) if crop is not None else None
        found, pending = {}, []
        for t in sorted(set(times)):
            key = t, width, box
            if key in self.cache:
                self.cache.move_to_end(key)
                found[t] = self.cache[key]
            else:
                pending.append(t)
        while pending:
            with self.container() as media:
                for pts, frame in self._video(media, pending[0]):
                    if pts < Fraction(str(pending[0])):
                        continue
                    if pts >= self.stop:
                        raise Unavailable("所选时间之后没有作品画面。")
                    image = frame.to_image()
                    if box:
                        image = image.crop(box)
                    image.thumbnail((width, 1920))
                    buf = BytesIO()
                    image.save(buf, "JPEG", quality=94, subsampling=0)
                    jpg = buf.getvalue()
                    while pending and Fraction(str(pending[0])) <= pts:
                        t = pending.pop(0)
                        key = t, width, box
                        found[t] = self.cache[key] = (dict(request=t, pts=frame.pts,
                            time=seconds(pts), time_base=str(frame.time_base)), jpg)
                        self.cached_bytes += len(jpg)
                    while self.cached_bytes > 16 * 1024**2 or len(self.cache) > 64:
                        self.cached_bytes -= len(self.cache.popitem(last=False)[1][1])
                    if not pending or pending[0] - float(pts) > 3:
                        break
                else:
                    raise Unavailable("所选时间之后没有可解码画面。")
        return [found[t] for t in times]

    def ocr(self, times, crop=None):
        frames = self.frames(times, width=1920, crop=crop)
        observations = {}
        for meta, jpeg in frames:
            key = meta["pts"], tuple(crop or ())
            if key not in self.text_cache:
                self.text_cache[key] = recognize(jpeg)
                if len(self.text_cache) > 32:
                    self.text_cache.popitem(last=False)
            self.text_cache.move_to_end(key)
            observations[meta["time"]] = self.text_cache[key]
        return dict(frames=[meta for meta, _ in frames], crop=crop,
                    lines=merge_lines(observations))

    def _interval(self, media, start, end, *, seek_to=None):
        left, right = Fraction(str(start)), Fraction(str(end))
        # An indexed run can seek inside its GOP. Seeking at the rounded
        # presentation timestamp may land in the preceding, uncached GOP.
        if seek_to is not None:
            # Multiple frame threads would read ahead beyond the prefetched run.
            media.streams.video[0].cctx.thread_count = 1
        for pts, frame in self._video(media, start if seek_to is None else seek_to):
            if pts >= right:
                break
            if pts >= left:
                yield pts, frame

    def inspect(self, start, end, *, ocr=True, anchor=None):
        key = (start, end, ocr, anchor)
        if self.preview and self.preview[0] == key:
            return self.preview[1]
        scan = self.scan(start, end)
        targets = self.targets
        if anchor is not None and anchor not in targets:
            # A stable representative is not necessarily the frame the user asked for.
            targets = targets.copy()
            if len(targets) >= 15:
                targets.remove(min(targets, key=lambda t: abs(t - anchor)))
            targets = sorted([*targets, anchor])
        with self.container() as media:
            data, sheet = overview(self._panels(media, start, end, targets), ocr=ocr, count=len(targets))
        self.source.finish_prefix()
        result = dict(start=start, end=end, count=scan["count"], **data), sheet
        self.preview = key, result
        return result

    def _panels(self, media, start, end, targets, *, convert=None, seek_to=None):
        # Seek only once. A VFR gap can place several targets on the same real frame.
        pending = iter(targets)
        target = next(pending)
        for pts, frame in self._interval(media, start, end, seek_to=seek_to):
            time = seconds(pts)
            if time < target:
                continue
            yield time, convert(frame) if convert else frame.to_ndarray(format="bgr24")
            while target <= time:
                target = next(pending, None)
                if target is None:
                    return

    def motion(self, start, end, step=None):
        self._window(start, end, 16)
        if step is None:
            # Adjacent samples retain fast zooms that optical flow loses at 100 ms.
            step = 0.016 if end - start <= 2 else 0.1
        if not (0.016 <= step <= 1 and end - start <= step * 160):
            raise Unavailable("采样间隔应在 0.016–1 秒之间，一次最多 160 个间隔。")
        with self.container() as media:
            data = trajectory(self._samples(media, start, end, step))
        if not data["pairs"]:
            raise Unavailable("至少需要两个不同的采样帧，请扩大区间或减小采样间隔。")
        return dict(start=start, end=end, step=step, **data)

    def _samples(self, media, start, end, step):
        next_time = Fraction(str(start))
        stride = Fraction(str(step))
        for pts, frame in self._interval(media, start, end):
            if pts < next_time:
                continue
            next_time += ((pts - next_time) // stride + 1) * stride
            ratio = min(1, 640 / max(frame.width, frame.height))
            sample = frame.reformat(width=round(frame.width * ratio), height=round(frame.height * ratio),
                                    format="gray")
            yield seconds(pts), sample.to_ndarray()

    def scan(self, start, end, *, seek_to=None):
        """Measure local change across all displayed frames, including bright UI."""
        self._window(start, end, 16)
        if self.timeline and (start, end) == (self.timeline["start"], self.timeline["end"]):
            return self.timeline
        stamps, changes, rows, brightness = [], [], [], []
        anchors = []
        prev = older = None
        with self.container() as media:
            for pts, frame in self._interval(media, start, end, seek_to=seek_to):
                now = frame.reformat(width=320, height=180, format="gray").to_ndarray()
                if not anchors or pts >= anchors[-1][0] + 1:
                    anchors.append((seconds(pts), cv2.resize(now, (32, 18), interpolation=cv2.INTER_AREA)))
                brightness.append(cv2.mean(now)[0])
                mean = peak = coverage = 0
                flash = False
                if prev is not None:
                    delta = cv2.absdiff(now, prev)
                    # Include small changes (e.g. button presses), not only full-screen cuts.
                    peak = delta.reshape(12, 15, 16, 20).mean(axis=(1, 3)).max()
                    mean = delta.mean()
                    coverage = np.count_nonzero(delta > 24) / delta.size
                    score = float(0.5 * mean + 0.5 * peak)
                    if score > 1:
                        changes.append((score, pts))
                    if older is not None and min(mean, rows[-1][1]) > 15:
                        if cv2.absdiff(older, now).mean() < 0.25 * min(mean, rows[-1][1]):
                            rows[-1][-1] = flash = True
                sharpness = cv2.Laplacian(now, cv2.CV_32F).var()
                rows.append([seconds(pts), mean, peak, coverage, sharpness, flash])
                older, prev = prev, now
                stamps.append(frame.pts)
        if not stamps:
            raise Unavailable("此时间段没有视频帧。")
        peaks = []
        for score, t in sorted(changes, reverse=True):
            if all(abs(t - p["time"]) > 0.22 for p in peaks):
                peaks.append(dict(time=math.floor(t * 1000000) / 1000000, change=round(score, 2)))
                if len(peaks) == 12:
                    break
        gaps = np.diff(stamps)
        self.timeline = dict(start=start, end=end, count=len(stamps), first_pts=stamps[0],
                             last_pts=stamps[-1], time_base=self.meta["time_base"],
                             origin=str(self.origin), min_step=int(gaps.min()) if gaps.size else None,
                             max_step=int(gaps.max()) if gaps.size else None,
                             changes=sorted(peaks, key=lambda p: p["time"]),
                             scenes=scene_list(start, end, rows))
        # A gradual flare can crest between two change peaks, without a sharp cut.
        brightest = np.argmax(brightness)
        if brightness[brightest] - np.median(brightness) >= 64:
            self.timeline["highlight"] = rows[brightest][0]
        self.targets = panel_times(self.timeline, anchors)
        return self.timeline

    def audio(self, start, end):
        """Use decoded sample timestamps to retain channel order and initial silence."""
        self._window(start, end, 10)
        with self.container(video_only=False) as media:
            if not media.streams.audio:
                raise Unavailable("没有音轨。")
            cctx = media.streams.audio[0].cctx
            rate, channels = cctx.sample_rate, cctx.channels
            first, last = round(rate * start), round(rate * end)
            if last <= first:
                raise Unavailable("音频区间短于一个采样点。")
            pcm, written = self._pcm(media, start, end, self.origin, rate, cctx.layout.name, channels)
        if not written:
            raise Unavailable("此区间没有音频样本。")
        data = BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setparams((channels, 2, rate, 0, "NONE", ""))
            wav.writeframes(pcm.tobytes())
        return dict(start=first/rate, end=last/rate, rate=rate, channels=channels,
                    samples_per_channel=last-first, decoded_samples=written), data.getvalue()

    def _pcm(self, media, start, end, origin, rate, layout, channels):
        stream = media.streams.audio[0]
        first, last = round(rate * start), round(rate * end)
        pcm = np.zeros((last - first, channels), dtype="<i2")
        convert = av.AudioResampler(format="s16", layout=layout, rate=rate)
        if start > 0.25:
            media.seek(int((start - 0.25 + float(origin)) / stream.time_base), stream=stream, backward=True)
        written = 0
        for packet in media.decode(stream):
            if instant(packet, origin) >= end:
                break
            for frame in convert.resample(packet):
                pos = round(instant(frame, origin) * rate)
                lo, hi = max(first, pos), min(last, pos + frame.samples)
                if lo < hi:
                    samples = frame.to_ndarray().reshape(-1, channels)
                    pcm[lo-first:hi-first] = samples[lo-pos:hi-pos]
                    written += hi - lo
        return pcm, written

    def _voice(self, start, end):
        """Mono samples for speech recognition, from the cheapest track that has them."""
        if self.voice_track:
            if self.sound is None:
                self.sound = open_voice(self.resources, *self.voice_track, transport=self.transport)
                self.resources.callback(self.sound.close)
            source = self.sound
            # The whole audio track may be read, but the session cap covers both tracks.
            source.limit = min(source.total, MAX_BYTES - self.source.used)
            source.seek(0)
            source.failure = None
            kind = container_format(source)
            source.seek(0)
            try:
                with av.open(source, format=kind, options={"protocol_whitelist": "none"}) as media:
                    origin = Fraction(media.start_time or 0, av.time_base)
                    pcm, _ = self._pcm(media, start, end, origin, speech.RATE, "mono", 1)
            finally:
                if source.failure:
                    raise source.failure from None
        else:
            source = self.source
            with self.container(video_only=False) as media:
                stream = media.streams.audio[0]
                for other in media.streams:
                    if other is not stream:
                        other.discard = av.stream.Discard.all
                read = nullcontext()
                if source.stats()["read_mode"] == "range":
                    entries = stream.index_entries
                    left, right, enough = ((t + float(self.origin)) / stream.time_base
                                           for t in (start - 1, end + 1, end - 2))
                    if len(entries) and (len(entries) == stream.frames or entries[-1].timestamp >= enough):
                        read = source.only([(e.pos, e.size) for e in entries if left <= e.timestamp < right])
                    elif source.used + source.total * (self.stop - start) / self.stop > source.limit:
                        raise source._limit_error()  # Do not spend the pictures' allowance on half an answer.
                    else:
                        read = source.stream_window()  # No index: packets must be read in file order.
                with read:
                    pcm, _ = self._pcm(media, start, end, self.origin, speech.RATE, "mono", 1)
        return pcm[:, 0].astype(np.float32) / 32768

    def transcript(self, start, end, deadline, *, download=False):
        """What is said: the site's captions if it has them, otherwise local recognition."""
        if not 0 <= start < end <= self.stop:
            raise Unavailable(f"请指定 0 到 {self.stop:g} 秒内的区间。")
        if self.captions:
            if self.cues is None:
                from platforms import read_captions
                self.cues = read_captions(self.meta["platform"], self.captions)
            if self.cues:
                lines, room = [], speech.ROOM
                result = dict(source=self.captions["kind"], language=self.captions["language"], start=start)
                for t, text in speech.condense(cue for cue in self.cues if start <= cue[0] < end):
                    room -= speech.size(text)
                    if room < 0:
                        return dict(**result, end=t, lines=lines, next_start=t)
                    lines.append([t, text])
                return dict(**result, end=end, lines=lines)
        if not (self.voice_track or self.meta["has_audio"]):
            raise Unavailable("这条视频没有字幕，也没有可读取的音轨。")
        model = speech.engine(deadline - monotonic(), download=download)
        lines, reached, failure = speech.transcribe(model, self._voice, start, end, deadline)
        result = dict(source="recognized", start=start, end=reached, lines=speech.condense(lines))
        if failure:
            result["reason"] = f"后面的声音没有读到：{failure}"
        elif reached < end:
            result["next_start"] = reached
        elif not lines:
            result["reason"] = "没有识别到说话声，可能只有音乐或环境声。"
        return result
