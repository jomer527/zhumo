#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""suite.py —— 朱墨 · 工程壳

学科无关的那一半。判分核只回答「这一空几分」，壳负责其余全部：
账本、双轮闸门、未命中聚类、统计、导出。

为什么壳要独立：换一科只换 rubric，壳一行不动。
生物题和英语作文用的是同一套账本、同一套闸门、同一套交分纪律。

用法：
    python suite.py init   --work DIR --subject bio        # 或 --rubric 路径
    python suite.py put    --work DIR --uc CODE --pass A --score 10 --tags '{"1":2,...}'
    python suite.py gate   --work DIR --uc CODE
    python suite.py audit  --work DIR
    python suite.py stats  --work DIR
    python suite.py export --work DIR --csv out.csv
    python suite.py selftest

退出码：0 放行 / 4 拦截（闸门、重复、分不自洽）
"""

import csv
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import datetime

# 科目名 → rubric 路径的解析放在判分核里，壳直接借用。
# 两边各写一份的话，迟早出现「壳认 bio、核不认」的错位。
try:
    from grader import resolve_rubric
except ImportError:  # 单独拷走 suite.py 时退化为只认路径
    def resolve_rubric(arg):
        return os.path.abspath(arg)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    from grader import norm
except Exception:  # 单文件跑也不该崩
    def norm(s):
        return (s or "").strip()

LEDGER = "ledger.jsonl"
META = "meta.json"


# ================================================================ 存储

def _p(work, name):
    return os.path.join(work, name)


def _meta(work):
    p = _p(work, META)
    if not os.path.exists(p):
        raise SystemExit("ERR %s 不是工作目录（缺 meta.json），先跑 init" % work)
    return json.load(open(p, encoding="utf-8"))


def _load(work):
    p = _p(work, LEDGER)
    if not os.path.exists(p):
        return []
    out = []
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _append(work, rec):
    with open(_p(work, LEDGER), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _now():
    return datetime.now().isoformat(timespec="seconds")


# ================================================================ init

def cmd_init(work, rubric_path):
    """建工作目录，并记住「这一批用的是什么标准」。

    记 sha256 不是为了防伪，是为了拦一类事故：
    批到一半把 rubric 改了，后半批按新标准、前半批按旧标准，
    最后分数混在一起谁也说不清哪份该是多少。
    """
    if not os.path.exists(rubric_path):
        return 4, "ERR rubric 不存在：%s" % rubric_path
    rubric = json.load(open(rubric_path, encoding="utf-8"))
    os.makedirs(work, exist_ok=True)
    blank_ids = [str(b["id"]) for b in rubric.get("blanks", [])]
    meta = {
        "rubric": os.path.abspath(rubric_path),
        "sha256": _sha(rubric_path),
        "id": rubric.get("id"),
        "subject": rubric.get("subject"),
        "driver": rubric.get("driver", "rule"),
        "topicNum": rubric.get("topicNum"),
        "total": rubric.get("total"),
        "blank_ids": blank_ids,
        "created": _now(),
    }
    json.dump(meta, open(_p(work, META), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    open(_p(work, LEDGER), "a").close()
    return 0, "OK 工作目录 %s（%s / %s，满分 %s）" % (
        work, meta["subject"], meta["driver"], meta["total"])


# ================================================================ put

def cmd_put(work, uc, pas, score, tags=None, answers=None, conf="high",
            note="", ceiling=None, force=False):
    """入账。三道检查都在这里，一道都不能省。

    1. 标准没变（sha256）
    2. 分空合计 == 提交分（拦加减法错误，纯机械的错只能机器拦）
    3. 同一份卷同一轮不许重复入账（幂等写在提交口，不靠调用方）
    """
    meta = _meta(work)
    rp = meta.get("rubric")
    if rp and os.path.exists(rp) and _sha(rp) != meta["sha256"]:
        return 4, ("ERR 标准文件已变（sha256 不符），拒绝入账。\n"
                   "     换题或改标准后请新建工作目录，别把两套口径混进一本账。")

    if tags is not None:
        s = sum(float(v) for v in tags.values())
        if abs(s - float(score)) > 1e-6:
            return 4, "ERR 分空合计 %g ≠ 提交分 %g，拒绝入账" % (s, score)
        missing = set(meta.get("blank_ids", [])) - set(tags.keys())
        if missing:
            return 4, "ERR tags 缺空 %s，拒绝入账" % sorted(missing)

    if not force:
        for r in _load(work):
            if r["uc"] == uc and r["pass"] == pas:
                return 4, ("DUP %s 的 %s 轮已入账（%g 分），拒绝重复。\n"
                           "     回评改分请加 --force。" % (uc, pas, r["score"]))

    rec = {
        "ts": _now(), "uc": uc, "pass": pas, "score": float(score),
        "tags": tags, "answers": answers, "conf": conf,
        "note": note, "ceiling": ceiling,
        "subject": meta.get("subject"), "rubricId": meta.get("id"),
    }
    _append(work, rec)
    return 0, "OK %s %s轮 入账 %g/%s 分%s" % (
        uc, pas, float(score), meta.get("total"),
        "" if not note else "（%s）" % note)


# ================================================================ gate

def verdict_of(recs):
    """返回 (状态, 分数, 理由)。状态：NONE / WAIT / READY / CONFLICT。

    同轮多条记录时，后写的覆盖前写的（--force 回评改分的语义）。
    """
    if not recs:
        return "NONE", None, "无记录"
    by = {}
    for r in recs:
        by[r["pass"]] = r
    a, b, c = by.get("A"), by.get("B"), by.get("C")

    if c:
        st, sc, why = "READY", c["score"], "C 轮裁决"
    elif a and b:
        if abs(a["score"] - b["score"]) > 1e-6:
            st, sc, why = "CONFLICT", None, "A/B 分差 %+g" % (b["score"] - a["score"])
        elif "low" in (a.get("conf"), b.get("conf")):
            st, sc, why = "CONFLICT", None, "任一轮 confidence=low"
        else:
            st, sc, why = "READY", a["score"], "A/B 一致"
    elif a:
        st, sc, why = "WAIT", None, "只有 A 轮（规则判完，模型未核）"
    else:
        st, sc, why = "WAIT", None, "只有 B 轮（缺 A 轮，不能单独放行）"

    if st == "READY":
        ceil = None
        for r in (c, b, a):
            if r and r.get("ceiling") is not None:
                ceil = r["ceiling"]
                break
        if ceil is not None and sc > ceil:
            st, sc, why = "CONFLICT", None, "分数 %g 超过硬约束上限 %g" % (sc, ceil)
    return st, sc, why


def cmd_gate(work, uc):
    meta = _meta(work)
    recs = [r for r in _load(work) if r["uc"] == uc]
    st, sc, why = verdict_of(recs)
    if st == "READY":
        print("READY   %s  %g/%s 分  —— %s" % (uc, sc, meta.get("total"), why))
        print("        可交分。交分前仍须核对 detail 尾部 [[空:分]] 之和。")
        return 0
    print("%-7s %s  %s" % (st, uc, why))
    if st == "CONFLICT":
        print("        不许交分。补 C 轮并写 reason，或回图重判。")
    elif st == "WAIT":
        print("        等另一轮。单轮不放行，这是设计，不是缺陷。")
    return 4


# ================================================================ audit

def cmd_audit(work):
    """未命中聚类 —— 化学版没有、多科版必须有的一层。

    一份卷判 0 是学生的问题；二十份卷同一个写法判 0，是规则的问题。
    规则引擎不会说话，这个命令替它说。
    """
    meta = _meta(work)
    recs = _load(work)
    if not recs:
        print("账本为空")
        return 0
    print("=== %s / %s，共 %d 条记录 ===" % (
        meta.get("subject"), meta.get("id"), len(recs)))

    if meta.get("driver") == "rule":
        for bid in meta.get("blank_ids", []):
            cnt = Counter()
            for r in recs:
                t = r.get("tags") or {}
                if float(t.get(bid, -1)) == 0:
                    cnt[norm((r.get("answers") or {}).get(bid, ""))] += 1
            if not cnt:
                continue
            total = sum(cnt.values())
            print("\n空%s 未命中聚类（共 %d 份）" % (bid, total))
            for txt, n in cnt.most_common(6):
                hot = n >= 3 or (n >= 2 and n >= total * 0.2)
                tag = "  <<< 高频，疑似规则漏写法" if hot else ""
                print("  %4d×  %s%s" % (n, txt or "（空白）", tag))
    else:
        ded = Counter()
        ceil = Counter()
        for r in recs:
            for d in (r.get("deductions") or []):
                ded[d] += 1
            if r.get("ceiling") is not None and r["ceiling"] < meta.get("total", 0):
                ceil["上限 %g" % r["ceiling"]] += 1
        print("\n硬扣分类型分布")
        for k, n in ded.most_common():
            print("  %4d×  %s" % (n, k))
        print("\n定档上限触发分布")
        for k, n in ceil.most_common():
            print("  %4d×  %s" % (n, k))

    low = [r["uc"] for r in recs if r.get("conf") == "low"]
    if low:
        print("\n待人工定分（%d 条）：%s" % (len(low), "、".join(sorted(set(low))[:12])))
    return 0


# ================================================================ stats / export

def cmd_stats(work):
    meta = _meta(work)
    recs = _load(work)
    if not recs:
        print("账本为空")
        return 0
    # 每份卷只算最终分：有 C 用 C，否则用 A（A/B 一致时同值）
    final = {}
    for r in recs:
        cur = final.get(r["uc"])
        if cur is None or r["pass"] == "C" or (r["pass"] == "A" and cur["pass"] != "C"):
            final[r["uc"]] = r
    scores = [r["score"] for r in final.values()]
    n = len(scores)
    total = meta.get("total") or 0
    print("=== %s / %s ===" % (meta.get("subject"), meta.get("id")))
    print("份数 %d   总分 %g   均分 %.2f / %g   得分率 %.1f%%" % (
        n, sum(scores), sum(scores) / n, total,
        (sum(scores) / n / total * 100) if total else 0))
    if meta.get("driver") == "rule":
        # 每空满分从 rubric 读，不假设都是 2 分——化学有 1 分部分分的空。
        maxes = {}
        try:
            rb = json.load(open(meta["rubric"], encoding="utf-8"))
            maxes = {str(b["id"]): b.get("max", 0) for b in rb.get("blanks", [])}
        except (IOError, OSError, ValueError, KeyError):
            pass
        for bid in meta.get("blank_ids", []):
            got = sum(float((r.get("tags") or {}).get(bid, 0)) for r in final.values())
            hit_n = sum(1 for r in final.values()
                        if (r.get("tags") or {}).get(bid) is not None
                        and float(r["tags"][bid]) > 0)
            mx = maxes.get(bid)
            if mx:
                # 「得分占比」是真实水平（拿到的分 / 满分），
                # 不能叫「得分率」——空4 均分 1.00 会被读成 100%，其实只有 50%。
                print("  空%-2s 得分占比 %5.1f%%   均分 %.2f/%g   得分人数 %d/%d" % (
                    bid, got / (n * mx) * 100, got / n, mx, hit_n, n))
            else:
                print("  空%-2s 均分 %.2f   得分人数 %d/%d" % (bid, got / n, hit_n, n))
    low = sum(1 for r in final.values() if r.get("conf") == "low")
    print("待人工定分 %d 份" % low)
    return 0


def cmd_export(work, csv_path):
    recs = _load(work)
    meta = _meta(work)
    bids = meta.get("blank_ids", [])
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["密号", "轮次", "得分"] + ["空%s" % b for b in bids] +
                   ["置信", "上限", "备注", "时间"])
        for r in recs:
            t = r.get("tags") or {}
            w.writerow([r["uc"], r["pass"], r["score"]] +
                       [t.get(b, "") for b in bids] +
                       [r.get("conf", ""), r.get("ceiling", ""),
                        r.get("note", ""), r["ts"]])
    print("OK 导出 %d 条 → %s" % (len(recs), csv_path))
    return 0


# ================================================================ 自测

def selftest():
    ok = total = 0

    def chk(name, cond, extra=""):
        nonlocal ok, total
        total += 1
        ok += bool(cond)
        print("%s %-26s %s" % ("PASS" if cond else "FAIL", name, extra))

    td1 = tempfile.TemporaryDirectory(prefix="zhumo-")
    tmp = td1.name
    rubric = os.path.join(HERE, "..", "assets", "rubric_bio_r20.json")
    rc, msg = cmd_init(tmp, rubric)
    chk("init 建目录", rc == 0, msg[:40])

    full = {"1": 2, "2": 2, "3": 2, "4": 2, "5": 2, "6": 2}

    def tags_for(score):
        """按每空 2 分构造一组和为 score 的 tags。分空合计必须自洽，否则进不了账。"""
        t, left = {}, float(score)
        for b in ("1", "2", "3", "4", "5", "6"):
            v = min(2.0, left)
            t[b] = v
            left -= v
        return t

    rc, msg = cmd_put(tmp, "T1", "A", 12, tags=full,
                      answers={k: "x" for k in full})
    chk("put A 轮入账", rc == 0, msg[:40])

    rc, _ = cmd_put(tmp, "T1", "A", 12, tags=full)
    chk("put 同轮重复被拒", rc == 4, "DUP")

    rc, _ = cmd_put(tmp, "T2", "A", 11, tags=full)
    chk("put 分不自洽被拒", rc == 4, "11≠12")

    bad = dict(full)
    bad.pop("6")
    rc, _ = cmd_put(tmp, "T3", "A", 10, tags=bad)
    chk("put 缺空被拒", rc == 4, "缺空")

    st, _, _ = verdict_of([r for r in _load(tmp) if r["uc"] == "T1"])
    chk("单 A 轮 → WAIT", st == "WAIT", st)

    rc, _ = cmd_put(tmp, "T1", "B", 12, tags=full)
    st, sc, _ = verdict_of([r for r in _load(tmp) if r["uc"] == "T1"])
    chk("A/B 一致 → READY", st == "READY" and sc == 12, "%s %g" % (st, sc))

    rc, _ = cmd_put(tmp, "T4", "A", 10, tags=tags_for(10))
    rc, _ = cmd_put(tmp, "T4", "B", 8, tags=tags_for(8))
    st, _, why = verdict_of([r for r in _load(tmp) if r["uc"] == "T4"])
    chk("A/B 不一致 → CONFLICT", st == "CONFLICT", why)

    rc, _ = cmd_put(tmp, "T4", "C", 9, tags=tags_for(9), note="回图后定 9")
    st, sc, _ = verdict_of([r for r in _load(tmp) if r["uc"] == "T4"])
    chk("C 轮裁决 → READY", st == "READY" and sc == 9, "%s %g" % (st, sc))

    rc, _ = cmd_put(tmp, "T5", "A", 10, tags=tags_for(10), ceiling=8)
    rc, _ = cmd_put(tmp, "T5", "B", 10, tags=tags_for(10), ceiling=8)
    st, _, why = verdict_of([r for r in _load(tmp) if r["uc"] == "T5"])
    chk("超硬上限 → CONFLICT", st == "CONFLICT", why)

    rc, _ = cmd_put(tmp, "T6", "A", 6, tags=tags_for(6), conf="low")
    rc, _ = cmd_put(tmp, "T6", "B", 6, tags=tags_for(6))
    st, _, why = verdict_of([r for r in _load(tmp) if r["uc"] == "T6"])
    chk("任一轮 low → CONFLICT", st == "CONFLICT", why)

    # 标准被改动 → 拒绝入账
    import shutil
    r2 = os.path.join(tmp, "rubric_copy.json")
    shutil.copy(rubric, r2)
    td2 = tempfile.TemporaryDirectory(prefix="zhumo2-")
    tmp2 = td2.name
    cmd_init(tmp2, r2)
    data = json.load(open(r2, encoding="utf-8"))
    data["total"] = 13
    json.dump(data, open(r2, "w", encoding="utf-8"), ensure_ascii=False)
    rc, msg = cmd_put(tmp2, "T7", "A", 12, tags=full)
    chk("标准改动后拒收", rc == 4 and "sha256" in msg, "标准漂移拦截")

    td1.cleanup()
    td2.cleanup()
    print("\n自测 %d/%d 通过" % (ok, total))
    return 0 if ok == total else 1


# ================================================================ 入口

def _arg(argv, key, default=None):
    return argv[argv.index(key) + 1] if key in argv else default


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd = argv[1]
    if cmd == "selftest":
        return selftest()

    work = _arg(argv, "--work")
    if not work:
        print("缺 --work")
        return 1

    if cmd == "init":
        src = _arg(argv, "--subject") or _arg(argv, "--rubric")
        rc, msg = cmd_init(work, resolve_rubric(src))
    elif cmd == "put":
        tags = json.loads(_arg(argv, "--tags")) if _arg(argv, "--tags") else None
        answers = json.loads(_arg(argv, "--answers")) if _arg(argv, "--answers") else None
        ceil = _arg(argv, "--ceiling")
        rc, msg = cmd_put(work, _arg(argv, "--uc"), _arg(argv, "--pass"),
                          float(_arg(argv, "--score")), tags=tags, answers=answers,
                          conf=_arg(argv, "--conf", "high"),
                          note=_arg(argv, "--note", ""),
                          ceiling=float(ceil) if ceil else None,
                          force="--force" in argv)
    elif cmd == "gate":
        return cmd_gate(work, _arg(argv, "--uc"))
    elif cmd == "audit":
        return cmd_audit(work)
    elif cmd == "stats":
        return cmd_stats(work)
    elif cmd == "export":
        return cmd_export(work, _arg(argv, "--csv", "export.csv"))
    else:
        print("未知子命令：%s" % cmd)
        return 1

    print(msg)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv))
