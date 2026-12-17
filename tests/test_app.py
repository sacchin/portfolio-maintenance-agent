import shutil

import pytest
from streamlit.testing.v1 import AppTest

from portfolio.repository import ROOT, SAMPLE_DIR

PAGES = ["気になった銘柄", "監視銘柄", "購入候補", "保有リスト", "入れ替え計画"]


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = shutil.copytree(SAMPLE_DIR, tmp_path / "data")
    monkeypatch.setenv("PORTFOLIO_DATA_DIR", str(path))
    return path


def open_page(name):
    app = AppTest.from_file(str(ROOT / "src/portfolio/app.py"), default_timeout=30).run()
    app.sidebar.radio[0].set_value(name).run()
    assert not app.exception
    return app


@pytest.mark.parametrize("page", PAGES)
def test_pages_open_with_and_without_data(folder, page):
    assert open_page(page).title[0].value == page
    for path in folder.iterdir():
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    open_page(page)


def test_interests_show_only_unreviewed_first(folder):
    assert list(open_page("気になった銘柄").dataframe[0].value["コード"]) == ["0005"]


def test_watchlist_is_ranked_and_shows_memo(folder):
    app = open_page("監視銘柄")
    table = app.dataframe[0].value
    assert list(table["コード"]) == ["0002", "000A"]
    assert table["期待収益（基本）"][0] == pytest.approx((2000 + 100 - 1890) / 1890 * 100)
    app.selectbox(key="watch_memo").set_value("0002").run()
    assert any("値上げ後も販売数量を維持している" in item.value for item in app.markdown)


def test_holdings_can_show_past_snapshot(folder):
    app = open_page("保有リスト")
    assert list(app.dataframe[0].value["コード"]) == ["0002", "0001", "000A"]
    app.selectbox[0].set_value(1).run()
    table = app.dataframe[0].value
    assert list(table["コード"]) == ["0002", "000A"]
    assert "期待収益（基本）" not in table


def test_plan_shows_execution_results(folder):
    app = open_page("入れ替え計画")
    assert list(app.dataframe[0].value["計画"]) == ["2026-12-14-01", "2026-12-01-01"]
    assert list(app.dataframe[1].value["結果"]) == ["約定", "一部約定"]
    (folder / "trades/tradehistory_20261217180000.csv").unlink()
    app.run()
    assert list(app.dataframe[1].value["結果"]) == ["未約定", "未約定"]
    assert any("そろっていない" in item.value for item in app.warning)


def test_broken_file_is_shown(folder):
    (folder / "stocks/0002.md").write_text("壊れたファイル", encoding="utf-8")
    assert any("stocks/0002.md" in item.value for item in open_page("監視銘柄").error)
