# portfolio-maintenance-agent

株式ポートフォリオの銘柄リスト、投資メモ、入れ替え計画をテキストファイルで管理するためのツールです。閲覧画面、検証コマンド、AIへの依頼文からなります。

- [運用手順](docs/workflow.md)
- [設計](docs/design.md)

## 準備

[uv](https://docs.astral.sh/uv/) を導入し、次を実行します。

```
uv sync
```

## 閲覧画面

次を実行すると、ブラウザで開きます。終了するときは、実行した画面で Ctrl+C を押します。

```
uv run python -m streamlit run src/portfolio/app.py
```

このPCからだけ接続できます。ファイルを変更した後は「ファイルを読み直す」を押してください。

## データフォルダ

実データは `portfolio-data/` に置きます。このフォルダはGitの管理対象外です。形式は [設計](docs/design.md) を、記入例は `sample-data/`（架空データ）を参照してください。

別の場所に置く場合は、環境変数 `PORTFOLIO_DATA_DIR` で指定します。

## AIへの依頼

デスクトップアプリのAIに、このリポジトリのフォルダへのアクセスを許可し、依頼文のファイルを指定します。

| 依頼文 | 使うとき | 依頼の例 |
|---|---|---|
| [1-screening.md](prompts/1-screening.md) | 気になった銘柄を追加した後 | `prompts/1-screening.md を読んで実行して` |
| [2-memo.md](prompts/2-memo.md) | 審査の後、または保有銘柄のメモがないとき | `prompts/2-memo.md を読んで、0001 と 0002 を対象に実行して` |
| [3-update.md](prompts/3-update.md) | 月次、決算、イベント | `prompts/3-update.md を読んで、月次更新を実行して` |
| [4-candidate.md](prompts/4-candidate.md) | 急落、購入検討価格への到達、決算 | `prompts/4-candidate.md を読んで実行して。きっかけはTOPIXの急落` |
| [5-holdings.md](prompts/5-holdings.md) | 計画を作る直前と、売買の後 | `prompts/5-holdings.md を読んで、売買後の取得として実行して` |
| [6-plan.md](prompts/6-plan.md) | 購入候補が出たとき、または上限を超えたとき | `prompts/6-plan.md を読んで実行して。きっかけはTOPIXの急落` |

期待収益や上限比率などの基準値は [common.md](prompts/common.md) にまとめています。

## 検証

ファイルを追加・変更したら実行します。

```
uv run python -m portfolio.validate
uv run python -m portfolio.validate --data-dir sample-data
```

エラーがあると終了コードは1になります。注意だけの場合は0です。

## テスト

```
uv run python -m pytest
```
