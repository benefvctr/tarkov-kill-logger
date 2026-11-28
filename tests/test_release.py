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


def test_every_fixture_file_is_in_git():
    import subprocess

    import pytest

    root = Path(__file__).resolve().parent.parent
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root:
        pytest.skip("not a git checkout of this repo (for example the unzipped release)")
    tracked = set(subprocess.run(["git", "ls-files", "tests/fixtures"], cwd=root, capture_output=True,
                                 text=True, check=True).stdout.splitlines())
    on_disk = {p.relative_to(root).as_posix() for p in (root / "tests" / "fixtures").rglob("*") if p.is_file()}
    assert on_disk - tracked == set()
