# Changelog

## 0.2.0 (2026-12-05)

故障注入ベンチマーク（`bench/`）で測った結果をもとにした改善:

- `next`: 原因の仮説を「失敗したテストが通ったブロック」と、それ以外をまとめた1つの仮説に変え、ベータ二項モデル（共役予測確率 `q_pred` と既定 `eps=0.002`、失敗トレースバックの軽い事前重みつき）で事後分布を更新・順位付けする。既存テストをこれ以上動かしても絞れないとき（最大情報量 0.05 ビット未満）はそう表示し、`--run` もそこで止める
- 呼び出し元の推定: 関数名だけでなく、import したライブラリの呼び出し（`json.load` など）、入れ子の関数を囲む関数の外からの呼び出し、どのテストでも呼び出し先と一緒に実行されていない呼び出しを除く。クラスの呼び出しを `__init__` に対応づける。`suggest` のヒントでは 2〜3 ホップの呼び出し連鎖・共通の呼び出し元での分岐・無条件呼び出し先の分岐条件・早期脱出の条件を拾って具体化する
- ガード節（`if 条件: return` など、本体が必ず抜ける if）のあとのブロックの経路に、抜けなかった側の条件を記録する（Python・tree-sitter の全言語）。「早期 return を起こす入力」という一般的なヒントが、具体的な条件に置き換わる
- `suggest`: 3ブロック以上の組に「1本で組を2つに割るテスト」（cuts）を、直交する分割利得と具体ヒントを優先して出す。10ブロック以上の組は Markdown で関数ごとの要約と先頭10ブロック・cuts だけを表示する。少数の広いテストだけが通す大きな組には、直接テストすると分かれやすい関数を示す
- `collect --merge MATRIX`（MCP の `merge`）: 指定したテストだけ流して既存の行列に足す。元の行列を取ったあとにソースが変わっていたら `stale_sources` で知らせる
- pytest アダプタ: Python 3.12 以上では `sys.monitoring`（`DISABLE` つき）と安全なインプロセス実行・AST `seg()` 高速化で収集を高速化（`KIRIWAKE_COV_BACKEND=coverage` で coverage.py に切り替え可）。失敗したテストのトレースバックを `tests[].trace` に記録し、`localize` / `rank` ではベータ二項（Barinel 型）尤度・トレースバック深さ重み・`--changed-since` で順位付けと同点崩しを行う
- `kiriwake probe`: AST ベースの変異生成（コメント・文字列を除外、連鎖比較対応、1ブロック最大 `--max-per-block 2` 件）と `fork` ベースの常駐ワーカー（メモリ上でのコード差し替え・並列実行・既定 `--top 0` で全ブロック走査）で、テストが実行しているのに結果を確かめていない箇所を高速に探す（Python / pytest）
- `metrics` に `unreached_blocks`（どのテストも通らないブロックの数）
- `kiriwake probe` を Rust・Go・JavaScript・TypeScript に広げた（共通の変異生成 `kiriwake.mutate`）。比較の反転・`&&`/`||`・`true`/`false`・`+ 1`/`- 1`・`if` 条件の先頭の `!` を外す変更を、tree-sitter の構文木の上で演算子だけに当て、構文が通るものだけを使う（コメント・文字列は変えない）。Python 以外（と pytest 以外のアダプタ）は、ファイルを書き換えてアダプタの `only` でそのブロックを通るテストだけを流し、元に戻す。ビルドできなかった変更は「気づかれた」に数えず invalid として記録し、次の変更を試す（JSON に `invalid` / `invalid_mutations`、ブロックごとの `invalid`）
- `kiriwake probe`（Rust）: 変更1件ごとのテスト実行に、Python と同じ見積もり（そのブロックを通るテストの記録時間の10倍＋3秒、最短5秒）の打ち切りを掛ける。ビルド時間は数えない。これまでは全体用の `timeout`（既定1800秒）をそのまま使い、テストを止まらなくする変更1件で最大30分待っていた。打ち切られた変更は「気づかれた」に数える（Go・JavaScript は1コマンドでビルドとテストを兼ねるので、従来どおり `timeout` のみ）
- テスト実行が打ち切られたとき（と Ctrl+C のとき）、テストランナーだけでなく、テストが自分で起動したプロセスもまとめて止める（POSIX ではテストを別のプロセスグループで走らせる）。これまでは、ハングしたテストの子プロセスが残り続けた
- Linux では、テスト実行の間 kiriwake を `PR_SET_CHILD_SUBREAPER` にし、テストが止めずに残したプロセス（`setsid` で別セッションに移したものも含む）を引き取って、実行の終わりに止めて回収する。実行前から kiriwake の子だったプロセスには触れない
- `kiriwake probe`（Rust）: 演算子を反転できない行にも変更を入れる。`Some(..)` を `None` に、`.min(` と `.max(` を入れ替え、1行の文（関数呼び出し・代入・`return`・`break`・`continue`・`f()?`）を消す（`sleep(..)` の呼び出しは消さない。ポーリングの待ちを消しても結果は変わらず、テストの穴でないのに「確かめていない」と出るため）。同じブロックでは、演算子を反転できる行を先に試す。文を消しても気づかれなかっただけのブロックは「確度が低いもの」として最後に分けて並べる（JSON の `weak: true` と `unchecked_weak`。oritakuai で無作為に読んだ10件では、文の削除で出た8件中4件が、テストで確かめようのない変更だった）。故障注入ベンチ（`bench/mutation.py`）の変異の集合は変えない（`line_candidates(..., extended=True)` のときだけ加わる）
- `localize` / `rank` / `next`: 同点の最後の手がかりに「失敗したテストが、そのブロックのファイルの行を何本実行したか」を加えた（Rust の `mod tests` のように同じファイルにあるテストコードの行も数える）。失敗したテストが測っているブロックを1つも実行していないとき（テストの子プロセスがシグナルで落ちてカバレッジが残らなかった場合など）、`localize` は空の一覧の代わりに、そのファイルのブロックを並べて理由を書く（JSON に `by_file_only`）。`next` の事後分布も同じときは、そのファイルのブロックだけを原因の候補にする（それまでは全ブロックが候補で、壊したブロックが oritakuai の1件で 153.5 位だった。同じ行列で 5 位）
- `BuildError`（`CollectError` の下位クラス）: `cargo test --no-run` の失敗、`go test` の `[build failed]` / `[setup failed]`、Jest の構文・型エラーによる読み込み失敗で投げる。終了コードとメッセージは従来どおり
- cargo アダプタ: テスト一覧を取るときの計測つきバイナリが、パッケージ直下に `default_*.profraw` を残していたのを直した
- 故障注入ベンチマーク（`bench/mutation.py`）が `.rs` / `.go` / `.js` / `.ts` / `.tsx` も壊せるようになった。ビルドできなかった変異は `invalid` として記録し、件数 N に数えない。Python の変異の選び方と指標は変えていない

- Rust 対応: `cargo` アダプタ（`-C instrument-coverage` と llvm-tools でテストごとの行カバレッジ。cargo のプラグイン不要）と tree-sitter-rust によるブロック分割（match の腕、`let x = if ...`、impl のメソッド。テストコードは除外）
- `kiriwake next`: 落ちたあと、ベイズ事後分布のエントロピーで原因の不確かさを示し、次に動かす既存テスト（`--baseline`）と書くべきテストを期待情報量で並べる。`--run K` で実行して行列に追加
- メタモルフィック関係の提案: 境目・上限・値の入れ替え・フラグ・並び替え・無関係な要素の追加・比例。`suggest` の各組と `next` の書くべきテストに付く
- MCP ツール `kiriwake_next`
- AIエージェント向け skill（`skills/kiriwake/SKILL.md`、4言語のメタモルフィックテスト例）
- 全アダプタでテストIDを指定して一部だけ実行できる（`next --run` が使う）。`Matrix.merge`

## 0.1.0

最初の製品版。試作（`kiriwake/`）を言語に依存しない中核と、言語ごとのアダプタに分けて作り直した。

- マトリクス形式 `kiriwake.matrix/1` を定義（試作の形式も読める）
- ブロック分割: Python（ast）、JavaScript / TypeScript / TSX / Go（tree-sitter）、その他は行の並び
- アダプタ: pytest、Jest、Go、command（LCOV / Go cover profile）
- CLI: init / collect / suggest / localize / metrics / check / rank / ci / mcp
- 出力: Markdown（日本語・英語）、JSON、SARIF 2.1.0、GitHub のワークフローコマンド
- 品質ゲート（`[gate]`）と、変更ファイルへの絞り込み（`--changed-since`）
- MCP サーバ（依存なし、stdio）
- GitHub Action（composite）
