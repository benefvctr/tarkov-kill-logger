"""Frames from a video file or a Twitch VOD, for --test and the recorder tools."""
from __future__ import annotations

import subprocess
import sys
from typing import Iterator

import imageio_ffmpeg
from PIL import Image

WIDTH, HEIGHT = 1920, 1080


def _hms(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def is_url(source: str) -> bool:
    return source.startswith(("http://", "https://")) or "twitch.tv/" in source


def _read_exact(stream, n: int) -> bytes:
    chunks, got = [], 0
    while got < n:
        b = stream.read(n - got)
        if not b:
            break
        chunks.append(b)
        got += len(b)
    return b"".join(chunks)


def iter_frames(source: str, fps: float, start_s: float = 0, duration_s: float | None = None,
                quality: str = "1080p60,1080p,best") -> Iterator[tuple[float, Image.Image]]:
    """Yield (seconds into the source, 1920x1080 RGB frame) at `fps`.

    A local file is decoded with ffmpeg directly. A Twitch URL is fetched with
    streamlink (only the requested window) and piped into ffmpeg.
    """
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    out = ["-vf", f"fps={fps},scale={WIDTH}:{HEIGHT}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    procs: list[subprocess.Popen] = []
    if is_url(source):
        sl = [sys.executable, "-m", "streamlink", "--loglevel", "error", "-O"]
        if start_s:
            sl += ["--hls-start-offset", _hms(start_s)]
        if duration_s:
            sl += ["--hls-duration", _hms(duration_s)]
        sl += [source, quality]
        fetch = subprocess.Popen(sl, stdout=subprocess.PIPE)
        procs.append(fetch)
        dec = subprocess.Popen([ffmpeg, "-loglevel", "error", "-i", "pipe:0"] + out,
                               stdin=fetch.stdout, stdout=subprocess.PIPE)
        fetch.stdout.close()     # ffmpeg owns the pipe now
    else:
        cmd = [ffmpeg, "-loglevel", "error"]
        if start_s:
            cmd += ["-ss", str(start_s)]
        cmd += ["-i", source]
        if duration_s:
            cmd += ["-t", str(duration_s)]
        dec = subprocess.Popen(cmd + out, stdout=subprocess.PIPE)
    procs.append(dec)
    size = WIDTH * HEIGHT * 3
    i = 0
    try:
        while True:
            buf = _read_exact(dec.stdout, size)
            if len(buf) < size:
                break
            yield start_s + i / fps, Image.frombytes("RGB", (WIDTH, HEIGHT), buf)
            i += 1
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
            p.wait()
