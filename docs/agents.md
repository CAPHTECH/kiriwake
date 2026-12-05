# AIエージェントでの使い方

エージェントは「テストを足す → 本当に診断しやすくなったかを確かめる」を自分で回せます。期待値はいまの出力ではなく仕様から決めさせるのが大切です。

## MCP（Claude Code など）

```bash
claude mcp add kiriwake -- kiriwake mcp --lang ja
```

他の MCP クライアントでは、stdio サーバとして `kiriwake mcp`（引数 `--root` でプロジェクトを指定可）を登録します。依存パッケージなしで動き、MCP 2024-11-05 〜 2025-11-25 の版に対応します。

| ツール | 内容 |
|---|---|
| `kiriwake_collect` | テストを流してマトリクスを書く（`out` で保存先、`test_args` でテストの絞り込み、`merge` で既存の行列に足す） |
| `kiriwake_suggest` | 分けるべき組と、片方だけを通す入力条件（`failing: true` で落ちたテストに関わる組だけ） |
| `kiriwake_check` | before / after を比べて、組が分かれたか |
| `kiriwake_next` | 落ちたあと、原因の候補の残り（ビット・実質の個数）と、次に動かす既存テスト（`baseline` が必要、`run` で実行まで）・書くべきテストを情報量順に。書くべきテストには入力条件とメタモルフィック関係つき |
| `kiriwake_localize` | 落ちたテストに対する怪しさの順位 |
| `kiriwake_metrics` | 組の数・最大の組・DDU |

サーバは初期化時に、上の手順をエージェント向けの説明として渡します。

## skill（SKILL.md）

[skills/kiriwake/SKILL.md](../skills/kiriwake/SKILL.md) は、エージェントがいつ・どう kiriwake を使うかを書いた skill です。`kiriwake skill` でプロジェクトの `.claude/skills/kiriwake/` に `SKILL.md` と `references/` を書き出します（他のエージェントには `--dest` で場所を指定）。MCP がつながっていれば MCP のツールを、なければ CLI を使うように書いてあります。

- テストを書くとき: collect → suggest → 提案1つにつきテスト1つ → collect → check（足したテストだけ流すなら `kiriwake_collect` の `merge` に before の行列、`test_args` に新しいテストを渡す。結果の `stale_sources` が空でなければ全部取り直す）
- テストが落ちたとき: collect → next → 動かす／書く → next を繰り返し、候補が1〜2個になったら localize を読んで直す
- 期待値が分からないとき: 提案されたメタモルフィック関係でテストを書く（[references/metamorphic-tests.md](../skills/kiriwake/references/metamorphic-tests.md) に Python・Jest・Go・Rust の例）

## 落ちたあとの `next` の出力（JSON `kiriwake.next/1`）

| フィールド | 内容 |
|---|---|
| `state` | `failing`（落ちたテスト数）、`entropy_bits`（原因の不確かさ）、`effective_candidates`（2^エントロピー＝実質の候補数）、`top_tied`（疑い度1位で並ぶブロック数） |
| `candidates` | 疑わしいブロック（Ochiai の順。`posterior` はベイズ事後確率、`same_group` は区別できない仲間の数） |
| `pool` | まだ動かしていない既存テスト（`--baseline` の行列から）。`gain`（ビット）、`p_fail`、落ちた／通った場合に残る実質の候補数 |
| `write` | 書くと効くテスト。`runs` を通り `skips` を通らない入力。`hints`（入力条件）、`relations`（メタモルフィック関係） |
| `ran` | `--run` で実行して行列に加えたテスト |

`relations` の各要素: `kind`（permute / irrelevant / boundary / cap / swap / flag / scale）、`at`（手がかりの行）、`transform`（入力の変え方）、`relation`（2つの結果の関係）、`why`、`separates`（その関係で他と分けられるブロック）。`suggest` の各組にも同じ形の `relations` が付きます。

研究メモの実験では、情報量でテストを3本選ぶと候補が平均 6.1 → 3.8 ブロックに減り、ランダムに選ぶと 5.5 でした。順位付けは Ochiai のまま、選ぶテストだけを情報量で決めるのが最もよい組み合わせでした。

## CLI だけで回す場合

```bash
kiriwake collect -o .kiriwake/before.json
kiriwake suggest --format json .kiriwake/before.json   # 機械向け
# ...エージェントがテストを追加...
kiriwake collect -o .kiriwake/after.json
kiriwake check .kiriwake/before.json .kiriwake/after.json --require-split 1 --forbid-new-groups
```

`check` は分かれた組が N 未満なら終了コード 1 を返すので、エージェントのループの終了条件に使えます。

## CLAUDE.md / AGENTS.md に書く例

```markdown
## テストを足すとき
- `kiriwake collect -o .kiriwake/before.json` のあと `kiriwake suggest` で、区別できない組と分け方を確認する
- 1つの提案につき1つ、片方のブロックだけを通るテストを書く。期待値は仕様から決め、いまの出力をコピーしない
- `kiriwake collect -o .kiriwake/after.json && kiriwake check .kiriwake/before.json .kiriwake/after.json --require-split 1` が通るまで続ける

## バグを直すとき
- テストが落ちたら、直す前に `kiriwake next` で原因の候補が何個残っているか見る。絞れていなければ、出てきた既存テストを動かすか、テストを書いてから直す
- 期待値が分からないときは、提案されたメタモルフィック関係（2回実行して結果どうしを比べる）でテストを書く
```
