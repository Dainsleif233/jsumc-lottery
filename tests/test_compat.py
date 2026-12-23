# -*- coding: utf-8 -*-
"""语法兼容性检查：源码必须能被 Python 3.9 解析。"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ("lottery.py", "tests/test_lottery.py")


class SyntaxCompatTest(unittest.TestCase):
    """用 ast 的 feature_version 按旧版语法解析，挡住「f-string 内嵌同类引号」这类新语法。"""

    def test_sources_parse_as_python_39(self) -> None:
        for name in SOURCES:
            source = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(source=name):
                ast.parse(source, filename=name, feature_version=(3, 9))

    def test_sources_are_utf8(self) -> None:
        for name in SOURCES:
            with self.subTest(source=name):
                (ROOT / name).read_bytes().decode("utf-8")


if __name__ == "__main__":
    unittest.main()
