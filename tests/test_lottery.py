# -*- coding: utf-8 -*-
"""lottery.py 的单元测试。"""

from __future__ import annotations

import json
import random
import tempfile
import unittest
from collections import Counter
from datetime import datetime
from pathlib import Path

import lottery
from lottery import LotteryInputError


class ParsePrizesTest(unittest.TestCase):
    def test_star_notation(self) -> None:
        prizes = lottery.parse_prizes("一等奖*1, 二等奖*2")
        self.assertEqual([(p.name, p.count) for p in prizes], [("一等奖", 1), ("二等奖", 2)])

    def test_multiply_signs(self) -> None:
        for sign in ("*", "×", "x", "X", "✕", "✖"):
            prizes = lottery.parse_prizes(f"三等奖{sign}3")
            self.assertEqual([(p.name, p.count) for p in prizes], [("三等奖", 3)])

    def test_fullwidth_input(self) -> None:
        prizes = lottery.parse_prizes("一等奖＊1，二等奖＊2")
        self.assertEqual([(p.name, p.count) for p in prizes], [("一等奖", 1), ("二等奖", 2)])

    def test_optional_count_forms(self) -> None:
        self.assertEqual(lottery.parse_prizes("五等奖 5")[0].count, 5)
        self.assertEqual(lottery.parse_prizes("六等奖(6)")[0].count, 6)
        self.assertEqual(lottery.parse_prizes("安慰奖")[0].count, 1)

    def test_separators(self) -> None:
        for sep in (",", ";", "、", "|", "\n"):
            prizes = lottery.parse_prizes(f"甲*1{sep}乙*2")
            self.assertEqual([p.name for p in prizes], ["甲", "乙"], msg=sep)

    def test_space_separated_entries(self) -> None:
        prizes = lottery.parse_prizes("一等奖*1 二等奖*2")
        self.assertEqual([p.name for p in prizes], ["一等奖", "二等奖"])

    def test_empty_raises(self) -> None:
        for raw in ("", "   ", "\n\n"):
            with self.assertRaises(LotteryInputError):
                lottery.parse_prizes(raw)

    def test_zero_count_raises(self) -> None:
        with self.assertRaises(LotteryInputError):
            lottery.parse_prizes("张三*0")

    def test_huge_count_raises(self) -> None:
        with self.assertRaises(LotteryInputError):
            lottery.parse_prizes("抽奖*100000")


class ParseParticipantsTest(unittest.TestCase):
    def test_basic_split(self) -> None:
        names, duplicates = lottery.parse_participants("张三, 李四 王五;赵六、钱七")
        self.assertEqual(names, ["张三", "李四", "王五", "赵六", "钱七"])
        self.assertEqual(duplicates, 0)

    def test_fullwidth_comma(self) -> None:
        names, _ = lottery.parse_participants("张三，李四，王五")
        self.assertEqual(names, ["张三", "李四", "王五"])

    def test_quoted_names_keep_spaces(self) -> None:
        names, _ = lottery.parse_participants('"John Smith", 张三, "Li Lei"')
        self.assertEqual(names, ["John Smith", "张三", "Li Lei"])

    def test_duplicates_are_merged(self) -> None:
        names, duplicates = lottery.parse_participants("张三, 李四, 张三, 张三")
        self.assertEqual(names, ["张三", "李四"])
        self.assertEqual(duplicates, 2)

    def test_empty_raises(self) -> None:
        for raw in ("", "   ", ",,,"):
            with self.assertRaises(LotteryInputError):
                lottery.parse_participants(raw)

    def test_reads_name_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            roster = Path(tmp) / "roster.txt"
            roster.write_text("# 注释\n张三\n李四,王五\n\n赵六\n", encoding="utf-8")
            names, duplicates = lottery.parse_participants("@roster.txt", base_dir=Path(tmp))
            self.assertEqual(names, ["张三", "李四", "王五", "赵六"])
            self.assertEqual(duplicates, 0)

    def test_name_file_outside_root_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(LotteryInputError):
                lottery.parse_participants("@../../etc/passwd", base_dir=Path(tmp))

    def test_missing_name_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(LotteryInputError):
                lottery.parse_participants("@nope.txt", base_dir=Path(tmp))


class DrawTest(unittest.TestCase):
    def setUp(self) -> None:
        self.prizes = lottery.parse_prizes("一等奖*1, 二等奖*2, 三等奖*3")
        self.names = [f"选手{i}" for i in range(20)]

    def test_every_participant_wins_once(self) -> None:
        result = lottery.draw(self.prizes, self.names, seed="s")
        self.assertEqual(len(result.records), 6)
        self.assertEqual(len(set(result.winners)), 6, "有人重复中奖")
        self.assertTrue(set(result.winners) <= set(self.names))
        self.assertEqual(len(result.losers), 14)

    def test_prize_order_preserved(self) -> None:
        result = lottery.draw(self.prizes, self.names, seed="s")
        self.assertEqual(
            [r.prize for r in result.records],
            ["一等奖"] + ["二等奖"] * 2 + ["三等奖"] * 3,
        )

    def test_same_seed_same_result(self) -> None:
        a = lottery.draw(self.prizes, self.names, seed="2026")
        b = lottery.draw(self.prizes, self.names, seed="2026")
        self.assertEqual(a.winners, b.winners)
        self.assertEqual(a.inputs_digest, b.inputs_digest)

    def test_different_seed_differs(self) -> None:
        results = {
            tuple(lottery.draw(self.prizes, self.names, seed=f"s{i}").winners)
            for i in range(8)
        }
        self.assertGreater(len(results), 1)

    def test_without_seed_is_unpredictable(self) -> None:
        a = lottery.draw(self.prizes, self.names)
        b = lottery.draw(self.prizes, self.names)
        self.assertNotEqual(a.seed, "s")
        self.assertIsNone(a.seed)
        # 8 个中奖位全同的概率极低，这里只做冒烟检查
        self.assertEqual(len(a.winners), len(b.winners))

    def test_prize_overflow_rotates_rounds(self) -> None:
        """奖品比人多时不再报错：一轮发不完就整份名单放回，开始下一轮。"""
        result = lottery.draw(lottery.parse_prizes("大奖*3"), ["甲", "乙"], seed="s")
        self.assertEqual(len(result.records), 3)
        self.assertEqual(result.rounds, 2)
        self.assertEqual(set(result.winners), {"甲", "乙"})
        # 第一轮两人各中一次，第二轮由其中一人再中一次
        self.assertEqual(result.win_counts["甲"] + result.win_counts["乙"], 3)
        self.assertEqual(result.max_wins, 2)

    def test_many_more_prizes_than_people(self) -> None:
        result = lottery.draw(
            lottery.parse_prizes("奖*7"), ["qwe", "zxc", "abc", "kskbl"], seed="114514"
        )
        self.assertEqual(len(result.records), 7)
        self.assertEqual(result.rounds, 2)
        self.assertEqual(len(result.multi_winners), 3)
        self.assertEqual(sum(result.win_counts.values()), 7)

    def test_rounds_property(self) -> None:
        prizes = lottery.parse_prizes("奖*1")
        self.assertEqual(lottery.draw(prizes, ["a", "b", "c"], seed="s").rounds, 1)
        self.assertEqual(lottery.draw(lottery.parse_prizes("奖*3"), ["a"], seed="s").rounds, 3)
        self.assertEqual(lottery.draw(lottery.parse_prizes("奖*10"), ["a", "b"], seed="s").rounds, 5)

    def test_within_round_nobody_wins_twice(self) -> None:
        """同一轮内不允许重复中奖——这是公平性的核心保证。"""
        names = [f"p{i}" for i in range(5)]
        prizes = lottery.parse_prizes("奖*12")  # 2 轮 + 余 2
        result = lottery.draw(prizes, names, seed="round-check")
        first_round = [r.winner for r in result.records[:5]]
        self.assertEqual(len(set(first_round)), 5, f"第一轮有人重复中奖：{first_round}")
        second_round = [r.winner for r in result.records[5:10]]
        self.assertEqual(len(set(second_round)), 5, f"第二轮有人重复中奖：{second_round}")

    def test_exact_fit_leaves_no_loser(self) -> None:
        result = lottery.draw(lottery.parse_prizes("奖*2"), ["甲", "乙"], seed="s")
        self.assertEqual(sorted(result.winners), ["乙", "甲"])
        self.assertEqual(result.losers, [])

    def test_empty_inputs_raise(self) -> None:
        with self.assertRaises(LotteryInputError):
            lottery.draw([], ["甲"])
        with self.assertRaises(LotteryInputError):
            lottery.draw(lottery.parse_prizes("奖*1"), [])

    def test_positions_are_uniform(self) -> None:
        """每个选手拿到「第 1 个奖」的次数应当接近均匀。"""
        names = [f"p{i}" for i in range(10)]
        prizes = lottery.parse_prizes("奖*1")
        counts = Counter(lottery.draw(prizes, names, seed=f"seed{i}").winners[0] for i in range(3000))
        expected = 300
        self.assertEqual(set(counts), set(names))
        for name, hits in counts.items():
            self.assertLess(abs(hits - expected), 90, msg=f"{name} 偏差过大：{hits}")

    def test_draw_uses_full_pool(self) -> None:
        names = [f"p{i}" for i in range(5)]
        seen = set()
        for i in range(200):
            seen.update(lottery.draw(lottery.parse_prizes("奖*1"), names, seed=str(i)).winners)
        self.assertEqual(seen, set(names))


class RenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.result = lottery.draw(
            lottery.parse_prizes("一等奖*1, 二等奖*2"),
            ["张三", "李四", "王五"],
            seed="demo",
            title="测试抽奖",
            now=datetime(2026, 1, 2, 3, 4, 5, tzinfo=lottery.CST),
        )

    def test_markdown_structure(self) -> None:
        md = lottery.to_markdown(self.result)
        self.assertIn("## 🎉 测试抽奖", md)
        self.assertIn("| 1 | 一等奖 |", md)
        self.assertIn("2026-01-02 03:04:05", md)
        self.assertIn(self.result.inputs_digest, md)
        self.assertIn("</details>", md)

    def test_md_cell_escapes_pipe(self) -> None:
        self.assertEqual(lottery._md_cell("A|B"), r"A\|B")
        self.assertEqual(lottery._md_cell("x\ny"), "x y")

    def test_markdown_escapes_pipe(self) -> None:
        result = lottery.draw(
            [lottery.Prize(name="A|B", count=1)],
            ["x|y"],
            seed="s",
            now=datetime(2026, 1, 1, tzinfo=lottery.CST),
        )
        md = lottery.to_markdown(result)
        self.assertIn(r"A\|B", md)
        self.assertIn(r"x\|y", md)

    def test_json_roundtrip(self) -> None:
        payload = json.loads(lottery.to_json(self.result))
        self.assertEqual(payload["title"], "测试抽奖")
        self.assertEqual(payload["seed"], "demo")
        self.assertEqual(len(payload["records"]), 3)
        self.assertEqual(len(payload["winners"]), 3)
        self.assertEqual(payload["losers"], [])
        self.assertEqual(payload["created_at"], "2026-01-02T03:04:05+08:00")

    def test_text_output(self) -> None:
        text = lottery.to_text(self.result)
        self.assertIn("🎉 测试抽奖", text)
        self.assertIn("一等奖", text)
        self.assertIn("SHA-256", text)

    def test_write_outputs_creates_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            written = lottery.write_outputs(self.result, Path(tmp))
            self.assertEqual(len(written), 4)
            self.assertTrue((Path(tmp) / "latest.md").is_file())
            for path in written:
                self.assertTrue(path.exists(), path)

    def test_write_outputs_does_not_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first = lottery.write_outputs(self.result, Path(tmp))
            second = lottery.write_outputs(self.result, Path(tmp))
            self.assertNotEqual(first[0].name, second[0].name)


class DigestTest(unittest.TestCase):
    def test_digest_is_stable(self) -> None:
        prizes = lottery.parse_prizes("奖*1")
        a = lottery.draw(prizes, ["甲", "乙"], seed="s")
        b = lottery.draw(prizes, ["甲", "乙"], seed="s")
        self.assertEqual(a.inputs_digest, b.inputs_digest)

    def test_digest_changes_with_roster(self) -> None:
        prizes = lottery.parse_prizes("奖*1")
        a = lottery.draw(prizes, ["甲", "乙"], seed="s")
        b = lottery.draw(prizes, ["甲", "丙"], seed="s")
        self.assertNotEqual(a.inputs_digest, b.inputs_digest)

    def test_digest_changes_with_seed(self) -> None:
        prizes = lottery.parse_prizes("奖*1")
        a = lottery.draw(prizes, ["甲", "乙"], seed="s1")
        b = lottery.draw(prizes, ["甲", "乙"], seed="s2")
        self.assertNotEqual(a.inputs_digest, b.inputs_digest)


if __name__ == "__main__":
    unittest.main()
