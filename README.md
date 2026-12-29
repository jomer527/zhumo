# 朱墨 · 高中多科阅卷（zhumo）

**朱笔定分，墨笔批注。** 一套面向高中多科阅卷的 Agent 技能（Skill）：给「试卷 + 参考答案 + 评分标准」，按统一口径逐空判分或整体定档，并输出成绩单、批注卷。

> 当前版本：**3.5.2**（见 [CHANGELOG.md](CHANGELOG.md)；版本号同时记在 `SKILL.md` 的 `version` 字段）

## 它能做什么

- **两种判分驱动**
  - `rule` 逐空判定：答案可枚举（术语 / 数值 / 方程式 / 选项 / 组合），分数完全由规则引擎决定，同一份卷跑一百次都是同一个分
  - `audit` 整体定档：作文、长句表述等不可枚举的题——脚本只给「事实 + 上限」，档位由模型读出来给
- **两条取卷通道**
  - `online` 线上平台（智学网、五岳阅卷/阅小二、云教智学等，一个平台一份适配）：一题 × 几百份，一份一判、过闸、交分（可选浏览器提交助手 `online_submit.py` / 常驻线上内核 `online_browser.py`）；复核材料分级与回评见 `references/online_review.md`，接新平台接口开发见 `references/online_adapter_guide.md`，五岳阅卷（阅小二）平台适配与页内快速提交见 `references/platform_wuyue_yuexiaoer.md`（`scripts/wuyue_fast_submit.js`）
  - `paper` 线下答题卡：整页切块、坏卡质检、跨页拼接、整卷汇总
- **四种识图方法**：快速 / 平衡（默认）/ 严格（两遍独立盲读，按批交隔离子代理）/ 双读—冲突合图（最严格，抽检与终审用）；读图守成本纪律：每批 ≤ 8 张拼图、一批一个新子代理、一次读完→一次输出即结束
- **多道闸门**：双轮状态机 `gate`、判分对账 `reconcile.py`、简单空识别风险筛查 `audit_strike.py`、坏卡质检 `qc`、开批前框位确认 `preview`
- **校准批（开全量前）**：原「试点闸」升级——先抽代表性样本（**份数可调**：默认 10–20 份；线上大班可先取前 100 份作校准批；同题型同 rubric 复用班级可缩为 3–5 份抽查），老师先给标准分 → 对账 + 四类归因（转录错 / 规则漏写法 / 口径分歧 / 读图方法不够）→ 修完再铺全班；细则见 `references/calibration-batch.md`
- **输出端**：成绩单（Markdown）、批注卷 PDF（红叉 / 打勾两种讲法）、框位确认件、复核工作台 `output.py review`（只读账本：待复核队列 / 逐题争议排行 / 人工改分记录 / 每份卷状态）
- **内置评分标准（rubric）**：生物第 20 题（12 分 6 空）、生物第 17 题（12 分 7 空，五岳阅卷/阅小二线上专版）、化学第 15 / 16 / 17 / 17(1) / 18 题、英语应用文 25 分五档

## 目录结构

```
zhumo/
├── SKILL.md                 # 技能入口：五问路由、26 条铁律、命令速查
├── CHANGELOG.md             # 版本记录
├── skill-dependencies.json  # 依赖清单与功能降级矩阵
├── install.ps1              # 安装 / 更新脚本（Windows PowerShell）
├── scripts/                 # 18 个脚本：判分核、工程壳、两条通道、闸门、输出端、页内快速提交…
├── references/              # 20 份细则：架构、读图、校准批、定框、通道、平台适配、学科细则…
└── assets/                  # 科目注册表、rubric、平台适配
```

## 适配环境

适配所有支持 `SKILL.md` 技能、具备本地命令 / Python 与浏览器能力的 Agent 环境，不绑定特定平台；优先适配豆包办公（Doubao Work）与 WorkBuddy。

- **运行依赖**：可执行本地文件与命令，安装 Python 3.9+ 及 `pymupdf pillow numpy`（线上自动提交可选 `playwright`）。
- **浏览器环节**：线上自动提交 / 浏览器提交需要 Agent 或环境提供浏览器操作能力。
- **安装**：豆包办公、WorkBuddy 可按下面目录放置；其他 Agent 把 `zhumo` 放入相应技能 / 工作区目录，或直接让其读取 `SKILL.md` 即可。

## 安装

所有支持 `SKILL.md` 技能的 Agent 环境都可以安装，不限于下面两个平台。把 `zhumo` 文件夹放到对应平台的用户技能目录（或工作区目录）：

**豆包办公（Doubao Work）**

```
%LOCALAPPDATA%\DoubaoWork\User Data\Default\.doubaowork\agent_mode\workspace\.user_skills\zhumo
```

**WorkBuddy**

```
%USERPROFILE%\.workbuddy\skills\zhumo
```

**其他 Agent 环境**

放入对应 Agent 的技能目录或工作区目录，或直接让其读取 `SKILL.md`。

> 仓库地址：<https://github.com/jomer527/zhumo>

### 方式一：脚本安装（推荐）

```powershell
curl.exe -L -o install-zhumo.ps1 https://raw.githubusercontent.com/jomer527/zhumo/main/install.ps1
pwsh -File .\install-zhumo.ps1 -Repo jomer527/zhumo
```

脚本会下载仓库 `main` 分支、解压并覆盖安装到上面的豆包办公目录；安装到 WorkBuddy 或其他路径时用 `-Dest` 指定：

```powershell
pwsh -File .\install-zhumo.ps1 -Repo jomer527/zhumo -Dest "$env:USERPROFILE\.workbuddy\skills\zhumo"
```

### 方式二：手动装（下载 zip）

```powershell
curl.exe -L -o zhumo.zip https://codeload.github.com/jomer527/zhumo/zip/refs/heads/main
Expand-Archive zhumo.zip -DestinationPath .
```

把解压出来的 `zhumo-main` 文件夹改名为 `zhumo`，放进对应 Agent 的技能 / 工作区目录即可（豆包办公与 WorkBuddy 对应上面的两个目录）。
（也可以在解压出的 `zhumo-main` 目录里直接运行 `pwsh -File .\install.ps1`，它会安装本地这一份。）

### 方式三：git clone

```powershell
git clone https://github.com/jomer527/zhumo.git
```

把克隆出的 `zhumo` 文件夹放进对应 Agent 的技能 / 工作区目录。

### 安装后自检

```powershell
python scripts/check_environment.py   # 环境检查（Python / PyMuPDF / Pillow / NumPy）
python scripts/grader.py selftest     # 判分核自测
```

环境依赖：Python 3.9+；`python -m pip install pymupdf pillow numpy`；线上自动提交另需 `playwright`（可选）。

### 装好之后先说什么

- 朱墨——**朱笔定分，墨笔批注**：既判分，也批注。
- 直接开口：「帮我批改这份卷，这是答案和评分标准」——要准备：试卷（可选，推荐）+ 参考答案（必需）+ 评分标准（可选，推荐）；线上平台题另给已登录的阅卷页地址。
- 不知道从哪开始：问一句「朱墨怎么用」，智能体会按 `SKILL.md` 的「使用引导」先给一段简短说明。
- 开批前可先跑 `python scripts/check_environment.py` 看环境状态。

## 使用

在对话里提到「批改 / 阅卷 / 判分 / 评分 / 答题卡 / 批注卷」等即会触发。开批前先看 `SKILL.md` 的「五问定路线」：

1. 卷子从哪来？→ 平台网页（`online`）还是整页答题卡（`paper`）
2. 这题是逐空给分还是整体给档？→ `rule` 还是 `audit`
3. 标准能写成白名单 / 数值 / 组合吗？
4. 要不要交到平台？
5. 判完怎么交出去？→ 成绩单 / 批注卷 / 只进账本

批完想复核：`python scripts/output.py review --work ./work --out 复核清单.md`（只读账本，不改分、不重算）。

详细的铁律、命令与各科判分细则都在 `SKILL.md` 与 `references/`。

## 更新

- 脚本安装：重新跑一遍 `install.ps1`（覆盖安装）
- `git clone` 的：`git pull`
- 更新前可对比 `SKILL.md` 里的 `version` 与 [CHANGELOG.md](CHANGELOG.md)

## 许可

[MIT](LICENSE)

## 说明

- 平台适配在 `assets/adapter_<平台id>.json`，内核不写死平台：
  - `adapter_zhixue.json`：智学网（zhixue.com）骨架（2026-12）——`auth` 登录探针已填；`selectors` 与 `actions` 待真实阅卷页实测后填（`online.py adapter --show zhixue` 会如实报缺项）。
  - `adapter_yjzhixue.json`：云教智学（yjzhixue.com）阅卷页的坐标实测记录，含 `auth` 登录探针与 `selectors` 占位（在真实阅卷页 F12 核实后填；空着就退回坐标）。
  - 接新平台见 `references/channel_online.md`「多平台：一个平台一份适配」；平台改版后坐标可能失效，可自行调整。
- 五岳阅卷（阅小二，`www.haoyuejuan.com`）：页面内 REPL 快速提交接口 `scripts/wuyue_fast_submit.js`（`wuyueState()` / `wuyueSubmit(score)`，满分自动从输入框 placeholder「满分 N 分」读取），平台锚点与复用边界见 `references/platform_wuyue_yuexiaoer.md`。
- 仓库不包含任何学生答卷或个人信息；使用时请勿把学生答卷、扫描件提交进仓库。
