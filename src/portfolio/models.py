"""データファイルの形式。アプリと検証コマンドで共有する。"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

Account = Literal["特定", "一般", "NISA"]
Side = Literal["buy", "sell"]


def _check_code(value: object) -> str:
    # YAMLで引用符を忘れると数値になり、先頭の0が失われるため、自動変換しない
    if not isinstance(value, str):
        raise ValueError('証券コードは "0000" のように引用符で囲んでください')
    if not re.fullmatch(r"[0-9A-Z]{4,5}", value):
        raise ValueError("証券コードは4～5桁の半角英大文字・数字で書いてください")
    return value


Code = Annotated[str, BeforeValidator(_check_code)]
Positive = Annotated[float, Field(gt=0)]
Quantity = Annotated[int, Field(gt=0)]


class Model(BaseModel):
    # 項目名の書き間違いを見逃さないよう、未定義の項目はエラーにする
    model_config = ConfigDict(extra="forbid")


class Interest(Model):
    """気になった銘柄リストの1行。"""

    code: Code
    name: str = Field(min_length=1)
    added_on: date
    reason: str | None = None
    result: Literal["passed", "rejected"] | None = None
    reviewed_on: date | None = None
    result_note: str | None = None

    @model_validator(mode="after")
    def _check_result(self):
        if self.result and not self.reviewed_on:
            raise ValueError("審査済みの銘柄には reviewed_on が必要です")
        if self.result == "rejected" and not self.result_note:
            raise ValueError("不採用の銘柄には result_note（理由）が必要です")
        return self


class FairValue(Model):
    bear: Positive
    base: Positive
    bull: Positive

    @model_validator(mode="after")
    def _check_order(self):
        if not self.bear <= self.base <= self.bull:
            raise ValueError("適正価格は 弱気 ≤ 基本 ≤ 強気 にしてください")
        return self


class Candidate(Model):
    """購入候補と判断したときの根拠。"""

    since: date
    price: Positive
    price_as_of: date
    expected_return_pct: float
    horizon_months: Quantity
    downside_pct: float
    target_weight_pct: Annotated[float, Field(gt=0, le=100)]
    expires_on: date


class Memo(Model):
    """投資メモの先頭部分。"""

    code: Code
    name: str = Field(min_length=1)
    sector: str = Field(min_length=1)
    status: Literal["watch", "candidate", "excluded"]
    grade: Literal["A", "B"] | None = None
    rank: Quantity | None = None
    fair_value: FairValue | None = None
    expected_dividends: Annotated[float, Field(ge=0)] | None = None  # 評価期間中の1株配当の合計
    buy_below: Positive | None = None
    reviewed_on: date
    next_review_on: date | None = None
    next_review_reason: str | None = None
    candidate: Candidate | None = None
    excluded_reason: str | None = None

    @model_validator(mode="after")
    def _check_status(self):
        required: list[str] = []
        if self.status == "excluded":
            required = ["excluded_reason"]
        else:
            required = ["grade", "rank", "next_review_on"]
            if self.excluded_reason:
                raise ValueError("excluded_reason は status が excluded のときだけ書きます")
        if self.status == "candidate":
            required.append("candidate")
        elif self.candidate:
            raise ValueError("candidate は status が candidate のときだけ書きます")
        if self.status == "candidate" or (self.status == "watch" and self.grade == "A"):
            required += ["fair_value", "buy_below"]
        if self.fair_value:
            required.append("expected_dividends")
        missing = [name for name in required if getattr(self, name) is None]
        if missing:
            raise ValueError(f"この状態・区分では次の項目が必要です: {', '.join(missing)}")
        return self


class Order(Model):
    code: Code
    side: Side
    quantity: Quantity
    limit_price: Positive | None = None
    account: Account


class Plan(Model):
    """入れ替え計画の先頭部分。"""

    id: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}-\d{2}$")
    status: Literal["draft", "approved", "executed", "cancelled"]
    trigger: str = Field(min_length=1)
    holdings_file: str
    approved_on: date | None = None
    closed_on: date | None = None
    decision: Literal["hold", "add", "replace", "cash"]
    orders: list[Order] = []

    @model_validator(mode="after")
    def _check_status(self):
        if self.status in ("approved", "executed") and not self.approved_on:
            raise ValueError("承認済みの計画には approved_on が必要です")
        if self.status == "executed" and not self.closed_on:
            raise ValueError("実行済みの計画には closed_on が必要です")
        if self.approved_on and self.closed_on and self.closed_on < self.approved_on:
            raise ValueError("closed_on は approved_on 以降にしてください")
        if self.decision in ("add", "replace") and not self.orders:
            raise ValueError("買い増し・入れ替えの計画には orders が必要です")
        if self.decision == "hold" and self.orders:
            raise ValueError("維持の計画には orders を書きません")
        if self.decision == "cash" and any(order.side == "buy" for order in self.orders):
            raise ValueError("現金維持の計画には買い注文を書きません")
        return self


def returns_at(memo: Memo, price: float) -> dict[str, float] | None:
    """株価 price で買った場合の、評価期間の配当込み収益率（%）。適正価格がなければ None。"""
    if not memo.fair_value:
        return None
    return {
        case: (value + memo.expected_dividends - price) / price * 100
        for case, value in memo.fair_value.model_dump().items()
    }


@dataclass(frozen=True)
class Holding:
    code: str
    name: str
    account: Account
    quantity: int
    average_price: float | None
    market_price: float | None
    market_value: float
    profit_loss: float


@dataclass(frozen=True)
class Snapshot:
    """ある時点の保有リスト。"""

    file: str
    as_of: datetime
    buying_power: float
    holdings: list[Holding]


@dataclass(frozen=True)
class Trade:
    """取引履歴のうち、現物の株数が変わる1行。"""

    code: str
    name: str
    account: Account
    side: Side
    traded_on: date
    quantity: int
    price: float | None


@dataclass(frozen=True)
class Issue:
    level: Literal["error", "warning"]
    file: str
    message: str
