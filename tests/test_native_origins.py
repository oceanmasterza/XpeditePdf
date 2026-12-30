"""The release audit must account for every portable executable and native extension."""

from pathlib import Path

import pytest

from tools.native_origins import reconcile

ORIGIN = ("Python distribution", "3.13", "DLLs/demo.dll", "d" * 64)
SOURCE = (Path("_internal/demo.dll"), ORIGIN)
INVENTORY = {str(SOURCE[0]): ORIGIN[3], "notes.md": "c" * 64}


def test_paths_and_identical_content_have_individual_records():
    second = Path("_internal/other/demo.dll")
    files = {**INVENTORY, str(second): ORIGIN[3]}
    report = reconcile(files, [(second, ORIGIN), SOURCE])
    assert list(report) == [SOURCE[0].as_posix(), second.as_posix()]
    assert report[second.as_posix()]["member"] == "DLLs/demo.dll"


@pytest.mark.parametrize("name", ["tool.exe", "unexpected.DLL", "extra.pyd"])
def test_unaccounted_files_stop_verification(name):
    with pytest.raises(ValueError, match="Missing provenance"):
        reconcile({**INVENTORY, name: "d" * 64}, [SOURCE])


@pytest.mark.parametrize("entries", [[SOURCE, SOURCE], [(Path("../demo.dll"), ORIGIN)]])
def test_duplicate_or_unsafe_destination(entries):
    with pytest.raises(ValueError, match="Unsafe or duplicate"):
        reconcile(INVENTORY, entries)


def test_identified_input_with_wrong_digest():
    with pytest.raises(ValueError, match="input mismatch"):
        reconcile({str(SOURCE[0]): "f" * 64}, [SOURCE])
