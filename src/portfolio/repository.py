"""データフォルダの読み込み。読めないファイルは飛ばさず Issue として返す。"""

import csv
import io
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from .holdings import load_snapshot
from .models import Interest, Issue, Memo, Plan, Snapshot
from .trades import History, load_history

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DIR = ROOT / "sample-data"

MEMO_SECTIONS = (
    "保有したい理由", "平常時の収益力", "適正価格の根拠", "見立てが崩れる条件",
    "配当・還元", "ポートフォリオへの役割", "出典", "更新履歴",
)
PLAN_SECTIONS = ("4案の比較", "採用した理由", "税・コスト・分散への影響", "振り返り")
REQUIRED_TEXT = {"保有したい理由", "見立てが崩れる条件", "出典", "4案の比較", "採用した理由"}


@dataclass(frozen=True)
class Document[T]:
    """先頭のYAMLと本文からなるファイル。"""

    file: str
    meta: T
    body: str


@dataclass
class Dataset:
    directory: Path
    interests: list[Interest] = field(default_factory=list)
    memos: list[Document[Memo]] = field(default_factory=list)
    plans: list[Document[Plan]] = field(default_factory=list)
    snapshots: list[Snapshot] = field(default_factory=list)  # 取得日時の古い順
    history: History = field(default_factory=lambda: History([], []))
    issues: list[Issue] = field(default_factory=list)


def data_directory(explicit: str | None = None) -> Path:
    """引数、環境変数、リポジトリ内の portfolio-data、サンプルの順に決める。"""
    if chosen := explicit or os.environ.get("PORTFOLIO_DATA_DIR"):
        path = Path(chosen).expanduser().resolve()
        if not path.is_dir():
            raise FileNotFoundError(f"データフォルダがありません: {path}")
        return path
    real = ROOT / "portfolio-data"
    return real if real.is_dir() else SAMPLE_DIR


def load(directory: Path) -> Dataset:
    data = Dataset(directory)
    _load_interests(data)
    data.memos = _load_documents(data, "stocks", Memo, MEMO_SECTIONS, lambda memo: memo.code)
    data.plans = _load_documents(data, "plans", Plan, PLAN_SECTIONS, lambda plan: plan.id)
    for path in sorted((directory / "mcp-result").glob("*.json")):
        try:
            snapshot, issues = load_snapshot(path)
        except KeyError as error:
            data.issues.append(Issue("error", path.name, f"項目がありません: {error}"))
        except (ValueError, TypeError, AttributeError) as error:
            data.issues.append(Issue("error", path.name, f"読み込めません: {error}"))
        else:
            data.snapshots.append(snapshot)
            data.issues += issues
    data.snapshots.sort(key=lambda snapshot: snapshot.as_of)
    data.history, issues = load_history((directory / "trades").glob("*.csv"))
    data.issues += issues
    return data


def _load_interests(data: Dataset) -> None:
    path = data.directory / "interests.csv"
    if not path.exists():
        return
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp932", errors="replace")  # Excelで保存した場合
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        where = f"{path.name} {reader.line_num}行目"
        if None in row:
            data.issues.append(Issue("error", where, "列が多すぎます（理由に「,」を含む場合は \" で囲んでください）"))
            continue
        values = {key: value.strip() or None for key, value in row.items() if value is not None}
        for key in ("added_on", "reviewed_on"):  # Excelは日付を 2026/1/5 の形に変える
            if match := re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", values.get(key) or ""):
                values[key] = f"{match[1]}-{int(match[2]):02}-{int(match[3]):02}"
        try:
            data.interests.append(Interest.model_validate(values))
        except ValidationError as error:
            data.issues += [Issue("error", where, message) for message in _messages(error)]


def _load_documents(data, folder, model, sections, key):
    documents = []
    for path in sorted((data.directory / folder).glob("*.md")):
        where = f"{folder}/{path.name}"
        try:
            meta, body = _split(path.read_text(encoding="utf-8-sig"))
            parsed = model.model_validate(meta)
        except ValidationError as error:
            data.issues += [Issue("error", where, message) for message in _messages(error)]
            continue
        except (ValueError, yaml.YAMLError) as error:
            data.issues.append(Issue("error", where, f"読み込めません: {error}"))
            continue
        if key(parsed) != path.stem:
            data.issues.append(Issue("error", where, f"ファイル名と内容（{key(parsed)}）が一致しません"))
        written = _sections(body)
        for section in sections:
            if section not in written:
                data.issues.append(Issue("error", where, f"見出し「{section}」がありません"))
            elif section in REQUIRED_TEXT and not written[section]:
                data.issues.append(Issue("error", where, f"「{section}」が空です"))
        documents.append(Document(where, parsed, body))
    return documents


def _split(text: str) -> tuple[object, str]:
    match = re.match(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)(.*)", text, re.DOTALL)
    if not match:
        raise ValueError("先頭に --- で囲んだ項目がありません")
    return yaml.safe_load(match[1]), match[2]


def _sections(body: str) -> dict[str, str]:
    parts = re.split(r"^## +(.+?)[ \t]*$", body, flags=re.MULTILINE)
    return dict(zip(parts[1::2], (text.strip() for text in parts[2::2])))


def _messages(error: ValidationError) -> list[str]:
    labels = {"missing": "必須の項目がありません", "extra_forbidden": "定義にない項目です"}
    result = []
    for item in error.errors():
        name = ".".join(str(part) for part in item["loc"])
        message = labels.get(item["type"]) or item["msg"].removeprefix("Value error, ")
        result.append(f"{name}: {message}" if name else message)
    return result
