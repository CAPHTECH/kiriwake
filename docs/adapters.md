# アダプタ（言語・テストフレームワーク）

アダプタは「テストを流して、テストごとにどの行を通ったか」をマトリクスにする部分です。分析（ブロック分割・組・提案）は言語に依存しない中核が行います。

## pytest（Python）

```bash
pip install "kiriwake[python]"   # coverage と pytest
kiriwake collect                  # = python -m pytest -p kiriwake.adapters.pytest_plugin ...
kiriwake collect -- tests/unit -k checkout   # -- の後ろは pytest にそのまま渡る
```

coverage.py の動的コンテキストで、1回のテスト実行でテストごとの行を記録します。xfail は skipped、teardown の失敗は error として扱います。`source` を省略するとルート全体を計測します（`kiriwake init` は `src/` やパッケージのディレクトリを推測して書きます）。

## Jest（JavaScript / TypeScript）

```bash
pip install "kiriwake[treesitter]"
kiriwake collect
```

プロジェクトの `node_modules/.bin/jest`（なければ `npx --no-install jest`）を、kiriwake 同梱のテスト環境で実行します。テスト環境は istanbul の文カウンタをテストの開始と終了で差分し、テストごとの行を取ります。そのため `--coverageProvider=babel` で動かします（v8 プロバイダでは取れません）。

- テストID: `test/checkout.test.js::describe名 > テスト名`
- jsdom などを使うプロジェクトは `base_env = "jsdom"`（既定は node。Jest 設定の testEnvironment は使われないので、ここで指定します）
- TypeScript: 構文解析は対応済み。ts-jest や babel で TS を変換しているプロジェクトでの収集は未確認です。
- Vitest は未対応です。`command` アダプタで1テストずつ LCOV を出すことはできます。

## Go

```bash
pip install "kiriwake[treesitter]"
kiriwake collect
```

`go test -list` でテストを列挙し、テストごとに `go test -run '^名前$' -coverprofile ... -coverpkg ...` を並列に実行します。テストID は `パッケージ::TestName`。サブテスト（`t.Run`）は親テスト単位で記録します。

## cargo（Rust）

```bash
pip install "kiriwake[treesitter]"
rustup component add llvm-tools-preview   # llvm-profdata と llvm-cov（PATH にあればそれでも可）
kiriwake collect
kiriwake collect -- --workspace            # -- の後ろは cargo test に渡る（-p クレート名 なども可）
```

cargo のプラグインは不要です。`RUSTFLAGS="-C instrument-coverage"` でテストバイナリを1回だけビルドし（ビルド先は `target/kiriwake/` なので普段のビルドキャッシュを壊しません）、`--list` でテストを列挙して、テストごとに `--exact` で別プロセス実行します。各テストのプロファイルを `llvm-profdata` と `llvm-cov export -format=lcov` で行カバレッジにします。

- テストID: `ターゲット名::テストのパス`。統合テスト `tests/checkout.rs` の `coupons` は `checkout::coupons`、`src/lib.rs` の `mod tests` の `member_ranks` は `shop::tests::member_ranks`
- `#[test]`・`#[cfg(test)]`・`mod tests` の中はテストコードとして分析から外します
- `match` の腕、`let x = if ... else ...`、`impl` のメソッド（`Item.new` のように型名つき）もブロックに分けます
- `#[ignore]` のテストは skipped。並列数は `[command] jobs` で変えられます

## command（その他の言語）

テストの一覧を出すコマンドと、1テストを流してカバレッジファイルを書くコマンドを設定すれば、どの言語でも使えます。カバレッジは LCOV（多くの言語のツールが出せる形式）か Go の cover profile を読みます。ブロック分割は、tree-sitter の定義がない言語では「同じテストに実行される隣り合った行」の近似になり、結果に `exact: false` と付きます。

`{test}` はテストID、`{test_regex}` はテストIDを正規表現にした `^...$`、`{coverage_file}` は書き出し先です。`{test}` と `{test_regex}` はシェル用に引用済みなので、さらに引用符で囲まないでください。

### 例: Python を coverage.py の LCOV で（動作確認済み）

```toml
adapter = "command"
source = ["shop"]
[command]
list = "python -m pytest --collect-only -q | grep '::'"
run = "python -m coverage run --data-file={coverage_file}.data --source=shop -m pytest -q {test} && python -m coverage lcov --data-file={coverage_file}.data -o {coverage_file} -q"
format = "lcov"
```

### 例: Node の組み込みテストランナー + c8（未確認の設定例）

```toml
adapter = "command"
[command]
list = "node scripts/list-tests.js"
run = "npx c8 --reporter=lcovonly --report-dir=$(dirname {coverage_file}) node --test --test-name-pattern={test_regex} && mv $(dirname {coverage_file})/lcov.info {coverage_file}"
format = "lcov"
```

## 手で作ったマトリクス

テスト実行の仕組みを持ち込めない場合は、[マトリクス形式](matrix-format.md)の JSON を自分で書き出し、`kiriwake suggest path/to/matrix.json` のように渡せます。
