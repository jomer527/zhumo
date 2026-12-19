#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""online.py —— 朱墨 · 线上改卷通道

线上通道错在「交」，而且交出去的分直接记到学生头上。
所以这一层的重点不是「判」，是「交之前的三道关」和「交得快不快」。

它跟线下通道的分工：
    线下：一份卷多题，先切后判，怕切错
    线上：一题多份，判完就交，怕交错

四个命令，对应四个线上才有的问题：

    adapter   坐标写死在代码里 → 平台一改版就全崩。外置成配置。
    pace      批了一批用了多久？还剩多少？慢在哪？要算出来，不能感觉。
    todo      断点续跑：哪几份缺 B 轮、哪几份有分歧没裁决。
    commit    过闸 + 出交分动作。**没过闸不许交**，这是唯一的硬拦。

回评改分走 suite.py 的 --force，本文件只负责留痕（fixlog.jsonl）。

用法：
    python online.py adapter --list
    python online.py adapter --show yjzhixue
    python online.py pace    --work ./work --target 700
    python online.py todo    --work ./work
    python online.py commit  --work ./work --uc paper01
    python online.py fix     --work ./work --uc paper01 --score 10 --why "第2空原卷写的是种间竞争"
    python online.py selftest

退出码：0 放行 / 4 拦截
"""

import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    import suite
except Exception as e:  # 单独拷走时也要能给出明确错误
    raise SystemExit("ERR 需要同目录的 suite.py：%s" % e)

ADAPTER_DIR = os.path.join(HERE, "..", "assets")
FIXLOG = "fixlog.jsonl"


# ================================================================ 适配配置

def _adapters():
    d = os.path.abspath(ADAPTER_DIR)
    if not os.path.isdir(d):
        return {}
    out = {}
    for f in sorted(os.listdir(d)):
        if f.startswith("adapter_") and f.endswith(".json"):
            try:
                a = json.load(open(os.path.join(d, f), encoding="utf-8"))
                out[a.get("id") or f[len("adapter_"):-len(".json")]] = a
            except json.JSONDecodeError:
                continue
    return out


def check_adapter(a):
    """配置体检。坐标类配置最容易出的错是「只有一组坐标」——
    平台换个皮肤就全废，而废的时候没有任何提示，只会点空。

    每个动作（input / submit）有两路来源：selectors 的 DOM 选择器（优先）或
    actions 的候选坐标（兜底）——至少给一个。只给坐标时仍要求 2~3 组候选。"""
    errs, warns = [], []
    if not a.get("id"):
        errs.append("缺 id")
    acts = a.get("actions") or {}
    sels = a.get("selectors") or {}
    if not isinstance(sels, dict):
        errs.append("selectors 应是对象 {字段: css 选择器}")
        sels = {}
    for act_key, sel_key in (("input", "score_input"), ("submit", "submit_btn")):
        has_sel = bool(sels.get(sel_key))
        v = acts.get(act_key)
        if v and (not isinstance(v, list) or not isinstance(v[0], list)):
            errs.append("actions.%s 应是「坐标列表的列表」，每组 [x,y]" % act_key)
            continue
        if has_sel:
            if v and len(v) < 2:
                warns.append("actions.%s 只有 1 组坐标，建议备 2~3 组（面板换布局时按序试）" % act_key)
            continue
        if not v:
            errs.append("缺 actions.%s 坐标，也没有 selectors.%s（两者至少给一个）" % (act_key, sel_key))
            continue
        if len(v) < 2:
            warns.append("actions.%s 只有 1 组坐标，建议备 2~3 组（面板换布局时按序试）" % act_key)
    for k, v in acts.items():
        if k in ("input", "submit"):
            continue
        if not isinstance(v, list):
            errs.append("actions.%s 应是列表" % k)
    clip = acts.get("clip")
    if clip and (len(clip) != 4):
        errs.append("actions.clip 应是 [x, y, w, h]")
    if not a.get("fallback"):
        warns.append("没写 fallback，坐标全失效时会彻底卡住（建议 fallback: dom）")
    auth = a.get("auth")
    if auth is not None:
        if not isinstance(auth, dict):
            errs.append("auth 应是对象")
        else:
            for mk in ("login_markers", "ready_markers"):
                if mk in auth and not isinstance(auth[mk], list):
                    errs.append("auth.%s 应是列表（marker 语法 url: / text: / selector:）" % mk)
    return errs, warns


def cmd_adapter(argv):
    ads = _adapters()
    if "--list" in argv or len(argv) < 3:
        if not ads:
            print("没有适配配置。放一份到 %s" % os.path.abspath(ADAPTER_DIR))
            return 0
        print("%-14s %-20s %s" % ("ID", "平台", "动作"))
        for k, a in ads.items():
            print("%-14s %-20s %s" % (k, a.get("name", "-"),
                                      "/".join((a.get("actions") or {}).keys())))
        return 0
    aid = argv[argv.index("--show") + 1] if "--show" in argv else argv[2]
    a = ads.get(aid)
    if not a:
        print("ERR 没有 %s。已有：%s" % (aid, "、".join(ads) or "无"))
        return 4
    errs, warns = check_adapter(a)
    print("适配 %s（%s）" % (aid, a.get("name", "-")))
    for k, v in (a.get("selectors") or {}).items():
        print("  sel.%-8s %s" % (k, v))
    for k, v in (a.get("actions") or {}).items():
        print("  %-8s %s" % (k, v))
    for e in errs:
        print("ERR  " + e)
    for w in warns:
        print("WARN " + w)
    return 4 if errs else 0


# ================================================================ 速度

def _ts(s):
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def pace_of(recs, target=None):
    """算节奏。只用账本里的时间戳，不引入任何额外计时——
    额外计时会和真实耗时脱节，而账本时间戳是唯一的既成事实。"""
    # 每份卷取最后一次入账的时间，作为「这份批完」的时刻
    last = {}
    for r in recs:
        uc = r.get("uc")
        t = _ts(r.get("ts", ""))
        if not uc or not t:
            continue
        if uc not in last or t > last[uc]:
            last[uc] = t
    times = sorted(last.values())
    n = len(times)
    if n == 0:
        return {"n": 0}
    span = (times[-1] - times[0]).total_seconds() if n > 1 else 0
    per = span / (n - 1) if n > 1 else 0
    gaps = [(times[i + 1] - times[i]).total_seconds() for i in range(n - 1)]
    recent = gaps[-20:] if len(gaps) >= 5 else gaps
    info = {
        "n": n, "span": span, "per": per,
        "start": times[0], "end": times[-1],
        "recent": (sum(recent) / len(recent)) if recent else 0,
        "max_gap": max(gaps) if gaps else 0,
        "stall": sum(1 for g in gaps if g > 120),   # 超过 2 分钟的空档 = 卡住过
    }
    if target:
        info["target"] = target
        info["left"] = max(0, target - n)
        info["eta"] = info["left"] * (info["recent"] or info["per"])
    return info


def cmd_pace(work, target=None):
    recs = suite._load(work)
    p = pace_of(recs, target)
    if not p["n"]:
        print("账本还是空的，没有节奏可算")
        return 0

    def hms(sec):
        sec = int(sec)
        return "%dh%02dm" % (sec // 3600, (sec % 3600) // 60)

    print("已改 %d 份   起 %s   止 %s   跨度 %s"
          % (p["n"], p["start"].strftime("%H:%M"),
             p["end"].strftime("%H:%M"), hms(p["span"])))
    print("均速 %.1fs/份   最近 %s/份   最长空档 %.0fs"
          % (p["per"], ("%.1fs" % p["recent"]) if p["recent"] else "-",
             p["max_gap"]))
    if p["stall"]:
        print("  有 %d 次超过 2 分钟的空档 —— 多半是面板换布局或提交后不翻页，"
              "值得回看当时在做什么" % p["stall"])
    if target:
        print("目标 %d 份 → 剩 %d 份，预计 %s"
              % (target, p["left"], hms(p["eta"]) if p["left"] else "已完成"))
    if p["per"] and p["per"] > 45:
        print("  提示：均速超过 45s/份，瓶颈通常在「等页面响应」，"
              "不在判分。先查提交后是否多等了一次。")
    return 0


# ================================================================ 待办

def cmd_todo(work):
    """断点续跑的唯一依据。三类待办按危险程度排序：
    CONFLICT（有分歧未裁决）最危险 —— 它会被当成「还没批」而被重复判，
    而重复判往往和第一次判得不一样。"""
    recs = suite._load(work)
    if not recs:
        print("账本空")
        return 0
    by = {}
    for r in recs:
        by.setdefault(r["uc"], []).append(r)
    conflict, wait, ready, problem = [], [], [], []
    for uc, rs in by.items():
        st, sc, why = suite.verdict_of(rs)
        if st == "CONFLICT":
            conflict.append((uc, why))
        elif st == "WAIT":
            wait.append((uc, why))
        elif st == "READY":
            note = " ".join(str(r.get("note") or "") for r in rs)
            if "问题卷" in note:
                problem.append((uc, sc))
            else:
                ready.append((uc, sc))
    print("账本 %d 份：可交 %d / 待补轮 %d / 有分歧 %d / 问题卷 %d"
          % (len(by), len(ready), len(wait), len(conflict), len(problem)))
    if conflict:
        print("\n[必须处理] 有分歧未裁决，这些不能交，也别当没批过：")
        for uc, why in conflict[:20]:
            print("  %-14s %s" % (uc, why))
        if len(conflict) > 20:
            print("  …还有 %d 份" % (len(conflict) - 20))
    if wait:
        print("\n[待补] 缺一轮，补完才能过闸：")
        for uc, why in wait[:10]:
            print("  %-14s %s" % (uc, why))
        if len(wait) > 10:
            print("  …还有 %d 份" % (len(wait) - 10))
    if problem:
        print("\n[人工] 问题卷（按 0 分交，进复核清单）：%s"
              % "、".join(uc for uc, _ in problem[:10]))
    return 0


# ================================================================ 提交

def cmd_commit(work, uc):
    """过闸 + 给交分动作。**这里不放行就绝不交**，没有「差不多」的选项。"""
    recs = [r for r in suite._load(work) if r["uc"] == uc]
    st, sc, why = suite.verdict_of(recs)
    if st != "READY":
        print("HOLD %s  %s  %s" % (uc, st, why))
        print("     不交分。先解决上面这条，再 commit。")
        return 4
    meta = suite._meta(work)
    print("OK   %s  %g/%s 分  可交" % (uc, sc, meta.get("total")))
    # detail 由 tags 生成，不许手写 —— 手写叙述是错分的主要来源
    tags = {}
    for r in recs:
        if r["pass"] in ("C", "A") and r.get("tags"):
            tags = r["tags"]
    detail = " ".join("%s:%g" % (k, float(v)) for k, v in sorted(tags.items(),
                                                                 key=lambda x: str(x[0])))
    print("     tags   %s" % json.dumps(tags, ensure_ascii=False))
    print("     detail [[%s]]  合计 %g = 提交分 %g"
          % (detail, sum(float(v) for v in tags.values()), sc))
    print("     提交动作：python scripts/online_submit.py run --work %s --uc %s --url <阅卷页URL>" % (work, uc))
    return 0


def cmd_fix(work, uc, score, why, tags=None, blank=None):
    """回评改分。必须留痕：改了哪份、从几分到几分、为什么。
    不留痕的改分，事后没人能解释成绩单上那个数字。

    回评的真实形态是「某一空改分」，不是「重填六个数」。
    所以只给总分时，差额自动落到 --blank 指定的那一空——
    否则账本会出现「总分 10、分空合计 12」这种自相矛盾的记录，
    而账本一旦自相矛盾，整批统计就全不可信了。
    """
    if not why:
        print("ERR 回评改分必须写 --why（为什么改）")
        return 4
    recs = [r for r in suite._load(work) if r["uc"] == uc]
    if not recs:
        print("ERR 账本里没有 %s，不能凭空改分" % uc)
        return 4
    st, old, _ = suite.verdict_of(recs)

    if tags is None:
        prev = None
        for r in reversed(recs):
            if r.get("tags"):
                prev = {str(k): float(v) for k, v in r["tags"].items()}
                break
        if prev is None:
            print("ERR 账本里没有分空明细，请用 --tags 给全")
            return 4
        delta = float(score) - sum(prev.values())
        if abs(delta) > 1e-6:
            if blank is None:
                print("ERR 总分差 %+g，但没指明改哪一空。用 --blank 2 指定"
                      % delta)
                return 4
            b = str(blank)
            prev[b] = prev.get(b, 0.0) + delta
            print("    第%s空 %g → %g（差 %+g）"
                  % (b, prev.get(b, 0.0) - delta, prev[b], delta))
        tags = prev

    rc, msg = suite.cmd_put(work, uc, "C", float(score), tags=tags,
                            note="回评改分：%s" % why, force=True)
    if rc != 0:
        print(msg)
        return rc
    rec = {"ts": datetime.now().isoformat(timespec="seconds"), "uc": uc,
           "from": old, "to": float(score), "why": why, "prev_state": st,
           "blank": blank, "tags": tags}
    with open(os.path.join(work, FIXLOG), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("OK  %s  %s → %g（%s）" % (uc, "未定" if old is None else "%g" % old,
                                   float(score), why))
    return 0


# ================================================================ 自测

def selftest():
    import tempfile
    ok = total = 0

    def chk(name, cond, detail=""):
        nonlocal ok, total
        total += 1
        ok += 1 if cond else 0
        print("%s %-30s %s" % ("PASS" if cond else "FAIL", name, detail))

    # 适配配置体检
    good = {"id": "t", "actions": {"input": [[1, 2], [3, 4]],
                                   "submit": [[5, 6], [7, 8]], "clip": [0, 0, 10, 10]},
            "fallback": "dom"}
    e, w = check_adapter(good)
    chk("完整配置通过", not e, str(e))
    one = json.loads(json.dumps(good))
    one["actions"]["input"] = [[1, 2]]
    e2, w2 = check_adapter(one)
    chk("单组坐标给 warn", not e2 and any("只有 1 组" in x for x in w2))
    bad = json.loads(json.dumps(good))
    del bad["actions"]["submit"]
    e3, _ = check_adapter(bad)
    chk("缺 submit 给 err", any("submit" in x for x in e3))
    bad2 = json.loads(json.dumps(good))
    bad2["actions"]["clip"] = [0, 0, 10]
    e4, _ = check_adapter(bad2)
    chk("clip 非 4 元组被拦", any("clip" in x for x in e4))
    dom_only = {"id": "t2", "selectors": {"score_input": "#score", "submit_btn": "#submit"},
                "fallback": "dom"}
    e5, _ = check_adapter(dom_only)
    chk("仅 selectors 通过（无需坐标）", not e5, str(e5))
    empty = {"id": "t3", "actions": {}, "selectors": {}, "fallback": "dom"}
    e6, _ = check_adapter(empty)
    chk("选择器与坐标都缺报错", len(e6) == 2, str(e6))

    # 速度计算
    from datetime import timedelta
    base = datetime(2026, 12, 1, 9, 0, 0)
    recs = []
    for i in range(6):
        t = base + timedelta(seconds=30 * i)
        recs.append({"uc": "u%d" % i, "pass": "A", "score": 10,
                     "ts": t.isoformat(timespec="seconds")})
    p = pace_of(recs)
    chk("均速算对（30s/份）", abs(p["per"] - 30) < 0.01, "%.2f" % p["per"])
    chk("份数算对", p["n"] == 6, str(p["n"]))
    p2 = pace_of(recs, target=10)
    chk("剩余与预估", p2["left"] == 4 and abs(p2["eta"] - 120) < 0.01,
        "剩 %d 预计 %.0fs" % (p2["left"], p2["eta"]))

    # 待办分类
    tmp = tempfile.mkdtemp()
    rp = os.path.join(tmp, "r.json")
    json.dump({"id": "t", "subject": "bio", "driver": "rule", "total": 12,
               "blanks": [{"id": str(i), "max": 2, "type": "numeric",
                           "value": 1} for i in range(1, 7)]},
              open(rp, "w", encoding="utf-8"))
    suite.cmd_init(tmp, rp)
    full = {str(i): 2 for i in range(1, 7)}
    suite.cmd_put(tmp, "A1", "A", 12, tags=full)          # WAIT
    suite.cmd_put(tmp, "A2", "A", 12, tags=full)
    suite.cmd_put(tmp, "A2", "B", 12, tags=full)          # READY
    suite.cmd_put(tmp, "A3", "A", 12, tags=full)
    half = dict(full, **{"2": 0})
    suite.cmd_put(tmp, "A3", "B", 10, tags=half)          # CONFLICT（12 vs 10）
    print("--- todo ---")
    cmd_todo(tmp)
    rs = [r for r in suite._load(tmp) if r["uc"] == "A3"]
    st, _, _ = suite.verdict_of(rs)
    chk("分歧份被判 CONFLICT", st == "CONFLICT", st)

    # commit 拦 WAIT
    rc1 = cmd_commit(tmp, "A1")
    chk("commit 拦只有 A 轮", rc1 == 4, "rc=%d" % rc1)
    rc2 = cmd_commit(tmp, "A2")
    chk("commit 放行 A/B 一致", rc2 == 0, "rc=%d" % rc2)

    # fix：只给总分必须指明改哪一空
    rc3 = cmd_fix(tmp, "A3", 12, "")
    chk("fix 缺理由被拒", rc3 == 4, "rc=%d" % rc3)
    rc3b = cmd_fix(tmp, "A3", 12, "第2空确实写了种间竞争")
    chk("fix 只给总分不指明空被拒", rc3b == 4, "rc=%d" % rc3b)
    rc4 = cmd_fix(tmp, "A3", 12, "第2空原卷写的是种间竞争，A轮把争看成静",
                  blank="2")
    chk("fix 带理由+空号成功", rc4 == 0, "rc=%d" % rc4)
    fixlog = os.path.join(tmp, FIXLOG)
    chk("改分留痕落盘", os.path.exists(fixlog)
        and "种间竞争" in open(fixlog, encoding="utf-8").read())
    st2, sc2, _ = suite.verdict_of([r for r in suite._load(tmp) if r["uc"] == "A3"])
    chk("改分后状态为 READY", st2 == "READY" and abs(sc2 - 12) < 1e-6,
        "%s %s" % (st2, sc2))
    # 差额必须真的落到第2空，而不是只改总分
    last = [r for r in suite._load(tmp) if r["uc"] == "A3"][-1]
    chk("差额落到指定空", abs(float(last["tags"]["2"]) - 2) < 1e-6,
        "空2 = %s" % last["tags"].get("2"))

    print("\n自测 %d/%d 通过" % (ok, total))
    return 0 if ok == total else 1


# ================================================================ 入口

def _arg(argv, key, default=None):
    if key in argv:
        i = argv.index(key)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd = argv[1]
    if cmd == "selftest":
        return selftest()
    if cmd == "adapter":
        return cmd_adapter(argv)
    if cmd == "pace":
        t = _arg(argv, "--target")
        return cmd_pace(_arg(argv, "--work"), int(t) if t else None)
    if cmd == "todo":
        return cmd_todo(_arg(argv, "--work"))
    if cmd == "commit":
        return cmd_commit(_arg(argv, "--work"), _arg(argv, "--uc"))
    if cmd == "fix":
        tags = _arg(argv, "--tags")
        return cmd_fix(_arg(argv, "--work"), _arg(argv, "--uc"),
                       _arg(argv, "--score"), _arg(argv, "--why"),
                       json.loads(tags) if tags else None,
                       _arg(argv, "--blank"))
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
