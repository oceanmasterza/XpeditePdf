"""Activity events cross checked native write, process and UI boundaries."""

import json
from threading import Event

import pytest
from pypdf import PdfReader

from apps.bridge import Receiver
from core import split, storage
from core.export import execute


class Feed:
    def __init__(self, messages):
        self.messages = iter(messages)

    def recv_bytes(self, limit):
        msg = next(self.messages, None)
        if msg is None:
            raise EOFError
        return json.dumps({"pdf_activity": msg}).encode("ascii")


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "write",
        [],
        [1, 2, 3],
        ["check", True, 1],
        ["check", 0, True],
        ["check", 1, 0],
        ["check", 3, 2],
        ["check", -1, 2],
        ["check", 0, 2**31],
        ["write", None, 0],
        ["write", -10, 0],
        ["write", 2**63, 0],
        ["write", 1, 2],
        ["write", False, 0],
        ["unknown", 1, 2],
    ],
)
def test_progress_header_preserves_large_byte_counts_and_rejects_bad_counters(bad):
    expected = [("write", 11_325_223_166, 0), ("check", 0, 100000), ("check", 100000, 100000)]
    observed = []
    receiver = Receiver(Feed([*expected, bad, expected[0]]))
    receiver.lost.connect(lambda: observed.append("disconnected"))
    receiver.pdf_activity.connect(observed.append)
    receiver.run()
    assert observed == [*expected, "disconnected"]


def test_fast_write_reports_the_final_total_only_once(monkeypatch):
    monkeypatch.setattr(split, "monotonic", lambda: 0)
    observed = []
    counter = split._Activity(lambda *a: observed.append(a), 1)
    for n in (631, 8847360, 320):
        counter.written(n)
    counter.finish_writing()
    counter.finish_writing()
    assert observed == [("write", 631, 0), ("write", 8848311, 0)]


def test_progress_rate_and_unconditional_boundaries(monkeypatch):
    times = iter([0.0, 0.011, 0.085, 0.101, 0.102, 0.13, 0.15, 0.21, 0.211])
    monkeypatch.setattr(split, "monotonic", lambda: next(times))
    observed = []
    counter = split._Activity(lambda *a: observed.append(a), 4)
    for _ in range(4):
        counter.written(1_000_000_000)
    for i in range(5):
        counter.checking(i)
    assert observed == [
        ("write", 1_000_000_000, 0),
        ("write", 4_000_000_000, 0),
        ("check", 0, 4),
        ("check", 3, 4),
        ("check", 4, 4),
    ]


@pytest.mark.parametrize("stage", ["write", "check", "finish", "report_error", "complete"])
def test_progress_cancellation_rolls_back_or_publishes_once(session, tmp_path, stage):
    if not storage._protected_staging(tmp_path):
        pytest.skip("Protected range staging required")
    output = tmp_path / "selection.pdf"
    cancel = Event()
    original = session.path.read_bytes()
    session.edit("rotate", 1, cancel, lambda *_: None, angle=90)
    before = session.state()
    (journal,) = tmp_path.rglob("*.dpapi")
    protected = journal.read_bytes()
    seen = []

    def report(phase, amount, pages):
        assert not output.exists()
        seen.append((phase, amount, pages))
        if stage == "report_error":
            raise RuntimeError("Lost status connection")
        if phase == stage or (stage == "finish" and phase == "check" and amount == pages):
            cancel.set()

    def run():
        return execute(
            "export",
            session,
            cancel,
            lambda *_: None,
            path=output,
            first=1,
            last=3,
            fmt="pdf",
            pdf_activity=report,
        )

    if stage == "complete":
        assert run()["pages"] == 2
        assert seen[0][0] == "write" and 0 < seen[0][1] <= output.stat().st_size
        assert seen[-2:] == [("check", 0, 2), ("check", 2, 2)]
        with PdfReader(output, strict=True) as probe:
            assert [p.rotation for p in probe.pages] == [90, 0]
    else:
        with pytest.raises(RuntimeError if stage == "report_error" else InterruptedError) as error:
            run()
        if stage == "report_error":
            assert "Lost status connection" in str(error.value)
        else:
            assert cancel.is_set()
        assert seen and not output.exists()
    assert not list(tmp_path.glob(".pdf-work-*"))
    assert before == session.state() and session.path.read_bytes() == original
    assert journal.read_bytes() == protected
