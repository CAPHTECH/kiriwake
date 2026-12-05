# kiriwake（切り分け）

テストが落ちたときに **どこが原因か区別できないコード** を見つけ、区別するためのテストの書き方を提案するツールです。

テストごとにどの行を実行したかを記録し、制御フローで区切ったブロックのうち **いつも同じテストの組にしか実行されないもの** を「組」としてまとめます。組の中のどれかにバグがあっても、テストの結果からはどれが原因か区別できません。kiriwake は組ごとに、片方だけを通す入力条件（分岐の反対側、呼び出し元の条件など）を示します。人もAIエージェントも、その条件どおりのテストを足せば組が分かれます。

テストが落ちたあとは、**次に動かす・書くと最も候補が絞れるテスト** を情報量（期待エントロピー減少）で選びます（`kiriwake next`）。正しい期待値が分からないコードには、**メタモルフィック関係**（「カートの並び順を変えても合計は同じ」「食品以外を足してもまとめ買い割引は変わらない」のように、2回の実行結果どうしの関係）をコードの分岐から提案します。

```
$ kiriwake collect && kiriwake suggest --top 1
9 tests / 33 blocks / 15 groups (5 with 2+ blocks, largest 8) / DDU 0.413

## Group 1: 8 blocks always run by the same 1 tests
Tests: `tests/test_checkout.py::test_coupons`
- `shop/checkout.py:59` coupon_discount()  path: L58 `if code == "WELCOME500"` -> true
- `shop/checkout.py:63` coupon_discount()  path: L62 `if code.startswith("PCT")` -> true
...
```

## 対応言語

| 言語 | テスト実行 | ブロック分割 | 状態 |
|---|---|---|---|
| Python | pytest（3.12+ は `sys.monitoring`、未満は coverage.py） | ast | 動作確認済み |
| JavaScript | Jest（istanbul の文カウンタをテストごとに差分） | tree-sitter | 動作確認済み |
| TypeScript / TSX | Jest | tree-sitter | 分割はテスト済み。ts-jest 等での収集は未確認 |
| Go | `go test`（テストごとに1プロセス、cover profile） | tree-sitter | 動作確認済み |
| Rust | `cargo test`（`-C instrument-coverage`、テストごとに1プロセス。cargo のプラグイン不要） | tree-sitter | 動作確認済み |
| その他 | `command` アダプタ（テスト一覧と1テストの実行コマンドを書く。LCOV か Go 形式） | 行の並び（近似） | LCOV 経路は確認済み |

マトリクス（どのテストがどの行を通ったか）は公開 JSON 形式なので、他のツールで作ったものも読めます（[docs/matrix-format.md](docs/matrix-format.md)）。

## インストール

Python 3.10 以上（3.11・3.12・3.13 で確認）。テストを動かす環境に入れてください。

```bash
pip install "kiriwake[all]"          # pytest用 + JS/TS/Go/Rust の構文解析
pip install "kiriwake[python]"       # Python だけ
pip install "kiriwake[treesitter]"   # JS/TS/Go/Rust の構文解析だけ（Jest・Go・Rust プロジェクト向け）
```

Rust では加えて `rustup component add llvm-tools-preview` が必要です。

PyPI にはまだ公開していません。GitHub から版を指定して入れます（リポジトリへのアクセス権が要ります）:

```bash
pip install "kiriwake[all] @ git+https://github.com/CAPHTECH/kiriwake@v0.2.0"
```

## 使い方

```bash
kiriwake init        # テストの種類を判定して kiriwake.toml を書く
kiriwake collect     # テストを1回実行して、テストごとのカバレッジを記録
kiriwake suggest     # 分けるべき組と、分ける入力条件（--format json / sarif / github）
kiriwake collect --merge .kiriwake/matrix.json -- tests/test_new.py   # 足したテストだけ流して行列に足す
kiriwake localize    # 落ちているテストがあるとき、怪しいコードの順位（例外が通った行・--changed-since で同点を崩す）
kiriwake next        # 落ちたあと、次に動かす既存テスト・書くべきテストを情報量順に（--baseline 全テストの行列, --run K）
kiriwake check before.json after.json --require-split 1   # テストを足して組が分かれたか
kiriwake probe       # テストが通るのに確かめていない箇所（Python は AST 変異を並列で高速走査。Rust / Go / JS / TS も対応）
kiriwake metrics     # 診断しやすさの指標（JSON）
kiriwake rank FILE:LINE   # その行のブロックが怪しさの何位か（評価用）
kiriwake ci          # CI用: 収集 → レポート → 品質ゲート
kiriwake skill       # AIエージェント向け skill を .claude/skills/kiriwake/ に書き出す
kiriwake mcp         # AIエージェント向け MCP サーバ（stdio）
```

`--lang ja` で日本語表示（環境変数 `LANG=ja_*` なら自動）。

終了コード: 0 正常 / 1 ゲート不合格・分割不足 / 2 使い方や設定の誤り / 3 テストの実行や収集に失敗 / 4 内部エラー。

## 開発プロセスへの組み込み

- **PRごとのCI**: GitHub Action を同梱。変更したファイルに関わる組だけを PR の行に注釈し、ステップサマリと SARIF を出します。`[gate]` の上限を超えたら失敗させられます。→ [docs/ci.md](docs/ci.md)
- **AIエージェント**: `claude mcp add kiriwake -- kiriwake mcp` で Claude Code などから使えます。「記録 → 提案 → テスト追加 → 再記録 → 分かれたか確認」をエージェントが自分で回せます。→ [docs/agents.md](docs/agents.md)
- **AIエージェント向け skill**: `kiriwake skill` で [skills/kiriwake/SKILL.md](skills/kiriwake/SKILL.md) をプロジェクトの `.claude/skills/kiriwake/` に書き出します（`--dest` で別の場所、`--print` で表示だけ）。置いておくと、テストを書くときと落ちたときに、エージェントが自分で kiriwake を使う手順を読み込みます。4言語のメタモルフィックテストの書き方例つき。
- **バグ修正の前**: テストが落ちたら `kiriwake next` で原因の候補がどれだけ残っているかを見て、候補を最も絞れるテストを先に動かす・書くことができます。夜間の全テストの行列を `--baseline` に渡すと、まだ動かしていない既存テストが候補になります。

## 文書

- [docs/configuration.md](docs/configuration.md) 設定
- [docs/adapters.md](docs/adapters.md) 言語・テストフレームワークごとの使い方と、未対応言語のつなぎ方
- [docs/ci.md](docs/ci.md) GitHub Actions など CI での使い方
- [docs/agents.md](docs/agents.md) AIエージェント（MCP / CLI）での使い方
- [docs/matrix-format.md](docs/matrix-format.md) マトリクス JSON の形式
- [bench/README.md](bench/README.md) 故障注入で実用性を測るベンチマーク（開発用）

## 限界

- 行カバレッジが元なので、同じ行の中の分岐（`a if c else b`、`&&` の右側など）は区別しません。
- テストを1つずつ別プロセスで流す `go` と `command` は、テスト数が多いと時間がかかります（`jobs` で並列化）。
- 組が分かれても、追加したテストの期待値が正しいかは保証しません。期待値は仕様から決めてください。
- `next` の情報量は「原因は1ブロック」「原因を通るテストは確率 q（既定 0.5）で落ちる」という単純なモデルに基づく目安です。書くべきテストの被覆と、大きな組の「1本で2つに割るテスト」の分かれ方は静的な推定です。
- `probe` は Python・Rust・Go・JavaScript・TypeScript に対応します。Python + pytest はメモリ上で差し替える高速ワーカー、それ以外はファイルを書き換えてアダプタでそのブロックを通るテストだけを流し、すぐ元に戻します（1変更ずつ順に流すので遅い。中断したら次回の起動時に戻す）。Rust / Go / JS / TS の変更は比較の反転・`&&`/`||`・`true`/`false`・`+ 1`/`- 1`・`if` 条件の先頭の `!` を外す、の機械的な置換で、tree-sitter（`treesitter` extra）があれば構文木の上で演算子だけを変え、構文が通るものだけを使います（ないときはコメントと文字列を除いた文字列置換で、構文は確かめない）。Rust では tree-sitter があるとき、さらに `Some(..)` → `None`、`.min(`/`.max(` の入れ替え、1行の文の削除（`sleep(..)` の呼び出しは除く）も試します。文を消しても気づかれなかった箇所は「確度が低いもの」として最後に分けて並べます（JSON では `weak: true`、件数は `unchecked_weak`）。消した文が同じことを繰り返すだけのこともあるためです。
- ビルドできなかった変更（`cargo test --no-run` の失敗、`go test` の `[build failed]`、Jest が構文エラーや ts-jest の型エラーでソースを読めない）は「気づかれた」に数えず invalid として記録し、そのブロックの次の変更を試します（`--max-per-block` はこれも含めた数）。`command` アダプタはビルド失敗とテスト失敗を区別できないので、ビルドできない変更も「気づかれた」になります。
- 1か所の機械的な変更で確かめるので、気づかれた変更があっても、そのブロックが十分に確かめられているとは限りません。
- メタモルフィック関係はコードの分岐の形から機械的に出した候補です。仕様に照らして成り立つものだけを使ってください。
- フレーキーなテストや順序に依存するテストは、組の判定を揺らします。
- 実用性は故障注入（1行の人工的な変更）でしか測っていません。対象は kiriwake 自身・`examples/python-shop`・社内の Rust プロジェクト1つで、本物のバグでの当たり方と他のプロジェクトでの数字は未確認です（測り方と結果は [bench/README.md](bench/README.md)）。

## 開発

```bash
pip install -e ".[dev]"
pytest              # 単体テスト + 例題プロジェクトでの通し実行（go・cargo があれば Go・Rust も）
ruff check src tests && mypy
```

Jest の通し実行は、`examples/js-shop` を別の場所にコピーして `npm install` し、`KIRIWAKE_JEST_EXAMPLE=そのパス pytest` で動きます。

## ライセンス

Apache License 2.0（[LICENSE](LICENSE)）。
