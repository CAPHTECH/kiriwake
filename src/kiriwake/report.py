"""Render analysis results: Markdown (people and agents), GitHub annotations and step
summaries, and SARIF (code-scanning UIs)."""

from __future__ import annotations

from typing import Any

from . import __version__
from .i18n import Messages


def suggestions_markdown(s: dict[str, Any], msg: Messages, max_hints: int = 3, max_blocks: int = 10) -> str:
    m = s["metrics"]
    out = [msg("md.title"), ""]
    out.append(msg("md.summary", tests=m["tests"], blocks=m["blocks"], groups=m["groups"],
                   amb=m["ambiguous_groups"], largest=m["largest_group"], ddu=m["DDU"]))
    if s.get("filtered_to_files") is not None:
        out.append(msg("md.changed"))
    out.append("")
    if not s["groups"]:
        out.append(msg("md.none"))
    for g in s["groups"]:
        out.append(msg("md.group", n=g["rank"], size=g["size"], ntests=len(g["tests"])))
        shown = g["tests"][:6]
        out.append(msg("md.tests") + ", ".join(f"`{t}`" for t in shown) + (" ..." if len(g["tests"]) > 6 else ""))
        out.append("")
        large = g["size"] >= max_blocks
        if large:
            funcs: dict[str, int] = {}
            for b in g["blocks"]:
                funcs[b["func"]] = funcs.get(b["func"], 0) + 1
            out.append(msg("md.funcs") + ", ".join(f"{f}() {n}" for f, n in
                                                    sorted(funcs.items(), key=lambda kv: -kv[1])))
        shown_blocks = g["blocks"][:max_blocks] if large else g["blocks"]
        for b in shown_blocks:
            out.append(f"- `{b['block']}` {b['func']}()  {msg('md.path')}" + " / ".join(b["path_text"]))
            for cs in b["called_from"][:3]:
                out.append(f"  - {msg('md.caller')} `{cs['at']}` {cs['func']}()  "
                           + (" / ".join(cs["path"]) or msg("entry")))
        if large:
            out.append(msg("md.more_blocks", n=g["size"] - len(shown_blocks)))
        out.append("")
        out.append("```")
        for b in shown_blocks:
            out.append(f"# {b['block']}  {b['func']}()")
            out.append(b["code"])
        out.append("```")
        for note in g["notes"]:
            out.append(f"> {note}")
        if g.get("cuts"):
            out.append(msg("md.cuts"))
            for c in g["cuts"]:
                out.append("- " + msg("md.cut", a=c["runs"], b=c["skips"], x=c["splits"][0], y=c["splits"][1]))
                for t in c["hints"][:2]:
                    out.append(f"  - {t}")
        if large:  # the cuts above are the advice; every adjacent pair would be noise
            _relations_md(out, g.get("relations", []), msg)
            out.append("")
            continue
        out.append(msg("md.hints"))
        for h in g["hints"]:
            a, b = h["pair"]
            for t in h["a_without_b"][:max_hints]:
                out.append(f"- [{a} {msg('md.only')}] {t}")
            for t in h["b_without_a"][:max_hints]:
                out.append(f"- [{b} {msg('md.only')}] {t}")
        _relations_md(out, g.get("relations", []), msg)
        out.append("")
    if s["groups"]:
        out.append(msg("md.task"))
    for w in s.get("warnings", []):
        out.append(f"\n> warning: {w}")
    return "\n".join(out).rstrip() + "\n"


def _relations_md(out: list[str], rels: list[dict[str, Any]], msg: Messages) -> None:
    if not rels:
        return
    out.append(msg("md.relations"))
    for r in rels:
        sep = f"  ({msg('md.separates')}: {', '.join(r['separates'])})" if r["separates"] else ""
        out.append(f"- `{r['at']}` {r['transform']} → {r['relation']}{sep}")


def next_markdown(r: dict[str, Any], msg: Messages) -> str:
    out = [msg("next.title"), ""]
    st = r["state"]
    if not st.get("failing"):
        return "\n".join([*out, msg("next.no_failure")]) + "\n"
    if r.get("ran"):
        out += [msg("next.ran", n=len(r["ran"]), tests=", ".join(f"`{t}`" for t in r["ran"])), ""]
    out.append(msg("next.state", failing=st["failing"], bits=st["entropy_bits"], eff=st["effective_candidates"],
                   tied=st["top_tied"]))
    out += ["", msg("next.candidates"), "", "| posterior | ochiai | block | function | group |",
            "|---|---|---|---|---|"]
    for c in r["candidates"]:
        out.append(f"| {c['posterior']:.3f} | {c['ochiai']:.3f} | `{c['block']}` | {c['func']} | {c['same_group']} |")
    out += ["", msg("next.pool"), ""]
    if r["pool"] and st.get("pool_exhausted"):
        out += [msg("next.exhausted", ig=st["best_pool_gain"]), ""]
    if r["pool"]:
        for i, x in enumerate(r["pool"], 1):
            out.append(f"{i}. " + msg("next.pool_item", test=x["test"], ig=x["gain"], pf=x["p_fail"],
                                      eff_f=x["eff_if_fail"], eff_p=x["eff_if_pass"]))
    else:
        out.append(msg("next.no_pool"))
    if r["write"]:
        out += ["", msg("next.write"), ""]
        for i, w in enumerate(r["write"], 1):
            out.append(f"{i}. " + msg("next.write_item", a=f"`{w['runs']}`", b=f"`{w['skips']}`", ig=w["gain"],
                                      eff_f=w["eff_if_fail"], eff_p=w["eff_if_pass"]))
            for h in w["hints"][:2]:
                out.append(f"   - {h}")
            sub: list[str] = []
            _relations_md(sub, w["relations"], msg)
            out += [f"   {x}" for x in sub]
    out += ["", msg("next.task")]
    for w in r.get("warnings", []):
        out.append(f"\n> warning: {w}")
    return "\n".join(out).rstrip() + "\n"


def check_markdown(c: dict[str, Any], msg: Messages) -> str:
    b, a = c["before"], c["after"]
    out = [msg("check.title"), "", msg("check.split", split=c["split"], of=c["of"]),
           msg("check.new", n=len(c["new_groups"])), "",
           "| | tests | ambiguous groups | largest | DDU |", "|---|---|---|---|---|",
           f"| before | {b['tests']} | {b['ambiguous_groups']} | {b['largest_group']} | {b['DDU']} |",
           f"| after | {a['tests']} | {a['ambiguous_groups']} | {a['largest_group']} | {a['DDU']} |", ""]
    for g in c["groups"]:
        mark = "x" if g["split"] else " "
        out.append(f"- [{mark}] {', '.join(g['blocks'])}" + (f" -> {g['pieces']}" if g["split"] else ""))
    for g in c["new_groups"]:
        out.append(f"- new: {', '.join(g)}")
    return "\n".join(out).rstrip() + "\n"


def localize_markdown(r: dict[str, Any], msg: Messages) -> str:
    out = [msg("loc.title"), ""]
    if not r["failing_tests"]:
        return "\n".join([*out, msg("loc.nofail")]) + "\n"
    out.append("failing: " + ", ".join(f"`{t}`" for t in r["failing_tests"][:10]))
    out.append("")
    if r.get("by_file_only"):
        out += [msg("loc.byfile"), ""]
    out.append("| score | block | function | " + msg("loc.same", n="n").replace("n ", "", 1) + " |")
    out.append("|---|---|---|---|")
    for x in r["ranking"]:
        marks = ("  ↯" if x.get("in_traceback") else "") + ("  Δ" if x.get("changed") else "")
        out.append(f"| {x['score']:.3f} | `{x['file']}:{x['lines']}`{marks} | {x['func']} | {x['same_group']} |")
    if any(x.get("in_traceback") or x.get("changed") for x in r["ranking"]):
        out += ["", msg("loc.marks")]
    return "\n".join(out) + "\n"


def probe_markdown(r: dict[str, Any], msg: Messages) -> str:
    out = [msg("probe.title"), "", msg("probe.summary", probed=r["probed"], unchecked=r["unchecked"]), ""]
    if r.get("restored_from_interrupted_run"):
        out += [msg("probe.restored", files=", ".join(r["restored_from_interrupted_run"])), ""]
    if r.get("invalid_mutations"):
        out += [msg("probe.invalid", n=r["invalid_mutations"], blocks=r.get("invalid", 0)), ""]
    un = [x for x in r["results"] if x["status"] == "unchecked"]
    for weak in (False, True):
        xs = [x for x in un if bool(x.get("weak")) == weak]
        if weak and xs:
            out += ["", msg("probe.weak", n=len(xs)), ""]
        for x in xs:
            out.append(f"- `{x['block']}` {x['func']}()  L{x['line']}: `{x['before']}` → `{x['after']}`  "
                       + msg("probe.ran_by", n=x["tests"]))
    if r["unchecked"]:
        out += ["", msg("probe.task")]
    return "\n".join(out).rstrip() + "\n"


def github_annotations(s: dict[str, Any], level: str = "notice", limit: int = 20) -> str:
    """Workflow commands that show up as annotations on the PR's changed lines."""
    lines = []
    for g in s["groups"][:limit]:
        others = len(g["blocks"]) - 1
        for b in g["blocks"]:
            first = b["lines"].split("-")[0]
            last = b["lines"].split("-")[-1]
            title = f"kiriwake: always runs together with {others} other block(s)"
            peers = ", ".join(x["block"] for x in g["blocks"] if x is not b)
            text = (f"Tests cannot tell this block apart from {peers}"
                    f" (run by the same {len(g['tests'])} test(s)). Run `kiriwake suggest` for how to split.")
            lines.append(f"::{level} file={b['file']},line={first},endLine={last},title={_esc(title)}::{_esc(text)}")
    return "\n".join(lines)


def _esc(s: str) -> str:
    return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A").replace(",", "%2C").replace("::", "%3A%3A")


def sarif(s: dict[str, Any]) -> dict[str, Any]:
    results = []
    for g in s["groups"]:
        locs = [{"physicalLocation": {"artifactLocation": {"uri": b["file"]},
                                      "region": {"startLine": int(b["lines"].split("-")[0]),
                                                 "endLine": int(b["lines"].split("-")[-1])}}}
                for b in g["blocks"]]
        hint = g["hints"][0]["a_without_b"][0] if g["hints"] and g["hints"][0]["a_without_b"] else ""
        results.append({
            "ruleId": "KW001",
            "level": "note",
            "message": {"text": f"{g['size']} blocks always run by the same {len(g['tests'])} test(s); "
                                f"a failure cannot tell them apart. {hint}".strip()},
            "locations": locs[:1],
            "relatedLocations": [{"id": i, **loc} for i, loc in enumerate(locs[1:], 1)],
            "properties": {"tests": g["tests"][:20], "group_size": g["size"]},
        })
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "kiriwake", "version": __version__, "rules": [{
                "id": "KW001", "name": "IndistinguishableBlocks",
                "shortDescription": {"text": "Code the tests cannot tell apart when they fail"},
                "help": {"text": "Add a test whose input runs one of these blocks but not the other."},
            }]}},
            "results": results,
        }],
    }
