# マトリクス形式 `kiriwake.matrix/1`

「どのテストがどの行を実行したか」と各テストの結果を表す JSON です。kiriwake の各アダプタが書き出し、`suggest` などすべての分析コマンドが読みます。自前のツールで書き出せば、kiriwake のアダプタがない環境でも分析だけ使えます。

```json
{
  "schema": "kiriwake.matrix/1",
  "tool": {"name": "kiriwake", "version": "0.1.0"},
  "adapter": "pytest",
  "root": "/abs/path/to/project",
  "created_at": "2026-12-04T03:40:00Z",
  "meta": {},
  "tests": [
    {"id": "tests/test_a.py::test_one", "outcome": "passed", "duration": 0.01},
    {"id": "tests/test_a.py::test_two", "outcome": "failed"}
  ],
  "files": {
    "src/a.py": {
      "lines": {"3": [0, 1], "4": [1]},
      "executable": [3, 4, 5]
    }
  }
}
```

- `schema`（必須）: `kiriwake.matrix/1`
- `root`: ソースを読むときの基準。分析時に `--root` で上書きできます（別のマシンで作ったマトリクスを読む場合）。
- `tests`（必須）: テストの配列。`outcome` は `passed` / `failed` / `error` / `skipped`。分析に使うのは `passed` と `failed` だけです。
- `files`（必須）: ルートからの相対パス（`/` 区切り）をキーに、
  - `lines`: 行番号（文字列）→ その行を実行したテストの `tests` 配列での位置
  - `executable`（任意）: 実行可能な行。言語の構文解析がない場合のブロック分割に使います
- `tests[].trace`（任意）: 失敗したテストの例外が通った計測対象の行（`"相対パス:行"` の配列、内側が後ろ）。`localize` と `rank` は、同じ点数のブロックのうちここに含まれるもの（より内側のフレームを優先）を先に並べます。pytest アダプタが記録します。
- `meta.sources`（任意）: 計測したファイルの内容のハッシュ。`collect --merge` が、元の行列を取ったあとにコードが変わったかを判定するのに使います。
- `duration`、`meta`、`tool`、`created_at` は任意です。

試作版の形式（`{"files": {絶対パス: {行: [テストID]}}, "outcomes": {...}}`）も読めます。
