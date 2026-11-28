import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("make_release", ROOT / "tools" / "make_release.py")
make_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_release)


def test_find_leaks_names_file_and_string():
    files = {"a.py": b"print('hi')", "b.txt": b"path C:\\Users\\someone\\x", "c.png": b"\x89PNG someone"}
    assert make_release.find_leaks(files, ["someone"]) == [("b.txt", "someone"), ("c.png", "someone")]
    assert make_release.find_leaks(files, []) == []


def test_find_leaks_is_case_insensitive():
    assert make_release.find_leaks({"x": b"SomeOne"}, ["someone"]) == [("x", "someone")]
