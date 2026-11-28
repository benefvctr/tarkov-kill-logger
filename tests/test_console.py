from killlog.console import disable_quick_edit, quick_edit_off


def test_quick_edit_is_turned_off_and_other_flags_kept():
    set_to = []
    assert quick_edit_off(lambda: 0x01F7, lambda m: set_to.append(m) or True) is True
    assert set_to == [(0x01F7 & ~0x0040) | 0x0080]


def test_no_console_is_fine():
    assert quick_edit_off(lambda: None, lambda m: (_ for _ in ()).throw(AssertionError())) is False


def test_real_call_never_raises():
    assert disable_quick_edit() in (True, False)


def test_logger_turns_quick_edit_off_first(monkeypatch, tmp_path):
    import killlog.console
    import killlog.ocr
    from killlog.app import run
    from killlog.config import Config

    called = []
    monkeypatch.setattr(killlog.console, "disable_quick_edit", lambda: called.append(1) or True)

    class NoOcr:
        def __init__(self):
            raise killlog.ocr.OcrUnavailable("stop here", "not_installed")

    monkeypatch.setattr(killlog.ocr, "WindowsOcr", NoOcr)
    assert run(Config(), tmp_path) == 1 and called == [1]
