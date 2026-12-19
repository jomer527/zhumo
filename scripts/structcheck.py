#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""structcheck.py —— 朱墨 · 转录字段校验

结构式、合成路线这类空，判分的依据是**取代基连在哪个位置**。
而转录常常写成「两个结构（COOH/NO2 对位+2CH3）」——读起来完整，
但那个位置信息不在里面。拿这句话判分只能猜，猜出来的中间值最像对的。

这个脚本把「必须有位置」变成机器能查的约束：

    python structcheck.py template --rubric assets/rubric_chem_r17.json
    python structcheck.py check --json trans.json \
           --rubric assets/rubric_chem_r17.json

判分前先跑 check：缺字段就 exit 4，不许进 put。

转录格式（rubric 的 `transcript` 字段声明这一空要什么）：

    {
      "uc": "s03",
      "blanks": {
        "6": {"mode": "structure",
              "structures": [
                {"parent": "苯环",
                 "subs": [{"group": "COOH", "pos": 1},
                          {"group": "NO2",  "pos": 4},
                          {"group": "CH3",  "pos": 3},
                          {"group": "CH3",  "pos": 5}]},
                {"parent": "苯环", "subs": [...]}
              ]},
        "7": {"mode": "path",
              "steps": [{"from": "邻硝基甲苯", "reagent": "Br2/光照", "to": "邻硝基苄溴"}]},
        "3": {"mode": "text", "text": "Kp = (0.1x18%)^2(0.1x47%)^3/(0.1x11%)^3"}
      }
    }

退出码：0 齐 / 4 缺字段（逐条列出缺什么）
"""

import json
import os
import sys

MODES = ("structure", "path", "text")
POS_MIN, POS_MAX = 1, 6


def _arg(argv, key, default=None):
    if key in argv:
        i = argv.index(key)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def _args(argv, key):
    out = []
    for i, a in enumerate(argv):
        if a == key and i + 1 < len(argv):
            out.append(argv[i + 1])
    return out


def load_json(p):
    if not os.path.exists(p):
        raise SystemExit("ERR 文件不存在：%s" % p)
    return json.load(open(p, encoding="utf-8"))


def model_blanks(rubric):
    """rubric 里需要读原图判的空 → {空id: transcript 声明}"""
    out = {}
    for b in rubric.get("blanks") or []:
        if b.get("type") != "model_image":
            continue
        spec = b.get("transcript") or {}
        out[str(b["id"])] = {
            "label": b.get("label") or ("空%s" % b["id"]),
            "mode": spec.get("mode", "text"),
            "require_count": spec.get("require_count"),
            "require_pos": spec.get("require_pos", True),
            "min_subs": spec.get("min_subs", 2),
        }
    return out


# ================================================================ 校验

def check_one(bid, spec, item):
    """校验一个空的转录。返回错误列表（每条一句话，能直接照着改）。"""
    errs = []
    tag = "空%s「%s」" % (bid, spec["label"])
    if item is None:
        return ["%s 缺转录（这一空必须给结构化转录，不能空着）" % tag]
    if not isinstance(item, dict):
        return ["%s 的转录不是对象" % tag]

    mode = item.get("mode") or spec["mode"]
    if mode not in MODES:
        errs.append("%s mode=%r 不认识（应为 %s）" % (tag, mode, "/".join(MODES)))
        return errs

    if mode == "text":
        t = (item.get("text") or "").strip()
        if not t:
            errs.append("%s mode=text 但没有 text 字段" % tag)
        return errs

    if mode == "path":
        steps = item.get("steps")
        if not isinstance(steps, list) or not steps:
            errs.append("%s mode=path 但没有 steps 数组（每一步写着什么试剂变成什么）" % tag)
            return errs
        for i, st in enumerate(steps, 1):
            if not isinstance(st, dict):
                errs.append("%s 第%d步 不是对象" % (tag, i))
                continue
            for f in ("from", "to"):
                if not str(st.get(f) or "").strip():
                    errs.append("%s 第%d步 缺 %s（起点/产物）" % (tag, i, f))
            if not str(st.get("reagent") or "").strip():
                errs.append("%s 第%d步 缺 reagent（试剂条件）" % (tag, i))
        return errs

    # ---- structure ----
    structs = item.get("structures")
    if not isinstance(structs, list) or not structs:
        errs.append("%s mode=structure 但没有 structures 数组"
                    "（哪怕只画了一个也要放进数组）" % tag)
        return errs
    need = spec.get("require_count")
    if need and len(structs) < int(need):
        errs.append("%s 要求 %d 个结构，只给了 %d 个"
                    % (tag, int(need), len(structs)))

    for i, st in enumerate(structs, 1):
        if not isinstance(st, dict):
            errs.append("%s 结构%d 不是对象" % (tag, i))
            continue
        if not str(st.get("parent") or "").strip():
            errs.append("%s 结构%d 缺 parent（母体，如「苯环」）" % (tag, i))
        subs = st.get("subs")
        if not isinstance(subs, list) or not subs:
            errs.append("%s 结构%d 缺 subs（取代基列表）" % (tag, i))
            continue
        if len(subs) < int(spec.get("min_subs") or 2):
            errs.append("%s 结构%d 只有 %d 个取代基，看起来没记全"
                        % (tag, i, len(subs)))
        seen = {}
        for j, su in enumerate(subs, 1):
            if not isinstance(su, dict):
                errs.append("%s 结构%d 取代基%d 不是对象" % (tag, i, j))
                continue
            g = str(su.get("group") or "").strip()
            if not g:
                errs.append("%s 结构%d 取代基%d 缺 group（如 COOH / NO2 / CH3）"
                            % (tag, i, j))
            if spec.get("require_pos", True):
                p = su.get("pos")
                if p is None:
                    errs.append("%s 结构%d 取代基「%s」缺 pos（连在第几个顶点）"
                                % (tag, i, g or "?"))
                elif not isinstance(p, int) or not (POS_MIN <= p <= POS_MAX):
                    errs.append("%s 结构%d 取代基「%s」的 pos=%r 不是 %d~%d"
                                % (tag, i, g or "?", p, POS_MIN, POS_MAX))
                else:
                    if p in seen:
                        errs.append("%s 结构%d 顶点 %d 上写了两个基团（%s 和 %s）"
                                    % (tag, i, p, seen[p], g or "?"))
                    seen[p] = g or "?"
    return errs


def cmd_check(trans_path, rubric_paths):
    trans = load_json(trans_path)
    blanks = (trans.get("blanks") if isinstance(trans.get("blanks"), dict)
              else trans)
    if not isinstance(blanks, dict):
        return 4, "ERR 转录文件里没有 blanks 对象"

    all_errs, all_warn, covered = [], [], set()
    for rp in rubric_paths:
        rub = load_json(rp)
        specs = model_blanks(rub)
        for bid, spec in specs.items():
            covered.add(bid)
            all_errs += check_one(bid, spec, blanks.get(bid))
        # 声明了但 rubric 里没有的空，只提示
        for bid in blanks:
            if bid not in specs:
                all_warn.append("空%s 不在 %s 的 model_image 名单里，忽略"
                                % (bid, os.path.basename(rp)))

    if not covered:
        return 4, "ERR 给的 rubric 里没有 model_image 类型的空，没什么可查的"

    for e in all_errs:
        print("E %s" % e)
    for w in all_warn:
        print("W %s" % w)
    if all_errs:
        print("\n%d 处缺字段。补全再判分——缺位置信息的转录，判分只能是猜。"
              % len(all_errs))
        return 4, ""
    print("OK 转录齐了（%d 个需读图的空）" % len(covered))
    return 0, ""


# ================================================================ 模板

def cmd_template(rubric_paths, out_path):
    tpl = {"uc": "", "blanks": {}}
    for rp in rubric_paths:
        rub = load_json(rp)
        for bid, spec in model_blanks(rub).items():
            m = spec["mode"]
            if m == "structure":
                n = int(spec.get("require_count") or 1)
                tpl["blanks"][bid] = {
                    "mode": "structure",
                    "_label": spec["label"],
                    "structures": [
                        {"parent": "", "_hint": "母体，如 苯环",
                         "subs": [{"group": "", "pos": 0}]} for _ in range(n)],
                }
            elif m == "path":
                tpl["blanks"][bid] = {
                    "mode": "path", "_label": spec["label"],
                    "steps": [{"from": "", "reagent": "", "to": ""}],
                }
            else:
                tpl["blanks"][bid] = {"mode": "text", "_label": spec["label"],
                                      "text": ""}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    json.dump(tpl, open(out_path, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print("OK 模板 → %s（%d 个空，照着填，填完跑 check）"
          % (out_path, len(tpl["blanks"])))
    return 0


# ================================================================ 自测

def chk(name, ok, detail=""):
    global _ok, _total
    _total += 1
    if ok:
        _ok += 1
    print("%s %-28s %s" % ("PASS" if ok else "FAIL", name,
                           "" if ok else "<<< %s" % detail))


_ok = _total = 0


def selftest():
    good = {
        "4": {"mode": "text", "text": "F + 环氧乙烷 → G + C2H5OH"},
        "6": {"mode": "structure", "structures": [
            {"parent": "苯环", "subs": [{"group": "COOH", "pos": 1},
                                        {"group": "NO2", "pos": 4},
                                        {"group": "CH3", "pos": 3},
                                        {"group": "CH3", "pos": 5}]},
            {"parent": "苯环", "subs": [{"group": "COOH", "pos": 1},
                                        {"group": "NO2", "pos": 4},
                                        {"group": "CH3", "pos": 2},
                                        {"group": "CH3", "pos": 6}]},
        ]},
        "7": {"mode": "path", "steps": [
            {"from": "邻硝基甲苯", "reagent": "Br2/光照", "to": "邻硝基苄溴"}]},
    }
    spec6 = {"label": "X 的两种结构简式", "mode": "structure",
             "require_count": 2, "require_pos": True, "min_subs": 2}
    spec7 = {"label": "补充合成路线", "mode": "path", "require_count": None,
             "require_pos": True, "min_subs": 2}

    chk("完整的结构转录通过", check_one("6", spec6, good["6"]) == [],
        str(check_one("6", spec6, good["6"])[:1]))

    # 只给了一个结构
    one = {"mode": "structure", "structures": good["6"]["structures"][:1]}
    chk("少写一个结构被拦", any("要求 2 个" in e for e in check_one("6", spec6, one)))

    # 缺 pos —— 就是这次判错的根源
    nopos = {"mode": "structure", "structures": [
        {"parent": "苯环", "subs": [{"group": "COOH"},
                                    {"group": "NO2", "pos": 4},
                                    {"group": "CH3", "pos": 3}]}]}
    es = check_one("6", spec6, nopos)
    chk("缺 pos 被拦", any("缺 pos" in e for e in es), str(es[:1]))

    # 整个空没给转录
    chk("整空缺转录被拦", check_one("6", spec6, None) != [])

    # pos 越界
    badpos = {"mode": "structure", "structures": [
        {"parent": "苯环", "subs": [{"group": "COOH", "pos": 9},
                                    {"group": "NO2", "pos": 4}]}]}
    chk("pos 越界被拦", any("不是 1~6" in e for e in check_one("6", spec6, badpos)))

    # 同一顶点两个基团
    dup = {"mode": "structure", "structures": [
        {"parent": "苯环", "subs": [{"group": "COOH", "pos": 1},
                                    {"group": "NO2", "pos": 1},
                                    {"group": "CH3", "pos": 3}]}]}
    chk("同顶点冲突被拦", any("写了两个基团" in e for e in check_one("6", spec6, dup)))

    # 路线缺试剂
    badpath = {"mode": "path", "steps": [{"from": "A", "to": "B"}]}
    chk("路线缺试剂被拦", any("缺 reagent" in e for e in check_one("7", spec7, badpath)))

    # text 模式
    chk("text 空通过", check_one("3", {"label": "Kp", "mode": "text",
                                       "require_pos": False},
                                 {"mode": "text", "text": "Kp=..."}) == [])
    chk("text 空文本为空被拦", check_one("3", {"label": "Kp", "mode": "text",
                                               "require_pos": False},
                                         {"mode": "text", "text": " "}) != [])

    # 端到端：写文件跑 check
    import tempfile
    t = tempfile.mkdtemp(prefix="zhumo-struct-")
    tjp = os.path.join(t, "trans.json")
    json.dump({"uc": "s03", "blanks": good}, open(tjp, "w", encoding="utf-8"),
              ensure_ascii=False)
    rp = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "..", "assets", "rubric_chem_r17.json")
    rc, msg = cmd_check(tjp, [rp])
    chk("端到端 check 退出 0", rc == 0, msg[:40])

    bad = dict(good)
    bad["6"] = one
    tjp2 = os.path.join(t, "trans_bad.json")
    json.dump({"blanks": bad}, open(tjp2, "w", encoding="utf-8"),
              ensure_ascii=False)
    rc, _ = cmd_check(tjp2, [rp])
    chk("端到端缺字段退出 4", rc == 4, str(rc))

    tp = os.path.join(t, "tpl.json")
    cmd_template([rp], tp)
    tpl = json.load(open(tp, encoding="utf-8"))
    # chem_r17 有三个 model_image 空：空4 方程式（text）、空6 结构、空7 路线
    chk("模板含 3 个需读图的空", len(tpl["blanks"]) == 3, str(sorted(tpl["blanks"])))
    chk("方程式空默认 text 模式", tpl["blanks"]["4"]["mode"] == "text")
    chk("模板结构数量按 rubric", "structures" in tpl["blanks"]["6"])

    print("\n自测 %d/%d 通过" % (_ok, _total))
    return 0 if _ok == _total else 4


# ================================================================ main

def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "selftest":
        return selftest()
    rubrics = _args(argv, "--rubric")
    if cmd == "template":
        if not rubrics:
            print("ERR 要给 --rubric")
            return 4
        return cmd_template(rubrics, _arg(argv, "--out", "trans.json"))
    if cmd == "check":
        j = _arg(argv, "--json")
        if not j or not rubrics:
            print("ERR 要给 --json 和 --rubric")
            return 4
        return cmd_check(j, rubrics)[0]
    print("ERR 未知命令 %s，可用：template / check / selftest" % cmd)
    return 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
