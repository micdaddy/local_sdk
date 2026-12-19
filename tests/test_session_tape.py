"""Tests for :class:`local_sdk.session_tape.SessionTape` crash-safe conversation memory."""

import json

from local_sdk.agent import _tape_history_pairs
from local_sdk.session_tape import SessionTape


def _lines(path) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_append_and_recover_roundtrip(tmp_path):
    tape = SessionTape(tmp_path / "tape.jsonl")
    tape.append("user", "hello")
    tape.append("assistant", "hi there")
    rec = tape.recover()
    assert [(t["role"], t["text"]) for t in rec["turns"]] == [
        ("user", "hello"),
        ("assistant", "hi there"),
    ]
    assert rec["last_user_prompt"] == "hello"
    assert rec["partial_reply"] == ""


def test_streaming_turn_mirrors_partial_and_seals(tmp_path):
    path = tmp_path / "tape.jsonl"
    tape = SessionTape(path)
    tape.begin_turn("do the thing")
    tape.append_delta("chunk1 ")
    tape.append_delta("chunk2")
    # Mid-stream: partial file exists with the in-flight text.
    partial = tmp_path / "tape.jsonl.partial"
    assert partial.exists()
    assert partial.read_text(encoding="utf-8") == "chunk1 chunk2"
    tape.end_turn("chunk1 chunk2")
    assert not partial.exists()
    turns = _lines(path)
    assert turns[0]["role"] == "user"
    assert turns[1] == {**turns[1], "role": "assistant", "text": "chunk1 chunk2"}
    assert "partial" not in turns[1]


def test_orphan_partial_is_flushed_exactly_once(tmp_path):
    path = tmp_path / "tape.jsonl"
    tape = SessionTape(path)
    tape.begin_turn("crash me")
    tape.append_delta("half a reply")
    # Simulate a crash: no end_turn, fresh instance recovers.
    tape2 = SessionTape(path)
    rec = tape2.recover()
    assert rec["turns"][-1] == {
        "role": "assistant",
        "text": "half a reply",
        "ts": rec["turns"][-1]["ts"],
        "partial": True,
    }
    assert rec["partial_reply"] == "half a reply"
    # The partial mirror is gone; a second open must not double-append.
    assert not (tmp_path / "tape.jsonl.partial").exists()
    tape3 = SessionTape(path)
    assert len(tape3.recover()["turns"]) == 2


def test_trim_keeps_only_max_turns(tmp_path):
    path = tmp_path / "tape.jsonl"
    tape = SessionTape(path, max_turns=5)
    for i in range(20):
        tape.append("user", f"msg {i}")
    turns = _lines(path)
    assert len(turns) == 5
    assert turns[-1]["text"] == "msg 19"


def test_replay_context_formats_and_caps(tmp_path):
    tape = SessionTape(tmp_path / "tape.jsonl")
    for i in range(10):
        tape.append("user", f"q{i}")
        tape.append("assistant", f"a{i}")
    ctx = tape.replay_context(n_turns=4)
    assert ctx.splitlines() == ["User: q8", "Assistant: a8", "User: q9", "Assistant: a9"]


def test_clear_wipes_tape_and_partial(tmp_path):
    path = tmp_path / "tape.jsonl"
    tape = SessionTape(path)
    tape.begin_turn("x")
    tape.append_delta("y")
    tape.clear()
    assert not path.exists()
    assert not (tmp_path / "tape.jsonl.partial").exists()
    assert tape.recover()["turns"] == []


def test_snapshot_reports_state(tmp_path):
    tape = SessionTape(tmp_path / "tape.jsonl")
    snap = tape.snapshot()
    assert snap["turns"] == 0
    assert snap["user_turns"] == 0
    assert snap["has_partial_reply"] is False
    tape.begin_turn("what are we building?")
    snap2 = tape.snapshot()
    assert snap2["turns"] == 1
    assert snap2["last_prompt_preview"] == "what are we building?"


def test_corrupt_lines_are_skipped_not_fatal(tmp_path):
    path = tmp_path / "tape.jsonl"
    path.write_text(
        '{"role": "user", "text": "good", "ts": 1.0}\nnot json\n'
        '{"role": "system", "text": "wrong role", "ts": 2.0}\n',
        encoding="utf-8",
    )
    tape = SessionTape(path)
    turns = tape.recover()["turns"]
    assert len(turns) == 1
    assert turns[0]["text"] == "good"


def test_tape_history_pairs_marks_cut_off_replies(tmp_path):
    tape = SessionTape(tmp_path / "tape.jsonl")
    tape.begin_turn("question one")
    tape.append_delta("answer one")
    # Crash before end_turn; next instance recovers it as partial.
    tape2 = SessionTape(tmp_path / "tape.jsonl")
    tape2.append("user", "question two")
    tape2.append("assistant", "answer two")
    tape2.begin_turn("question three")  # dangling prompt, no reply yet
    pairs = _tape_history_pairs(tape2)
    assert pairs == [
        ("question one", "answer one [...reply was cut off by a disconnect]"),
        ("question two", "answer two"),
        ("question three", ""),
    ]


def test_tape_history_pairs_caps_at_max(tmp_path):
    tape = SessionTape(tmp_path / "tape.jsonl")
    for i in range(10):
        tape.append("user", f"q{i}")
        tape.append("assistant", f"a{i}")
    pairs = _tape_history_pairs(tape, max_pairs=3)
    assert [p[0] for p in pairs] == ["q7", "q8", "q9"]
