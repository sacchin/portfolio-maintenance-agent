"""閲覧画面。起動: uv run python -m streamlit run src/portfolio/app.py"""

import re
from datetime import date

import pandas as pd
import streamlit as st

from portfolio import tables
from portfolio.repository import SAMPLE_DIR, Dataset, Document, data_directory, load
from portfolio.trades import JST
from portfolio.validate import check

PRICE = st.column_config.NumberColumn(format="localized")
PERCENT = st.column_config.NumberColumn(format="%+.1f%%")
SHARE = st.column_config.NumberColumn(format="%.1f%%")
FORMATS = {
    "取得時の株価": PRICE, "購入検討価格": PRICE, "判定時の株価": PRICE, "平均取得単価": PRICE,
    "評価額": PRICE, "評価損益": PRICE, "数量": PRICE, "予定数量": PRICE, "約定数量": PRICE,
    "指値": PRICE, "平均約定価格": PRICE,
    "検討価格まで": PERCENT, "下落率（弱気）": PERCENT, "構成比": SHARE, "購入後の比率": SHARE,
} | {
    # 3つ並べても画面に収まるよう、見出しを短くする
    f"期待収益（{case}）": st.column_config.NumberColumn(f"収益 {case}", format="%+.1f%%", help="評価期間の期待収益（配当込み）")
    for case in ("弱気", "基本", "強気")
}


def show_table(rows: list[dict], empty: str) -> None:
    if not rows:
        st.info(empty)
        return
    frame = pd.DataFrame(rows)
    config = {name: FORMATS[name] for name in frame.columns if name in FORMATS}
    st.dataframe(frame, hide_index=True, width="stretch", height="content", column_config=config, placeholder="－")


def show_body(text: str) -> None:
    # Streamlitは $…$ を数式、~…~ を取り消し線として扱うため、文字として表示させる
    text = text.replace("$", r"\$").replace("~", r"\~")
    st.markdown(re.sub(r"^## ", "#### ", text, flags=re.MULTILINE))


def show_memo(documents: list[Document], key: str) -> None:
    if not documents:
        return
    names = {document.meta.code: f"{document.meta.code} {document.meta.name}" for document in documents}
    code = st.selectbox(
        "投資メモを読む", list(names), index=None, format_func=names.get, placeholder="銘柄を選ぶ", key=key
    )
    if code:
        with st.container(border=True):
            show_body(next(document.body for document in documents if document.meta.code == code))


def show_issues(data: Dataset) -> None:
    issues = check(data, date.today())
    if not issues:
        return
    errors = [issue for issue in issues if issue.level == "error"]
    with st.expander(f"確認が必要な項目: エラー {len(errors)}件、注意 {len(issues) - len(errors)}件", expanded=bool(errors)):
        for issue in sorted(issues, key=lambda issue: issue.level != "error"):
            (st.error if issue.level == "error" else st.warning)(f"{issue.file}: {issue.message}")


def price_note(data: Dataset) -> str:
    if not data.snapshots:
        return "保有リストがないため、株価と期待収益は表示できません。"
    as_of = data.snapshots[-1].as_of.astimezone(JST)
    return (
        f"株価は {as_of:%Y-%m-%d %H:%M} に取得した保有リストの値で、最新ではありません。保有していない銘柄の株価は表示しません。"
        "期待収益は、その株価で買った場合の評価期間全体の収益率（配当込み、税・コスト控除前）です。"
    )


def interests_page(data: Dataset) -> None:
    options = ["未審査", "合格", "不採用", "すべて"]
    chosen = st.segmented_control("審査結果", options, default="未審査", required=True)
    rows = [row for row in tables.interest_rows(data.interests) if chosen in ("すべて", row["審査結果"])]
    show_table(rows, "該当する銘柄はありません。interests.csv に追加すると表示されます。")


def watch_page(data: Dataset) -> None:
    excluded = st.toggle("除外した銘柄を表示")
    documents = [d for d in data.memos if d.meta.status == ("excluded" if excluded else "watch")]
    left, right = st.columns(2)
    grades = left.multiselect("区分", ["A", "B"], format_func=tables.GRADES.get, placeholder="すべて")
    sectors = right.multiselect("業種", sorted({d.meta.sector for d in documents}), placeholder="すべて")
    documents = [
        d for d in documents
        if (not grades or d.meta.grade in grades) and (not sectors or d.meta.sector in sectors)
    ]
    documents.sort(key=lambda d: (d.meta.rank or 0, d.meta.code))
    show_table(tables.watch_rows(documents, tables.latest_holdings(data)), "該当する銘柄はありません。")
    st.caption(price_note(data))
    show_memo(documents, "watch_memo")


def candidates_page(data: Dataset) -> None:
    documents = sorted((d for d in data.memos if d.meta.status == "candidate"), key=lambda d: d.meta.rank)
    show_table(tables.candidate_rows(documents, tables.latest_holdings(data)), "購入候補はありません。")
    if documents:
        st.caption("株価と収益率は、購入候補と判断したときの値です。売買の前に最新の株価と開示を確認してください。")
    show_memo(documents, "candidate_memo")


def holdings_page(data: Dataset) -> None:
    if not data.snapshots:
        st.info("保有リストがありません。mcp-result フォルダに保存すると表示されます。")
        return
    snapshots = data.snapshots[::-1]
    index = st.selectbox(
        "取得日時", range(len(snapshots)),
        format_func=lambda i: f"{snapshots[i].as_of.astimezone(JST):%Y-%m-%d %H:%M}{'（最新）' if i == 0 else ''}",
    )
    snapshot = snapshots[index]
    columns = st.columns(3)
    columns[0].metric("評価額の合計", f"{sum(h.market_value for h in snapshot.holdings):,.0f}円")
    columns[1].metric("評価損益の合計", f"{sum(h.profit_loss for h in snapshot.holdings):+,.0f}円")
    columns[2].metric("買付余力", f"{snapshot.buying_power:,.0f}円")
    memos = {document.meta.code: document.meta for document in data.memos}
    show_table(tables.holding_rows(snapshot, memos, with_returns=index == 0), "保有銘柄はありません。")
    st.caption(
        "現物株だけの値で、信用取引のヘッジは含みません。構成比は現物株の評価額に占める割合です。"
        + (price_note(data) if index == 0 else "過去の保有リストでは、期待収益を表示しません。")
    )
    held = {holding.code for holding in snapshot.holdings}
    show_memo([document for document in data.memos if document.meta.code in held], "holding_memo")


def plans_page(data: Dataset) -> None:
    rows = tables.plan_rows(data)
    show_table(rows, "入れ替え計画はありません。")
    if not rows:
        return
    documents = {document.meta.id: document for document in data.plans}
    chosen = st.selectbox("計画の詳細", [row["計画"] for row in rows])
    document = documents[chosen]
    st.subheader("注文と約定")
    show_table(tables.execution_rows(document, data), "この計画に注文はありません。")
    if document.meta.status in ("approved", "executed") and not tables.history_covers(document, data, date.today()):
        st.warning("売買期間の取引履歴CSVがそろっていないため、約定が表示されていない可能性があります。")
    with st.container(border=True):
        show_body(document.body)


PAGES = {
    "気になった銘柄": interests_page,
    "監視銘柄": watch_page,
    "購入候補": candidates_page,
    "保有リスト": holdings_page,
    "入れ替え計画": plans_page,
}


def main() -> None:
    st.set_page_config(page_title="ポートフォリオ", layout="wide")
    try:
        directory = data_directory()
    except FileNotFoundError as error:
        st.error(str(error))
        return
    data = load(directory)
    page = st.sidebar.radio("画面", list(PAGES), index=1)
    st.sidebar.button("ファイルを読み直す")  # 押すと画面全体が再実行され、最新の内容になる
    st.sidebar.caption(f"データ: {directory}")
    if directory == SAMPLE_DIR:
        st.info("架空のサンプルデータを表示しています。")
    st.title(page)
    show_issues(data)
    PAGES[page](data)


main()
