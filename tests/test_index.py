"""Offline unit tests for LocalIndex using a fake client (no server needed)."""

import hashlib

import pytest

from local_sdk import IndexChunk, LocalIndex, SearchHit
from local_sdk.client import EmbeddingResult


class FakeClient:
    """Deterministic stand-in for Client.embed built on text hashing."""

    def __init__(self):
        self.calls = []

    def embed(self, input, model=None, **extra):
        texts = [input] if isinstance(input, str) else list(input)
        self.calls.append({"texts": texts, "model": model})
        return EmbeddingResult(embeddings=[self._vector(text) for text in texts], model="fake")

    @staticmethod
    def _vector(text):
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return [byte / 255.0 for byte in digest[:8]]


@pytest.fixture
def client():
    return FakeClient()


@pytest.fixture
def index(client):
    return LocalIndex(client=client, model="fake-model")


# -- chunking -----------------------------------------------------------


def test_chunk_lines_splits_with_overlap_and_line_numbers():
    from local_sdk.index import _chunk_lines

    lines = [f"line {i}" for i in range(10)]
    chunks = _chunk_lines(lines, chunk_lines=4, overlap=2)
    assert [(start, end) for start, end, _ in chunks] == [(1, 4), (3, 6), (5, 8), (7, 10)]
    assert chunks[0][2].startswith("1: line 0")
    assert "4: line 3" in chunks[0][2]


def test_chunk_lines_single_window_for_short_input():
    from local_sdk.index import _chunk_lines

    chunks = _chunk_lines(["a", "b"], chunk_lines=80, overlap=15)
    assert len(chunks) == 1
    assert chunks[0][:2] == (1, 2)


def test_index_directory_chunks_files(index, tmp_path):
    source = "\n".join(f"def f{i}(): pass" for i in range(50))
    (tmp_path / "a.py").write_text(source, encoding="utf-8")
    (tmp_path / "notes.md").write_text("# title\n\nbody text", encoding="utf-8")
    (tmp_path / "skip.txt").write_text("ignored", encoding="utf-8")

    added = index.index_directory(tmp_path, chunk_lines=30, overlap=5)

    assert added == 2 + 1  # two chunks from a.py, one from notes.md
    paths = {chunk.path for chunk in index.chunks}
    assert paths == {"a.py", "notes.md"}
    assert all(chunk.vector for chunk in index.chunks)
    assert all(chunk.id.startswith(("a.py:", "notes.md:")) for chunk in index.chunks)


def test_index_directory_skips_known_directories(index, tmp_path):
    for directory in (".git", "__pycache__", ".venv", "node_modules", ".checkpoints"):
        nested = tmp_path / directory
        nested.mkdir()
        (nested / "junk.py").write_text("x = 1", encoding="utf-8")
    (tmp_path / "real.py").write_text("y = 2", encoding="utf-8")

    added = index.index_directory(tmp_path)

    assert added == 1
    assert [chunk.path for chunk in index.chunks] == ["real.py"]


def test_index_directory_rejects_missing_root(index, tmp_path):
    with pytest.raises(NotADirectoryError):
        index.index_directory(tmp_path / "nope")


# -- incremental behaviour ----------------------------------------------


def test_add_texts_skips_unchanged_hash(index):
    items = [{"id": "doc1", "text": "hello world"}]
    assert index.add_texts(items) == 1
    calls_before = len(index.client.calls)
    # Same id and same text -> same implicit hash -> skipped.
    assert index.add_texts(items) == 0
    assert len(index.client.calls) == calls_before


def test_add_texts_reembeds_on_content_change(index):
    index.add_texts([{"id": "doc1", "text": "version one"}])
    added = index.add_texts([{"id": "doc1", "text": "version two"}])
    assert added == 1
    assert len(index.chunks) == 2
    assert {chunk.text for chunk in index.chunks} == {"version one", "version two"}


def test_index_directory_reindexes_modified_file(index, tmp_path):
    target = tmp_path / "doc.py"
    target.write_text("alpha = 1\nbeta = 2\ngamma = 3", encoding="utf-8")
    assert index.index_directory(tmp_path) == 1
    original_hash = index.chunks[0].content_hash

    target.write_text("alpha = 999\nbeta = 2\ngamma = 3", encoding="utf-8")
    added = index.index_directory(tmp_path)

    assert added == 1
    assert len(index.chunks) == 1
    assert "999" in index.chunks[0].text
    assert index.chunks[0].content_hash != original_hash


def test_index_directory_removes_chunks_of_deleted_file(index, tmp_path):
    (tmp_path / "keep.py").write_text("a = 1", encoding="utf-8")
    doomed = tmp_path / "gone.py"
    doomed.write_text("b = 2", encoding="utf-8")
    assert index.index_directory(tmp_path) == 2

    doomed.unlink()
    added = index.index_directory(tmp_path)

    assert added == 0
    assert [chunk.path for chunk in index.chunks] == ["keep.py"]


def test_index_directory_noop_when_nothing_changed(index, tmp_path):
    (tmp_path / "doc.md").write_text("unchanged content", encoding="utf-8")
    assert index.index_directory(tmp_path) == 1
    calls_before = len(index.client.calls)
    assert index.index_directory(tmp_path) == 0
    assert len(index.client.calls) == calls_before


# -- search ---------------------------------------------------------------


def test_search_ranks_by_cosine_similarity_and_respects_top_k():
    class DirectionalClient:
        def embed(self, input, model=None, **extra):
            texts = [input] if isinstance(input, str) else list(input)
            vectors = []
            for text in texts:
                if text == "query":
                    vectors.append([1.0, 0.0])
                elif "cats" in text:
                    vectors.append([0.9, 0.1])
                elif "dogs" in text:
                    vectors.append([0.5, 0.5])
                else:
                    vectors.append([0.0, 1.0])
            return EmbeddingResult(embeddings=vectors)

    index = LocalIndex(client=DirectionalClient())
    index.add_texts(
        [
            {"id": "a", "text": "cats"},
            {"id": "b", "text": "dogs"},
            {"id": "c", "text": "birds"},
        ]
    )

    hits = index.search("query", top_k=2)
    assert len(hits) == 2
    assert [hit.chunk.id for hit in hits] == ["a", "b"]
    assert hits[0].score > hits[1].score
    assert all(isinstance(hit, SearchHit) for hit in hits)


def test_search_returns_empty_for_empty_index(client):
    index = LocalIndex(client=client)
    assert index.search("anything") == []


# -- persistence ------------------------------------------------------------


def test_save_load_round_trip(index, tmp_path):
    index.add_texts(
        [
            {"id": "x", "path": "x.py", "start_line": 1, "end_line": 3, "text": "one"},
            {"id": "y", "path": "y.md", "start_line": 1, "end_line": 2, "text": "two"},
        ]
    )
    target = tmp_path / "index.json"
    index.save(target)

    loaded = LocalIndex.load(target, client=index.client, model="fake-model")

    assert len(loaded.chunks) == 2
    assert isinstance(loaded.chunks[0], IndexChunk)
    assert [chunk.id for chunk in loaded.chunks] == ["x", "y"]
    assert loaded.chunks[0].vector == index.chunks[0].vector
    assert loaded.chunks[0].content_hash == index.chunks[0].content_hash
    assert loaded.model == "fake-model"
    # The loaded index dedupes against the restored hashes.
    assert loaded.add_texts([{"id": "x", "text": "one"}]) == 0


def test_save_leaves_no_temp_files(index, tmp_path):
    target = tmp_path / "index.json"
    index.save(target)
    assert [p.name for p in tmp_path.iterdir()] == ["index.json"]


# -- CLI: index and search -----------------------------------------------


def _patch_embed(monkeypatch, owner):
    """Route every Client.embed call on *owner* through the deterministic FakeClient."""
    fake = FakeClient()
    monkeypatch.setattr(
        owner,
        "embed",
        lambda self, input, model=None, **kw: fake.embed(input, model=model),
    )
    return fake


def test_cli_index_creates_and_updates_index(monkeypatch, capsys, tmp_path):
    from local_sdk import __main__ as cli

    _patch_embed(monkeypatch, cli.Client)
    (tmp_path / "doc.py").write_text("alpha = 1\nbeta = 2\ngamma = 3", encoding="utf-8")
    out_file = tmp_path / ".local_sdk_index.json"

    code = cli.main(["index", str(tmp_path), "--output", str(out_file)])

    assert code == 0
    out = capsys.readouterr().out
    assert "indexed 1 new chunk(s)" in out
    assert "1 total" in out
    assert out_file.exists()

    # Second run is incremental: nothing changed, so zero new chunks.
    code = cli.main(["index", str(tmp_path), "--output", str(out_file)])
    assert code == 0
    out = capsys.readouterr().out
    assert "indexed 0 new chunk(s)" in out
    assert "1 total" in out


def test_cli_search_prints_ranked_results(monkeypatch, capsys, tmp_path):
    from local_sdk import __main__ as cli

    _patch_embed(monkeypatch, cli.Client)
    (tmp_path / "doc.py").write_text("alpha = 1\nbeta = 2\ngamma = 3", encoding="utf-8")
    out_file = tmp_path / ".local_sdk_index.json"
    assert cli.main(["index", str(tmp_path), "--output", str(out_file)]) == 0

    code = cli.main(["search", "alpha", "--index", str(out_file), "--top-k", "3"])

    assert code == 0
    out = capsys.readouterr().out
    assert "doc.py:1-3" in out
    assert "[" in out and "]" in out  # score bracket present


def test_cli_search_missing_index_exits_with_error(monkeypatch, capsys, tmp_path):
    from local_sdk import __main__ as cli

    _patch_embed(monkeypatch, cli.Client)
    missing = tmp_path / "nope.json"

    code = cli.main(["search", "anything", "--index", str(missing)])

    assert code == 1
    captured = capsys.readouterr()
    assert "index file not found" in captured.err


# -- workspace semantic_search tool ---------------------------------------


def test_semantic_search_tool_registered_when_index_exists(monkeypatch, tmp_path):
    from local_sdk import agent as agent_mod
    from local_sdk.agent import build_workspace_registry

    _patch_embed(monkeypatch, agent_mod.Client)
    (tmp_path / "doc.py").write_text("alpha = 1\nbeta = 2\ngamma = 3", encoding="utf-8")
    index_file = tmp_path / ".local_sdk_index.json"
    idx = LocalIndex(client=FakeClient())
    idx.index_directory(tmp_path)
    idx.save(index_file)

    reg = build_workspace_registry(tmp_path)

    out = reg.dispatch("semantic_search", {"query": "alpha", "top_k": 2})
    assert "doc.py:1-3" in out


def test_semantic_search_tool_absent_without_index(tmp_path):
    from local_sdk.agent import build_workspace_registry
    from local_sdk.tools import ToolError

    reg = build_workspace_registry(tmp_path)
    with pytest.raises(ToolError):
        reg.dispatch("semantic_search", {"query": "anything"})
