"""Messages for suggestions and reports, in Japanese and English.

The language is chosen by ``--lang``, the ``lang`` config key, or the ``LANG``
environment variable (``ja*`` gives Japanese), in that order. Default: English.
"""

from __future__ import annotations

import os

from .blocks import PathElem

_MSG: dict[str, dict[str, str]] = {
    "ja": {
        "neg.if.true": "L{line} の `{text}` が偽になる",
        "neg.if.false": "L{line} の `{text}` が真になる",
        "neg.while.else": "L{line} の while を break で抜ける",
        "neg.for.body": "L{line} の `for {text}` が一度も回らない（空の入力）",
        "neg.for.else": "L{line} の `for {text}` を break で抜ける",
        "neg.except": "L{line} の `{text}` の例外処理に入らない（その例外が起きない）",
        "neg.try-else": "L{line} の try 本体で例外が起きる",
        "neg.case": "L{line} の `case {text}` に一致しない値",
        "neg.default": "L{line} の switch でどれかの case に一致する値",
        "neg.select": "L{line} の select でこの分岐が選ばれない",
        "neg.other": "L{line} の `{kind} {text}` を通らない",
        "hint.same_func": "{func}() で {neg}入力（{a} は通るが {b} は通らない）",
        "hint.early_exit": "{a} と {b} の間の早期 return/raise/break を起こす入力",
        "hint.early_exit_cond": "{func}() で {cond} の早期脱出（{a} は通るが {b} に達しない）",
        "hint.caller_cond": "{func}() で {neg}入力（L{line} の {callee}() 呼び出しを通らない）",
        "hint.caller_callee_cond": "{func}()（L{line} で {callee}() を呼ぶ）で {bfunc}() 側の {neg}入力",
        "hint.sibling_cond": "共通の呼び出し元 {caller}() で {neg}入力（{a_func}() は呼ばれるが {b_func}() には入らない）",
        "hint.always_calls": "{func}() は L{line} で必ず {callee}() を呼ぶ。{b} 側の分岐条件を変えるか、"
                             "{bfunc}() を別の入力で直接テストする",
        "hint.not_reach_call": "{func}() が L{line} の {callee}() 呼び出しに達しない入力",
        "hint.direct": "{func}() を {bfunc}() が呼ばれない形で実行する（{func}() を直接テストする等）",
        "hint.or_callee": "または {bfunc}() を呼びつつ {neg}入力",
        "hint.inexact": "{a} と {b} が分けられるかは静的に確かめていない（この言語のブロック解析がない）。"
                        "間に分岐があれば、片方だけを通る入力を探す",
        "entry": "(関数の入口)",
        "md.title": "# 分けるべき組（いつも一緒に実行されていて、失敗時に原因を区別できない箇所）",
        "md.summary": "テスト {tests} 本 / ブロック {blocks} / 組 {groups}（2ブロック以上の組 {amb}、最大 {largest}）/ DDU {ddu}",
        "md.group": "## 組 {n}: {size} ブロックが常に同じ {ntests} 本のテストで実行されている",
        "md.tests": "テスト: ",
        "md.path": "経路: ",
        "md.caller": "呼び出し元",
        "md.single_test": "※ 1本のテストだけが通している。このテストが複数のケースをまとめて確かめているなら、"
                          "ケースごとに別のテスト（parametrize や table-driven test など）に分けるだけで組が分かれる。",
        "md.hints": "分け方のヒント:",
        "md.cuts": "まず書くと効くテスト（1本で組を大きく2つに割る。静的な見積もり）:",
        "md.cut": "{a} を通り {b} を通らないテスト → 約 {x} + {y} ブロックに分かれる",
        "md.funcs": "関数ごとのブロック数: ",
        "md.more_blocks": "…ほか {n} ブロック（全部は --format json で）",
        "md.entries": "※ この組は {ntests} 本の広いテストだけが通している。次の関数を直接テストすると分かれやすい: {funcs}",
        "md.only": "だけ",
        "md.none": "分けるべき組はありません（2ブロック以上の組がない）。",
        "md.task": "テストを書いたら `kiriwake collect` で取り直し、`kiriwake check` で組が分かれたか確かめる。"
                   "期待値は今の実装の出力ではなく仕様から決めること（バグを仕様として固定しないため）。",
        "md.changed": "（変更のあったファイルに関わる組だけを表示）",
        "check.title": "# 組が分かれたか",
        "check.split": "分かれた組: {split} / {of}",
        "check.new": "新しくできた組（2ブロック以上）: {n}",
        "loc.title": "# 怪しい順（Ochiai）",
        "loc.same": "同じ組に {n} ブロック",
        "loc.nofail": "失敗したテストがないので順位をつけられない。",
        "loc.byfile": "失敗したテストは、測っているブロックを1つも実行していない（プロセスが落ちてカバレッジが残らなかった可能性がある）。失敗したテストが行を実行したファイルのブロックを並べる。",
        "probe.title": "# テストが確かめていない箇所（変えても誰も気づかない）",
        "probe.summary": "{probed} ブロックを1か所ずつ変えて、そのブロックを通るテストだけを流した。気づかれなかった変更: {unchecked}",
        "probe.restored": "前回中断した probe が残した変更を元に戻した: {files}",
        "probe.invalid": "ビルドできなかった変更 {n} 件は「気づかれた」に数えていない（どの変更もビルドできなかったブロック: {blocks}）",
        "probe.ran_by": "（{n} 本のテストが通っているが、どれも落ちなかった）",
        "probe.weak": "## 確度が低いもの（{n}）: 文を1つ消しても気づかれなかった。消した文が同じことを繰り返すだけ"
                      "（2度目の close など）や、後の処理が同じ結果になるだけのこともあるので、コードを読んで確かめる。",
        "probe.task": "これらはテストで実行されているのに結果が確かめられていない。仕様から期待値を決めてアサーションを足すか、"
                      "期待値が分からなければ `kiriwake suggest` のメタモルフィック関係を使う。",
        "loc.marks": "↯ = 失敗したテストの例外がこのブロックを通った、Δ = 変更したファイル。同じ点数の中ではこれらを先に並べる。",
    },
    "en": {
        "neg.if.true": "`{text}` at L{line} is false",
        "neg.if.false": "`{text}` at L{line} is true",
        "neg.while.else": "the while loop at L{line} exits via break",
        "neg.for.body": "`for {text}` at L{line} runs zero times (empty input)",
        "neg.for.else": "`for {text}` at L{line} exits via break",
        "neg.except": "the handler `{text}` at L{line} is not entered (that error does not occur)",
        "neg.try-else": "the try body at L{line} raises",
        "neg.case": "the value does not match `case {text}` at L{line}",
        "neg.default": "the value matches some case of the switch at L{line}",
        "neg.select": "this select arm at L{line} is not chosen",
        "neg.other": "`{kind} {text}` at L{line} is not taken",
        "hint.same_func": "call {func}() with input where {neg} ({a} runs, {b} does not)",
        "hint.early_exit": "an input that hits an early return/raise/break between {a} and {b}",
        "hint.early_exit_cond": "call {func}() with input taking the early exit where {cond} ({a} runs, {b} does not)",
        "hint.caller_cond": "call {func}() with input where {neg} (skips the {callee}() call at L{line})",
        "hint.caller_callee_cond": "call {func}() (calls {callee}() at L{line}) with input where {neg} in {bfunc}()",
        "hint.sibling_cond": "via caller {caller}(), pass input where {neg} (reaches {a_func}() without {b_func}())",
        "hint.always_calls": "{func}() always calls {callee}() at L{line}; change the branch condition on the "
                             "{b} side, or test {bfunc}() directly with other input",
        "hint.not_reach_call": "an input with which {func}() never reaches the {callee}() call at L{line}",
        "hint.direct": "run {func}() without {bfunc}() being called (e.g. test {func}() directly)",
        "hint.or_callee": "or call {bfunc}() with input where {neg}",
        "hint.inexact": "whether {a} and {b} can be separated was not checked statically (no block analysis "
                        "for this language); if there is a branch between them, find input that takes only one",
        "entry": "(function entry)",
        "md.title": "# Groups to split (code that always runs together, so a failure cannot tell them apart)",
        "md.summary": "{tests} tests / {blocks} blocks / {groups} groups ({amb} with 2+ blocks, largest {largest}) / DDU {ddu}",
        "md.group": "## Group {n}: {size} blocks always run by the same {ntests} tests",
        "md.tests": "Tests: ",
        "md.path": "path: ",
        "md.caller": "called from",
        "md.single_test": "Note: only one test runs these. If it checks several cases at once, splitting it into "
                          "one test per case (parametrize, table-driven tests, ...) splits the group.",
        "md.hints": "How to split:",
        "md.cuts": "Write these first (one test splits the group roughly in two; static estimate):",
        "md.cut": "a test that runs {a} but not {b} → about {x} + {y} blocks",
        "md.funcs": "Blocks per function: ",
        "md.more_blocks": "... and {n} more blocks (all of them with --format json)",
        "md.entries": "Note: only {ntests} broad tests run this group. Testing these functions directly splits it: "
                      "{funcs}",
        "md.only": "only",
        "md.none": "Nothing to split: no group has two or more blocks.",
        "md.task": "After writing tests, run `kiriwake collect` again and `kiriwake check` to confirm the split. "
                   "Derive expected values from the specification, not from what the code returns today, "
                   "so a bug is not frozen into the test.",
        "md.changed": "(only groups touching changed files are shown)",
        "check.title": "# Did the groups split?",
        "check.split": "Groups split: {split} / {of}",
        "check.new": "New groups (2+ blocks): {n}",
        "loc.title": "# Most suspicious first (Ochiai)",
        "loc.same": "{n} blocks in the same group",
        "loc.nofail": "No failing tests, so nothing to rank.",
        "loc.byfile": "The failing tests ran none of the measured blocks (their process may have died before "
                      "writing coverage). Listed instead: the blocks of the files they ran lines of.",
        "probe.title": "# Code the tests run but do not check (a change nobody notices)",
        "probe.summary": "Changed {probed} blocks one at a time and ran only the tests that run each. "
                         "Changes no test noticed: {unchecked}",
        "probe.restored": "Restored changes left by an interrupted probe: {files}",
        "probe.invalid": "{n} change(s) did not build and are not counted as noticed (blocks where no change built: "
                         "{blocks})",
        "probe.ran_by": "({n} tests run it; none failed)",
        "probe.weak": "## Weak evidence ({n}): a dropped statement nobody noticed. The statement may only repeat "
                      "what is already done (a second close) or be followed by code with the same effect: "
                      "read the code to confirm.",
        "probe.task": "Tests run this code but do not check its result. Add assertions with expected values from "
                      "the specification, or use the metamorphic relations from `kiriwake suggest` if they are "
                      "unknown.",
        "loc.marks": "↯ = a failing test's exception passed through this block, Δ = changed file. "
                     "Among equal scores these come first.",
    },
}


def resolve_lang(lang: str | None = None) -> str:
    if lang in _MSG:
        return lang
    env = os.environ.get("KIRIWAKE_LANG") or os.environ.get("LC_ALL") or os.environ.get("LANG") or ""
    return "ja" if env.lower().startswith("ja") else "en"


class Messages:
    def __init__(self, lang: str | None = None) -> None:
        self.lang = resolve_lang(lang)
        self._m = _MSG[self.lang]

    def __call__(self, key: str, **kw: object) -> str:
        return self._m[key].format(**kw)

    def negation(self, e: PathElem) -> str:
        k, b = e.kind, e.branch
        kw = {"line": e.line, "text": e.text, "kind": e.kind}
        if k in ("if", "elif", "while", "ternary") and b == "true":
            return self("neg.if.true", **kw)
        if k in ("if", "elif", "ternary") and b == "false":
            return self("neg.if.false", **kw)
        if k == "while" and b == "else":
            return self("neg.while.else", **kw)
        if k == "for" and b == "body":
            return self("neg.for.body", **kw)
        if k == "for" and b == "else":
            return self("neg.for.else", **kw)
        if k == "except":
            return self("neg.except", **kw)
        if k == "try-else":
            return self("neg.try-else", **kw)
        if k == "case":
            return self("neg.case", **kw)
        if k == "default":
            return self("neg.default", **kw)
        if k == "select":
            return self("neg.select", **kw)
        return self("neg.other", **kw)


# ---- metamorphic relations and `kiriwake next` --------------------------------------
_MSG["ja"].update({
    "mr.permute.transform": "`{coll}` の要素の並び順を入れ替えて、もう一度実行する",
    "mr.permute.relation": "結果は元と同じ",
    "mr.permute.why": "L{line} のループが順番に依存していなければ成り立つ。崩れたらループ本体を疑う",
    "mr.irrelevant.transform": "`{coll}` に、L{cline} の `{cond}` を満たさない要素を1つ足す",
    "mr.irrelevant.relation": "L{cline} の分岐が効いている部分（割引など）は変わらない",
    "mr.irrelevant.why": "足した要素はその分岐を通らないので、分岐の中のブロックと外のブロックを分けられる",
    "mr.boundary.transform": "`{expr}` を境目 {k} の直前と直後の値にした2つの入力で実行する",
    "mr.boundary.relation": "2つの結果の差は L{line} の分岐の効果だけ。境目から離れた値どうしでは同じ式に従う",
    "mr.boundary.why": "`{cond}` のどちら側かで通るブロックが変わる",
    "mr.cap.transform": "`{expr}` を上限を超えた範囲でさらに大きくする",
    "mr.cap.relation": "結果は変わらない（上限で止まる）",
    "mr.cap.why": "上限処理（L{line}）が正しければ成り立つ",
    "mr.swap.transform": "`{expr}` を `{lit}` から、それ以外の2つの値に変えて実行する",
    "mr.swap.relation": "`{lit}` 以外の値どうしでは結果が同じで、`{lit}` との差はこの分岐（L{line}）の効果だけ",
    "mr.swap.why": "値の一致で入る分岐を、ほかの分岐から切り離せる",
    "mr.flag.transform": "`{flag}` だけを切り替え、別の2つの入力それぞれで実行する",
    "mr.flag.relation": "切り替えによる結果の差は、どちらの入力でも同じ（L{line} の分岐の効果は他の入力に依存しない）",
    "mr.flag.why": "フラグの分岐だけを動かすので、その中のブロックを切り離せる",
    "mr.scale.transform": "L{line} の `{expr}` に入る金額や数量を2倍にする",
    "mr.scale.relation": "その項も2倍になる（端数処理の差を除く）",
    "mr.scale.why": "率を掛ける計算が線形なら成り立つ",
    "md.relations": "期待値が分からないときの書き方（メタモルフィック関係。2回実行して結果どうしを比べる）:",
    "md.separates": "分けられるブロック",
    "next.title": "# 次に動かすテスト（情報量で選ぶ）",
    "next.state": "失敗テスト {failing} 本。候補の不確かさ {bits} ビット（実質 {eff} ブロック相当）。"
                  "疑い度1位で並んでいるブロック {tied} 個",
    "next.no_failure": "失敗しているテストがないので、選ぶ必要はありません。",
    "next.candidates": "## いま疑わしいブロック",
    "next.pool": "## 既存のテストから次に動かすもの",
    "next.pool_item": "`{test}`  情報量 {ig} ビット / 失敗する確率 {pf}。失敗すれば実質 {eff_f} 個、通れば {eff_p} 個に絞れる",
    "next.exhausted": "既存のテストをこれ以上動かしても候補はほとんど絞れません（最大 {ig} ビット）。下の「書くと効くテスト」を書いてください。",
    "next.no_pool": "動かしていない既存テストはありません（`--baseline` に全テストの行列を渡すと候補になります）。",
    "next.write": "## 書くと効くテスト",
    "next.write_item": "{a} を通り {b} を通らないテスト  情報量 {ig} ビット（実質 {eff_f} 個か {eff_p} 個に絞れる）",
    "next.ran": "次の {n} 本を実行して行列に加えました: {tests}",
    "next.task": "テストを動かしたら `kiriwake next` をもう一度実行する。書いたテストは `kiriwake collect` で取り込む。",
})
_MSG["en"].update({
    "mr.permute.transform": "reorder the elements of `{coll}` and run again",
    "mr.permute.relation": "the result is the same",
    "mr.permute.why": "holds if the loop at L{line} does not depend on order; if it breaks, suspect the loop body",
    "mr.irrelevant.transform": "add one element to `{coll}` that does not satisfy `{cond}` (L{cline})",
    "mr.irrelevant.relation": "the part decided by the branch at L{cline} (a discount, say) is unchanged",
    "mr.irrelevant.why": "the added element skips that branch, so blocks inside it separate from those outside",
    "mr.boundary.transform": "run with `{expr}` just below and just above the threshold {k}",
    "mr.boundary.relation": "the two results differ only by the effect of the branch at L{line}; values away "
                            "from the threshold follow the same formula",
    "mr.boundary.why": "which side of `{cond}` the input is on decides which blocks run",
    "mr.cap.transform": "raise `{expr}` further beyond the cap",
    "mr.cap.relation": "the result does not change (it stops at the cap)",
    "mr.cap.why": "holds if the capping at L{line} is right",
    "mr.swap.transform": "change `{expr}` from `{lit}` to two other values",
    "mr.swap.relation": "the two other values give the same result, and the difference from `{lit}` is only "
                        "this branch's effect (L{line})",
    "mr.swap.why": "isolates the branch taken on an exact value from the other branches",
    "mr.flag.transform": "toggle only `{flag}`, on two different other inputs",
    "mr.flag.relation": "the change caused by the toggle is the same for both inputs (the branch at L{line} "
                        "does not depend on the rest)",
    "mr.flag.why": "moves only the flag's branch, so the blocks inside it separate",
    "mr.scale.transform": "double the amount or quantity that feeds `{expr}` (L{line})",
    "mr.scale.relation": "that term doubles too (up to rounding)",
    "mr.scale.why": "holds if the rate calculation is linear",
    "md.relations": "If you don't know the expected value (metamorphic relations: run twice, compare the results):",
    "md.separates": "separates",
    "next.title": "# Next test to run (chosen by information gain)",
    "next.state": "{failing} failing tests. Uncertainty {bits} bits (about {eff} blocks). "
                  "{tied} blocks tie for the top suspicion score",
    "next.no_failure": "No test is failing, so there is nothing to narrow down.",
    "next.candidates": "## Most suspicious blocks now",
    "next.pool": "## Existing tests to run next",
    "next.pool_item": "`{test}`  gain {ig} bits / P(fail) {pf}. If it fails, about {eff_f} blocks remain; "
                      "if it passes, {eff_p}",
    "next.exhausted": "Running more existing tests would hardly narrow the candidates (at most {ig} bits). "
                      "Write one of the tests below instead.",
    "next.no_pool": "No existing test is left unrun (pass a full-suite matrix with `--baseline` to use them).",
    "next.write": "## Tests worth writing",
    "next.write_item": "a test that runs {a} but not {b}  gain {ig} bits (leaves about {eff_f} or {eff_p} blocks)",
    "next.ran": "Ran these {n} tests and added them to the matrix: {tests}",
    "next.task": "After running a test, run `kiriwake next` again. Bring in tests you wrote with `kiriwake collect`.",
})
