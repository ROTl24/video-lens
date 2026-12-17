"""Single-file index hints must not affect frame identity or expand access."""
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

import av
import httpx
from yt_dlp.networking import Response

from adaptive import overview_auto
from lens import Lens
from platforms import _Pages, extract
from source import Ranges
from test_lens import MEDIA, fixture, transport


PAGE = "https://framatube.org/w/example"
INDEX = "https://framatube.org/hls/index.m3u8"
URL = "https://framatube.org/hls/video.mp4"


def listing(size):
    video = dict(height=720, url=URL, filesize=size)
    index = dict(height=720, url=INDEX, protocol="m3u8_native")
    return dict(id="1", formats=[video, index])


def manifest(text):
    return Response(BytesIO(text.encode()), INDEX, {"Content-Type": "application/vnd.apple.mpegurl"})


class TestFragments(TestCase):
    def test_index_is_optional_and_scoped_to_one_track(self):
        info = listing(20000)
        with patch.object(_Pages, "page", return_value=info), patch.object(_Pages, "urlopen") as fetch:
            self.assertEqual(extract(PAGE)[1], URL)
            info["formats"][1]["url"] = "https://other.example/index.m3u8"
            self.assertNotIn("_fragment_index", extract(PAGE, prefetch=True)[0])
            fetch.assert_not_called()

        for start, path in [(1001, "video.mp4"), (1000, "other.mp4")]:
            text = f"#EXTM3U\n#EXT-X-BYTERANGE:19000@{start}\n{path}\n#EXT-X-ENDLIST"
            with patch.object(_Pages, "page", return_value=listing(20000)), \
                    patch.object(_Pages, "urlopen", return_value=manifest(text)) as fetch:
                self.assertNotIn("_fragment_index", extract(PAGE, prefetch=True)[0])
                fetch.assert_called_once_with(INDEX)

    def test_prefetch_keeps_original_frames_and_times(self):
        # Remux the VFR fixture into separate fragments without a global seek table.
        out = BytesIO()
        options = dict(movflags="default_base_moof+empty_moov+skip_trailer", frag_duration="1200000")
        with av.open(BytesIO(fixture())) as src, av.open(out, "w", "mp4", options=options) as dst:
            stream = dst.add_stream_from_template(src.streams.video[0])
            for packet in src.demux(video=0):
                if packet.dts is not None:
                    packet.stream = stream
                    dst.mux(packet)
        movie = out.getvalue()
        offsets = []
        pos = 0
        while pos < len(movie):
            if movie[pos+4:pos+8] == b"moof":
                offsets.append(pos)
            pos += int.from_bytes(movie[pos:pos+4], "big")
        text = "#EXTM3U\n" + "".join(f"#EXT-X-BYTERANGE:{b-a}@{a}\nvideo.mp4\n"
                                    for a, b in zip(offsets, offsets[1:] + [len(movie)])) + "#EXT-X-ENDLIST"
        plain = Lens(MEDIA, transport=transport(movie, []), auto=True, wide=True, prefix=True)
        self.addCleanup(plain.close)
        calls = []
        media = transport(movie, calls)

        def serve(req):
            self.assertEqual(str(req.url), URL)
            return media.handle_request(httpx.Request(req.method, MEDIA, headers=req.headers))

        with patch.object(_Pages, "page", return_value=listing(len(movie))), \
                patch.object(_Pages, "urlopen", return_value=manifest(text)), \
                patch.object(Ranges, "prefetch", autospec=True, side_effect=Ranges.prefetch) as prefetch:
            lens = Lens(PAGE, transport=httpx.MockTransport(serve), auto=True, wide=True, prefix=True)
        self.addCleanup(lens.close)
        self.assertNotIn("_fragment_index", lens.meta)
        self.assertTrue(any(len(call.args[1]) >= len(offsets) for call in prefetch.call_args_list))
        self.assertEqual(overview_auto(lens, ocr=False), overview_auto(plain, ocr=False))
        self.assertLessEqual(lens.source.used, lens.source.limit)
        self.assertEqual(lens.source.used, sum(b - a + 1 for a, b in calls))
