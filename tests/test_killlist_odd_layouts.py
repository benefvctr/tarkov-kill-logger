from PIL import Image

from killlog.killlist import read_frame
from killlog.ocr import OcrWord


class FakeOcr:
    def __init__(self, words):
        self._w = words

    def words(self, img):
        return self._w

    def text(self, img):
        return ""


IMG = Image.new("RGB", (1920, 1080), (30, 30, 30))


def test_header_words_in_reverse_order_is_not_a_kill_list():
    words = [OcrWord("STATUS", 300, 200, 60, 12), OcrWord("FACTION", 500, 200, 60, 12),
             OcrWord("TIME", 900, 200, 40, 12), OcrWord("LOCATION", 1400, 200, 80, 12),
             OcrWord("USEC", 700, 280, 40, 12)]
    assert read_frame(IMG, FakeOcr(words)) is None


def test_header_squeezed_to_the_right_edge_does_not_raise():
    words = [OcrWord("LOCATION", 1700, 200, 60, 12), OcrWord("TIME", 1760, 200, 40, 12),
             OcrWord("PLAYER", 1800, 200, 40, 12), OcrWord("STATUS", 1900, 200, 15, 12)]
    r = read_frame(IMG, FakeOcr(words))
    assert r is None or r.scrollbar is False
