# 更新日志

版本号写在 `SKILL.md` frontmatter 的 `version` 字段里。

## 3.1.0 — 2026-12-19

- `scripts/audit_strike.py`：取消「仅 1 分空」限制——R1（相反词并存）、R2（多候选答案）改为对满分 ≤2 的空全部生效；满分 >2 的空仍整条跳过。规则版本 `strike-audit-v1` → `strike-audit-v2`。
- `SKILL.md`：铁律 23 的 R1、R2 括注由「（1 分空）」改为「（1–2 分空）」；底部「目录」代码块补上 `reconcile.py`、`framefit.py`（脚本清单 13 → 15，与 `scripts/` 实际一致）。
- `references/commands.md`：新增 `audit_strike.py` 用法段（用法 / 参数 / 输出），文末补「简单空筛查」流程提示。

## 3.0.0 — 初始

- 在 WorkBuddy 写就并整理后迁入豆包办公的技能包；WorkBuddy 侧版本号为 3.0.0，此前的改动历史留在 WorkBuddy 侧。
- 本版包含：判分核 `grader.py`（rule / audit 两种驱动）、工程壳 `suite.py`、`online` / `paper` 两条通道、输出端 `output.py`、闸门 `reconcile.py` / `dualread.py` / `audit_strike.py`、框位工具 `inkbox.py` / `framefit.py`、涂卡 `choice_scan.py`、结构校验 `structcheck.py` / `chembal.py` 等，共 15 个脚本；内置生物、化学（r15–r18）、英语作文 rubric。