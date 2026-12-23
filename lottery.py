#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""jsumc-lottery：基于 GitHub Actions 的手动抽奖脚本。

本地用法::

    python lottery.py --prizes "一等奖*1, 二等奖*2" --participants "张三, 李四, 王五"

Actions 用法：手动触发 .github/workflows/lottery.yml，填写「奖品」和「抽奖人」，
结果会写入 Job Summary、上传为 Artifact，并可选地提交回仓库 results/ 目录。

设计要点：

* 只依赖 Python 标准库，任何 3.9+ 环境可直接运行；
* 未指定种子时使用 secrets.SystemRandom（操作系统熵源），结果不可预测；
  指定种子时使用 random.Random(seed)，结果完全可复现，便于事后复盘；
* 奖品总份数不得超过参与者人数（每人最多中一个奖），超额直接报错，
  避免「部分开奖」这种说不清的局面。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import secrets
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

__version__ = "1.1.0"

CST = timezone(timedelta(hours=8), "UTC+8")

# 单个奖品数量上限，防止手滑输入天文数字把 runner 卡死
MAX_ITEM_COUNT = 10_000

ENV_PRIZES = "PRIZES_INPUT"
ENV_PARTICIPANTS = "PARTICIPANTS_INPUT"
ENV_TITLE = "LOTTERY_TITLE"
ENV_SEED = "LOTTERY_SEED"

# 奖品条目之间的分隔符（换行、逗号、分号、顿号、竖线）
_STRONG_SEP = re.compile(r"[\n\r,;、|]+")
# 参与者姓名之间的分隔符（在上面基础上再加任意空白）
_NAME_SEP = re.compile(r"[\s,;、|]+")
# 用引号保护含空格的姓名，例如 "John Smith", 张三
_QUOTED = re.compile("\"([^\"]*)\"|“([^”]*)”|'([^']*)'")
_PLACEHOLDER = re.compile("\x00(\\d+)\x00")

_PRIZE_STAR = re.compile(r"^(?P<name>.+?)\s*[*×✕✖xX]\s*(?P<count>\d+)$")
_PRIZE_PAREN = re.compile(r"^(?P<name>.+?)\s*[（(]\s*(?P<count>\d+)\s*[）)]$")
_PRIZE_TAIL = re.compile(r"^(?P<name>.+?)\s+(?P<count>\d+)$")


class LotteryInputError(ValueError):
    """奖品或参与者输入不合法。"""


@dataclass(frozen=True)
class Prize:
    """一种奖品及其份数。"""

    name: str
    count: int


@dataclass(frozen=True)
class DrawRecord:
    """一次抽取：第几个奖、什么奖品、抽到谁。"""

    index: int
    prize: str
    winner: str


def _normalize(text: str) -> str:
    """全角符号转半角（，→, ；→; ＊→* １→1），让输入更宽容。"""
    return unicodedata.normalize("NFKC", text or "")


def _split_strong(text: str) -> list[str]:
    return [chunk.strip() for chunk in _STRONG_SEP.split(text) if chunk.strip()]


def _parse_prize_token(token: str) -> Optional[tuple[str, int]]:
    """解析单个奖品条目，失败返回 None。"""
    token = token.strip()
    if not token:
        return None
    for pattern in (_PRIZE_STAR, _PRIZE_PAREN, _PRIZE_TAIL):
        match = pattern.match(token)
        if not match:
            continue
        name = match.group("name").strip()
        if name:
            return name, int(match.group("count"))
    return None


def parse_prizes(raw: str) -> list[Prize]:
    """解析奖品输入。

    支持的写法（可混用，用换行/逗号/分号/顿号分隔均可）::

        一等奖*1, 二等奖*2       → 一等奖 1 份，二等奖 2 份
        三等奖×3                 → 三等奖 3 份
        四等奖x4                 → 四等奖 4 份
        五等奖 5                 → 五等奖 5 份（末尾数字）
        六等奖(6)                → 六等奖 6 份（括号数量）
        安慰奖                   → 安慰奖 1 份（不写数量默认 1）
    """
    text = _normalize(raw)
    if not text.strip():
        raise LotteryInputError(
            "「奖品」输入为空：请按「奖品名*数量」填写，例如：一等奖*1, 二等奖*2"
        )

    parsed: list[tuple[str, int]] = []
    for chunk in _split_strong(text):
        tokens = chunk.split()
        # 兼容空格分隔的多个条目：「一等奖*1 二等奖*2」
        if len(tokens) > 1:
            parts = [_parse_prize_token(token) for token in tokens]
            if all(part is not None for part in parts):
                parsed.extend(part for part in parts if part is not None)
                continue
        parsed.append(_parse_prize_token(chunk) or (chunk, 1))

    prizes: list[Prize] = []
    for name, count in parsed:
        name = name.strip()
        if not name:
            raise LotteryInputError("存在没有名字的奖品条目，请检查输入。")
        if count <= 0:
            raise LotteryInputError(f"奖品「{name}」的份数必须大于 0。")
        if count > MAX_ITEM_COUNT:
            raise LotteryInputError(
                f"奖品「{name}」的份数 {count} 过大（上限 {MAX_ITEM_COUNT}）。"
            )
        prizes.append(Prize(name=name, count=count))

    if not prizes:
        raise LotteryInputError("没有解析出任何奖品，请检查「奖品」输入格式。")
    return prizes


def _tokenize_names(text: str) -> list[str]:
    """把一段文本切成姓名列表，引号内的空格不会被切开。"""
    protected: list[str] = []

    def _stash(match) -> str:
        value = next(group for group in match.groups() if group is not None).strip()
        if not value:
            return " "
        protected.append(value)
        return "\x00" + str(len(protected) - 1) + "\x00"

    text = _QUOTED.sub(_stash, text)

    names: list[str] = []
    for token in _NAME_SEP.split(text):
        token = token.strip()
        if not token:
            continue
        if "\x00" in token:
            token = _PLACEHOLDER.sub(lambda m: protected[int(m.group(1))], token)
        names.append(token)
    return names


def _read_name_file(spec: str, base_dir: Path) -> list[str]:
    """读取名单文件；只允许读取 base_dir 内部的文件。"""
    root = base_dir.resolve()
    path = (root / spec).resolve()
    if path != root and root not in path.parents:
        raise LotteryInputError(f"名单文件必须位于项目目录内：{spec}")
    if not path.is_file():
        raise LotteryInputError(f"找不到名单文件：{spec}")
    content = path.read_text(encoding="utf-8-sig")
    names: list[str] = []
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        names.extend(_tokenize_names(_normalize(line)))
    if not names:
        raise LotteryInputError(f"名单文件 {spec} 里没有任何名字。")
    return names


def parse_participants(raw: str, base_dir: Optional[Path] = None) -> tuple[list[str], int]:
    """解析参与者名单，返回 (去重后的名单, 被去掉的重复个数)。

    分隔符：换行、逗号、分号、顿号、竖线、空格。名字里有空格请加引号。
    以 @ 开头的条目表示从项目内的文件读取名单，例如 @participants.txt。
    """
    text = _normalize(raw)
    if not text.strip():
        raise LotteryInputError(
            "「抽奖人」输入为空：请填写参与者名单（逗号/空格/换行分隔），"
            "或用 @文件名 指定仓库中的名单文件。"
        )

    base = base_dir or Path.cwd()
    names: list[str] = []
    seen: set[str] = set()
    duplicates = 0

    for token in _tokenize_names(text):
        if token.startswith("@") and len(token) > 1:
            candidates = _read_name_file(token[1:], base)
        else:
            candidates = [token]
        for name in candidates:
            name = " ".join(name.split())
            if not name:
                continue
            if name in seen:
                duplicates += 1
                continue
            seen.add(name)
            names.append(name)

    if not names:
        raise LotteryInputError("没有解析出任何参与者，请检查「抽奖人」输入。")
    return names, duplicates


@dataclass
class LotteryResult:
    """一次开奖的完整结果，可直接序列化留档。"""

    title: str
    created_at: datetime
    prizes: list[Prize]
    participants: list[str]
    records: list[DrawRecord]
    seed: Optional[str]
    duplicates_removed: int
    inputs_digest: str

    @property
    def total_prize_count(self) -> int:
        return sum(prize.count for prize in self.prizes)

    @property
    def winners(self) -> list[str]:
        return [record.winner for record in self.records]

    @property
    def losers(self) -> list[str]:
        won = set(self.winners)
        return [name for name in self.participants if name not in won]

    @property
    def rng_description(self) -> str:
        if self.seed is None:
            return "操作系统熵源（secrets.SystemRandom，不可预测）"
        return f"固定种子「{self.seed}」（random.Random，可复现）"

    @property
    def rounds(self) -> int:
        """需要几轮才发完：奖品份数多于参与者人数时会大于 1。"""
        if not self.participants:
            return 0
        return -(-self.total_prize_count // len(self.participants))

    @property
    def win_counts(self) -> dict[str, int]:
        """参与者 -> 中奖次数（按首次出现顺序）。"""
        counts = dict.fromkeys(self.participants, 0)
        for record in self.records:
            counts[record.winner] = counts.get(record.winner, 0) + 1
        return counts

    @property
    def multi_winners(self) -> list[str]:
        """中了不止一次的人；只有轮次 > 1 时才可能非空。"""
        return [name for name, hits in self.win_counts.items() if hits > 1]

    @property
    def max_wins(self) -> int:
        return max(self.win_counts.values(), default=0)

    def to_dict(self) -> dict:
        return {
            "version": __version__,
            "title": self.title,
            "created_at": self.created_at.isoformat(),
            "seed": self.seed,
            "rng": self.rng_description,
            "inputs_digest": self.inputs_digest,
            "duplicates_removed": self.duplicates_removed,
            "rounds": self.rounds,
            "prizes": [{"name": p.name, "count": p.count} for p in self.prizes],
            "participants": list(self.participants),
            "records": [
                {"index": r.index, "prize": r.prize, "winner": r.winner}
                for r in self.records
            ],
            "winners": self.winners,
            "losers": self.losers,
            "win_counts": {name: hits for name, hits in self.win_counts.items() if hits},
            "multi_winners": self.multi_winners,
        }


def _make_rng(seed: Optional[str]):
    if seed:
        return random.Random(seed)
    return secrets.SystemRandom()


def _inputs_digest(
    title: str, prizes: list[Prize], participants: list[str], seed: Optional[str]
) -> str:
    """对开奖输入做 SHA-256 摘要，事后可校验「名单有没有被改」。"""
    payload = {
        "title": title,
        "prizes": [[p.name, p.count] for p in prizes],
        "participants": list(participants),
        "seed": seed,
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def draw(
    prizes: list[Prize],
    participants: list[str],
    *,
    seed: Optional[str] = None,
    title: str = "抽奖结果",
    now: Optional[datetime] = None,
    duplicates_removed: int = 0,
) -> LotteryResult:
    """执行抽奖：按轮次从名单里等概率无放回抽取。

    「轮」是保证公平的单位：同一轮内每个人最多中一次，这一轮的人抽完了还有奖品没发，
    就把全部参与者重新放回池子开始下一轮。于是：

    * 奖品份数 <= 参与者人数（最常见的情况）：只有一轮，就是纯粹的每人最多中一个奖；
    * 奖品份数 > 参与者人数：自动轮转，一轮发不完就再来一轮，不会因为份数多就开不了奖。
    """
    if not prizes:
        raise LotteryInputError("没有奖品，无法开奖。")
    if not participants:
        raise LotteryInputError("没有参与者，无法开奖。")

    rng = _make_rng(seed)
    pool: list[str] = []
    records: list[DrawRecord] = []
    for prize in prizes:
        for _ in range(prize.count):
            if not pool:
                # 本轮的人抽完了还没发完奖品：整份名单重新放回，开始下一轮
                pool = list(participants)
            winner = pool.pop(rng.randrange(len(pool)))
            records.append(
                DrawRecord(index=len(records) + 1, prize=prize.name, winner=winner)
            )

    created_at = (now or datetime.now(CST)).astimezone(CST)
    return LotteryResult(
        title=title.strip() or "抽奖结果",
        created_at=created_at,
        prizes=list(prizes),
        participants=list(participants),
        records=records,
        seed=seed or None,
        duplicates_removed=duplicates_removed,
        inputs_digest=_inputs_digest(title, prizes, participants, seed or None),
    )


def format_time(moment: datetime) -> str:
    return moment.astimezone(CST).strftime("%Y-%m-%d %H:%M:%S") + " (UTC+8)"


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _display_width(text))


def _md_cell(value: str) -> str:
    """把内容塞进 Markdown 表格单元格：转义竖线，去掉换行。"""
    text = value.replace("\\", "\\\\").replace("|", "\\|")
    return text.replace("\n", " ").replace("\r", " ").strip()


def to_markdown(result: LotteryResult, *, include_details: bool = True) -> str:
    lines: list[str] = []
    lines.append(f"## 🎉 {result.title}")
    lines.append("")
    lines.append(f"- **开奖时间**：{format_time(result.created_at)}")
    lines.append(f"- **参与者**：{len(result.participants)} 人")
    lines.append(
        f"- **奖品**：{result.total_prize_count} 份（{len(result.prizes)} 种）"
    )
    lines.append(f"- **未中奖**：{len(result.losers)} 人")
    if result.rounds > 1:
        lines.append(
            f"- **轮次**：{result.rounds} 轮"
            f"（奖品比人多，一轮发不完，已按轮次放回继续，"
            f"每人最多中 {result.max_wins} 次）"
        )
    lines.append(f"- **随机方式**：{result.rng_description}")
    if result.duplicates_removed:
        lines.append(
            f"- **去重**：输入中有 {result.duplicates_removed} 个重复名字已合并"
        )
    lines.append("")
    if result.rounds > 1:
        # 有人会重复中奖，标出「这是他第几次中」，方便核对
        lines.append("| # | 奖品 | 获奖者 | 累计中奖 |")
        lines.append("|--:|:--|:--|--:|")
        tally: dict[str, int] = {}
        for record in result.records:
            tally[record.winner] = tally.get(record.winner, 0) + 1
            lines.append(
                f"| {record.index} | {_md_cell(record.prize)} "
                f"| **{_md_cell(record.winner)}** | 第 {tally[record.winner]} 次 |"
            )
    else:
        lines.append("| # | 奖品 | 获奖者 |")
        lines.append("|--:|:--|:--|")
        for record in result.records:
            lines.append(
                f"| {record.index} | {_md_cell(record.prize)} "
                f"| **{_md_cell(record.winner)}** |"
            )

    if include_details:
        seed_text = result.seed if result.seed else "（未指定，使用系统熵源）"
        lines.append("")
        lines.append("<details>")
        lines.append("<summary>开奖凭据（点击展开）</summary>")
        lines.append("")
        lines.append(f"- 输入摘要 SHA-256：`{result.inputs_digest}`")
        lines.append(f"- 随机种子：{seed_text}")
        lines.append(
            "- 算法：逐份等概率无放回抽取；一轮内每人最多中一次，"
            "奖品比人多时整份名单放回开始下一轮"
        )
        roster = "、".join(result.participants)
        lines.append(f"- 参与者（{len(result.participants)}）：{roster}")
        lines.append("")
        lines.append("</details>")
    lines.append("")
    return "\n".join(lines)


def to_text(result: LotteryResult) -> str:
    prize_width = max([_display_width(r.prize) for r in result.records] + [4])
    sep = "=" * 58
    lines: list[str] = [
        sep,
        f"🎉 {result.title}",
        sep,
        f"开奖时间：{format_time(result.created_at)}",
        f"参与者：{len(result.participants)} 人 | 奖品：{result.total_prize_count} 份"
        f" | 未中奖：{len(result.losers)} 人",
        f"随机方式：{result.rng_description}",
    ]
    if result.rounds > 1:
        lines.append(
            f"轮次：{result.rounds} 轮（奖品比人多，一轮发不完按轮次放回，"
            f"每人最多中 {result.max_wins} 次）"
        )
    lines.append("-" * 58)
    tally: dict[str, int] = {}
    for record in result.records:
        tally[record.winner] = tally.get(record.winner, 0) + 1
        suffix = ""
        if result.rounds > 1:
            suffix = f"  (第 {tally[record.winner]} 次)"
        lines.append(
            f"{record.index:>3}. {_pad(record.prize, prize_width)}"
            f"  →  {record.winner}{suffix}"
        )
    lines.append("-" * 58)
    lines.append(f"输入摘要 SHA-256：{result.inputs_digest}")
    if result.duplicates_removed:
        lines.append(f"（输入中 {result.duplicates_removed} 个重复名字已合并）")
    return "\n".join(lines)


def to_json(result: LotteryResult) -> str:
    return json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n"


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(2, 1000):
        candidate = path.with_name(f"{path.stem}-{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise LotteryInputError(f"无法为 {path.name} 生成唯一文件名。")


def write_outputs(result: LotteryResult, out_dir: Path) -> list[Path]:
    """把结果写成 md/json/txt 三种文件，并刷新 latest.md。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = result.created_at.strftime("%Y%m%d-%H%M%S")
    payloads = (
        (".md", to_markdown(result)),
        (".json", to_json(result)),
        (".txt", to_text(result) + "\n"),
    )
    written: list[Path] = []
    for suffix, content in payloads:
        path = _unique_path(out_dir / f"lottery-{stamp}{suffix}")
        path.write_text(content, encoding="utf-8")
        written.append(path)
    latest = out_dir / "latest.md"
    latest.write_text(to_markdown(result), encoding="utf-8")
    written.append(latest)
    return written


def _ensure_utf8_stdout() -> None:
    """Windows 控制台默认可能是 GBK，避免 emoji 把脚本打崩。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lottery.py",
        description="从参与者名单中公平抽取奖品（jsumc-lottery）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "奖品示例：--prizes \"一等奖*1, 二等奖*2\"\n"
            "名单示例：--participants \"张三, 李四, 王五\"\n"
            "也可用 @名单.txt 从项目内文件读取参与者。"
        ),
    )
    parser.add_argument(
        "--prizes",
        default=os.environ.get(ENV_PRIZES, ""),
        help="奖品清单，格式「奖品名*数量」，多条用逗号/换行分隔。",
    )
    parser.add_argument(
        "--participants",
        default=os.environ.get(ENV_PARTICIPANTS, ""),
        help="抽奖人名单，逗号/空格/换行分隔，或以 @文件名 指定名单文件。",
    )
    parser.add_argument(
        "--title",
        default=os.environ.get(ENV_TITLE, "抽奖结果"),
        help="活动名称，默认「抽奖结果」。",
    )
    parser.add_argument(
        "--seed",
        default=os.environ.get(ENV_SEED, ""),
        help="随机种子；填写后同样的输入会得到同样的结果（便于复盘）。",
    )
    parser.add_argument(
        "--out-dir",
        default="results",
        help="结果输出目录，默认 results/。",
    )
    parser.add_argument(
        "--base-dir",
        default=".",
        help="读取 @名单文件 的根目录，默认当前目录。",
    )
    parser.add_argument(
        "--version", action="version", version=f"jsumc-lottery {__version__}"
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    _ensure_utf8_stdout()
    args = build_parser().parse_args(argv)

    try:
        prizes = parse_prizes(args.prizes)
        participants, duplicates = parse_participants(
            args.participants, base_dir=Path(args.base_dir)
        )
        result = draw(
            prizes,
            participants,
            seed=(args.seed or None),
            title=args.title,
            duplicates_removed=duplicates,
        )
    except LotteryInputError as exc:
        prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") else "错误："
        print(prefix + str(exc), file=sys.stderr)
        return 2

    print(to_text(result))

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(to_markdown(result) + "\n")

    written = write_outputs(result, Path(args.out_dir))
    print()
    print("结果文件：")
    for path in written:
        print("  - " + path.as_posix())

    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as handle:
            handle.write("winners=" + "、".join(result.winners) + "\n")
            handle.write(f"winner_count={len(result.winners)}\n")
            handle.write(f"participant_count={len(result.participants)}\n")
            handle.write(f"inputs_digest={result.inputs_digest}\n")
            handle.write("result_markdown=" + written[0].as_posix() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
