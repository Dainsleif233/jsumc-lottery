#!/usr/bin/env python3
"""jsumc-lottery：由 webhook 触发，结果以 Markdown 打印到标准输出（工作流回帖到工单）。

环境变量:
  TITLE_INPUT         结果标题，取工单标题（可选，默认「抽奖结果」）
  PRIZES_INPUT        奖品，"奖A*1\n奖B*2"
  PARTICIPANTS_INPUT  抽奖人，逗号/空格/换行分隔
  RUN_URL             Actions 运行链接（可选）
  SEED_INPUT          复现用：填结果里公布的种子即可得到同样结果（可选）

机制：按奖品顺序逐个随机抽人，一人最多中一次；
      份数超过人数时只发前面的「人数」份，其余不发。

种子：运行时用 secrets 现场生成，运行前不可预测；打印在结果里，
      拿它重跑能得到完全一样的结果，事后可复核。
"""

import os
import random
import re
import secrets
import sys
import unicodedata

# 「奖A*1」「奖A(1)」「奖Ax1」「奖A×1」
COUNT = re.compile(r"^(?P<name>.+?)\s*[*xX×✕✖(（]\s*(?P<count>\d+)\s*[)）]?$")
# 「奖A 1」
COUNT_SPACE = re.compile(r"^(?P<name>.+?)\s+(?P<count>\d+)\s*[)）]?$")
# 名单分隔符
SPLIT = re.compile(r"[\s,;、|]+")


def parse_prizes(raw):
    """「奖A*1, 奖B*2」→ [("奖A", 1), ("奖B", 2)]。不写数量算 1 份。"""
    prizes = []
    for chunk in re.split(r"[,\n;、|]+", unicodedata.normalize("NFKC", raw)):
        chunk = chunk.strip()
        if not chunk:
            continue
        m = COUNT.match(chunk) or COUNT_SPACE.match(chunk)
        prizes.append((m.group("name").strip(), int(m.group("count"))) if m else (chunk, 1))
    if not prizes:
        raise ValueError("奖品不能为空，格式：奖A*1, 奖B*2")
    return prizes


def parse_people(raw):
    """切分名单并去重。"""
    people = []
    for name in SPLIT.split(unicodedata.normalize("NFKC", raw)):
        if name and name not in people:
            people.append(name)
    if not people:
        raise ValueError("抽奖人不能为空")
    return people


def draw(prizes, people, seed):
    """奖品展开成若干份，截到人数为止，逐份随机抽人（不放回）。"""
    slots = [name for name, count in prizes for _ in range(count)][: len(people)]
    rng = random.Random(seed)
    pool = list(people)
    return [(slot, pool.pop(rng.randrange(len(pool)))) for slot in slots]


def report(records, prizes, people, seed, title="抽奖结果"):
    """拼成回帖用的 Markdown。"""
    total = sum(count for _, count in prizes)
    dropped = total - len(records)

    lines = ["## 🎉 " + title, "", "| # | 奖品 | 获奖者 |", "|--:|:--|:--|"]
    for i, (prize, winner) in enumerate(records, 1):
        lines.append("| %d | %s | **%s** |" % (i, prize, winner))
    lines.append("")

    summary = "参与者 %d 人 · 中奖 %d 人 · 未中奖 %d 人" % (
        len(people), len(records), len(people) - len(records))
    if dropped:
        summary += " · 奖品多于人数，%d 份未发" % dropped
    lines.append(summary)
    lines.append("")
    lines.append("**参与名单**（%d 人）：%s" % (len(people), "、".join(people)))
    lines.append("")

    lines.append("种子 `%s`" % seed)
    run_url = os.environ.get("RUN_URL", "")
    if run_url:
        lines.append("")
        lines.append("[运行记录](%s)" % run_url)
    return "\n".join(lines)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    try:
        prizes = parse_prizes(os.environ.get("PRIZES_INPUT", ""))
        people = parse_people(os.environ.get("PARTICIPANTS_INPUT", ""))
    except ValueError as exc:
        print("::error::" + str(exc), file=sys.stderr)
        return 2

    title = os.environ.get("TITLE_INPUT", "").strip() or "抽奖结果"
    seed = os.environ.get("SEED_INPUT") or secrets.token_hex(8)
    md = report(draw(prizes, people, seed), prizes, people, seed, title)
    print(md)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(md + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())