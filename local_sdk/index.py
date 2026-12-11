"""Minimal stdlib-only vector index backed by the local embeddings server."""

import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from local_sdk.client import Client, cosine_similarity

#: Directory names skipped while walking a tree in :meth:`LocalIndex.index_directory`.
SKIP_DIRS = frozenset({".git", "__pycache__", ".venv", "node_modules", ".checkpoints"})


@dataclass
class IndexChunk:
    """One embedded slice of text stored in the index."""

    id: str = ""
    path: str = ""
    start_line: int = 0
    end_line: int = 0
    text: str = ""
    content_hash: str = ""
    vector: List[float] = field(default_factory=list)


@dataclass
class SearchHit:
    """A chunk paired with its cosine similarity score."""

    chunk: IndexChunk = field(default_factory=IndexChunk)
    score: float = 0.0


def _sha256(text: str) -> str:
    """Return the SHA-256 hex digest of *text* encoded as UTF-8."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _chunk_lines(lines: List[str], chunk_lines: int, overlap: int) -> List[Tuple[int, int, str]]:
    """Split *lines* into ``(start_line, end_line, text)`` tuples with overlap.

    Line numbers are 1-based and each output line is prefixed with its number so
    the embedding carries positional context.
    """
    if chunk_lines <= 0:
        raise ValueError("chunk_lines must be positive")
    stride = max(1, chunk_lines - max(0, overlap))
    chunks: List[Tuple[int, int, str]] = []
    for start in range(0, len(lines), stride):
        window = lines[start : start + chunk_lines]
        if not window:
            break
        text = "\n".join(f"{start + i + 1}: {line}" for i, line in enumerate(window))
        chunks.append((start + 1, start + len(window), text))
        if start + chunk_lines >= len(lines):
            break
    return chunks


class LocalIndex:
    """Embed-and-search index over text chunks using a local embeddings server."""

    def __init__(self, client: Optional[Client] = None, model: Optional[str] = None) -> None:
        """Create an empty index, optionally bound to *client* and embedding *model*."""
        self.client = client if client is not None else Client()
        self.model = model
        self.chunks: List[IndexChunk] = []

    # -- internals ----------------------------------------------------

    def _existing(self) -> Dict[Tuple[str, str], IndexChunk]:
        """Return a map of ``(id, content_hash)`` to chunk for the current index."""
        return {(chunk.id, chunk.content_hash): chunk for chunk in self.chunks}

    def _embed(self, texts: List[str]) -> List[List[float]]:
        """Embed *texts* through the client and return one vector per input."""
        result = self.client.embed(texts, model=self.model)
        return result.embeddings

    # -- ingestion ------------------------------------------------------

    def add_texts(self, items: List[Dict[str, Any]]) -> int:
        """Add dict items with ``id``/``text`` keys and return how many were embedded.

        Items whose ``(id, content_hash)`` pair already exists in the index are
        skipped; *content_hash* defaults to the SHA-256 of the item text.
        """
        if not items:
            return 0
        existing = self._existing()
        pending: List[Dict[str, Any]] = []
        for item in items:
            content_hash = item.get("content_hash") or _sha256(item["text"])
            if (item["id"], content_hash) not in existing:
                pending.append({**item, "content_hash": content_hash})
        if not pending:
            return 0
        vectors = self._embed([item["text"] for item in pending])
        for item, vector in zip(pending, vectors):
            self.chunks.append(
                IndexChunk(
                    id=item["id"],
                    path=item.get("path", ""),
                    start_line=int(item.get("start_line", 0)),
                    end_line=int(item.get("end_line", 0)),
                    text=item["text"],
                    content_hash=item["content_hash"],
                    vector=list(vector),
                )
            )
        return len(pending)

    def index_directory(
        self,
        root: Union[str, Path] = ".",
        extensions: Tuple[str, ...] = (".py", ".md"),
        chunk_lines: int = 80,
        overlap: int = 15,
    ) -> int:
        """Index matching files under *root* and return how many chunks were embedded.

        Chunks whose ``(id, content_hash)`` pair is unchanged are not re-embedded;
        stale chunks for edited or deleted files are removed.
        """
        root_path = Path(root)
        if not root_path.is_dir():
            raise NotADirectoryError(f"not a directory: {root_path}")

        fresh_chunks: List[IndexChunk] = []
        for file_path in sorted(root_path.rglob("*")):
            if not file_path.is_file() or file_path.suffix not in extensions:
                continue
            if any(part in SKIP_DIRS for part in file_path.parts):
                continue
            rel = str(file_path.relative_to(root_path))
            text = file_path.read_text(encoding="utf-8", errors="replace")
            for start, end, chunk_text in _chunk_lines(text.splitlines(), chunk_lines, overlap):
                fresh_chunks.append(
                    IndexChunk(
                        id=f"{rel}:{start}-{end}",
                        path=rel,
                        start_line=start,
                        end_line=end,
                        text=chunk_text,
                        content_hash=_sha256(chunk_text),
                    )
                )

        # A chunk survives only if the exact (id, hash) pair still exists on disk;
        # anything else belongs to a deleted or modified file and is dropped.
        fresh_keys = {(chunk.id, chunk.content_hash) for chunk in fresh_chunks}
        kept = [
            chunk for chunk in self.chunks if (chunk.id, chunk.content_hash) in fresh_keys
        ]
        existing = {(chunk.id, chunk.content_hash) for chunk in kept}
        pending = [
            chunk for chunk in fresh_chunks if (chunk.id, chunk.content_hash) not in existing
        ]
        if pending:
            vectors = self._embed([chunk.text for chunk in pending])
            for chunk, vector in zip(pending, vectors):
                chunk.vector = list(vector)

        self.chunks = kept + pending
        return len(pending)

    # -- querying --------------------------------------------------------

    def search(self, query: str, top_k: int = 5) -> List[SearchHit]:
        """Return the *top_k* chunks most similar to *query*, best score first."""
        if not self.chunks:
            return []
        (query_vector,) = self._embed([query])
        scored = [
            SearchHit(chunk=chunk, score=cosine_similarity(query_vector, chunk.vector))
            for chunk in self.chunks
        ]
        scored.sort(key=lambda hit: hit.score, reverse=True)
        return scored[: max(0, top_k)]

    # -- persistence -------------------------------------------------------

    def save(self, path: Union[str, Path]) -> None:
        """Write the index to *path* as JSON via an atomic temp-file replace."""
        target = Path(path)
        payload = {"chunks": [asdict(chunk) for chunk in self.chunks]}
        fd, tmp_name = tempfile.mkstemp(dir=str(target.parent or Path(".")), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            os.replace(tmp_name, target)
        except BaseException:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    @classmethod
    def load(
        cls,
        path: Union[str, Path],
        client: Optional[Client] = None,
        model: Optional[str] = None,
    ) -> "LocalIndex":
        """Rebuild an index previously written by :meth:`save`."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        instance = cls(client=client, model=model)
        instance.chunks = [IndexChunk(**entry) for entry in data.get("chunks", [])]
        return instance
