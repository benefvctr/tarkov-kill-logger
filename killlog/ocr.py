"""Windows' built-in OCR (Windows.Media.Ocr) through PyWinRT.

Nothing to install beyond the pip packages: the OCR engine ships with Windows.
It needs an OCR language for the user's display language (English on English
Windows).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from PIL import Image


class OcrUnavailable(Exception):
    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason  # not_installed | no_language | path_too_long


@dataclass(frozen=True)
class OcrWord:
    text: str
    x: int
    y: int
    w: int
    h: int

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


class WindowsOcr:
    def __init__(self) -> None:
        try:
            from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.storage.streams import Buffer
        except ImportError as exc:  # pragma: no cover - depends on the machine
            if "too long" in str(exc):
                raise OcrUnavailable(
                    "Windows refused a file path over 260 characters; move the tool "
                    r"to a shorter folder, like C:\KillLogger", "path_too_long") from exc
            raise OcrUnavailable(f"OCR packages are not installed: {exc}", "not_installed") from exc
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:  # pragma: no cover
            raise OcrUnavailable("Windows has no OCR language installed for this user", "no_language")
        self._engine = engine
        self._bitmap_type = SoftwareBitmap
        self._buffer_type = Buffer
        self._bgra8 = BitmapPixelFormat.BGRA8

    def _bitmap(self, image: Image.Image):
        data = image.convert("RGBA").tobytes("raw", "BGRA")
        buf = self._buffer_type(len(data))
        buf.length = len(data)
        memoryview(buf)[:] = data
        return self._bitmap_type.create_copy_from_buffer(buf, self._bgra8, image.width, image.height)

    async def _recognize(self, image: Image.Image):
        return await self._engine.recognize_async(self._bitmap(image))

    def words(self, image: Image.Image) -> list[OcrWord]:
        """Every recognised word with its box, in image pixel coordinates."""
        result = asyncio.run(self._recognize(image))
        out: list[OcrWord] = []
        for line in result.lines:
            for word in line.words:
                r = word.bounding_rect
                out.append(OcrWord(word.text, int(r.x), int(r.y), int(r.width), int(r.height)))
        return out

    def text(self, image: Image.Image) -> str:
        result = asyncio.run(self._recognize(image))
        return "\n".join(line.text for line in result.lines)
