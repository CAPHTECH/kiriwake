from __future__ import annotations

from pathlib import Path

from kiriwake.adapters.formats import read_gocover, read_lcov


def test_lcov(tmp_path: Path) -> None:
    lcov = tmp_path / "lcov.info"
    lcov.write_text("TN:\nSF:src/a.js\nDA:1,1\nDA:2,0\nDA:3,4\nend_of_record\nSF:/abs/b.js\nDA:9,1\nend_of_record\n")
    cov = read_lcov(str(lcov), str(tmp_path))
    a = str(tmp_path / "src" / "a.js")
    assert cov[a] == ({1, 3}, {1, 2, 3})
    assert cov["/abs/b.js"] == ({9}, {9})


def test_gocover_drops_brace_lines(tmp_path: Path) -> None:
    src = tmp_path / "f.go"
    src.write_text("package m\n\nfunc F(x int) int {\n\tif x > 0 {\n\t\treturn 1\n\t}\n\treturn 0\n}\n")
    prof = tmp_path / "c.out"
    prof.write_text("mode: set\n"
                    "example.com/m/f.go:3.20,4.11 1 1\n"
                    "example.com/m/f.go:4.11,6.3 1 0\n"
                    "example.com/m/f.go:7.2,7.10 1 1\n")
    cov = read_gocover(str(prof), {"example.com/m": str(tmp_path)})
    hit, exe = cov[str(src)]
    assert 5 in exe and 5 not in hit          # the if body did not run
    assert 4 in hit and 7 in hit              # the if header and the return did
    assert 6 not in exe                       # a lone closing brace is not code
    assert 3 not in exe                       # nor is the func header after its '{'
