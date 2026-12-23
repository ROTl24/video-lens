"""What is said: captions, local recognition and the reads that feed them."""
from contextlib import ExitStack
from fractions import Fraction
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, main
from unittest.mock import patch

import av
import httpx
import numpy as np

from lens import Lens
from longform import spread
import platforms
from source import MEDIA, Ranges, Unavailable
import speech
from test_lens import MEDIA as ADDRESS, SHORT, transport


def movie(kind="mp4", picture="mpeg4", voice="aac"):
    """Eight seconds with a tone that rises each second, interleaved with noisy pictures."""
    contents = BytesIO()
    rng = np.random.default_rng(7)
    with av.open(contents, mode="w", format=kind) as mux:
        video = mux.add_stream(picture, rate=30)
        video.cctx.gop_size, video.cctx.bit_rate = 30, 4_000_000
        video.cctx.width, video.cctx.height, video.cctx.pix_fmt = 320, 180, "yuv420p"
        sound = mux.add_stream(voice, rate=16000, layout="mono")
        for i in range(240):
            frame = av.VideoFrame.from_ndarray(rng.integers(0, 255, (180, 320, 3), np.uint8), format="rgb24")
            frame.pts, frame.time_base = i, Fraction(1, 30)
            mux.mux(video.encode(frame))
            if i % 30 == 0:
                t = np.arange(16000) / 16000
                wave = (np.sin(2 * np.pi * (200 + 10 * i) * t) * 9000).astype(np.int16)
                part = av.AudioFrame.from_ndarray(wave[None], format="s16", layout="mono")
                part.sample_rate, part.pts, part.time_base = 16000, i // 30 * 16000, Fraction(1, 16000)
                mux.mux(sound.encode(part))
        mux.mux(video.encode())
        mux.mux(sound.encode())
    return contents.getvalue()


def several(blob, calls, *, status=206):
    """A server that answers several ranges in one multipart response, or refuses to."""
    def handle(request):
        if request.url.host != httpx.URL(ADDRESS).host:
            return transport(blob, []).handler(request)
        spans = [tuple(map(int, s.split("-"))) for s in request.headers["range"].removeprefix("bytes=").split(",")]
        calls.append(spans)
        if len(spans) == 1:
            (left, right), = spans
            return httpx.Response(206, headers={"content-range": f"bytes {left}-{right}/{len(blob)}"},
                                  stream=httpx.ByteStream(blob[left:right + 1]))
        if status != 206:
            return httpx.Response(status, stream=httpx.ByteStream(b"no"))
        body = b"".join(b"\r\n--XX\r\nContent-Type: video/mp4\r\nContent-Range: bytes %d-%d/%d\r\n\r\n"
                        % (a, b, len(blob)) + blob[a:b + 1] for a, b in spans) + b"\r\n--XX--\r\n"
        return httpx.Response(206, headers={"content-type": "multipart/byteranges; boundary=XX"},
                              stream=httpx.ByteStream(body))
    return httpx.MockTransport(handle)


def read(source, position, size):
    source.seek(position)
    data = b""
    while len(data) < size:
        data += source.read(size - len(data))  # A read may stop at the edge of a block.
    return data


class Heard:
    """Stands in for the model: one sentence per piece, naming its length."""
    def __call__(self, wave):
        return [(0.5, f"片段{len(wave) / speech.RATE:.0f}秒"), (1.5, "。")]


class TestReads(TestCase):
    blob = bytes(np.random.default_rng(3).integers(0, 255, 4 * 1024**2, np.uint8))
    packets = [(100_000 + i * 9000, 300) for i in range(250)]

    def test_many_small_packets_share_requests(self):
        calls = []
        with httpx.Client(transport=several(self.blob, calls)) as client:
            source = Ranges(client, ADDRESS, domains=MEDIA)
            before = source.used
            with source.only(self.packets):
                for position, size in self.packets:
                    self.assertEqual(read(source, position, size), self.blob[position:position + size])
                # The gap is not read. It must not look like data or like the end of the file.
                source.seek(105_000)
                self.assertEqual(source.read(4000), bytes(4000))
            self.assertEqual([len(c) for c in calls[1:]], [100, 100, 50])
            self.assertLess(source.used - before, 250 * 300 * 1.5)
            spent = source.used
            with source.only(self.packets):
                pass
            self.assertEqual(source.used, spent)
            # Outside the block the reader fetches real bytes again.
            source.seek(105_000)
            self.assertEqual(source.read(10), self.blob[105_000:105_010])

    def test_server_without_multiple_ranges_gets_ordinary_ones(self):
        for status in (200, 416, 501):
            calls = []
            with self.subTest(status=status), httpx.Client(
                    transport=several(self.blob, calls, status=status)) as client:
                source = Ranges(client, ADDRESS, domains=MEDIA)
                source.block_size = 4096
                with source.only(self.packets[:20]):
                    for position, size in self.packets[:20]:
                        self.assertEqual(read(source, position, size), self.blob[position:position + size])
                self.assertTrue(all(len(c) == 1 for c in calls[2:]))

    def test_budget_is_checked_before_the_request(self):
        calls = []
        with httpx.Client(transport=several(self.blob, calls)) as client:
            source = Ranges(client, ADDRESS, domains=MEDIA)
            source.limit = 20_000
            with self.assertRaisesRegex(Unavailable, "字节上限"), source.only(self.packets):
                pass
            self.assertEqual(len(calls), 1)

    def test_wrong_part_is_rejected(self):
        def handle(request):
            reply = several(self.blob, []).handler(request)
            if "," in request.headers["range"]:
                body = reply.stream.read() if hasattr(reply.stream, "read") else b"".join(reply.stream)
                return httpx.Response(206, headers=reply.headers, stream=httpx.ByteStream(
                    body.replace(b"bytes 100000-", b"bytes 100001-")))
            return reply
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            source = Ranges(client, ADDRESS, domains=MEDIA)
            with self.assertRaisesRegex(Unavailable, "范围"), source.only(self.packets):
                pass

    def local(self, blob):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "whole.mkv"
            path.write_bytes(blob)
            lens = Lens(str(path))
            self.addCleanup(lens.close)
            heard = lens._voice(1, 7)
            lens.close()
        self.assertGreater(float(np.abs(heard).max()), .1)
        return heard

    def test_interleaved_sound_matches_a_full_decode(self):
        blob, calls = movie(), []
        lens = Lens(SHORT, transport=several(blob, calls), auto=True, wide=True)
        self.addCleanup(lens.close)
        before = lens.source.used
        self.assertTrue(np.array_equal(lens._voice(1, 7), self.local(blob)))
        self.assertLess(lens.source.used - before, len(blob) // 5)
        self.assertTrue(any(len(c) > 1 for c in calls))

    def test_sound_without_an_index_needs_consent_to_read_it_all(self):
        blob = movie("webm", "libvpx", "libopus")
        lens = Lens(SHORT, transport=several(blob, []), auto=True, wide=True)
        self.addCleanup(lens.close)
        before = lens.source.used
        with self.assertRaisesRegex(Unavailable, "征得用户同意"):
            lens._voice(1, 7)
        self.assertLess(lens.source.used - before, len(blob) // 5)
        full = Lens(SHORT, transport=several(blob, []), auto=True, wide=True, allow_full=True)
        self.addCleanup(full.close)
        self.assertTrue(np.array_equal(full._voice(1, 7), self.local(blob)))


class TestWords(TestCase):
    def test_cues_drop_tags_repeats_and_blank_lines(self):
        text = ("WEBVTT\r\n\r\n00:00:01.500 --> 00:00:03.000 align:start\r\nHello &amp; <c>welcome</c>\r\n\r\n"
                "00:00:03.000 --> 00:00:05.000\r\nHello &amp; welcome\r\nto the talk\r\n\r\n"
                "01:00:05,250 --> 01:00:06,000\r\n\xa0\r\n\r\n01:00:07,250 --> 01:00:08,000\r\n再见\r\n")
        self.assertEqual(speech.cues(text), [(1.5, "Hello & welcome"), (3, "to the talk"), (3607.25, "再见")])

    def test_short_lines_join_without_moving_the_start(self):
        lines = [(1.27, "one"), (3, "two"), (12, "三"), (13, "四")]
        self.assertEqual(speech.condense(lines), [[1.2, "one two"], [12, "三四"]])

    def test_cuts_fall_in_silence_and_cover_everything(self):
        wave = np.ones(40 * speech.RATE, np.float32)
        for second in (9, 20, 31):
            wave[second * speech.RATE:(second + 1) * speech.RATE] = 0
        cuts = list(speech._cuts(wave))
        self.assertEqual((cuts[0][0], cuts[-1][1]), (0, len(wave)))
        self.assertTrue(all(a[1] == b[0] for a, b in zip(cuts, cuts[1:])))
        self.assertTrue(all(9 <= stop / speech.RATE % 11 <= 10 for _, stop in cuts[:-1]))

    def test_long_recording_continues_without_a_gap(self):
        asked = []

        def voice(start, end):
            asked.append((start, end))
            return np.random.default_rng(1).normal(0, .1, round((end - start) * speech.RATE)).astype(np.float32)
        lines, reached, _ = speech.transcribe(Heard(), voice, 0, 300, monotonic() - 1)
        self.assertEqual(asked, [(0, 120)])  # Always one stretch, even when out of time.
        self.assertTrue(100 < reached < 120)
        more, end, _ = speech.transcribe(Heard(), voice, reached, 300, monotonic() + 60)
        self.assertEqual(end, 300)
        self.assertEqual(asked[1][0], reached)
        times = [t for t, _ in lines + more]
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(b - a <= 14.1 for a, b in zip(times, times[1:])))

    def test_a_later_failure_keeps_what_was_heard(self):
        def voice(start, end):
            if start:
                raise httpx.ReadTimeout("slow")
            return np.random.default_rng(1).normal(0, .1, round((end - start) * speech.RATE)).astype(np.float32)
        lines, reached, failure = speech.transcribe(Heard(), voice, 0, 300, monotonic() + 60)
        self.assertTrue(lines and 100 < reached < 120)
        self.assertIn("连接失败", failure)
        with self.assertRaises(httpx.ReadTimeout):
            speech.transcribe(Heard(), voice, 1, 300, monotonic() + 60)

    def test_model_is_never_downloaded_without_consent(self):
        speech._loading.cache_clear()
        with TemporaryDirectory() as folder, patch.object(speech, "FOLDER", Path(folder)), \
                patch.object(speech.httpx, "stream", side_effect=AssertionError("network")) as stream:
            with self.assertRaisesRegex(Unavailable, "征得用户同意"):
                speech.engine(1)
            stream.assert_not_called()
            stream.side_effect = httpx.ConnectError("down")
            for _ in range(2):  # A failure is reported each time, not remembered.
                with self.assertRaisesRegex(Unavailable, "下载失败"):
                    speech.engine(1, download=True)
            self.assertEqual(stream.call_count, 2)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_altered_model_is_not_kept(self):
        real = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"other")))
        speech._loading.cache_clear()
        with TemporaryDirectory() as folder, patch.object(speech, "FOLDER", Path(folder)), \
                patch.object(speech.httpx, "stream", lambda method, url, **_: real.stream(method, url)):
            with self.assertRaisesRegex(Unavailable, "校验失败"):
                speech.engine(1, download=True)
            self.assertEqual(list(Path(folder).iterdir()), [])
        real.close()


class TestCaptions(TestCase):
    def test_spoken_language_then_chinese_then_english(self):
        def tracks(*names):
            return {n: [dict(ext="json3", url="x"), dict(ext="vtt", url=n)] for n in names}
        choose = platforms._captions
        self.assertEqual(choose(dict(language="en-US", subtitles=tracks("zh-CN", "en", "fr")))["url"], "en")
        self.assertEqual(choose(dict(subtitles=tracks("fr", "en", "zh-Hans")))["url"], "zh-Hans")
        self.assertEqual(choose(dict(subtitles=tracks("fr", "en")))["url"], "en")
        # A machine translation is not what was said. Only the original transcript counts.
        machine = dict(subtitles={}, automatic_captions=tracks("zh-Hans", "ja-orig"))
        self.assertEqual((choose(machine)["url"], choose(machine)["kind"]), ("ja-orig", "auto_captions"))
        self.assertIsNone(choose(dict(subtitles=dict(danmaku=[dict(ext="xml", url="x")]),
                                      automatic_captions=tracks("zh-Hans"))))

    def test_segmented_captions_stay_on_the_site(self):
        base = "https://hls.ted.com/subtitles/"
        pages = {base + "en.m3u8": "#EXTM3U\n#EXTINF:3.5,\nen.vtt?segment=-2\n#EXT-X-DISCONTINUITY\n"
                                   "#EXTINF:30,\nen.vtt?segment=0\n#EXTINF:30,\nen.vtt?segment=1\n",
                 base + "en.vtt?segment=-2": "WEBVTT\n\n00:00.000 --> 00:00.001\n\xa0",
                 base + "en.vtt?segment=0": "WEBVTT\n\n00:02.100 --> 00:04.000\nGood morning.\n\n"
                                            "00:28.000 --> 00:31.000\nTwo\nlines",
                 base + "en.vtt?segment=1": "WEBVTT\n\n00:28.000 --> 00:31.000\nTwo\nlines\n\n00:32.000 --> 00:33.000\nEnd"}
        seen = []

        def handle(request):
            seen.append(str(request.url))
            return httpx.Response(200, text=pages[str(request.url)])
        real = httpx.Client
        with patch.object(platforms.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handle), **kw)):
            track = dict(kind="subtitles", language="en", url=base + "en.m3u8", data=None)
            self.assertEqual(platforms.read_captions("TedTalk", track),
                             [(2.1, "Good morning."), (28, "Two"), (28, "lines"), (32, "End")])
            seen.clear()
            self.assertEqual(platforms.read_captions("TedTalk", dict(track, url="https://example.com/a.vtt")), [])
            self.assertEqual(seen, [])


class TestServer(TestCase):
    def inspect(self, blob, **changes):
        import server

        def make(link, **kw):
            lens = Lens(link, transport=several(blob, []), **kw)
            vars(lens).update(changes)
            return lens
        with patch.object(server, "Lens", make):
            result, _ = server.video_inspect(SHORT, question="讲了什么", ocr=False)
            data = json.loads(result)
            self.addCleanup(server.active.clear)
            return server, data

    def test_long_captions_are_paged_without_losing_a_line(self):
        cues = [(i / 40, f"第{i}句话讲了一件事。") for i in range(300)]
        with patch.object(speech, "ROOM", 1200):
            server, data = self.inspect(movie(), captions=dict(kind="subtitles", language="zh"), cues=cues)
            heard = data["speech"]
            text = "".join(t for _, t in heard["lines"])
            while "next_start" in heard:
                heard = server.video_transcript(data["session"], heard["next_start"])
                text += "".join(t for _, t in heard["lines"])
        self.assertEqual(text, "".join(t for _, t in cues))
        server.video_close(data["session"])

    def test_speech_comes_with_the_pictures(self):
        with patch.object(speech, "engine", lambda wait, download: Heard()):
            server, data = self.inspect(movie())
        self.assertEqual(data["speech"], dict(source="recognized", start=0, end=data["end"],
                                              lines=[[0.5, "片段8秒。"]]))
        server.video_close(data["session"])

    def test_missing_model_keeps_the_pictures_and_says_so(self):
        speech._loading.cache_clear()
        with TemporaryDirectory() as folder, patch.object(speech, "FOLDER", Path(folder)):
            server, data = self.inspect(movie())
        self.assertTrue(data["times"])
        self.assertIsNone(data["speech"]["source"])
        self.assertIn("download_model=True", data["speech"]["reason"])
        server.video_close(data["session"])


class TestCoverage(TestCase):
    def test_long_videos_get_more_samples_and_short_ones_do_not(self):
        self.assertEqual([spread(t, 16, 20) for t in (30, 300, 600, 1153, 7200)], [16, 16, 30, 40, 40])


if __name__ == "__main__":
    main()
