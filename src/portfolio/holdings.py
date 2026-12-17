"""MONEX MCP Serverの応答から保有リストを読み込む。"""

import json
from datetime import datetime
from pathlib import Path

from .models import Holding, Issue, Snapshot

JP_STOCKS = "get-jp-stock-positions"
ACCOUNTS = {"TOKUTEI": "特定", "IPPAN": "一般", "NISA": "NISA"}


def load_snapshot(path: Path) -> tuple[Snapshot, list[Issue]]:
    """読み込めない場合は ValueError、KeyError、TypeError のいずれかを送出する。"""
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    summary = raw["accountSummary"]["data"]
    responses = raw["positionResponses"]
    pages = responses[JP_STOCKS]
    issues: list[Issue] = []

    def warn(message: str) -> None:
        issues.append(Issue("warning", path.name, message))

    if not pages or pages[-1]["pagination"]["hasMore"]:
        issues.append(Issue("error", path.name, "日本株の続きのページが取得されていません"))

    holdings: list[Holding] = []
    seen: set[tuple[str, str]] = set()
    for item in (item for page in pages for item in page["data"]):
        category = item["accountCategory"]
        if category not in ACCOUNTS:
            raise ValueError(f"未対応の口座区分です: {category}")
        detail = item.get("detail") or {}
        holding = Holding(
            code=str(item["productCode"]),
            name=item["productName"],
            account=ACCOUNTS[category],
            quantity=int(item["quantity"]),
            average_price=detail.get("averagePriceInJpy"),
            market_price=detail.get("marketPriceInJpy"),
            market_value=item["marketValueInJpy"],
            profit_loss=item["unrealizedProfitLossInJpy"],
        )
        if holding.average_price is None:
            warn(f"{holding.code} の平均取得単価がありません（detailLevel を full にして取得してください）")
        key = (holding.code, holding.account)
        if key in seen:
            issues.append(Issue("error", path.name, f"{holding.code}（{holding.account}）が重複しています"))
            continue
        seen.add(key)
        holdings.append(holding)

    buying_power = summary["buyingPowerInJpy"]
    total = summary["totalMarketValueInJpy"]
    difference = total - buying_power - _market_value(responses)
    if abs(difference) > 1:
        warn(f"評価額と買付余力の合計が口座全体の金額と {difference:+,.0f}円 合いません（取得漏れの可能性）")

    as_of = datetime.fromisoformat(raw["retrievedAt"])
    if as_of.tzinfo is None:
        raise ValueError("retrievedAt に時差（+09:00 など）がありません")
    return Snapshot(path.name, as_of, buying_power, holdings), issues


def _market_value(responses: dict) -> float:
    total = 0.0
    for response in responses.values():
        for page in response if isinstance(response, list) else [response]:
            data = page.get("data") or []
            if isinstance(data, dict):  # 貴金属は一覧ではなく合計額で返る
                total += data.get("totalMarketValueInJpy", 0)
            else:
                total += sum(item.get("marketValueInJpy", 0) for item in data)
    return total
