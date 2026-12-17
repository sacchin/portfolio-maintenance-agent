"""画面の表に出す行の組み立て。表示の仕方は app.py が決める。"""

from datetime import date

from .models import Holding, Interest, Memo, Snapshot, returns_at
from .repository import Dataset, Document
from .trades import Execution, match_plan

RESULTS = {None: "未審査", "passed": "合格", "rejected": "不採用"}
GRADES = {"A": "A 価格待ち", "B": "B 改善確認待ち"}
PLAN_STATUS = {"draft": "下書き", "approved": "承認済み", "executed": "実行済み", "cancelled": "見送り"}
DECISIONS = {"hold": "維持", "add": "買い増し", "replace": "新規購入・入れ替え", "cash": "現金維持"}
SIDES = {"buy": "買い", "sell": "売り"}


def interest_rows(interests: list[Interest]) -> list[dict]:
    return [
        {
            "コード": item.code,
            "銘柄名": item.name,
            "追加日": item.added_on,
            "気になった理由": item.reason,
            "審査結果": RESULTS[item.result],
            "審査日": item.reviewed_on,
            "判定の理由": item.result_note,
        }
        for item in interests
    ]


def latest_holdings(data: Dataset) -> dict[str, Holding]:
    """証券コードごとの直近の保有。株価は口座によらず同じなので、どの口座の行でもよい。"""
    return {holding.code: holding for holding in data.snapshots[-1].holdings} if data.snapshots else {}


def watch_rows(documents: list[Document[Memo]], held: dict[str, Holding]) -> list[dict]:
    rows = []
    for memo in (document.meta for document in documents):
        holding = held.get(memo.code)
        price = holding.market_price if holding else None
        returns = returns_at(memo, price) if price else None
        fair = memo.fair_value
        rows.append(
            {
                "順位": memo.rank,
                "区分": GRADES.get(memo.grade, "除外"),
                "コード": memo.code,
                "銘柄名": memo.name,
                "保有": "保有中" if holding else "",
                "取得時の株価": price,
                "購入検討価格": memo.buy_below,
                "検討価格まで": (memo.buy_below / price - 1) * 100 if memo.buy_below and price else None,
                "期待収益（基本）": returns["base"] if returns else None,
                "適正価格（弱気 / 基本 / 強気）": f"{fair.bear:,g} / {fair.base:,g} / {fair.bull:,g}" if fair else None,
                "次回確認日": memo.next_review_on,
                "確認する内容": memo.excluded_reason or memo.next_review_reason,
                "業種": memo.sector,
                "更新日": memo.reviewed_on,
            }
        )
    return rows


def candidate_rows(documents: list[Document[Memo]], held: dict[str, Holding]) -> list[dict]:
    return [
        {
            "順位": memo.rank,
            "コード": memo.code,
            "銘柄名": memo.name,
            "期限": memo.candidate.expires_on,
            "保有": "保有中" if memo.code in held else "",
            "判定時の株価": memo.candidate.price,
            "株価の基準日": memo.candidate.price_as_of,
            "購入検討価格": memo.buy_below,
            "期待収益（基本）": memo.candidate.expected_return_pct,
            "下落率（弱気）": memo.candidate.downside_pct,
            "購入後の比率": memo.candidate.target_weight_pct,
            "候補にした日": memo.candidate.since,
        }
        for memo in (document.meta for document in documents)
    ]


def holding_rows(snapshot: Snapshot, memos: dict[str, Memo], with_returns: bool) -> list[dict]:
    """with_returns: 適正価格は今のメモの値なので、過去の保有リストでは計算しない。"""
    total = sum(holding.market_value for holding in snapshot.holdings)
    rows = []
    for holding in sorted(snapshot.holdings, key=lambda item: -item.market_value):
        memo = memos.get(holding.code)
        row = {
            "コード": holding.code,
            "銘柄名": holding.name,
            "口座": holding.account,
            "数量": holding.quantity,
            "平均取得単価": holding.average_price,
            "取得時の株価": holding.market_price,
            "評価額": holding.market_value,
            "評価損益": holding.profit_loss,
            "構成比": holding.market_value / total * 100 if total else None,
        }
        if with_returns:
            returns = returns_at(memo, holding.market_price) if memo and holding.market_price else None
            for case, label in (("bear", "弱気"), ("base", "基本"), ("bull", "強気")):
                row[f"期待収益（{label}）"] = returns[case] if returns else None
            row["次回確認日"] = memo.next_review_on if memo else None
        rows.append(row)
    return rows


def plan_rows(data: Dataset) -> list[dict]:
    return [
        {
            "計画": plan.id,
            "きっかけ": plan.trigger,
            "採用した案": DECISIONS[plan.decision],
            "状態": PLAN_STATUS[plan.status],
            "注文数": len(plan.orders),
            "承認日": plan.approved_on,
            "完了日": plan.closed_on,
        }
        for plan in sorted((document.meta for document in data.plans), key=lambda plan: plan.id, reverse=True)
    ]


def execution_rows(document: Document, data: Dataset) -> list[dict]:
    names = {memo.meta.code: memo.meta.name for memo in data.memos}
    names |= {trade.code: names.get(trade.code, trade.name) for trade in data.history.trades}
    plan = document.meta
    executions = match_plan(plan, data.history.trades) or [
        Execution(order.code, order.account, order.side, order.quantity, order.limit_price, 0, None, None)
        for order in plan.orders
    ]
    started = plan.status in ("approved", "executed")
    return [
        {
            "コード": item.code,
            "銘柄名": names.get(item.code),
            "口座": item.account,
            "売買": SIDES[item.side],
            "予定数量": item.planned,
            "約定数量": item.filled,
            "指値": item.limit_price,
            "平均約定価格": item.average_price,
            "最後の約定日": item.last_traded_on,
            "結果": _result(item) if started else "発注前" if plan.status == "draft" else "見送り",
        }
        for item in executions
    ]


def _result(item: Execution) -> str:
    if item.planned == 0:
        return "計画にない売買"
    if item.filled == 0:
        return "未約定"
    if item.filled < item.planned:
        return "一部約定"
    return "約定" if item.filled == item.planned else "予定より多い"


def history_covers(document: Document, data: Dataset, today: date) -> bool:
    """計画の売買期間が、手元の取引履歴CSVに収まっているか。"""
    plan = document.meta
    return not plan.approved_on or data.history.covers(plan.approved_on, plan.closed_on or today)
