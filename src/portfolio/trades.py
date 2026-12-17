"""取引履歴CSVの読み込み、計画との対応づけ、保有数量の照合。"""

import csv
import io
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .models import Issue, Plan, Snapshot, Trade

JST = timezone(timedelta(hours=9))
COLUMNS = ("銘柄名", "銘柄コード", "口座区分", "取引区分", "約定日", "数量", "約定価格")
ACCOUNTS = {"特定": "特定", "一般": "一般", "非税": "NISA"}
MARGIN = re.compile(r"(新規|返済)（.+）(買|売)")
IGNORED = re.compile(r".*配当|源泉徴収（.+）|税額還付（.+）")

Row = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class History:
    trades: list[Trade]
    # 各CSVが対象とする期間（最初の約定日、ダウンロード日）
    periods: list[tuple[date, date]]

    def covers(self, start: date, end: date) -> bool:
        reached, found = start, False
        for first, last in sorted(self.periods):
            if first <= reached:
                reached, found = max(reached, last), True
        return found and reached >= end


def load_history(paths: Iterable[Path]) -> tuple[History, list[Issue]]:
    merged: Counter[Row] = Counter()
    origin: dict[Row, str] = {}
    periods: list[tuple[date, date]] = []
    issues: list[Issue] = []
    for path in sorted(paths):
        try:
            rows = _read_rows(path)
            dates = [_date(dict(row)["約定日"]) for row in rows]
        except (ValueError, csv.Error) as error:
            issues.append(Issue("error", path.name, f"読み込めません: {error}"))
            continue
        # 取引番号がないため、期間が重なるCSVでは同じ行の件数の最大値を採用する
        merged |= rows
        for row in rows:
            origin.setdefault(row, path.name)
        if dates:
            periods.append((min(dates), _downloaded_on(path) or max(dates)))

    trades: list[Trade] = []
    for row, count in merged.items():
        try:
            trade = _to_trade(dict(row))
        except ValueError as error:
            issues.append(Issue("error", origin[row], str(error)))
            continue
        if trade:
            trades += [trade] * count
    trades.sort(key=lambda trade: (trade.traded_on, trade.code))
    return History(trades, periods), issues


def _read_rows(path: Path) -> Counter[Row]:
    reader = csv.DictReader(io.StringIO(path.read_bytes().decode("cp932")), strict=True)
    missing = [name for name in COLUMNS if name not in (reader.fieldnames or [])]
    if missing:
        raise ValueError(f"列がありません: {', '.join(missing)}")
    rows: Counter[Row] = Counter()
    for row in reader:
        if None in row or None in row.values():
            raise ValueError(f"{reader.line_num}行目の列数が見出しと合いません")
        rows[tuple(row.items())] += 1
    return rows


def _downloaded_on(path: Path) -> date | None:
    match = re.search(r"_(\d{8})\d{6}", path.name)
    return datetime.strptime(match[1], "%Y%m%d").date() if match else None


def _date(text: str) -> date:
    return datetime.strptime(text, "%Y/%m/%d").date()


def _to_trade(row: dict[str, str]) -> Trade | None:
    """現物の株数が変わらない行は None を返す。"""
    kind = row["取引区分"]
    if MARGIN.fullmatch(kind) or IGNORED.fullmatch(kind):
        return None
    # 現引・現渡は実際のCSVで表記を確認できていないため、部分一致で判定する
    if kind == "株式現物買" or "現引" in kind:
        side = "buy"
    elif kind == "株式現物売" or "現渡" in kind:
        side = "sell"
    else:
        raise ValueError(f"未対応の取引区分です: {kind}（{row['約定日']} {row['銘柄名']}）")
    if row["口座区分"] not in ACCOUNTS:
        raise ValueError(f"未対応の口座区分です: {row['口座区分']}（{row['約定日']} {row['銘柄名']}）")
    price = row["約定価格"].replace(",", "")
    return Trade(
        code=row["銘柄コード"],
        name=row["銘柄名"],
        account=ACCOUNTS[row["口座区分"]],
        side=side,
        traded_on=_date(row["約定日"]),
        quantity=int(row["数量"].replace(",", "")),
        price=None if price in ("", "－") else float(price),
    )


@dataclass(frozen=True)
class Execution:
    """計画の注文と約定の比較。planned が 0 の場合は計画にない売買。"""

    code: str
    account: str
    side: str
    planned: int
    limit_price: float | None
    filled: int
    average_price: float | None
    last_traded_on: date | None


def match_plan(plan: Plan, trades: Iterable[Trade]) -> list[Execution]:
    if plan.status not in ("approved", "executed") or not plan.approved_on:
        return []
    end = plan.closed_on or date.max
    filled: dict[tuple, list[Trade]] = defaultdict(list)
    for trade in trades:
        if plan.approved_on <= trade.traded_on <= end:
            filled[trade.code, trade.account, trade.side].append(trade)
    ordered: dict[tuple, list] = defaultdict(list)
    for order in plan.orders:
        ordered[order.code, order.account, order.side].append(order)

    result = []
    for key in [*ordered, *(key for key in filled if key not in ordered)]:
        orders, fills = ordered.get(key, []), filled.get(key, [])
        quantity = sum(trade.quantity for trade in fills)
        priced = bool(fills) and all(trade.price is not None for trade in fills)
        limits = {order.limit_price for order in orders}
        result.append(
            Execution(
                *key,
                planned=sum(order.quantity for order in orders),
                # 同じ銘柄に指値の違う注文が複数ある場合は、1つの値で表せない
                limit_price=limits.pop() if len(limits) == 1 else None,
                filled=quantity,
                average_price=sum(t.quantity * t.price for t in fills) / quantity if priced else None,
                last_traded_on=max((trade.traded_on for trade in fills), default=None),
            )
        )
    return result


def reconcile(before: Snapshot, after: Snapshot, history: History) -> list[str]:
    """2時点の保有数量の差が、その間の売買で説明できない銘柄を返す。"""
    start, end = (s.as_of.astimezone(JST).date() for s in (before, after))
    if not history.covers(start, end):
        return [f"{start} から {end} までの取引履歴CSVがそろっていないため、数量を照合できません"]

    old = {(h.code, h.account): h.quantity for h in before.holdings}
    new = {(h.code, h.account): h.quantity for h in after.holdings}
    certain: Counter = Counter()
    uncertain: dict[tuple, list[int]] = defaultdict(list)
    for trade in history.trades:
        key = (trade.code, trade.account)
        change = trade.quantity if trade.side == "buy" else -trade.quantity
        if start < trade.traded_on < end:
            certain[key] += change
        elif trade.traded_on in (start, end):
            # CSVに時刻がなく、取得の前後どちらの売買か分からない
            uncertain[key].append(change)

    messages = []
    for key in sorted(old.keys() | new.keys() | certain.keys() | uncertain.keys()):
        possible = {old.get(key, 0) + certain[key]}
        for change in uncertain[key]:
            possible |= {quantity + change for quantity in possible}
        actual = new.get(key, 0)
        if actual not in possible:
            expected = old.get(key, 0) + certain[key] + sum(uncertain[key])
            messages.append(
                f"{key[0]}（{key[1]}）の数量が取引履歴と合いません: 計算 {expected}株、保有 {actual}株"
                "（当日の売買の未反映、株式分割・併合などの可能性）"
            )
    return messages
