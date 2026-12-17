"""検証コマンド。エラーがあれば終了コード1を返す。"""

import argparse
import sys
from collections import defaultdict
from datetime import date
from itertools import pairwise

from .models import Issue, returns_at
from .repository import SAMPLE_DIR, Dataset, data_directory, load
from .trades import reconcile


def check(data: Dataset, today: date) -> list[Issue]:
    """読み込み時の問題に、ファイル間の整合性と期限の確認を加えて返す。"""
    issues = list(data.issues)

    def error(file: str, message: str) -> None:
        issues.append(Issue("error", file, message))

    def warn(file: str, message: str) -> None:
        issues.append(Issue("warning", file, message))

    # 形式エラーで読めないメモを「メモがない」と二重に報告しないよう、ファイルの有無で調べる
    memo_codes = {path.stem for path in (data.directory / "stocks").glob("*.md")}

    seen: set[str] = set()
    for interest in data.interests:
        if interest.code in seen:
            error("interests.csv", f"{interest.code} が重複しています")
        seen.add(interest.code)
        if interest.result == "passed" and interest.code not in memo_codes:
            warn("interests.csv", f"{interest.code} {interest.name} は審査に合格していますが、投資メモがありません")

    ranks: dict[int, list[str]] = defaultdict(list)
    for document in data.memos:
        memo = document.meta
        if memo.status == "excluded":
            continue
        ranks[memo.rank].append(memo.code)
        if memo.next_review_on < today:
            warn(document.file, f"{memo.name} の次回確認日（{memo.next_review_on}）を過ぎています")
        if memo.candidate and memo.fair_value:
            computed = returns_at(memo, memo.candidate.price)
            written = {"base": memo.candidate.expected_return_pct, "bear": memo.candidate.downside_pct}
            for case, label in (("base", "期待収益"), ("bear", "下落率")):
                if abs(computed[case] - written[case]) > 1:
                    error(document.file, f"{label}の記載（{written[case]:g}%）が計算値（{computed[case]:.1f}%）と合いません")
        if memo.candidate and memo.candidate.expires_on < today:
            warn(document.file, f"{memo.name} の購入候補の期限（{memo.candidate.expires_on}）が切れています")
    for rank, codes in sorted(ranks.items()):
        if len(codes) > 1:
            error("stocks", f"順位 {rank} が重複しています: {', '.join(codes)}")

    active = []
    for document in data.plans:
        plan = document.meta
        if not (data.directory / "mcp-result" / plan.holdings_file).is_file():
            error(document.file, f"保有リスト {plan.holdings_file} がありません")
        if plan.status in ("approved", "executed"):
            active.append((plan.approved_on, plan.closed_on or date.max, document.file))
    for (_, end, first), (start, _, second) in pairwise(sorted(active)):
        if start <= end:
            warn(second, f"{first} と売買期間が重なるため、同じ約定が両方の計画に表示されます")

    if data.snapshots:
        latest = data.snapshots[-1]
        names = {holding.code: holding.name for holding in latest.holdings}
        for code, name in names.items():
            if code not in memo_codes:
                warn(latest.file, f"保有中の {code} {name} の投資メモがありません")
    if len(data.snapshots) > 1:
        before, after = data.snapshots[-2:]
        for message in reconcile(before, after, data.history):
            warn(after.file, message)
    return issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="データフォルダの形式と整合性を確認します")
    parser.add_argument("--data-dir", help="データフォルダ（省略時は PORTFOLIO_DATA_DIR、portfolio-data の順）")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")
    try:
        directory = data_directory(args.data_dir)
    except FileNotFoundError as error:
        print(error, file=sys.stderr)
        return 2

    data = load(directory)
    issues = check(data, date.today())
    print(f"対象: {directory}{'（サンプルデータ）' if directory == SAMPLE_DIR else ''}")
    print(
        f"気になった銘柄 {len(data.interests)}件、投資メモ {len(data.memos)}件、計画 {len(data.plans)}件、"
        f"保有リスト {len(data.snapshots)}件、現物の約定 {len(data.history.trades)}件"
    )
    errors = [issue for issue in issues if issue.level == "error"]
    warnings = [issue for issue in issues if issue.level == "warning"]
    for label, group in (("エラー", errors), ("注意", warnings)):
        if group:
            print(f"\n{label} {len(group)}件")
            for issue in group:
                print(f"  {issue.file}: {issue.message}")
    if not issues:
        print("\n問題はありません")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
