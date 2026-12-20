"""Append-only conversation tape so GUI sessions survive disconnects and restarts.

The Aider-Agent GUI historically kept conversation history in a RAM-only list,
so losing the HTTP connection (or restarting the server) wiped the session.
This module persists every turn to a JSON Lines tape and mirrors the in-flight
reply to a sibling ``.partial`` file, so a crash mid-stream still leaves a
recoverable partial reply. On reopen, any leftover partial is flushed into the
tape exactly once, marked ``"partial": true``.

Stdlib only: json, threading, pathlib, time.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

#: Default tape location, next to the other dotfiles in the workspace root.
DEFAULT_TAPE_PATH = Path(".local_sdk_session_tape.jsonl")

#: Default cap for how many turns are reloaded into context on resume.
DEFAULT_REPLAY_TURNS = 12


class SessionTape:
    """Persist and replay a chat session to a JSONL tape file.

    Completed turns are appended as one JSON object per line. While a reply
    streams, :meth:`append_delta` mirrors it to ``<tape>.partial``; if the
    process dies mid-stream, the next :meth:`SessionTape` instance recovers
    that text as a partial turn instead of losing it.
    """

    def __init__(self, path: Path = DEFAULT_TAPE_PATH, max_turns: int = 200) -> None:
        """Open (or create) the tape at *path*, trimming to the last *max_turns* turns."""
        self._path = Path(path)
        self._partial_path = self._path.with_suffix(self._path.suffix + ".partial")
        self._lock = threading.Lock()
        self._max_turns = max(1, int(max_turns))
        self._streaming = False
        self._trim_if_needed()
        self._flush_orphan_partial()

    def _flush_orphan_partial(self) -> None:
        """Fold a crash-orphaned partial reply into the tape exactly once."""
        with self._lock:
            if not self._partial_path.exists():
                return
            try:
                text = self._partial_path.read_text(encoding="utf-8")
            except OSError:
                text = ""
            if text:
                self._append_line(
                    {"role": "assistant", "text": text, "ts": time.time(), "partial": True}
                )
            try:
                self._partial_path.unlink()
            except OSError:
                pass

    def _read_lines(self) -> List[str]:
        if not self._path.exists():
            return []
        try:
            return self._path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

    def _append_line(self, obj: Dict[str, Any]) -> None:
        try:
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self._trim_if_needed()
        except OSError:
            pass  # non-fatal: persistence must never break the live session

    def _trim_if_needed(self) -> None:
        lines = self._read_lines()
        if len(lines) <= self._max_turns:
            return
        kept = lines[-self._max_turns :]
        try:
            self._path.write_text("\n".join(kept) + "\n", encoding="utf-8")
        except OSError:
            pass

    def append(self, role: str, text: str) -> None:
        """Append one completed message (role ``"user"`` or ``"assistant"``) to the tape."""
        if not text:
            return
        with self._lock:
            self._append_line({"role": role, "text": text, "ts": time.time()})

    def begin_turn(self, prompt: str) -> None:
        """Record the user prompt and open the in-flight partial mirror."""
        with self._lock:
            if prompt:
                self._append_line({"role": "user", "text": prompt, "ts": time.time()})
            self._streaming = True
            try:
                self._partial_path.write_text("", encoding="utf-8")
            except OSError:
                pass

    def append_delta(self, delta: str) -> None:
        """Mirror a streaming reply chunk to the partial file (crash-safe)."""
        if not self._streaming or not delta:
            return
        with self._lock:
            try:
                with self._partial_path.open("a", encoding="utf-8") as fh:
                    fh.write(delta)
            except OSError:
                pass

    def end_turn(self, final_text: Optional[str] = None) -> None:
        """Seal the in-flight reply, writing it to the tape as a completed turn."""
        with self._lock:
            self._streaming = False
            text = final_text if final_text is not None else self._read_partial()
            if text:
                self._append_line({"role": "assistant", "text": text, "ts": time.time()})
            try:
                self._partial_path.unlink()
            except OSError:
                pass

    def _read_partial(self) -> str:
        try:
            return self._partial_path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def recover(self) -> Dict[str, Any]:
        """Return the full session state: all turns plus any partial in-flight reply."""
        turns: List[Dict[str, Any]] = []
        for line in self._read_lines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue  # skip corrupt lines; never lose the rest of the tape
            if not isinstance(obj, dict):
                continue
            role = obj.get("role")
            if role in ("user", "assistant") and isinstance(obj.get("text"), str):
                turns.append(
                    {
                        "role": role,
                        "text": obj["text"],
                        "ts": obj.get("ts", 0.0),
                        "partial": bool(obj.get("partial")),
                    }
                )
        if self._streaming:
            live = self._read_partial()
            if live:
                turns.append(
                    {"role": "assistant", "text": live, "ts": time.time(), "partial": True}
                )
        last_user = next((t["text"] for t in reversed(turns) if t["role"] == "user"), "")
        partial = ""
        if turns and turns[-1]["role"] == "assistant" and turns[-1]["partial"]:
            partial = turns[-1]["text"]
        return {"turns": turns, "last_user_prompt": last_user, "partial_reply": partial}

    def replay_context(self, n_turns: int = DEFAULT_REPLAY_TURNS) -> str:
        """Format the last *n_turns* turns as a context block for prompt reconstruction."""
        turns = self.recover()["turns"][-n_turns:]
        lines = [f"{'User' if t['role'] == 'user' else 'Assistant'}: {t['text']}" for t in turns]
        return "\n".join(lines)

    def clear(self) -> None:
        """Delete the tape and any partial mirror, wiping all persisted history."""
        with self._lock:
            self._streaming = False
            for p in (self._path, self._partial_path):
                try:
                    p.unlink()
                except OSError:
                    pass

    def snapshot(self) -> Dict[str, Any]:
        """Return a small status dict describing the tape (used by ``/api/session``)."""
        rec = self.recover()
        turns = rec["turns"]
        return {
            "path": str(self._path),
            "turns": len(turns),
            "user_turns": sum(1 for t in turns if t["role"] == "user"),
            "last_prompt_preview": rec["last_user_prompt"][:120],
            "has_partial_reply": bool(rec["partial_reply"]),
        }
