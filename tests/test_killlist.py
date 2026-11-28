import difflib
import json

import pytest
from PIL import Image

from killlog import killlist
from killlog.killlist import KillListMerger, is_pmc, parse_elapsed, read_frame


def _expected(fixtures):
    return json.loads((fixtures / "killlist" / "expected.json").read_text())


def _hms(s: str) -> int:
    h, m, sec = (int(p) for p in s.split(":"))
    return h * 3600 + m * 60 + sec


CASES = ["factory_pmc.png", "customs_3.png", "factory_infected.png", "gz_6.png",
         "infected_top.png", "infected_scrolled.png"]


@pytest.mark.parametrize("name", CASES)
def test_reads_each_fixture_exactly(fixtures, ocr, name):
    exp = _expected(fixtures)[name]
    frame = read_frame(Image.open(fixtures / "killlist" / name), ocr)
    assert frame is not None
    got = [(r.num, r.location, r.elapsed, r.level, r.faction) for r in frame.rows]
    want = [(e["num"], e["location"], _hms(e["elapsed"]), e["level"], e["faction"])
            for e in exp["rows"]]
    assert got == want
    for r, e in zip(frame.rows, exp["rows"]):
        assert r.status.split()[0] == e["status"].split()[0]
        if e["faction"] in ("USEC", "BEAR", "PMC"):
            assert r.name == e["name"]          # the names that get looked up must be exact
        else:
            assert difflib.SequenceMatcher(None, r.name, e["name"]).ratio() >= 0.75, (r.name, e["name"])


@pytest.mark.parametrize("name", CASES)
def test_scrollbar_detected(fixtures, ocr, name):
    exp = _expected(fixtures)[name]
    frame = read_frame(Image.open(fixtures / "killlist" / name), ocr)
    assert frame.scrollbar is exp["scrollbar"]


def test_negative_frame_is_none(fixtures, ocr):
    assert read_frame(Image.open(fixtures / "killlist" / "negative_experience.png"), ocr) is None


def test_death_screen_is_not_a_kill_list(fixtures, ocr):
    assert read_frame(Image.open(fixtures / "death" / "leth1_kia.png"), ocr) is None


def test_merger_combines_scrolled_frames(fixtures, ocr):
    m = KillListMerger()
    for n in ("infected_top.png", "infected_scrolled.png"):
        m.add(read_frame(Image.open(fixtures / "killlist" / n), ocr))
    rows = m.rows()
    assert [r.num for r in rows] == list(range(1, 12))
    assert [r.elapsed for r in rows][-2:] == [_hms("00:04:34"), _hms("00:04:35")]


def test_cut_off_warning(fixtures, ocr):
    m = KillListMerger()
    m.add(read_frame(Image.open(fixtures / "killlist" / "infected_top.png"), ocr))
    assert m.maybe_cut_off() is True
    m2 = KillListMerger()
    m2.add(read_frame(Image.open(fixtures / "killlist" / "customs_3.png"), ocr))
    assert m2.maybe_cut_off() is False


def test_merger_votes_on_name_misreads():
    m = KillListMerger()
    row = killlist.KillRow(1, "Customs", 192, "ExtractCamper68", 15, "USEC", "Headshot (MP5, 11.7m)")
    bad = killlist.KillRow(1, "Customs", 192, "ExtractCamperб8", None, "USEC", "Headshot (MP5, 11.7m)")
    m.add(killlist.KillListFrame([row], False, False, ""))
    m.add(killlist.KillListFrame([bad], False, False, ""))
    m.add(killlist.KillListFrame([row], False, False, ""))
    (only,) = m.rows()
    assert only.name == "ExtractCamper68" and only.level == 15


@pytest.mark.parametrize("raw,secs", [("ØØ:Ø923", 563), ("øø•2338", 1418), ("ØØ:14:50", 890),
                                      ("00:02:44", 164), ("002135", 1295)])
def test_elapsed_parse(raw, secs):
    assert parse_elapsed(raw) == secs


def test_elapsed_parse_rejects_garbage():
    assert parse_elapsed("Factory") is None


@pytest.mark.parametrize("raw,norm", [("U5EC", "USEC"), ("8EAR", "BEAR"), ("SCAV", "SCAV"),
                                      ("PMC", "PMC"), ("INFECTED", "INFECTED")])
def test_faction_misreads(raw, norm):
    assert killlist.normalize_faction(raw) == norm


@pytest.mark.parametrize("raw,clean", [("Xenonø5", "Xenon05"), ("QUATTGØØN", "QUATTG00N"),
                                       ("Vector—X", "Vector-X"), ("Vector–X", "Vector-X"),
                                       ("Bad_GameDev", "Bad_GameDev"), ("???", "???")])
def test_clean_name_undoes_the_slashed_zero_font(raw, clean):
    assert killlist.clean_name(raw) == clean


def test_read_frame_cleans_player_names(fixtures, ocr):
    from dataclasses import replace

    class Slashed:
        """Real OCR, but reading the font's slashed zero as a Danish o (what Windows OCR does live)."""

        def words(self, img):
            return [replace(w, text=w.text.replace("68", "6ø")) for w in ocr.words(img)]

        def text(self, img):
            return ocr.text(img)

    frame = read_frame(Image.open(fixtures / "killlist" / "customs_3.png"), Slashed())
    assert frame.rows[0].name == "ExtractCamper60"


def test_is_pmc():
    mk = lambda f: killlist.KillRow(1, "Customs", 1, "x", None, f, "")
    assert is_pmc(mk("USEC")) and is_pmc(mk("BEAR")) and is_pmc(mk("PMC"))
    assert not is_pmc(mk("SCAV")) and not is_pmc(mk("INFECTED"))


def _hms(s):
    h, m, x = map(int, s.split(":"))
    return h * 3600 + m * 60 + x


def test_half_scrolled_rows_are_not_read(fixtures, ocr):
    """Mid-scroll, a row cut in half by the list edge must be skipped, not misread."""
    exp = json.loads((fixtures / "killlist" / "expected.json").read_text())
    truth = {_hms(r["elapsed"]) for n in ("infected_top.png", "infected_scrolled.png") for r in exp[n]["rows"]}
    top = Image.open(fixtures / "killlist" / "infected_top.png").convert("RGB")
    view_top, view_bot = 244, 845
    merger = KillListMerger()
    bogus = []
    for shift in range(0, 61, 6):           # the list content moved up by `shift` px inside its box
        im = top.copy()
        im.paste(top.crop((0, view_top + shift, 1920, view_bot)), (0, view_top))
        if shift:
            im.paste(top.crop((0, view_bot - 4, 1920, view_bot)).resize((1920, shift)), (0, view_bot - shift))
        f = read_frame(im, ocr)
        assert f is not None
        bogus += [(shift, r.elapsed, r.name) for r in f.rows if r.elapsed not in truth]
        merger.add(f)
    assert bogus == []
    assert len(merger.rows()) == len(exp["infected_top.png"]["rows"])
