import json
import shutil
from datetime import date

import pytest

from portfolio.repository import MEMO_SECTIONS, PLAN_SECTIONS, ROOT, SAMPLE_DIR, load
from portfolio.trades import load_history, match_plan
from portfolio.validate import check, main

TODAY = date(2026, 12, 17)
CSV = "trades/tradehistory_20261217180000.csv"
LATEST = "mcp-result/2026-12-17T1530.json"


@pytest.fixture
def folder(tmp_path):
    return shutil.copytree(SAMPLE_DIR, tmp_path / "data")


def replace(path, old, new, encoding="utf-8"):
    text = path.read_bytes().decode(encoding)
    assert old in text
    path.write_bytes(text.replace(old, new, 1).encode(encoding))


def messages(folder, today=TODAY, level=None):
    return [i.message for i in check(load(folder), today) if level in (None, i.level)]


def test_sample_has_no_issues():
    assert check(load(SAMPLE_DIR), TODAY) == []


@pytest.mark.parametrize(("name", "sections"), [("2-memo.md", MEMO_SECTIONS), ("6-plan.md", PLAN_SECTIONS)])
def test_prompt_uses_the_required_headings(name, sections):
    table = (ROOT / "prompts" / name).read_text(encoding="utf-8").split("| 見出し | 書くこと |\n")[1]
    rows = [line.split("|")[1].strip() for line in table.split("\n\n")[0].splitlines()[1:]]
    assert tuple(rows) == sections


@pytest.mark.parametrize(("side", "allowed"), [("sell", True), ("buy", False)])
def test_cash_plan_allows_only_sell_orders(folder, side, allowed):
    order = f'orders:\n  - {{code: "0002", side: {side}, quantity: 100, account: 特定}}\n'
    replace(folder / "plans/2026-12-01-01.md", "decision: cash\n", "decision: cash\n" + order)
    assert (messages(folder, level="error") == []) == allowed


def test_plan_is_compared_with_executions():
    data = load(SAMPLE_DIR)
    sell, buy = match_plan(data.plans[1].meta, data.history.trades)
    assert (sell.code, sell.planned, sell.filled, sell.average_price) == ("0002", 100, 100, 1905)
    assert (buy.code, buy.planned, buy.filled, buy.average_price) == ("0001", 300, 200, 855)
    assert match_plan(data.plans[0].meta, data.history.trades) == []


def test_unplanned_trade_is_listed(folder):
    replace(folder / "plans/2026-12-14-01.md", '  - {code: "0002", side: sell, quantity: 100, limit_price: 1900, account: 特定}\n', "")
    data = load(folder)
    extra = match_plan(data.plans[1].meta, data.history.trades)[1]
    assert (extra.code, extra.planned, extra.filled) == ("0002", 0, 100)


def test_overlapping_csv_is_not_double_counted(folder):
    original = folder / CSV
    shutil.copy(original, folder / "trades/tradehistory_20261218180000.csv")
    assert len(load_history((folder / "trades").glob("*.csv"))[0].trades) == 4


def test_identical_rows_in_one_csv_are_all_counted(folder):
    replace(folder / CSV, '"856"', '"854"', "cp932")
    replace(folder / CSV, "-85600", "-85400", "cp932")
    assert len(load(folder).history.trades) == 4
    assert messages(folder) == []


def test_unknown_trade_type_is_an_error(folder):
    replace(folder / CSV, "国内株式配当", "謎の取引", "cp932")
    assert any("未対応の取引区分" in m for m in messages(folder, level="error"))


def test_margin_delivery_changes_quantity(folder):
    replace(folder / CSV, "株式現物買", "現引", "cp932")
    assert messages(folder) == []


def test_quantity_mismatch_is_reported(folder):
    replace(folder / CSV, "株式現物売", "国内株式配当", "cp932")
    assert any("0002（特定）の数量が取引履歴と合いません: 計算 300株、保有 200株" in m for m in messages(folder))


def test_missing_history_is_reported(folder):
    (folder / CSV).unlink()
    assert any("そろっていない" in m for m in messages(folder))


def test_incomplete_pages_and_total_are_reported(folder):
    path = folder / LATEST
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["positionResponses"]["get-jp-stock-positions"][0]["pagination"]["hasMore"] = True
    raw["accountSummary"]["data"]["totalMarketValueInJpy"] += 1000
    path.write_text(json.dumps(raw), encoding="utf-8")
    found = messages(folder)
    assert any("続きのページ" in m for m in found)
    assert any("+1,000円" in m for m in found)


@pytest.mark.parametrize("content", ["{", "[]", "{}", '{"accountSummary": null}'])
def test_broken_snapshot_is_an_error(folder, content):
    (folder / LATEST).write_text(content, encoding="utf-8")
    assert messages(folder, level="error")


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ('code: "0001"', "code: 0001", "引用符"),
        ('code: "0001"', 'code: "0009"', "ファイル名と内容"),
        ("bear: 630", "bear: 1200", "弱気 ≤ 基本 ≤ 強気"),
        ("rank: 1", "rank: 2", "順位 2 が重複"),
        ("buy_below: 900\n", "", "buy_below"),
        ("buy_below", "buy_bellow", "定義にない項目"),
        ("expected_dividends: 48\n", "", "expected_dividends"),
        ("expected_return_pct: 35", "expected_return_pct: 45", "計算値（35.1%）"),
        ("- 決算短信（架空、2026-11-10確認）\n", "", "「出典」が空"),
        ("---\n", "", "---"),
    ],
)
def test_memo_errors(folder, old, new, expected):
    replace(folder / "stocks/0001.md", old, new)
    assert any(expected in m for m in messages(folder, level="error"))


def test_deadlines_are_reported(folder):
    found = messages(folder, today=date(2027, 1, 6))
    assert any("見本食品 の次回確認日" in m for m in found)
    assert any("サンプル工業 の購入候補の期限" in m for m in found)


def test_missing_memo_is_reported(folder):
    (folder / "stocks/0002.md").unlink()
    found = messages(folder)
    assert any("審査に合格" in m for m in found)
    assert any("保有中の 0002" in m for m in found)


def test_interests_saved_by_excel(folder):
    path = folder / "interests.csv"
    text = path.read_text(encoding="utf-8").replace("2026-12-10", "2026/12/10")
    path.write_bytes(text.encode("cp932"))
    assert load(folder).interests[-1].added_on == date(2026, 12, 10)
    assert messages(folder) == []


def test_rejected_interest_needs_reason(folder):
    replace(folder / "interests.csv", "貸倒費用の見通しを説明できない", "")
    assert any("result_note" in m for m in messages(folder, level="error"))


def test_plan_needs_existing_holdings_file(folder):
    replace(folder / "plans/2026-12-14-01.md", "2026-12-14T1530.json", "none.json")
    assert any("none.json がありません" in m for m in messages(folder, level="error"))


def test_exit_code(folder, capsys):
    assert main(["--data-dir", str(folder)]) == 0
    replace(folder / "stocks/0001.md", "rank: 1", "rank: 2")
    assert main(["--data-dir", str(folder)]) == 1
    assert main(["--data-dir", str(folder / "none")]) == 2
