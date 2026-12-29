# 更新日志

版本号写在 `SKILL.md` frontmatter 的 `version` 字段里。

## 3.5.2 — 2026-12-29（五岳阅卷（阅小二）平台适配）

- 明确平台归属：本次线上改卷网站为**五岳阅卷（阅小二，`www.haoyuejuan.com`）**；历史文档中的「好阅卷」经确认是同一平台，旧记录保留原文不追改。
- 新增 `references/platform_wuyue_yuexiaoer.md`：平台级可复用范围与边界、已验证页面锚点（密号、正在评卷 `n/N`、题图、`input[placeholder*="满分"]`、`.rawSoce`、`button.btnSubmit`、平均分、评卷历史 `.el-pager`）、`wuyueState()` / `wuyueSubmit(score)` 协议、接同平台新题的验收与回评纪律。
- 新增 `scripts/wuyue_fast_submit.js`：五岳阅卷（阅小二）页面内 REPL 快速提交**平台通用版**——`wuyueState()` / `wuyueSubmit(score)`，满分自动从输入框 placeholder「满分N分」解析，同平台不同满分题目可复用；`scripts/q17_fast_submit.js` 保留为 Q17 12 分专用版与历史兼容。
- `references/channel_online.md`、`references/online_adapter_guide.md`、`SKILL.md`：补五岳阅卷（阅小二）平台适配入口、目录树与触发词；版本号 3.5.1 → 3.5.2。
- 未改：通用读图、线下 `paper` 通道与任何 rubric 评分口径。

## 3.5.1 — 2026-12-26（线上通道专属规则补丁）

- 新增 `references/online_review.md`（只属于 `online` 线上通道）：
  - 待老师判断的材料按“需要判断的不同试卷份数”选形式：≤4 份文字+图片；5–10 份酌情；≥11 份交互 HTML；
  - 复核回传先分「改分型 / 仅备注型 / 维持原判」，仅改分型回平台改分；
  - 回评后按密号查评卷历史 + 批次净变化对账；
  - “维持原判”也记录维持理由；口径冲突按“老师最新、针对具体卷面的回传”优先，旧案例标注已被纠正。
- 新增 `references/online_adapter_guide.md`：每平台一份适配的线上接口开发指南——通用协议 vs 平台适配、页面锚点、`state()`/`submit(score)` 阶段与返回、接新平台流程、验收清单、常见坑。
- `references/channel_online.md`：新补「线上识别档位：原图直读 + 触发裁剪补读」（方法二·平衡的线上轻量单 Agent 版，非 OCR、非全量双读）与「页面内 REPL 快速提交接口」说明，并链接到 `online_review.md`、`online_adapter_guide.md`。
- `SKILL.md`：通道细则与目录树补新文档入口；版本号 3.5.0 → 3.5.1。
- 未改通用读图、线下 `paper` 通道与任何 rubric。

## 3.5.0 — 2026-12-23

- 新增 `output.py review` 复核工作台（**只读账本，不改分、不重算**）：
  - 参数：`--work` 工作目录或 `--ledger`（目录 / `ledger.jsonl`），可给多个（多题 / 多目录）；`--out` 写 Markdown；`--top N` 只截队列行数。
  - 产出四段：总览；「需要重新看的（复核队列）」（必看 = A/B 分歧逐空、问题卷；建议看 = 双轮待核、`confidence=low`、`__待核__` / 逐空 flag、`strike_audit.json` 命中）；逐题争议排行（待复核格 / 人工改分 / 争议最多的空）；人工修改记录（`fixlog.jsonl`、同轮 `--force` 改分、C 轮「回评改分」备注）；每份卷状态。状态口径复用 `suite.verdict_of`，与 `report` 一致。
  - `output.py selftest` 83 → 91 项（新增 8 项 review 用例）。
- 把「试点闸」扩成「校准批」（质量闸 + 成本闸）：
  - 新增 `references/calibration-batch.md`：代表性选样、老师先给标准分、同档位同纪律执行、对账与四类归因（转录错 / 规则漏写法 / 口径分歧 / 读图方法不够）、四条通过标准、`calib/` 留痕；**校准批份数可调**：默认 10–20 份，线上大班可先取前 N 份（如 100 份）整体作校准批，同题型 / 同 rubric / 口径未改的后续班级可缩为 3–5 份抽查（以上均覆盖好/中/差、潦草、涂改、画图结构、长答跨行、空白）；改了 rubric / 换题型 / 换识图档位回到默认或加大档。
  - `SKILL.md`：总流程图下加校准批提示；铁律新增第 26 条「开全量前必须过校准批」（份数可调 + 三档参考）；读图成本纪律「试点闸」改为「校准批（原试点闸）」；`paper` 流程加第 ⑪ 步复核（`output.py review`）；目录树补 `calibration-batch.md` 与 `output.py` 说明。
  - `references/reading.md`、`references/dual-read-adjudication.md`、`references/frame-fit.md`：试点闸改为校准批并链到新文档；复核工作台入口写明。
  - `references/commands.md`：新增 `output.py review` 用法段与「校准批」流程提示。
- 修复 `choice_scan.py selftest` 把通过数写死为 21（实际 22 条）导致总是 exit 1。
- 版本号 3.4.1 → 3.5.0。

## 3.4.1 — 2026-12-20

- 新增「B 读评分标准压缩读图卡片」备选方案（**默认不启用**；冲突回图与五类一致复核保持强制）：
  - `references/dual-read-adjudication.md` 新增「八·补」：定位（只用于双读 B 读、需老师显式启用）、卡片规格（保留 label / 可写 / 易混·别抄成 / 注意；删 max/mode/type/note 长逻辑）、试点量级、优势（B 材料字符 −64.2%、读图输入 token 约 −25.5%、回图后卷面分一致）、劣势（B 读完全匹配 −2.43pp、CER +2.04pp、`[?]` 3→9、同读误读风险）、启用与回退规则。
  - `SKILL.md`：四种识图方法后新增「B 读材料默认完整评分标准；压缩卡片只是备选、默认不启用」说明；铁律 25 补一句同口径；目录树版本改 3.4.1。
- 版本号 3.4.0 → 3.4.1。

## 3.4.0 — 2026-12-20

- 读图成本纪律（修复严格 / 双读模式下子代理逐轮重发历史图片导致 token 爆炸的问题）：
  - `SKILL.md`：四种识图方法表改为「子代理隔离与派单 / 遍数」两列，明确「遍是隔离单位、批才是派单单位」；新增「读图成本纪律」段（每批 ≤ 8 张拼图、一批一个新子代理、一次读完→一次输出即结束、拼图宽 ≤ 1200px、主会话只拿路径 + 摘要、试点闸）；总流程图下子代理隔离提示与「边界」表同步改口径。
  - `references/dual-read-adjudication.md`：成本说明由「~3× 单读」改为「~2–3× 遍数」并写明每轮重发上下文的实际计费；5.1 / 5.2 子代理提示词模板加「读图纪律」4 条（一次并行读完、一次输出即结束、不写中间文件、超 8 张回「超批」）；第十节改写为「派单纪律 + 方法一 / 二 / 三派单表」。
  - `references/reading.md`：新增第十节「读图成本纪律」（派单纪律、拼图规格上限、主会话纪律、成本估算），与第九节呼应。
- 版本号 3.3.0 → 3.4.0（`SKILL.md` frontmatter 与目录树、`README.md`）。

## 3.3.0 — 2026-12-19

- 新增 `assets/adapter_zhixue.json`：智学网（zhixue.com）适配骨架——`auth` 登录探针已填；`selectors` 与 `actions` 留空，待真实阅卷页实测后填（`online.py adapter --show zhixue` 会如实报两条缺项）。
- 多平台化（不再写死云教智学）：
  - `scripts/online.py`：`check_adapter` 改为 `selectors` 与 `actions` 二选一即可（DOM 优先，坐标兜底）；`adapter --show` 打印 `selectors`；`selftest` 16 → 18 项（新增「仅 selectors 通过」「两者全缺报 2 条错」）。
  - `scripts/online_browser.py`：`--adapter` 不再默认 `yjzhixue`——`serve` / `doctor` 未给且会话里没有时直接报错并列出可用适配；`doctor` 支持从 `work/session.json` 读适配；新增 `_adapter_ids()`。
  - `scripts/online_submit.py`：`--adapter` 不再默认 `yjzhixue`，不给报错。
- 文档：`references/channel_online.md` 增「多平台：一个平台一份适配」（两平台对照、接新平台步骤）；`references/commands.md` 示例改 `--adapter zhixue`；`SKILL.md` 目录树补 `adapter_zhixue.json`；`README.md` 版本与说明段改为多平台。

## 3.2.0 — 2026-12-19

- 新增 `scripts/online_browser.py`：线上内核（常驻浏览器 + 单步命令）。
  - 会话层 `serve`：独立持久 profile 或 `--cdp` 接管已开 Edge；按 `adapter.auth` 的 `login_markers` / `ready_markers` 判定登录态，`LOGIN_REQUIRED` 时在同一窗口等人扫码（每 2 秒轮询，最多 `wait_login_sec`）；URL 只给一次，记在 `work/session.json`。
  - 取卷层 `capture`：`selectors.answer_img` DOM 截图 → `actions.clip` → 视口；`uc` 取 `selectors.student_id` 页面学号（无选择器则 `auto-0001`），记 `work/inbox/index.jsonl`。
  - 提交层 `submit`：过闸（READY）+ 同 `uc` 重复提交拦截（`ALREADY_SUBMITTED`）+ 学号一致校验（`STUDENT_MISMATCH`）+ 只点一次 + 等学号变化（未变化记 `UNKNOWN` 且继续阻止重复提交）；三张截图与结论写 `work/submitlog.jsonl`。
  - `doctor`（环境 + 登录态体检）、`selftest`（本地 mock 阅卷页 16 项自测，不碰真平台）。
- `assets/adapter_yjzhixue.json`：新增 `auth`（登录探针配置）与 `selectors` 占位（空着退回坐标，学号一致与翻页校验跳过，填了才生效）。
- 文档：`references/channel_online.md` 增「常驻内核」段；`references/commands.md` 增 `online_browser.py` 命令；`references/architecture.md`、`references/setup-guide.md`、`skill-dependencies.json`、`check_environment.py`、`SKILL.md`（含目录树：脚本 15 → 16）同步提及。
- 新增「使用引导（智能体读）」与触发词（`朱墨怎么用`、`使用说明`、`帮我阅卷`）：`SKILL.md` 顶部、`README.md` 的「装好之后先说什么」、`install.ps1` 装完回显。
- 仓库层：`README.md`、`install.ps1`、`LICENSE`（MIT）、`.gitignore`；`github/` 为发布副本（对应 GitHub 仓库 jomer527/zhumo）。

## 3.1.0 — 2026-12-19

- `scripts/audit_strike.py`：取消「仅 1 分空」限制——R1（相反词并存）、R2（多候选答案）改为对满分 ≤2 的空全部生效；满分 >2 的空仍整条跳过。规则版本 `strike-audit-v1` → `strike-audit-v2`。
- `SKILL.md`：铁律 23 的 R1、R2 括注由「（1 分空）」改为「（1–2 分空）」；底部「目录」代码块补上 `reconcile.py`、`framefit.py`（脚本清单 13 → 15，与 `scripts/` 实际一致）。
- `references/commands.md`：新增 `audit_strike.py` 用法段（用法 / 参数 / 输出），文末补「简单空筛查」流程提示。

## 3.0.0 — 初始

- 在 WorkBuddy 写就并整理后迁入豆包办公的技能包；WorkBuddy 侧版本号为 3.0.0，此前的改动历史留在 WorkBuddy 侧。
- 本版包含：判分核 `grader.py`（rule / audit 两种驱动）、工程壳 `suite.py`、`online` / `paper` 两条通道、输出端 `output.py`、闸门 `reconcile.py` / `dualread.py` / `audit_strike.py`、框位工具 `inkbox.py` / `framefit.py`、涂卡 `choice_scan.py`、结构校验 `structcheck.py` / `chembal.py` 等，共 15 个脚本；内置生物、化学（r15–r18）、英语作文 rubric。