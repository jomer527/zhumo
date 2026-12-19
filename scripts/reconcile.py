#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""reconcile.py —— 朱墨 · 判分对账闸门

回答一个问题：**账本里的分，规则引擎照着转录重新判，还是这个分吗？**

为什么需要它
-------------
出卷链路是「看图 → 转录 → 判分 → 写账本 → 出卷」。输出端（铁律 11）只从
账本读分、不重算，这是对的——但代价是：如果判分那一步是「看着图当场拍的」，
没有真的把转录喂给 rubric 跑一遍，账本里的分和规则之间就没有任何约束关系。
一次 10 份的小批就是这样：某空十份里 9 份写了正确答案却都记了 0 分，
出题端、闸门、自测全都不会发现——因为它们都不碰判分那一步。

本闸门把断掉的那一环补上：拿**已经落盘的转录**当唯一事实，逐空重跑规则引擎，
再和账本分数比。凡是「引擎分 ≠ 账本分」，逐条打出来并 exit 4，出卷流程必须停下。

它拦什么
--------
  * 转录误读被当成判分依据（羰基看成羧基、划改后没取最终值）
  * 口径漂移（规则已改、账本没跟上，或反之）
  * 加减法之外的「单空分错了」——这是 suite.gate 的分空合计检查拦不到的

它不拦什么
----------
  * model_image 空（结构式 / 方程式 / 合成路线）：引擎本就不判分，转录里没有对应
    条目时跳过，报告里计入「人工空」。这类空靠 structcheck + 回图。
  * 转录本身写错了：闸门只保证「分与转录一致」，不保证「转录与原卷一致」。
    转录的事实性仍由铁律 16 与看图复核负责。

用法
----
    python reconcile.py --transcript T.json --ledger G.json --rubrics DIR \
                        [--map '{"15":"chem_r15.json",...}'] [--report out.md]
    # 退出码 0 = 全部一致，可出卷；4 = 有差异，禁止出卷
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import grader

DEFAULT_MAP = {"15": "chem_r15.json", "16": "chem_r16.json",
               "17": "chem_r17.json", "18": "chem_r18.json"}


def norm_score(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def reconcile(transcript, ledger, rubrics, qmap):
    """返回 (diffs, stats)。diffs 每条是一份卷一个空的不一致。"""
    rubcache = {}
    for q, fn in qmap.items():
        if os.path.isabs(fn):
            p = fn
        else:
            p = os.path.join(rubrics, fn)
            if not os.path.exists(p):
                alt = os.path.join(rubrics, "rubric_" + os.path.basename(fn))
                if os.path.exists(alt):
                    p = alt
        rubcache[q] = json.load(open(p, encoding="utf-8"))

    def ledger_q(sid, q):
        """账本有两种常见结构：s01.15.1（按题号）与 s01.A.15.1（按面）。
        两种都认——批注流程按面存，判分流程按题号存，不该逼调用方改格式。"""
        rec = ledger.get(sid, {})
        if q in rec:
            return rec[q]
        for face in ("A", "B"):
            if q in rec.get(face, {}):
                return rec[face][q]
        return {}

    diffs, stats = [], {"checked": 0, "match": 0, "manual": 0, "students": set()}
    for sid in sorted(transcript):
        for q, blanks in transcript[sid].items():
            rub = rubcache.get(q)
            if not rub:
                continue
            rule_by_id = {str(b["id"]): b for b in rub["blanks"]}
            acct_q = ledger_q(sid, q)
            for bid, text in blanks.items():
                b = rule_by_id.get(str(bid))
                if b is None:
                    continue
                # model_image：引擎不判分，交人工（铁律 14）
                if b.get("type") == "model_image":
                    stats["manual"] += 1
                    continue
                acct = acct_q.get(str(bid))
                if acct is None:
                    continue
                # 转录员标了「待核」= 这一空没读清，不拿它硬判（铁律 16）
                if isinstance(text, str) and text.startswith("__"):
                    stats["manual"] += 1
                    diffs.append({"sid": sid, "q": q, "blank": bid, "kind": "MANUAL",
                                  "text": text, "engine": None, "ledger": norm_score(acct),
                                  "why": "转录待核，回原图确认后再对账"})
                    continue
                res = grader.judge_rule({"blanks": [b]}, {str(bid): text})["blanks"][str(bid)]
                eng = norm_score(res["score"])
                acc = norm_score(acct)
                stats["checked"] += 1
                stats["students"].add(sid)
                if res["conf"] == "low" or res["flag"] == "image":
                    stats["manual"] += 1
                    diffs.append({"sid": sid, "q": q, "blank": bid, "kind": "MANUAL",
                                  "text": text, "engine": eng, "ledger": acc,
                                  "why": res["why"]})
                elif abs(eng - acc) > 1e-6:
                    diffs.append({"sid": sid, "q": q, "blank": bid, "kind": "DIFF",
                                  "text": text, "engine": eng, "ledger": acc,
                                  "why": res["why"]})
                else:
                    stats["match"] += 1
    stats["students"] = sorted(stats["students"])
    return diffs, stats


def cmd_reconcile(transcript_p, ledger_p, rubrics, qmap, report_p=None):
    transcript = json.load(open(transcript_p, encoding="utf-8"))
    ledger = json.load(open(ledger_p, encoding="utf-8"))
    diffs, stats = reconcile(transcript, ledger, rubrics, qmap)

    hard = [d for d in diffs if d["kind"] == "DIFF"]
    manual = [d for d in diffs if d["kind"] == "MANUAL"]

    lines = ["# 判分对账报告", "",
             "转录：`%s`　账本：`%s`" % (transcript_p, ledger_p), "",
             "核对 %d 空（%d 份），一致 %d，差异 %d，需人工 %d。" %
             (stats["checked"], len(stats["students"]), stats["match"], len(hard), len(manual)),
             ""]
    if hard:
        lines += ["## 差异（引擎分 ≠ 账本分）—— 禁止出卷", "",
                  "| 份 | 空 | 转录 | 引擎 | 账本 | 引擎理由 |",
                  "|---|---|---|---|---|---|"]
        for d in hard:
            lines.append("| %s | %s(%s) | %s | %s | %s | %s |" %
                         (d["sid"], d["q"], d["blank"], d["text"] or "（空）",
                          d["engine"], d["ledger"], d["why"]))
        lines.append("")
    if manual:
        lines += ["## 需人工确认（引擎交人 / 画图空）", "",
                  "| 份 | 空 | 转录 | 引擎 | 账本 | 说明 |",
                  "|---|---|---|---|---|---|"]
        for d in manual:
            lines.append("| %s | %s(%s) | %s | %s | %s | %s |" %
                         (d["sid"], d["q"], d["blank"], d["text"] or "（空）",
                          d["engine"], d["ledger"], d["why"]))
        lines.append("")

    report = "\n".join(lines)
    if report_p:
        with open(report_p, "w", encoding="utf-8") as f:
            f.write(report)

    print(report if not report_p else report.split("\n")[3])
    if hard:
        print("拦截：%d 个空的账本分与规则引擎不符，改分或修规则后重跑。" % len(hard))
        return 4
    print("PASS：账本分与规则引擎逐空一致，可出卷。")
    return 0



# ================================================================ 自测

def selftest():
    """闸门本身也要过自测：能抓差异、能放行一致、能认两种账本结构、待核不误判。"""
    import tempfile
    ok = fail = 0

    def chk(name, cond):
        nonlocal ok, fail
        if cond:
            ok += 1
            print("PASS %-24s" % name)
        else:
            fail += 1
            print("FAIL %-24s" % name)

    d = tempfile.mkdtemp()
    rb = os.path.join(d, "r.json")
    json.dump({"blanks": [
        {"id": "1", "max": 2, "type": "exact_text", "accept": ["A"]},
        {"id": "2", "max": 2, "type": "model_image"},
    ]}, open(rb, "w", encoding="utf-8"))
    qmap = {"15": os.path.basename(rb)}

    t = {"s01": {"15": {"1": "A"}}}
    good_flat = {"s01": {"15": {"1": 2}}}
    good_face = {"s01": {"A": {"15": {"1": 2}}}}
    bad = {"s01": {"15": {"1": 0}}}

    diffs, st = reconcile(t, good_flat, d, qmap)
    chk("两种账本结构都认(flat)", not [x for x in diffs if x["kind"] == "DIFF"])
    diffs, st = reconcile(t, good_face, d, qmap)
    chk("两种账本结构都认(face)", not [x for x in diffs if x["kind"] == "DIFF"])
    diffs, st = reconcile(t, bad, d, qmap)
    chk("账本错分能抓出", len([x for x in diffs if x["kind"] == "DIFF"]) == 1)
    t2 = {"s01": {"15": {"1": "A", "2": "结构式"}}}
    diffs, st = reconcile(t2, good_flat, d, qmap)
    chk("model_image 交人工", st["manual"] == 1)
    t3 = {"s01": {"15": {"1": "__待核__"}}}
    diffs, st = reconcile(t3, good_flat, d, qmap)
    chk("待核转录不误判", st["manual"] == 1 and
        not [x for x in diffs if x["kind"] == "DIFF"])

    print("\n自测 %d/%d 通过" % (ok, ok + fail))
    return 0 if fail == 0 else 4


def main():
    ap = argparse.ArgumentParser(description="朱墨 · 判分对账闸门")
    ap.add_argument("--transcript", help="转录文本 json（传 selftest 跑自测）")
    ap.add_argument("--ledger", help="账本分数 json（grades.json）")
    ap.add_argument("--rubrics", help="rubric 目录")
    ap.add_argument("--map", help="题号→rubric 文件名 json，覆盖默认映射")
    ap.add_argument("--report", help="额外写一份 markdown 报告")
    a = ap.parse_args()
    if a.transcript == "selftest":
        return selftest()
    qmap = json.loads(a.map) if a.map else DEFAULT_MAP
    return cmd_reconcile(a.transcript, a.ledger, a.rubrics, qmap, a.report)


if __name__ == "__main__":
    sys.exit(main())
