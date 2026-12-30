"""Read only a disposable Python child's resident page metadata."""

import mmap
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows working set")
def test_resident_page_attribution(tmp_path):
    from benchmarks.working_set import snapshot

    program = """
import mmap, sys
with open("private-example.pdf","w+b") as file:
    file.truncate(1024**2)
    with mmap.mmap(file.fileno(),1024**2) as data:
        private=bytearray(2*1024**2)
        for block in [data,private]:
            for start in range(0,len(block),mmap.PAGESIZE):
                block[start]=1
        print("ready",flush=True)
        sys.stdin.readline()
"""
    with subprocess.Popen(
        [sys._base_executable, "-I", "-S", "-c", program],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        cwd=tmp_path,
    ) as proc:
        try:
            assert proc.stdout.readline().strip() == "ready"
            data = snapshot(proc.pid)
        finally:
            proc.communicate("\n", timeout=5)
        assert proc.returncode == 0
    assert "private-example.pdf" not in str(data)
    assert data["largest_private_allocations"][0] >= 2
    assert data["largest_mapped_allocations"][0] >= 1
    total = data["total"]
    assert total["resident"] == pytest.approx(
        data["observed_pages"] * mmap.PAGESIZE / 2**20, abs=0.001
    )
    for key in ("by_family", "by_mapping"):
        for name, amount in total.items():
            assert sum(row[name] for row in data[key].values()) == pytest.approx(amount, abs=0.002)
