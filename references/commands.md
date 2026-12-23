# 命令速查

```bash
# ---- 切科目：看表 / 直接写科目键 ----
python scripts/grader.py subjects                                # 列出已注册科目

# ---- 读图空：结构式 / 合成路线的转录必须先过校验 ----
python scripts/structcheck.py template --rubric assets/rubric_chem_r17.json \
        --out trans.json                                         # 出转录模板
python scripts/structcheck.py check --json trans.json \
        --rubric assets/rubric_chem_r17.json                    # 缺 pos 就 exit 4
python scripts/structcheck.py selftest

# ---- 判分核：判一份卷（科目键与 .json 路径等价）----
python scripts/grader.py rule   bio     '{"1":"S型","2":"种间竞争",...}'
python scripts/grader.py audit  english --text essay.txt
python scripts/grader.py check  bio                              # 开批前必跑
python scripts/grader.py selftest                                # 全部 rubric 自测

# ---- 判分对账闸门：出卷前必跑（铁律 20）----
python scripts/reconcile.py --transcript trans.json --ledger grades.json \
        --rubrics assets --report 对账报告.md   # 0=一致可出卷 / 4=有差异禁出卷
python scripts/reconcile.py --transcript selftest                       # 闸门自测

# ---- 简单空识别风险筛查：判完先扫，命中回图核字（铁律 23，strike-audit-v2）----
python scripts/audit_strike.py <ledger.json>                     # 默认写账本同目录 strike_audit.json
python scripts/audit_strike.py <ledger.json> --out audit.json    # 指定输出路径
# 扫满分 ≤2 的空，四类风险：R1 相反词并存 / R2 多候选答案 / R3 划改痕迹标注 / R4 待核旗标
# 只提示不决策：命中项放大回原图核字；输出 rule_version / count / hits

# ---- 工程壳：一批卷 ----
python scripts/suite.py init  --work ./work --subject bio
python scripts/suite.py put   --work ./work --uc paper01 --pass A \
        --score 10 --tags '{"1":2,"2":0,"3":0,"4":2,"5":2,"6":2}' \
        --answers '{"1":"S型","2":"种间静",...}' --conf high
python scripts/suite.py gate  --work ./work --uc paper01     # 0 放行 / 4 拦截
python scripts/suite.py audit --work ./work                     # 未命中聚类
python scripts/suite.py stats --work ./work                     # 份数/均分/得分率
python scripts/suite.py export --work ./work --csv out.csv
python scripts/suite.py selftest

# ---- 线上通道 online（一题多份、平台交分；--adapter 必填，不默认任何平台）----
python scripts/online.py adapter --list                          # 有哪些平台适配（assets/adapter_*.json）
python scripts/online.py adapter --show zhixue                   # 配置体检（平台 id：zhixue 智学网 / yjzhixue 云教智学）
python scripts/online.py pace   --work ./work --target 700       # 速度看板 + 剩余预估
python scripts/online.py todo   --work ./work                    # 断点续跑：缺轮/分歧/问题卷
python scripts/online.py commit --work ./work --uc paper01    # 过闸，不放行不许交
python scripts/online.py fix    --work ./work --uc paper01 \
        --score 10 --blank 2 --why "第2空原卷写的是种间竞争"
python scripts/online.py selftest
# 内置浏览器提交助手（单份；默认 dry-run；加 --yes 才真正打开 Edge 点提交）
python scripts/online_submit.py run --work ./work --uc paper01 \
        --url "https://<阅卷页>" --adapter zhixue
# 线上内核 online_browser（常驻浏览器 + 单步命令；先一个终端 serve，再在另一个终端跑 status/capture/submit/stop）
python scripts/online_browser.py serve   --work ./work --adapter zhixue --url "https://<阅卷页>"
python scripts/online_browser.py status  --work ./work                        # 登录态 + 当前卷学号
python scripts/online_browser.py capture --work ./work                        # → work/inbox/<学号>.png
python scripts/online_browser.py submit  --work ./work --uc <学号>             # 过闸+学号一致 → 填分 → 点一次 → 验翻页
python scripts/online_browser.py stop    --work ./work
python scripts/online_browser.py doctor  --adapter zhixue --url "https://<阅卷页>"   # 环境+登录态体检
python scripts/online_browser.py selftest                                     # mock 阅卷页全流程自测

# ---- 线下通道 paper（整页切块、本地出分）----
python scripts/paper.py qc     --dir ./cards --layout layout.json           # 先筛坏卡
python scripts/paper.py detect --card blank.png --out layout.json           # 自动找题框
python scripts/paper.py layout --card blank.png --out layout.json --rows 4  # 等分兜底
python scripts/paper.py check  --layout layout.json --card card01.png          # 模板体检
python scripts/paper.py split  --card card01.png --layout layout.json --out ./cut
python scripts/paper.py batch  --dir ./cards --layout layout.json --out ./cut
python scripts/paper.py sheet  --dir ./cut --plan sheet.json                # 整卷汇总
python scripts/paper.py selftest

# ---- 框线贴边：没有墨迹包络时的规则兜底（铁律 22）----
python scripts/framefit.py selftest                              # 贴边 + 重叠自检，必须 0

# ---- 最严格识别档：双读—冲突合图（铁律 25）----
python scripts/dualread.py compare --a A.txt --b B.txt \
        --map _blind_map.json --out conflict.csv                 # clean() 后比对
python scripts/dualread.py score --pred final.txt --gt gt.txt    # 完全匹配率 / CER
python scripts/dualread.py selftest

# ---- 选择题涂卡：定位块校准，不靠固定坐标 ----
python scripts/choice_scan.py diag --paper A.pdf --pages 1-10        # 先看读数分布
python scripts/choice_scan.py scan --paper A.pdf --pages 1-52 \
        --key CCBDADDBDADBCD --each 3 --out marks.json               # --each 每题分值，别写死
python scripts/output.py mark ... --choice marks.json                # 连涂卡区一起标

# ---- 定框：先看墨迹占多大，再出框位给人确认 ----
python scripts/inkbox.py report  --paper A.pdf --layout layout.json --pages 1-10
python scripts/inkbox.py suggest --paper A.pdf --layout layout.json \
        --pages 1-10 --out layout_ink.json
python scripts/output.py preview --paper A.pdf --layout layout.json \
        --pages 1-3 --out 框位确认.pdf                          # 开批前必出

# ---- 输出端 output（答题卡判完之后怎么交出去）----
# 题框直接复用 paper 的 layout，不标第二遍
python scripts/output.py check  --layout layout.json --sheet sheet.json \
        --paper 答题卡.jpg                                       # 布局体检
python scripts/output.py report --layout layout.json --sheet sheet.json \
        --ledger ./cut --out 成绩单.md                           # 普通模式
python scripts/output.py mark   --paper 答题卡.jpg --layout layout.json \
        --sheet sheet.json --ledger ./cut                        # 批注层 + 合成件
python scripts/output.py mark   --paper 答题卡.jpg --layout layout.json \
        --sheet sheet.json --ledger ./cut --no-total             # B 面：不画总分框
python scripts/output.py mark   --paper scan_001.jpg --paper scan_002.jpg \
        --layout layout.json --ledger ./cut --dpi 300            # 多页 / 多文件
python scripts/output.py mark   --paper 卡.jpg --layout layout.json \
        --ledger ./cut --mark-right --no-total                    # 勾模式：对打勾、错留白
python scripts/output.py plan   --rubric assets/rubric_bio_r20.json \
        --paper 答题卡.jpg --out plan.json                       # 手写 plan 骨架
python scripts/output.py review --work ./work --out 复核清单.md    # 复核工作台（只读账本）
python scripts/output.py review --work ./work15 --work ./work17 \
        --out 复核清单.md                                        # 多题 / 多工作目录
python scripts/output.py review --ledger ./cut/ledger.jsonl --top 20  # 只列前 20 条队列
python scripts/output.py selftest
```

**复核工作台 `review`**：只读账本，不改分、不重算；状态口径与 `report` 一致（`suite.verdict_of`）。产出四段：总览；「需要重新看的（复核队列）」（必看 = A/B 分歧逐空、问题卷；建议看 = 双轮待核、`confidence=low`、`__待核__` / 逐空 flag、`strike_audit.json` 命中）；逐题争议排行；人工修改记录（`fixlog.jsonl` + 同轮 `--force` 改分）；每份卷状态。`--top N` 只截队列行数；改了分（`online.py fix` / `suite.py put --pass C --note`）重跑一遍即可。

**切科 = 换一个词，不是换一套工具。** `bio` 与 `assets/rubric_bio_r20.json`
等价，`--subject english` 与 `--rubric assets/rubric_english_essay_25.json`
等价。注册表在 `assets/subjects.json`，加一科加一行，不改代码。

**开批顺序不能乱**：`check` → `init` → 逐份 `put A` → 逐份 `put B` → `gate` → 交分 → `stats` / `audit`。

**简单空筛查（铁律 23）**：分进了账本之后跑 `audit_strike.py <ledger.json>`，命中 R1–R4 的空一律放大回原图核字确认——检测器只提示，不决策、不改分。

**校准批（铁律 26）**：开全量前先抽代表性样本——**份数可调**（默认 10–20 份；线上大班可先取前 N 份如 100 份作校准批；同 rubric 复用班级可缩为 3–5 份抽查）——覆盖好/中/差、潦草、涂改、画图结构、长答跨行、空白；老师先给标准分 → 同档位跑一遍 → `reconcile` 对账 + 四类归因（转录错 / 规则漏写法 / 口径分歧 / 读图方法不够）→ 修完重跑 → 再铺全班；流程与 `calib/` 留痕格式见 `references/calibration-batch.md`。

---
