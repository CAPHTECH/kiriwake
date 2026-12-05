from __future__ import annotations

import json
from pathlib import Path

from kiriwake.analysis import Analysis
from kiriwake.i18n import Messages, resolve_lang
from kiriwake.model import Matrix
from kiriwake.report import github_annotations, sarif, suggestions_markdown


def _suggest(root: Path) -> dict:  # type: ignore[type-arg]
    m = Matrix(str(root))
    m.add_test("t1", "passed", {"calc.py": [2, 3, 6, 10, 12]})
    return Analysis(m, lang="en").suggest()


def test_markdown_in_both_languages(calc_project: Path) -> None:
    s = _suggest(calc_project)
    en = suggestions_markdown(s, Messages("en"))
    ja = suggestions_markdown(s, Messages("ja"))
    assert "calc.py" in en and "calc.py" in ja
    assert en != ja


def test_sarif_is_valid_shape(calc_project: Path) -> None:
    doc = sarif(_suggest(calc_project))
    assert doc["version"] == "2.1.0"
    res = doc["runs"][0]["results"]
    assert res and res[0]["ruleId"] == "KW001"
    json.dumps(doc)


def test_github_annotations_escape(calc_project: Path) -> None:
    out = github_annotations(_suggest(calc_project))
    assert out.startswith("::notice file=calc.py")
    assert "\n" not in out.splitlines()[0][:-1]


def test_resolve_lang(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("KIRIWAKE_LANG", raising=False)
    monkeypatch.setenv("LANG", "ja_JP.UTF-8")
    assert resolve_lang() == "ja"
    monkeypatch.setenv("LANG", "C")
    assert resolve_lang() == "en"
    assert resolve_lang("ja") == "ja"
