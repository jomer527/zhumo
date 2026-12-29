# 线上改卷通道（online）

> 一次一题，判完就交。分直接记到学生头上。

## 为什么它要独立成一层

线上改卷和线下改卷的差别不在「用什么标准」，而在**错在哪一环**：

| | 线上 | 线下 |
|---|---|---|
| 错在哪 | **交**（交错分，不可逆） | **切**（切错块，看不出来） |
| 单位 | 一题 × 几百份 | 一份卷 × 几题 |
| 瓶颈 | 网页往返 | 版面定位 |
| 保险位置 | 提交口 | 切图口 |

所以线上这一层的代码几乎不碰「判分」，全部用来保证两件事：**交出去的分是对的**、**交得够快**。

## 一、速度：地板在哪里

实测：线上串行批改**均速约 30 秒/份**。

这个数字不是实现水平，是平台约束：

- 平台以「未提交」锁住当前卷，`scanrecorddetail` 重复返回同一份（试过 5 种参数组合）
- 所以只能 `commit → next` 串行，**无法并行、无法预取**
- 33 秒是这套流程的物理地板，往下压只能减少无效往返

`pace` 命令就是把这个约束变成可看的数：

```bash
python scripts/online.py pace --work ./work --target 700
```

```
已改 120 份   起 09:00   止 10:02   跨度 1h02m
均速 30.1s/份   最近 27.5s/份   最长空档 128s
  有 3 次超过 2 分钟的空档 —— 多半是面板换布局或提交后不翻页
目标 140 份 → 剩 20 份，预计 10m
```

**「最长空档」比「均速」更有用。** 均速 28.8s 看着正常，但其中有 3 次卡了近 6 分钟——那才是真正能省的时间，而均速会把它平均掉。

## 一·五、线上识别档位：原图直读 + 触发裁剪补读

线上平台一次只展示一题时，**平台题图本身就是单题原图**，不需要再拼图，也不需要为此另开子代理。

- 默认由模型**直接看平台题图逐空判分**，不在本地做 OCR；
- 遇字迹潦草、涂改、划改、插入小字、边界判分，裁剪对应空放大复核；仍不确定就列待老师确认；
- 这是方法二·平衡的**线上轻量单 Agent 版**：一遍原图直读 + 触发式裁剪补读；不是本地 OCR，也不是全量双读/两遍严格；
- 每批日志记录本次识图档位（如「原图直读 + 触发裁剪补读；未 OCR；未双读」），避免事后追问时说法不一致。

本地 `grader.py` 只用于离线校验 rubric/自测，不参与线上自动判分。

## 二、提交纪律：三道关，缺一不可

```
put A/B ──► gate ──► commit ──► 平台 cycle
  入账      一致性     放行        真实提交
```

| 关 | 拦什么 | 触发 |
|---|---|---|
| `put` | 分空合计 ≠ 提交分、tags 缺空、同轮重复 | exit 4 |
| `gate` | 只有 A 轮、A/B 分歧、任一轮 low、超硬上限 | exit 4 |
| `commit` | 状态不是 READY | exit 4 |

**`commit` 不放行就绝不交。** 没有「差不多」「先交了再说」这个选项——交出去的分只能靠回评改，而回评的成本是重新找到那份卷。

## 二·五、提交动作：`online_submit.py`（单份）与 `online_browser.py`（常驻内核）

两个工具，二选一：

- **`online_submit.py run`**：单份、每次重开一次浏览器（轻量，适合偶尔交一份或人工逐份审核）。
- **`online_browser.py`**：常驻一个 Edge 进程 + 单步命令 `serve / status / capture / submit / stop`（适合连批几百份；不用每份重开浏览器，还带学号一致与翻页校验）。

两者都要求：`python -m pip install playwright` + 本机 Microsoft Edge；首次用 `--profile` 指向的目录手动登录阅卷页（之后复用登录态）。默认都**不盲点**。

### 单份：`online_submit.py run`

过闸后，把一份卷填进阅卷页：

```bash
# 1) 先 dry-run：只打印计划，不打开浏览器、不点任何东西
python scripts/online_submit.py run --work ./work --uc paper01 \
        --url "https://<阅卷页>" --adapter zhixue

# 2) 核对计划后加 --yes：打开本机 Edge（独立登录目录）、填入得分、点一次提交
python scripts/online_submit.py run --work ./work --uc paper01 \
        --url "https://<阅卷页>" --adapter zhixue --yes
```

- 它只做「填得分 → 点一次提交 → 截图」：不循环、不自动取下一份、不改分；提交前/后截图存在 `--shots` 目录（默认 `work/submit_shots/`），人工核对页面确实翻到下一份。
- 默认 dry-run；没有 `--yes` 绝不点击。找不到输入框/提交按钮时直接停手，不盲点。
- 没装 Playwright 或页面改版时，用 `online.py commit` 打印的得分与明细在阅卷页手动提交；提交后再跑 `online.py todo` 看剩余与分歧。

### 常驻内核：`online_browser.py`（serve + 单步命令）

```bash
# 终端 A：常驻（首次带 --url，之后记在 work/session.json 不用再给；未登录会在窗口里等你扫码）
python scripts/online_browser.py serve --work ./work --adapter zhixue --url "https://<阅卷页>"

# 终端 B：单步
python scripts/online_browser.py status  --work ./work     # 登录态 + 当前卷学号
python scripts/online_browser.py capture --work ./work     # 截当前卷 → work/inbox/<学号>.png
#   （中间照常：判分、suite put A/B、online.py gate）
python scripts/online_browser.py submit  --work ./work --uc <学号>
python scripts/online_browser.py stop    --work ./work

# 体检（临时开一次浏览器）与自测（本地 mock 阅卷页，不碰真平台）
python scripts/online_browser.py doctor --adapter zhixue --url "https://<阅卷页>"
python scripts/online_browser.py selftest
```

- **会话层 `serve`**：独立持久 profile（默认 `~/.workbuddy/zhumo-edge-profile`）或 `--cdp http://127.0.0.1:9222` 接管已开的 Edge。按 `adapter.auth` 的 marker 判登录态（语法 `url:` / `text:` / `selector:`）：命中 `login_markers` → `LOGIN_REQUIRED`，在同一窗口里每 2 秒检查一次、最多等 `wait_login_sec`；命中 `ready_markers` → `READY`；都没命中 → `UNKNOWN`（警告后继续）。单步命令走本地 `127.0.0.1` 的 HTTP 端口（端口写进 `work/session.json`）。
- **取卷层 `capture`**：优先 `selectors.answer_img` DOM 截图 → 退回 `actions.clip` 坐标 → 再退回整视口；`uc` 取 `selectors.student_id` 页面学号（没配则 `auto-0001`）。索引记 `work/inbox/index.jsonl`。
- **提交层 `submit`**：依次拦——没过闸（`NOT_READY`）／该 `uc` 已有 `OK|UNKNOWN` 提交记录（`ALREADY_SUBMITTED`，防连点）／页面学号与 `uc` 不符（`STUDENT_MISMATCH`）。只点一次提交，然后等学号变化：变了记 `OK`（`next_uc` 为下一份学号）；没变记 `UNKNOWN`，继续阻止重复提交，看 `submit_shots/` 里的 after 截图人工核对。三张截图与结论写 `work/submitlog.jsonl`。
- **适配 v2 字段**：`auth`（`login_markers` / `ready_markers` / `wait_login_sec`）与 `selectors`（`answer_img` / `student_id` / `score_input` / `detail_input` / `submit_btn`）。`selectors` 空着就走回 `actions` 坐标，同时学号一致与翻页校验会被跳过（结果里 `guard: skipped`）；选择器要在真实阅卷页 F12 核实后再填。
- 没装 Playwright 或页面改版时，退回 `online_submit.py` 或 `online.py commit` 手动提交。

### 页面内 REPL 快速提交接口（可选，轻量）

如果当前浏览器已有阅卷页会话和持久 JS REPL，可以直接在页面内跑一个小适配脚本，不必额外启 Playwright：

- `state()`：读当前密号/序号/进度、题图 URL、得分输入框、页面分数回显、平均分；
- `submit(score)`：填分 → 核对输入框与回显都等于目标分 → 只点一次提交 → 轮询密号变化确认翻页；
- 失败分阶段返回：`verify` 表示尚未提交，`after_click` 表示已点过但未确认翻页，**禁止盲目重交**；
- 脚本只做取态、填分、校验、提交、等翻页，**不做识别、不做判分、不用本地 OCR**；
- 选择器和页面文案按平台/页面版本单独维护，换平台或页面改版就重写适配，不复用旧选择器。
- 已有平台适配：**五岳阅卷（阅小二，`www.haoyuejuan.com`；旧文档简称「好阅卷」）** → `references/platform_wuyue_yuexiaoer.md` + `scripts/wuyue_fast_submit.js`（`wuyueState()` / `wuyueSubmit(score)`，满分自动从输入框 placeholder「满分N分」读取，可用于同平台不同满分的题）；`scripts/q17_fast_submit.js` 是 Q17 12 分专用版。

通用协议、页面锚点、接新平台步骤与验收清单见 `references/online_adapter_guide.md`。已有 `online_browser.py` 仍可继续使用；两者按当前环境二选一。

### 多平台：一个平台一份适配

平台差异只在 `assets/adapter_<平台id>.json` 里，内核与提交助手不写死任何平台。当前仓库自带：

| 适配 id | 平台 | 状态 |
|---|---|---|
| `zhixue` | 智学网（zhixue.com，科大讯飞；登录后「考试阅卷」→「我要阅卷」） | 骨架：`auth` 登录探针已填；`selectors` / `actions` 待实测（2026-12 新建） |
| `yjzhixue` | 云教智学（yjzhixue.com） | 已有坐标候选，`selectors` 占位待填 |

- **页面内 REPL 快速提交（不走 `adapter_*.json`）**：五岳阅卷（阅小二，`www.haoyuejuan.com`）已验证，见 `references/platform_wuyue_yuexiaoer.md` 与 `scripts/wuyue_fast_submit.js`。

- **`--adapter` 没有默认值**：`serve` / `doctor` / `online_submit.py run` 都要显式给 `--adapter zhixue` 这类平台 id（或直接给 adapter json 路径）；不给会报错并列出可用适配。`serve` 起过一次后适配记在 `work/session.json`，之后的 `status` / `capture` / `submit` / `stop` 不用再给。
- **换平台 = 换一份适配 + 换一个 `--work` 目录**（`--profile` 也建议各平台一个，别共用登录目录）。
- **接新平台，或给 `zhixue` 骨架填实测值**：
  1. `python scripts/online_browser.py doctor --adapter zhixue --url "https://<阅卷页>"` 体检登录态；按真页面调 `auth.login_markers` / `ready_markers`（语法 `url:` / `text:` / `selector:`）。
  2. 在真实阅卷页 F12 找 5 个元素填进 `selectors`：`answer_img`（题图区域）/ `student_id`（页面上的学号文本）/ `score_input`（得分输入框）/ `detail_input`（可选，明细）/ `submit_btn`（提交按钮）。填了 `selectors` 就不再需要坐标。
  3. 暂时找不到选择器时，填 `actions.input` / `actions.submit` / `actions.clip` 坐标候选列表（至少 2 组）兜底；`selectors` 与 `actions` 至少给一组。
  4. `python scripts/online.py adapter --show zhixue` 没有 ERR 后，先用 `online_submit.py run` dry-run 核对计划，再加 `--yes` 单份试交。

---

## 三、坐标失效：按这个顺序处置

线上通道最脆的地方是坐标。一次大批量批改里，代价最大的就是每次面板变布局都要重新试坐标。

所以坐标外置在 `assets/adapter_<平台>.json`，**并且是候选列表**：

```json
"input": [[1545, 210], [1557, 216]]
```

失效时按这个顺序处置，不要跳步：

1. **试下一组候选坐标** —— 面板换布局时，第一组点空、第二组能中
2. **改走 DOM** —— `fallback: dom`，点击输入框节点 → 输入 → 重新取 DOM → 点提交节点
3. **报人** —— 两路都不通，说明平台改版了，不是坐标问题

**不要做的事**：不要在一次会话里反复试新坐标然后凭记忆写回配置。写回去的必须是「验证过能中」的坐标，否则下次会带着一个假坐标开工。

## 四、断点续跑

线上改卷中途停下是常态（关机、卡住、临时有事）。`todo` 给出唯一可信的续跑依据：

```bash
python scripts/online.py todo --work ./work
```

```
账本 120 份：可交 118 / 待补轮 0 / 有分歧 2 / 问题卷 0

[必须处理] 有分歧未裁决，这些不能交，也别当没批过：
  paper003       A/B 分差 +2
```

**`CONFLICT` 是最危险的状态**，因为它看起来像「还没批」，容易被重新判一遍——而重判往往和第一次判得不一样，于是同一份卷有了三个分数。

## 五、回评改分

```bash
python scripts/online.py fix --work ./work --uc paper003 \
        --score 10 --blank 2 --why "第2空原卷写的是X，A轮把某字看错"
```

三条硬规则：

1. **必须写 `--why`。** 不留痕的改分，事后没人能解释成绩单上那个数字。
2. **必须指明 `--blank`。** 只给总分改不动分空，账本会出现「总分 10、分空合计 12」的自相矛盾记录。
3. **改分写进 `fixlog.jsonl`，不覆盖原记录。** 原始判定和改分理由都要留得住。

> 2026-12 的教训：那次两份误填（8 应 10、7 应 9）是靠人工翻回评列表逐份找回的。
> 页码点击和时间筛选都不好用，最后按「给分时间 + 序号」定位。
> **改分之前先确认自己找对了卷** —— 改错卷比判错分更难发现。

**线上复核与回评的完整规则见 `references/online_review.md`**：待判断材料按份数选文字+图片或 HTML、复核回传分「改分型 / 仅备注型」、回评后的单卷历史核验与批次净变化对账、「维持原判」留理由、口径冲突优先级与旧案例标注。
