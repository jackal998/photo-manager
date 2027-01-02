"""The search model: how its files come, and that it computes what the ONNX files say.

A real server on this computer hands out the files. The models are tiny ones written here: the real ones are 1.2 GB.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import numpy as np
from PIL import Image
import pytest
from tokenizers import Tokenizer, models, pre_tokenizers

from infrastructure import model_files, search_model
from infrastructure.model_files import BROKEN, MISSING, NO_PLACE, NO_ROOM, OFFLINE, PICTURES, READY, SENTENCES, WORDS, ModelFile, ModelFiles
from infrastructure.onnx_numbers import _field, _number, numbers_in_file
from infrastructure.search_model import WIDTH, SearchModel


class _Server:
    """Hands out ``content``; what it was asked for is in ``asked``."""

    def __init__(self, content: dict[str, bytes]) -> None:
        self.content, self.asked = content, []
        self.ends_after: list[int] = []  # so many bytes, then the line is cut; one number for each request
        self.knows_ranges = True
        self.instead = b""  # a page that is sent in place of everything
        self.moved: dict[str, str] = {}
        self.holds: threading.Event | None = None  # waits for it after the first half
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - named by http.server
                name, asked_range = self.path[1:], self.headers.get("Range")
                outer.asked.append((name, asked_range))
                if name in outer.moved:
                    self.send_response(302)
                    self.send_header("Location", outer.moved[name])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                whole = outer.instead or outer.content.get(name)
                if whole is None:
                    self.send_error(404)
                    return
                start = int(asked_range[6:-1]) if asked_range and outer.knows_ranges and not outer.instead else 0
                body = whole[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if outer.ends_after:
                    self.wfile.write(body[: outer.ends_after.pop(0)])
                    self.close_connection = True
                    return
                half = len(body) // 2
                self.wfile.write(body[:half])
                self.wfile.flush()
                if outer.holds is not None:
                    outer.holds.wait(10)
                self.wfile.write(body[half:])

            def log_message(self, *_args: object) -> None:
                """Not into the output of the tests."""

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self._http.server_port}/"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def file(self, name: str, sha256: str | None = None) -> ModelFile:
        body = self.content[name]
        return ModelFile(name, self.address + name, len(body), sha256 or hashlib.sha256(body).hexdigest())

    def end(self) -> None:
        self._http.shutdown()
        self._http.server_close()


@pytest.fixture(name="server")
def _server(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Server]:
    monkeypatch.setattr(model_files, "_TRY_AGAIN_S", (0.01, 0.01))
    server = _Server({"one": bytes(range(256)) * 4000, "two": b"second" * 50_000})
    yield server
    server.end()


def _until(is_so: Callable[[], bool]) -> None:
    end = time.monotonic() + 10
    while not is_so():
        assert time.monotonic() < end, "it did not come to that"
        time.sleep(0.01)


def _ended(files: ModelFiles) -> dict[str, int | str]:
    files.start()
    _until(lambda: files.status()["state"] != "fetching")
    return files.status()


def test_the_files_come_whole_and_are_not_asked_for_again(server: _Server, tmp_path: Path) -> None:
    files = ModelFiles(tmp_path / "model", [server.file("one"), server.file("two")])
    assert files.status() == {"state": MISSING, "done": 0, "all": 1_324_000}

    assert _ended(files) == {"state": READY, "done": 1_324_000, "all": 1_324_000}
    assert {path.name: path.read_bytes() for path in files.folder.iterdir()} == server.content

    _ended(files)
    assert len(server.asked) == 2


def test_a_cut_line_goes_on_from_where_it_was(server: _Server, tmp_path: Path) -> None:
    server.ends_after = [700_000, 0, 200_000]
    files = ModelFiles(tmp_path, [server.file("one")])

    assert _ended(files)["state"] == READY
    assert (tmp_path / "one").read_bytes() == server.content["one"]
    starts = [int(asked[6:-1]) if asked else 0 for _, asked in server.asked]
    assert starts[0] == 0 and starts == sorted(starts) and starts[-1] >= 800_000


def test_a_server_that_only_gives_whole_files_is_understood(server: _Server, tmp_path: Path) -> None:
    (tmp_path / "one.part").write_bytes(server.content["one"][:5000])
    server.knows_ranges = False

    assert _ended(ModelFiles(tmp_path, [server.file("one")]))["state"] == READY
    assert (tmp_path / "one").read_bytes() == server.content["one"]


def test_what_was_fetched_before_a_stop_is_kept_for_the_next_start(server: _Server, tmp_path: Path) -> None:
    server.holds = threading.Event()
    files = ModelFiles(tmp_path, [server.file("one")])
    files.start()
    _until(lambda: files.status()["done"] >= 500_000)
    files.stop()
    server.holds.set()
    _until(lambda: files.status()["state"] != "fetching")
    assert files.status()["state"] == MISSING
    assert not files.has(server.file("one"))

    after_restart = ModelFiles(tmp_path, [server.file("one")])
    assert _ended(after_restart)["state"] == READY
    assert int(server.asked[-1][1][6:-1]) >= 500_000
    assert (tmp_path / "one").read_bytes() == server.content["one"]


def test_another_file_than_expected_is_never_used(server: _Server, tmp_path: Path) -> None:
    files = ModelFiles(tmp_path, [server.file("one", sha256="0" * 64)])

    assert _ended(files)["state"] == BROKEN
    assert list(tmp_path.iterdir()) == []


def test_without_the_file_or_the_network_it_says_so_and_can_be_tried_again(server: _Server, tmp_path: Path) -> None:
    files = ModelFiles(tmp_path, [server.file("one")])
    body = server.content.pop("one")
    assert _ended(files)["state"] == OFFLINE

    server.content["one"] = body
    assert _ended(files)["state"] == READY


def test_the_page_of_a_network_that_wants_a_login_first_spoils_nothing(server: _Server, tmp_path: Path) -> None:
    (tmp_path / "one.part").write_bytes(server.content["one"][:900_000])
    files = ModelFiles(tmp_path, [server.file("one")])
    server.instead = b"<html>Welcome! Please log in.</html>"
    assert _ended(files) == {"state": OFFLINE, "done": 900_000, "all": 1_024_000}

    server.instead = b""
    assert _ended(files)["state"] == READY
    assert server.asked[-1] == ("one", "bytes=900000-")


def test_the_file_may_lie_elsewhere_and_a_part_that_is_too_long_is_not_used(server: _Server, tmp_path: Path) -> None:
    file = server.file("one")
    server.moved["old"] = server.address + "one"
    (tmp_path / "one.part").write_bytes(bytes(file.size + 1))

    assert _ended(ModelFiles(tmp_path, [file._replace(source=server.address + "old")]))["state"] == READY
    assert (tmp_path / "one").read_bytes() == server.content["one"]


def test_a_stop_and_a_start_right_after_it_give_one_whole_file(server: _Server, tmp_path: Path) -> None:
    server.holds = threading.Event()
    files = ModelFiles(tmp_path, [server.file("one")])
    files.start()
    _until(lambda: files.status()["done"] > 0)
    for _ in range(3):
        files.stop()
        files.start()
    server.holds.set()
    _until(lambda: files.status()["state"] != "fetching")

    assert files.status()["state"] == READY
    assert (tmp_path / "one").read_bytes() == server.content["one"]


def test_a_proxy_that_cannot_be_used_and_a_folder_that_cannot_be_made_are_told(
    server: _Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "file").write_text("")
    assert _ended(ModelFiles(tmp_path / "file" / "model", [server.file("one")]))["state"] == NO_PLACE

    # Windows hands on a SOCKS proxy of its settings in this form, and httpx knows no such kind.
    monkeypatch.setenv("http_proxy", "socks4://127.0.0.1:9")
    monkeypatch.setenv("no_proxy", "")
    assert _ended(ModelFiles(tmp_path / "model", [server.file("one")]))["state"] == OFFLINE


def test_a_full_disk_is_not_filled_up(server: _Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_files, "_ROOM_LEFT", 1 << 60)

    assert _ended(ModelFiles(tmp_path, [server.file("one")]))["state"] == NO_ROOM
    assert server.asked == []


# Tiny ONNX files, written by hand as onnx.proto says, so that no further package is needed.

def _tensor(name: str, numbers: np.ndarray) -> bytes:
    kind = {"float32": 1, "int64": 7}[numbers.dtype.name]
    dims = b"".join(b"\x08" + _number(size) for size in numbers.shape)
    return _field(5, dims + b"\x10" + _number(kind) + _field(8, name.encode()) + _field(9, numbers.tobytes()))


def _node(kind: str, inputs: list[str], output: str) -> bytes:
    named = b"".join(_field(1, name.encode()) for name in inputs)
    return _field(1, named + _field(2, output.encode()) + _field(4, kind.encode()))


def _place(number: int, name: str, kind: int, rank: int) -> bytes:
    shape = b"".join(_field(1, _field(2, f"{name}{at}".encode())) for at in range(rank))
    return _field(number, _field(1, name.encode()) + _field(2, _field(1, b"\x08" + _number(kind) + _field(2, shape))))


def _onnx(graph: bytes) -> bytes:
    return b"\x08\x0a" + _field(7, graph + _field(2, b"tiny")) + _field(8, b"\x10" + _number(18))


_TABLE = np.random.default_rng(1).normal(size=(50, WIDTH)).astype(np.float32)
_MORE = np.random.default_rng(3).normal(size=WIDTH).astype(np.float32)  # large enough to be left in the file
_COLOURS = np.random.default_rng(2).normal(size=(3, WIDTH)).astype(np.float32)


@pytest.fixture(name="model")
def _model(tmp_path: Path) -> SearchModel:
    """A sentence is the mean of the rows of its words, and something added; a picture is its mean colour."""
    (tmp_path / SENTENCES.name).write_bytes(_onnx(
        _node("Gather", ["table", "input_ids"], "rows") + _node("ReduceMean", ["rows", "second"], "flat")
        + _node("Squeeze", ["flat", "second"], "mean") + _node("Add", ["mean", "more"], "pooler_output")
        + _tensor("second", np.array([1])) + _tensor("more", _MORE) + _tensor("table", _TABLE)
        + _place(11, "input_ids", 7, 2) + _place(12, "pooler_output", 1, 2)))
    (tmp_path / PICTURES.name).write_bytes(_onnx(
        _node("ReduceMean", ["pixel_values", "sides"], "small") + _node("Squeeze", ["small", "sides"], "colour")
        + _node("MatMul", ["colour", "weights"], "pooler_output")
        + _tensor("sides", np.array([2, 3])) + _tensor("weights", _COLOURS)
        + _place(11, "pixel_values", 1, 4) + _place(12, "pooler_output", 1, 2)))
    words = Tokenizer(models.WordLevel({"[pad]": 0, "[end]": 1, "[start]": 2, "red": 7, "beach": 9, "海": 11}, "[pad]"))
    words.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    words.save(str(tmp_path / WORDS.name))
    return SearchModel(ModelFiles(tmp_path))


def _unit(vector: np.ndarray) -> np.ndarray:
    return vector / np.linalg.norm(vector)


def test_a_sentence_is_computed_as_by_the_whole_model(model: SearchModel) -> None:
    english, other = np.load(Path(model_files.__file__).with_name("any_word.npy"))
    red_beach = _unit((_TABLE[7] + _TABLE[9] + _TABLE[1] + 61 * _TABLE[0]) / 64 + _MORE)
    np.testing.assert_allclose(model.sentence("Red BEACH"), red_beach - english, atol=1e-6)

    sea = _unit((_TABLE[11] + _TABLE[1] + 62 * _TABLE[0]) / 64 + _MORE)
    np.testing.assert_allclose(model.sentence("海"), sea - other, atol=1e-6)


def test_when_it_is_ready_a_first_sentence_was_computed(model: SearchModel, monkeypatch: pytest.MonkeyPatch) -> None:
    """Catches: the numbers come from the disk only with the first question, which then takes seconds."""
    computed = []
    begin = search_model._session

    class Counted:
        def __init__(self, *given) -> None:
            self._session = begin(*given)

        def run(self, *given):
            computed.append(given)
            return self._session.run(*given)

    monkeypatch.setattr(search_model, "_session", Counted)
    model.be_ready_for_sentences()
    assert len(computed) == 1


def test_what_marks_the_ends_of_a_sentence_is_no_word(model: SearchModel) -> None:
    np.testing.assert_array_equal(model.sentence("[start] red [end] beach [pad]"), model.sentence("red beach"))


def test_the_package_that_computes_reports_to_nobody(tmp_path: Path) -> None:
    """As it comes, it writes a number for this computer into the user's folder as soon as it is loaded."""
    home = {name: str(tmp_path) for name in ("HOME", "XDG_CACHE_HOME", "LOCALAPPDATA", "USERPROFILE")}
    env = {name: value for name, value in os.environ.items() if name != "ORT_DISABLE_TELEMETRY"} | home
    root = Path(model_files.__file__).parents[1]
    done = subprocess.run(
        [sys.executable, "-c", "from infrastructure.quiet_onnxruntime import onnxruntime as load; load().SessionOptions()"],
        cwd=root, env=env, check=False, timeout=60)

    assert done.returncode == 0
    assert list(tmp_path.rglob("*")) == []


def test_a_very_long_sentence_keeps_its_beginning(model: SearchModel) -> None:
    np.testing.assert_array_equal(model.sentence("red " * 500), model.sentence("red " * 63))


def test_pictures_of_any_kind_become_vectors(model: SearchModel) -> None:
    red, grey = Image.new("RGB", (900, 20), (255, 0, 0)), Image.new("L", (8, 8), 255)
    found = model.pictures([red, grey])

    np.testing.assert_allclose(found[0], _unit(np.array([1, -1, -1]) @ _COLOURS), atol=1e-5)
    np.testing.assert_allclose(found[1], _unit(np.array([1, 1, 1]) @ _COLOURS), atol=1e-5)

    model.let_go()
    np.testing.assert_array_equal(model.pictures([red])[0], found[0])


def test_the_numbers_of_the_model_stay_in_its_file(model: SearchModel, tmp_path: Path) -> None:
    del model
    whole = numbers_in_file(tmp_path / SENTENCES.name)

    assert (whole.folder, whole.rows) == (tmp_path.resolve(), "table")
    np.testing.assert_array_equal(whole.table, _TABLE)
    assert len(whole.small) < 2000 < _MORE.nbytes < _TABLE.nbytes


def test_the_file_of_the_model_may_be_a_link(model: SearchModel, tmp_path: Path) -> None:
    before = model.sentence("red beach")
    model.let_go_of_sentences()  # Windows neither moves nor deletes a file that is in use
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for file in (WORDS, SENTENCES):
        (tmp_path / file.name).rename(elsewhere / file.name)
        try:
            (tmp_path / file.name).symlink_to(elsewhere / file.name)
        except OSError:
            pytest.skip("this account of Windows may not make links")
    np.testing.assert_array_equal(SearchModel(ModelFiles(tmp_path)).sentence("red beach"), before)
