"""Round-trip word geometry through a separate XML reader and a real PDF worker."""

import json
import subprocess
from contextlib import closing
from pathlib import Path
from threading import Event
from xml.etree import ElementTree as ET

import pymupdf as pdf
import pytest
from pypdf import PdfReader

from core.creation import create
from core.word_import import _parse
from tests.test_batch import cli
from tests.test_creation_edge import DocumentWorker, request

EXAMPLE = b'<words version="1" unit="pt"><page number="1" width="360" height="412"><word left="10" top="20" right="38" bottom="40">West</word></page></words>'


def validate_schema(path):
    schema = Path(__file__).resolve().parents[1] / "docs/astra-words-v1.xsd"
    script = r"""
$ErrorActionPreference='Stop'
$options=[System.Xml.XmlReaderSettings]::new()
$options.DtdProcessing='Prohibit'
$options.XmlResolver=$null
$options.Schemas.XmlResolver=$null
$options.ValidationType='Schema'
$options.ValidationFlags='ReportValidationWarnings'
$source=[System.Xml.XmlReaderSettings]::new()
$source.XmlResolver=$null
$source.DtdProcessing='Prohibit'
$schema=[System.Xml.XmlReader]::Create($env:ASTRA_TEST_XSD,$source)
try { $null=$options.Schemas.Add($null,$schema) } finally { $schema.Dispose() }
$options.Schemas.Compile()
if ($options.Schemas.Count -ne 1) {throw 'Missing schema'}
$reader=[System.Xml.XmlReader]::Create($env:ASTRA_TEST_XML,$options)
try {while($reader.Read()) {}} finally {$reader.Dispose()}
"""
    import os

    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=dict(os.environ, ASTRA_TEST_XSD=str(schema), ASTRA_TEST_XML=str(path)),
        creationflags=subprocess.CREATE_NO_WINDOW,
        capture_output=True,
        timeout=20,
    )


def test_export_xml_matches_json_and_import(tmp_path):
    path = tmp_path / "private.pdf"
    with pdf.open() as doc:
        for angle in (0, 90, 180, 270):
            page = doc.new_page(width=400, height=300)
            page.insert_text((50, 90), 'Caf\u00e9 A&B <01> "Z"')
            page.set_cropbox(pdf.Rect(10, 20, 380, 280))
            page.set_rotation(angle)
        doc.new_page()
        doc.save(path)
    before = path.read_bytes()
    for operation in ("words", "xml", "xml"):
        code, events = cli(tmp_path, [operation, str(path), "--resume"])
        assert code == 0 and "Caf" not in str(events), events
        if operation == "words":
            expected = json.loads((tmp_path / events[-2]["output"]).read_bytes())["pages"]
    assert events[-2]["status"] == "verified"
    xml = tmp_path / events[-2]["output"]
    raw = xml.read_bytes()
    assert b"A&amp;B" in raw and b"&lt;01&gt;" in raw
    assert _parse(raw, Event(), xml=True) == expected
    assert path.read_bytes() == before
    check = validate_schema(xml)
    assert check.returncode == 0, check.stderr
    bad = tmp_path / "wrong.xml"
    bad.write_bytes(raw.replace(b'unit="pt"', b'unit="mm"'))
    assert validate_schema(bad).returncode != 0
    root = ET.fromstring(raw)
    assert [int(p.attrib["number"]) for p in root] == [1, 2, 3, 4, 5]
    assert len(root[-1]) == 0
    out = tmp_path / "Transcript.pdf"
    with closing(DocumentWorker()) as worker:
        reply, _ = request(worker, "create", path=str(out), word_xml=str(xml))
    assert reply.get("data") == dict(path=str(out), count=5), reply
    with closing(PdfReader(out, strict=True)) as reader:
        assert len(reader.pages) == 5 and not reader.pages[-1].extract_text()
        assert "".join(reader.pages[0].extract_text().split()) == 'Caf\u00e9A&B<01>"Z"'
    assert xml.read_bytes() == raw


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"<words/>",
        EXAMPLE[:-2],
        EXAMPLE.replace(b'unit="pt"', b'unit="mm"'),
        EXAMPLE.replace(b'version="1"', b'version="2"'),
        EXAMPLE.replace(b'left="10"', b'left="-1"'),
        EXAMPLE.replace(b"360", b"NaN"),
        EXAMPLE.replace(b"West", b"two words"),
        EXAMPLE.replace(b"West", b"<entry/>"),
        EXAMPLE.replace(b"West", b"a" * 513),
        EXAMPLE.replace(b"West", b"&#xA;"),
        EXAMPLE.replace(b"20", b"45"),
        EXAMPLE.replace(b"words ", b'words xmlns="other" '),
        b"<!DOCTYPE words>" + EXAMPLE,
        b'<?xml-stylesheet type="text/css" href="unused.css"?>' + EXAMPLE,
        EXAMPLE.decode().encode("utf-16"),
        b'<?xml version="1.0" encoding="ISO-8859-1"?>' + EXAMPLE,
        EXAMPLE.replace(b"</words>", b'<page number="1" width="80" height="120"/></words>'),
    ],
)
def test_xml_refusals(tmp_path, data):
    source = tmp_path / "bad.xml"
    source.write_bytes(data)
    target = tmp_path / "never.pdf"
    with pytest.raises(ValueError):
        create(target, Event(), lambda *_: None, word_xml=source)
    assert list(tmp_path.iterdir()) == [source]


def test_streaming_across_chunks():
    data = EXAMPLE.replace(b"West", b"A&amp;B")
    offset = data.index(b"&amp;")
    raw = b" " * (65534 - offset) + data
    assert _parse(raw, Event(), xml=True)[0]["words"][0]["text"] == "A&B"


def test_workflow_both_formats_and_retry(tmp_path):
    from benchmarks.compact import generate
    from core.batch_flow import run_flow
    from tests.test_batch_flow import plan, rule

    source = generate(tmp_path)
    recipe = plan(rule("words", "xml"))
    for expected in ("completed", "verified"):
        [job] = run_flow([source], tmp_path, recipe)
        assert job["status"] == expected, job
        [words, xml] = job["steps"]
        assert (
            _parse((tmp_path / xml["output"]).read_bytes(), Event(), xml=True)
            == json.loads((tmp_path / words["output"]).read_bytes())["pages"]
        )


def test_cancel_before_xml_publication(tmp_path):
    source = tmp_path / "positions.xml"
    source.write_bytes(EXAMPLE)
    target = tmp_path / "result.pdf"
    cancel = Event()

    def stop(n, count):
        if n == count:
            cancel.set()

    with pytest.raises(InterruptedError):
        create(target, cancel, stop, word_xml=source)
    assert list(tmp_path.iterdir()) == [source]


def test_xml_schema_decimal_spellings():
    from core.word_xml import _decimal

    assert _decimal(-0.0) == "0"
    for number in (float("inf"), float("nan"), -1):
        with pytest.raises(ValueError):
            _decimal(number)
    raw = (
        EXAMPLE.replace(b'number="1"', b'number=" +1 "')
        .replace(b'left="10"', b'left=".5"')
        .replace(b'right="38"', b'right="+38."')
    )
    (page,) = _parse(raw, Event(), xml=True)
    assert page["page"] == 1 and page["words"][0]["box"] == [0.5, 20, 38, 40]


@pytest.mark.parametrize("vertical", [True, False])
def test_dense_aligned_word_boxes(vertical):
    from core.word_import import _check_overlap

    def box(i):
        return [0, i, 20, i + 1] if vertical else [i, 0, i + 1, 20]

    words = [dict(box=box(i)) for i in range(4096)]
    _check_overlap(words, Event())
    words[-1]["box"] = box(3095)
    with pytest.raises(ValueError, match="overlap"):
        _check_overlap(words, Event())
