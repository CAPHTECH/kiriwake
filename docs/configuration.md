# 設定

プロジェクトのルートにある `kiriwake.toml`（または `.kiriwake.toml`）か、`pyproject.toml` の `[tool.kiriwake]` を読みます。どれもなければすべて既定値です。コマンドラインの指定が設定ファイルより優先されます。知らないキーがあると、打ち間違いに気づけるよう終了コード 2 で止まります。

`kiriwake init` で、テストの種類を判定した雛形を書けます。

```toml
adapter = "pytest"            # pytest | jest | go | cargo | command（省略時は自動判定）
source = ["src"]              # 計測する対象（ルートからの相対）
include = []                  # 分析するファイルをこのglobに限る
exclude = ["*/migrations/*"]  # 除外するglob（既定の除外に追加）
use_default_excludes = true   # テストファイル・node_modules・vendor などを除外する既定
test_args = ["-x"]            # テストランナーに渡す追加の引数
matrix = ".kiriwake/matrix.json"
lang = "ja"                   # ja | en
timeout = 1800                # テスト実行全体の秒数
base_env = "jsdom"            # Jest のみ: 元にするテスト環境（node / jsdom / モジュール名）

[command]                     # adapter = "command" のとき（jobs は go・cargo でも使う）
list = "..."                  # テストIDを1行に1つ出すコマンド
run = "... {test} ... {coverage_file}"   # 1テストを実行してカバレッジを書くコマンド
format = "lcov"               # lcov | gocover
jobs = 4                      # 並列数（0 = CPU数）

[gate]                        # kiriwake ci が失敗（終了コード 1）にする上限
max_ambiguous_groups = 20             # 2ブロック以上の組の数
max_largest_group = 8                 # 最大の組の大きさ
max_blocks_in_ambiguous_groups = 60   # 組に入っているブロックの合計
min_ddu = 0.4                         # DDU の下限
max_groups_in_changed_files = 0       # --changed-since で変更したファイルに関わる組の数
```

## 自動判定の順序

1. `go.mod` があれば `go`
2. `package.json` に jest があるか `jest.config.*` があれば `jest`
3. `pytest.ini` / `conftest.py` / `pyproject.toml` の pytest 設定 / `test_*.py` があれば `pytest`

## 指標

- **組（group）**: まったく同じテストの集合に実行されるブロックのまとまり。2ブロック以上の組は、そこにバグがあってもテスト結果からは区別できません。
- **DDU**: 密度 × 多様性 × 一意性（Perez ら 2017）。0〜1 で高いほど診断しやすいテスト群です。絶対値より、PR 前後の差を見るのに向いています。

## 言語

`--lang`、設定の `lang`、環境変数 `KIRIWAKE_LANG`、`LANG`（`ja` で始まれば日本語）の順に決まり、どれもなければ英語です。エラーメッセージは現在英語のみです。
