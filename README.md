# jsumc-lottery

基于 GitHub Actions 的手动抽奖脚本。在 GitHub 网页上点几下，填两个输入框（**奖品** + **抽奖人**），
几秒钟后开奖结果出现在 Actions 页面，并自动归档到仓库的 `results/` 目录。

- 纯 Python 标准库，无第三方依赖
- 每人最多中一个奖，逐份等概率抽取
- 结果同时产出 Markdown / JSON / 纯文本三份，JSON 带 SHA-256 输入摘要，事后可复盘
- 支持固定随机种子：同样的输入 + 同样的种子 = 完全一样的结果

## 怎么用（网页操作）

1. 打开仓库的 **Actions** 页面，左侧点 **抽奖**；
2. 右上角 **Run workflow** 下拉，分支选 `main`；
3. 填写输入框：

   | 输入框 | 必填 | 说明 | 例子 |
   |---|---|---|---|
   | 奖品 | ✅ | `奖品名*数量`，多条用逗号分隔 | `一等奖*1, 二等奖*2, 三等奖*3` |
   | 抽奖人 | ✅ | 参与者名单，逗号/空格/换行分隔 | `张三, 李四, 王五` |
   | 活动名称 | ❌ | 结果标题 | `2026 迎新晚会抽奖` |
   | 随机种子 | ❌ | 填了可复现 | `2026-newcomer` |
   | 是否提交结果 | ❌ | 默认开启 | — |

4. 点 **Run workflow**，等 ~20 秒，进入这次运行：
   - **Summary** 页：中奖名单表格；
   - **Artifacts**：`lottery-<run>` 压缩包，含 `results/` 全部文件；
   - 仓库 `results/` 目录：自动提交本次结果。

> GitHub 网页的输入框是单行的，所以**用逗号分隔**最方便；通过 API / CLI 触发时可以换行。
> 名单很长时，把它放进仓库里的 `participants.txt`，输入框只写 `@participants.txt`。

## 输入格式

### 奖品

| 写法 | 含义 |
|---|---|
| `一等奖*1` | 一等奖 1 份 |
| `二等奖*2` | 二等奖 2 份 |
| `三等奖×3` / `三等奖x3` / `三等奖X3` | 乘法号写法同样支持 |
| `四等奖 4` | 名字和数字之间用空格 |
| `五等奖(5)` | 括号写法 |
| `安慰奖` | 不写数量默认 1 份 |

多条之间可以用**逗号、分号、顿号、竖线或换行**分隔。
全角符号（`，` `；` `＊`）会被自动转成半角，不用切换输入法。

### 抽奖人

- 分隔符：逗号、空格、换行、分号、顿号、竖线；
- 名字里有空格请加引号：`"John Smith", 张三`；
- 重复的名字自动合并，并在结果里注明去重个数；
- 以 `@` 开头表示读取仓库内的文件（只允许读项目目录里的文件）：
  `@participants.txt`。

`participants.txt` 已带模板，一行一个名字，`#` 开头是注释。

### 规则约束

奖品总份数 **不能超过** 参与者人数——每人最多中一个奖。
超了会直接报错退出，不会"抽到一半"。

## 本地运行

```bash
python lottery.py --prizes "一等奖*1, 二等奖*2" --participants "张三, 李四, 王五"

# 指定活动名、种子、输出目录
python lottery.py \
  --prizes "一等奖*1, 二等奖*2" \
  --participants @participants.txt \
  --title "2026 迎新晚会" \
  --seed 2026-newcomer \
  --out-dir results
```

`python lottery.py --help` 查看全部参数。环境变量 `PRIZES_INPUT` /
`PARTICIPANTS_INPUT` / `LOTTERY_TITLE` / `LOTTERY_SEED` 也能提供默认值（Actions 里就是这么传的）。

## 输出

每次开奖会在 `--out-dir`（Actions 中是 `results/`）写入：

| 文件 | 内容 |
|---|---|
| `lottery-YYYYMMDD-HHMMSS.md` | Markdown 表格，Actions Summary 同款 |
| `lottery-YYYYMMDD-HHMMSS.json` | 完整结构化结果，含输入摘要、种子、未中奖名单 |
| `lottery-YYYYMMDD-HHMMSS.txt` | 终端里直接念的排版 |
| `latest.md` | 最近一次结果，覆盖更新 |

JSON 里的 `inputs_digest` 是「奖品 + 名单 + 种子」的 SHA-256。开奖后如果有人质疑名单被改，
重算一次摘要对比即可。

## 公平性说明

- 未填种子时使用 `secrets.SystemRandom`（操作系统熵源），结果不可预测、不可复现；
- 填了种子时使用 `random.Random(seed)`，同样的输入必然得到同样的结果，适合需要公示复盘的场合；
- 抽取方式是**逐份无放回**：第 k 份奖品从剩下的 (N-k+1) 人中等概率抽一人，因此每种
  奖品组合的出现概率均等，不存在"先抽的人更容易中"的问题。

## 目录结构

```
lottery.py                     抽奖主程序（标准库，零依赖）
tests/test_lottery.py          单元测试
tests/test_compat.py           语法兼容性检查（源码须能被 3.9 解析）
participants.txt               名单模板（一行一个名字）
.github/workflows/lottery.yml  手动触发的开奖流程
.github/workflows/test.yml     push/PR 时跑单元测试
results/                       历次开奖结果归档
```

## 测试

```bash
python -m unittest discover -s tests -v
```

CI 会在 push / PR 时对 Python 3.10 与 3.13 各跑一遍（`.github/workflows/test.yml`）。
另外 `tests/test_compat.py` 用 `ast.parse(..., feature_version=(3, 9))` 保证源码不会
误用更新的语法——例如 f-string 里嵌同类引号，这种写法 3.12 能过、3.11 及以下会 SyntaxError。
