"""Local speech-to-text with SenseVoice. Audio never leaves this computer."""
from concurrent.futures import ThreadPoolExecutor
from functools import cache
import hashlib
from html import unescape
import os
from pathlib import Path
import re
from time import monotonic

import httpx
import numpy as np

from source import Unavailable

RATE = 16000
HOP, WINDOW = 160, 400
# Clients cut a very long tool result in the middle. Return about this many tokens, then continue.
ROOM = 6000
# Many single-threaded runs beat one wide run: 41x against 29x real time on 20 cores.
WORKERS = max(1, min(8, (os.cpu_count() or 2) // 2))
FOLDER = Path.home() / ".cache" / "video-lens" / "sense-voice"
ORIGIN = "https://modelscope.cn/models/pengzhendong/sherpa-onnx-sense-voice-zh-en-ja-ko-yue/resolve/master/"
FILES = {
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
}


def install():
    """Fetch the pinned model once. A partial or altered file is never used."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, expected in FILES.items():
        target = FOLDER / name
        if target.is_file():
            continue
        digest, part = hashlib.sha256(), target.with_suffix(f".{os.getpid()}.part")
        try:
            with httpx.stream("GET", ORIGIN + name, follow_redirects=True, timeout=30) as reply, \
                    part.open("wb") as out:
                reply.raise_for_status()
                for chunk in reply.iter_bytes(1 << 20):
                    digest.update(chunk)
                    out.write(chunk)
            if digest.hexdigest() != expected:
                raise Unavailable("语音模型校验失败，已删除。请稍后重试。")
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
    return FOLDER


class SenseVoice:
    def __init__(self, folder):
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        options.intra_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(str(folder / "model.int8.onnx"), options,
                                                    providers=["CPUExecutionProvider"])
        meta = self.session.get_modelmeta().custom_metadata_map
        self.shift, self.scale = (np.array(meta[k].split(","), np.float32) for k in ("neg_mean", "inv_stddev"))
        self.stack, self.stride = int(meta["lfr_window_size"]), int(meta["lfr_window_shift"])
        self.language, self.digits = int(meta["lang_auto"]), int(meta["with_itn"])
        rows = (folder / "tokens.txt").read_text(encoding="utf8").splitlines()
        self.tokens = [row.rsplit(" ", 1)[0] for row in rows]

    def features(self, wave):
        """Kaldi-style 80-bin log mel, then stacked frames, as the model was trained on."""
        count = 1 + (len(wave) - WINDOW) // HOP
        frames = np.lib.stride_tricks.sliding_window_view(wave * 32768, WINDOW)[::HOP][:count]
        frames = frames - frames.mean(axis=1, keepdims=True)
        frames = np.concatenate((frames[:, :1] * .03, frames[:, 1:] - .97 * frames[:, :-1]), axis=1)
        power = np.abs(np.fft.rfft(frames * np.hamming(WINDOW), 512)) ** 2
        mel = np.log(np.maximum(power[:, :256] @ _mel_bank(), np.finfo(np.float32).eps)).astype(np.float32)
        half = (self.stack - 1) // 2
        rows = -(-count // self.stride)
        index = np.arange(rows)[:, None] * self.stride + np.arange(self.stack) - half
        return (mel[index.clip(0, count - 1)].reshape(rows, -1) + self.shift) * self.scale

    def __call__(self, wave):
        """Return [(seconds, token)] from the best path; the first four outputs are tags."""
        feats = self.features(wave)
        names = [i.name for i in self.session.get_inputs()]
        logits, = self.session.run(None, dict(zip(names, (
            feats[None], np.int32([len(feats)]), np.int32([self.language]), np.int32([self.digits])))))
        best = logits[0].argmax(axis=-1)
        if self.tokens[best[0]] == "<|nospeech|>":
            return []
        best = best[4:]
        keep = np.flatnonzero((best != 0) & (best != np.r_[-1, best[:-1]]))
        return [(i * self.stride * HOP / RATE, self.tokens[best[i]]) for i in keep.tolist()]


@cache
def _mel_bank():
    mel = lambda f: 1127 * np.log1p(f / 700)
    edges = np.linspace(mel(20), mel(RATE / 2), 82)
    bins = mel(np.arange(256) * RATE / 512)[:, None]
    return np.maximum(0, np.minimum((bins - edges[:-2]) / np.diff(edges[:-1]), (edges[2:] - bins) / np.diff(edges[1:])))


def _cuts(wave, low=6, high=14):
    """Split at the quietest point between low and high seconds, not in mid-word."""
    step = RATE // 20
    level = np.sqrt((wave[:len(wave) // step * step].reshape(-1, step) ** 2).mean(axis=1))
    quiet = np.convolve(level, np.ones(6) / 6, "same")
    first = 0
    while len(wave) - first * step > high * RATE:
        window = quiet[first + low * 20:first + high * 20]
        last = first + low * 20 + int(window.argmin())
        yield first * step, last * step
        first = last
    if len(wave) - first * step >= RATE // 10:
        yield first * step, len(wave)


@cache
def _loading():
    return ThreadPoolExecutor(1).submit(lambda: SenseVoice(install()))


def engine(wait, *, download=False):
    """Load the model. Download it only when asked to, in the background if it takes long."""
    if not (download or _loading.cache_info().currsize or all((FOLDER / name).is_file() for name in FILES)):
        raise Unavailable("这条视频没有字幕，本机也没有语音模型，所以还不知道里面说了什么。先征得用户同意，再调用 "
                          "video_transcript(download_model=True)，或在项目目录运行 python speech.py："
                          "从 ModelScope 下载 239 MB，仅需一次，识别在本机完成。")
    job = _loading()
    try:
        error = job.exception(timeout=max(10, wait))  # Loading alone takes about a second.
    except TimeoutError:
        raise Unavailable("正在后台下载语音模型（239 MB，仅需一次）。稍后再次调用 video_transcript。") from None
    if error:
        _loading.cache_clear()  # Let the next call try again.
        raise error if isinstance(error, Unavailable) else Unavailable(
            f"语音模型下载失败，请检查网络后重试：{type(error).__name__}")
    return job.result()


def size(text):
    """Roughly how many tokens a line costs. A CJK character is one, four Latin letters are one."""
    return sum(1 if ord(char) > 0x2E80 else .25 for char in text)


def transcribe(model, voice, start, end, deadline):
    """Return [(seconds, sentence)], how far it got before the deadline or a full result,
    and what stopped the reading, if anything did after the first stretch.

    voice(a, b) supplies mono samples. At least one stretch is always done, so
    a caller that continues from the returned position will finish."""
    lines, first = [], start
    with ThreadPoolExecutor(WORKERS) as pool:
        while start < end:
            stop = min(start + 120, end)
            try:
                wave = voice(start, stop)
            except (Unavailable, httpx.HTTPError) as error:
                if start == first:
                    raise
                return lines, start, error if isinstance(error, Unavailable) else "视频源连接失败，请稍后重试。"
            cuts = list(_cuts(wave))
            if stop < end:
                cuts.pop()  # Its sentence probably continues in the next stretch.
            for (a, _), words in zip(cuts, pool.map(lambda cut: model(wave[slice(*cut)]), cuts)):
                for sentence in re.finditer(r"[^。！？.!?]+[。！？.!?]*", "".join(w for _, w in words)):
                    text = sentence[0].replace("▁", " ").strip()
                    if text:
                        # Map the sentence back to the time of its first token.
                        seen = 0
                        for t, word in words:
                            seen += len(word)
                            if seen > sentence.start():
                                break
                        lines.append((start + a / RATE + t, text))
            start = start + cuts[-1][1] / RATE if stop < end else end
            if monotonic() >= deadline or sum(size(text) for _, text in lines) > ROOM:
                break
    return lines, start, None


def cues(text):
    """Read WebVTT or SRT. Rolling captions repeat the previous line, so drop repeats."""
    lines = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n")):
        stamp = re.search(r"(?:(\d+):)?(\d+):(\d+)[.,](\d+)\s*-->.*", block)
        if not stamp:
            continue
        hours, minutes, secs, fraction = stamp.groups()
        time = int(hours or 0) * 3600 + int(minutes) * 60 + int(secs) + float("0." + fraction)
        for line in block[stamp.end():].split("\n"):
            line = unescape(re.sub(r"<[^>]*>", "", line)).strip()
            if line and (not lines or line != lines[-1][1]):
                lines.append((time, line))
    return lines


def condense(lines):
    """Join short lines into passages of about ten seconds: fewer timestamps to read."""
    passages = []
    for time, text in lines:
        if passages and time < passages[-1][0] + 10 and len(passages[-1][1]) < 160:
            wide = ord(passages[-1][1][-1]) > 0x2E80 or ord(text[0]) > 0x2E80
            passages[-1][1] += text if wide else " " + text
        else:
            passages.append([int(time * 10) / 10, text])  # Never later than the first word.
    return passages


if __name__ == "__main__":
    print("正在检查语音模型（首次下载约 239 MB）……", flush=True)
    print(f"语音模型已就绪：{install()}")
