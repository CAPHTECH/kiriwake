# CI での使い方

`kiriwake ci` は「テストを流して記録 → レポート → 品質ゲート」を1コマンドで行います。

```bash
kiriwake ci --changed-since origin/main --report kiriwake-report.md --sarif kiriwake.sarif
```

- `--changed-since REF`: REF からの変更ファイルに関わる組だけを注釈し、ゲートの `max_groups_in_changed_files` もそれで数えます。
- `--matrix FILE`: テストは別のステップで流し、記録済みのマトリクスだけ使う。
- `--no-gate`: 報告だけして失敗させない（導入初期向け）。
- 環境変数 `GITHUB_ACTIONS=true` のとき、PR の行への注釈を出し、`GITHUB_STEP_SUMMARY` にレポートを追記します。
- 終了コード 1 がゲート不合格、2 が設定の誤り、3 がテスト実行の失敗です。テストが落ちても収集はできるので、kiriwake はテストの失敗では止まりません（テストの合否は普段のテストジョブで見てください）。

## GitHub Actions

同梱の `action.yml`（composite action）を使います。ワークフローの例は [examples/github-workflow.yml](examples/github-workflow.yml)。

```yaml
- uses: actions/checkout@v4
  with: { fetch-depth: 0 }
- uses: actions/setup-python@v5
  with: { python-version: "3.12" }
- run: pip install -e . pytest          # プロジェクト自身のテスト依存
- uses: YOUR-ORG/kiriwake@<commit-sha>
  with:
    sarif: kiriwake.sarif
```

| 入力 | 既定 | 内容 |
|---|---|---|
| `working-directory` | `.` | プロジェクトのルート |
| `package` | （空） | kiriwake の pip 指定。空ならアクション自身のチェックアウトから入れる |
| `extras` | `all` | `python` / `treesitter` / `all` |
| `changed-since` | PR のベースブランチ | 比較する git ref |
| `gate` | `true` | `[gate]` の上限を超えたらジョブを失敗させる |
| `sarif` | （空） | SARIF の出力先。`github/codeql-action/upload-sarif` でコードスキャンに載せられる |
| `report` | `kiriwake-report.md` | Markdown レポートの出力先（PR コメント用） |
| `annotations` | `true` | PR の行に注釈を出す |
| `args` | （空） | テストランナーへの追加引数 |

Node や Go のプロジェクトでも、kiriwake 自体は Python で動くので `setup-python` が要ります（Node / Go のセットアップも普段どおり行ってください）。

導入の進め方の目安:

1. まず `gate: "false"` で数週間、注釈とサマリだけ出す
2. 現状の値を見て `[gate]` に少し余裕を持たせた上限を入れる
3. `max_groups_in_changed_files = 0` で「変更したコードに新しい区別できない組を作らない」を守る

## 他の CI

GitHub 以外では `kiriwake ci --report report.md --sarif kiriwake.sarif` を実行し、終了コードと成果物を使ってください。SARIF は GitLab や Azure DevOps などのコードスキャン表示にも読めます。
