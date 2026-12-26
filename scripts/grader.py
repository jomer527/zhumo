#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""grader.py —— 朱墨 · 多科判分核

一个核，两类驱动：

  rule   逐空判定（填空 / 术语 / 数值 / 选项）
         脚本直接定分，可复现、可审计。生物、化学、物理的填空走这条。

  audit  整体定档（作文 / 长句表述）
         脚本不猜分，只出「体检事实 + 硬扣分 + 定档上限」，档位交模型。
         语文、英语的写作题走这条。

为什么必须分成两类：见 references/architecture.md

用法：
    python grader.py rule   <rubric.json> '<json answers>'
    python grader.py rule   <rubric.json> --file answers.json
    python grader.py audit  <rubric.json> --text essay.txt
    python grader.py audit  <rubric.json> --text essay.txt --json
    python grader.py check  <rubric.json>
    python grader.py selftest [rubrics_dir]

口径（老师 2026-12-07 定，全科通用）：
    默认严格。只有 rubric 里显式写了 mode=loose 的空才宽松。
    「没说宽松，就是严格」——这条写死在 mode_of()，是唯一入口。
"""

import json
import os
import re
import sys
import unicodedata

# 化学配平校验。独立成文件，因为它是一套完整的解析器，
# 混进判分核会让这个文件从「规则表」变成「规则表 + 化学式解析器」。
try:
    import chembal
except ImportError:
    chembal = None

# ================================================================ 基础

PUNCT = [("（", "("), ("）", ")"), ("，", ","), ("；", ";"),
         ("：", ":"), ("、", ","), ("～", "~"), ("—", "-"), ("–", "-")]


def norm(s):
    """全角转半角、去空白、统一标点、去首尾标点。所有匹配前必须过这一步。"""
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    s = re.sub(r"\s+", "", s)
    for a, b in PUNCT:
        s = s.replace(a, b)
    return s.strip("。.、,;:'\" ")


def hit(text, words):
    """返回 text 中命中的词（已规范化）。空串不算命中。"""
    return [w for w in words if w and norm(w) and norm(w) in text]


# ================================================================ 口径

STRICT_WORDS = ("strict", "严格", "严格处理", "严格判定", "严格定义")
LOOSE_WORDS = ("loose", "宽松", "宽松处理", "从宽", "宽松判定")


def mode_of(b):
    """解析一个空的判分口径。缺省 = strict。

    全引擎唯一的口径入口。任何规则函数都不许自己判断宽严——
    否则加一条规则就漏一处判断，「该严格的空被悄悄给了分」就是这么来的。
    """
    m = b.get("mode")
    if m is None:
        return "loose" if b.get("loose") else "strict"
    key = norm(str(m)).lower()
    if key in STRICT_WORDS:
        return "strict"
    if key in LOOSE_WORDS:
        return "loose"
    raise ValueError("空 %s 的 mode 无法识别：%r（只接受 strict / loose）"
                     % (b.get("id"), b.get("mode")))


# ================================================================ 规则函数
# 统一签名：(text, blank) -> (score, conf, why, flag)
#   conf: high 分数确定 / low 分数待人工定
#   flag: none 无人介入 / image 分数已定 0，但疑似看错字，需回图


def r_must_phrase(t, r):
    """必须含核心术语。术语类空专用。

    判断顺序三条，都不能换：
      1. 白名单先于近义 ——「竞争」是「种间竞争」的子串，先判近义会误杀正确答案。
      2. misread_like 先于 near_miss ——「初次生」含「次生」，若先判 near
         就被归成普通错答，丢掉了「可能看错字」这条线索。
      3. 空白先于一切。
    """
    mx = r["max"]
    loose = mode_of(r) == "loose"
    if not t:
        return 0, "high", "空白", "none"
    # reject：硬否决（如 17(3)⑤ 只认溶钙圈，写「蓝绿色溶钙圈」颜色错也判 0）
    bad = hit(t, r.get("reject", []))
    if bad:
        return 0, "high", "命否决词 %s，判 0" % bad, "none"
    if hit(t, [r["phrase"]] + r.get("alias", [])):
        return mx, "high", "命中核心术语「%s」" % r["phrase"], "none"
    mis = hit(t, r.get("misread_like", []))
    if mis:
        if loose:
            return 0, "low", "疑似笔误 %s，宽松口径交人定分" % mis, "none"
        return 0, "high", "字形近似 %s，判0；回图确认是否看错" % mis, "image"
    near = hit(t, r.get("near_miss", []))
    if near:
        if loose:
            return mx, "high", "宽松口径：接受同义写法 %s" % near, "none"
        return 0, "high", "严格定义，擦边 %s 不给分" % near, "none"
    if loose:
        return 0, "low", "宽松口径：未命中「%s」，交人定分" % r["phrase"], "none"
    return 0, "high", "未命中「%s」" % r["phrase"], "none"


def r_any_of(t, r):
    """多组同义表述，命中任一组即满分。理由、过程描述类空专用。"""
    mx = r["max"]
    loose = mode_of(r) == "loose"
    if not t:
        return 0, "high", "空白", "none"
    # 先判错（硬否决优先于半分，跟 r_all_of 一个道理）
    wrong = hit(t, r.get("reject", []))
    if wrong:
        return 0, "high", "含典型错误理由 %s" % wrong, "none"
    # result_only：这组只是「结果」，单独出现给半分；必须与原因组同时出现才满分。
    # 生物阅卷口径：只写「有利于晶体析出」给 1 分，写了「降低溶解度/极性」才给满。
    # require_result：判断前置——result_only 这组没出现，就不看后边的理由，直接 0 分。
    # 生物 17(2)② 口径（老师 2026-12-24 定）：没写出「不能」（或改写成「能」），
    # 理由写得再对也不给分。
    ro = r.get("result_only", [])
    ro_hit = hit(t, ro) if ro else []
    if ro and r.get("require_result") and not ro_hit:
        return 0, "high", "未写判断（须写出 %s 之一），不看理由，判 0" % ro[:2], "none"
    cause = [grp for grp in r["points"] if hit(t, grp)]
    if cause:
        return mx, "high", "命中原因采分点 %s" % cause, "none"
    if ro_hit:
        return mx / 2, "high", "只写结果 %s，未写原因，给半分" % ro_hit, "none"
    wrong = hit(t, r.get("reject", []))
    if wrong:
        return 0, "high", "含典型错误理由 %s" % wrong, "none"
    if loose:
        return 0, "low", "未命中采分点，可能是新表述，需人工确认", "none"
    return 0, "high", "未命中任一采分点（严格口径，不交人）", "none"


def _point_hit(t, p):
    """一个采分点。p 是字符串时按单个词判；p 是列表时按「任一命中」判。

    化学终点现象里「浅红」和「粉红」是同一个采分点的两种写法，
    不能拆成两个 AND 条件——拆了之后写「粉红」的学生会缺「浅红」而丢分。
    """
    if isinstance(p, (list, tuple)):
        return hit(t, list(p))
    return hit(t, [p])


def r_all_of(t, r):
    """要素必须齐全，缺一个不给分。

    reject 是硬否决：出现即 0，不看其它要素写得多好。
    化学滴定终点那空用它——写「紫色」无论多完整都是 0 分，
    因为 KMnO4 过量时溶液才显紫，方向说反了。
    """
    mx = r["max"]
    loose = mode_of(r) == "loose"
    if not t:
        return 0, "high", "空白", "none"
    bad = hit(t, r.get("reject", []))
    if bad:
        return 0, "high", "硬否决：出现 %s" % bad, "none"
    found = [p for p in r["points"] if _point_hit(t, p)]
    missing = [p for p in r["points"] if not _point_hit(t, p)]
    if not missing:
        return mx, "high", "要素齐全", "none"
    # split_points：多要点列举型（如「CaCl2 的作用」两点各 1 分），
    # 命中几组给几组的分。作用/原因类才启用，客观填空仍按全对全错。
    if found and r.get("split_points"):
        n = len(r["points"])
        return mx * len(found) / n, "high", "命中 %d/%d 个要点 %s" % (len(found), n, found), "none"
    if found and loose:
        return 0, "low", "只写了 %s，缺 %s，宽松口径交人" % (found, missing), "none"
    if found:
        return 0, "high", "只写了 %s，缺 %s（严格口径，不给分）" % (found, missing), "none"
    return 0, "high", "要素全缺", "none"


def r_exact_text(t, r):
    """逐字符精确匹配，用于精度敏感的空。

    为什么不能用 numeric：float("1.2600") == float("1.26")。
    末位 0 是有效数字，不是冗余——滴定管读数写 1.26 就是错的，
    转成浮点就把这个信息抹掉了，而且抹掉之后判对，没人发现。
    """
    mx = r["max"]
    if not t:
        return 0, "high", "空白", "none"
    cands = [norm(x) for x in r["accept"]]
    if t in cands:
        return mx, "high", "精确命中 %s" % t, "none"
    if r.get("partial_single"):
        # 填空区多选：答案组合写全才满分，只写一个正确字母给半分。
        # 逐字符比，写错字母（如 ACD 里的 C）不给半分——半分只给「选对一半且没选错」。
        full = set(cands[0])
        got = set(t) - {",", "、"}
        if got == full:
            return mx, "high", "字母相同（顺序不同），满分", "none"
        if got and got <= full and len(got) < len(full):
            return mx / 2, "high", "填空多选只写对一半 %s，给半分" % t, "none"
    if r.get("decimals"):
        nums = re.findall(r"\d+\.?\d*", t)
        if nums:
            got, want = nums[0], cands[0]
            if got.replace(".", "").rstrip("0") == want.replace(".", "").rstrip("0"):
                return 0, "high", "末位 0 缺失：写 %s，应 %s（%d 位小数）" % (
                    got, want, r["decimals"]), "none"
    return 0, "high", "与标准答案不符（应 %s）" % cands[0], "none"


def r_ordered(t, r, raw=None):
    """有序短路判定。化学方程式专用，也可用于任何「顺序不能换」的题。

    化学的判分顺序是老师定的，不是代码定的：
      先看等号 → 再看草酸有没有拆写 → 数物质 → 最后才看配平。
    靠前的一步不过就 0 分，**不再往下判**。

    为什么顺序重要：用 → 代替 = 的卷子，即使配平完全正确也该 0 分，
    因为 → 表示不可逆，而这个反应是可逆条件下的定量滴定。
    如果先判配平再判等号，会给出「配平对，给 1 分」——这是错的。

    为什么要 raw：配平校验必须看原始文本。norm() 的 NFKC 会把
    Fe³⁺ 压成 Fe3+、NH₄⁺ 压成 NH4+，两者的 3 和 4 一个是电荷一个是下标，
    压平之后就分不出来了。所以这一步绕开 norm，直接用 raw。

    每一步支持：
      reject_any    出现即失败（硬否决）
      require_all   必须全部出现
      require_any   至少出现一个
      balance       调 chembal 验配平，能算就定分，算不了标 low
    """
    mx = r["max"]
    if not t:
        return 0, "high", "空白", "none"
    for i, st in enumerate(r["steps"], 1):
        sid = st.get("id", "S%d" % i)
        why = st.get("why", "")
        fail = st.get("fail_score", 0)

        bad = hit(t, st.get("reject_any", []))
        if bad:
            return fail, "high", "[%s] %s：出现 %s" % (sid, why, bad), "none"

        need = st.get("require_all", [])
        if need:
            miss = [p for p in need if not hit(t, [p])]
            if miss:
                return fail, "high", "[%s] %s：缺 %s" % (sid, why, miss), "none"

        anyof = st.get("require_any", [])
        if anyof and not hit(t, anyof):
            return fail, "high", "[%s] %s" % (sid, why), "none"

        if st.get("balance"):
            if chembal is None:
                return fail, "low", "[%s] 配平校验器未加载，需人工确认" % sid, "none"
            stt, msg = chembal.check(chembal.normalize(raw if raw else t))
            if stt == "ok":
                return st.get("pass_score", mx), "high", "[%s] 配平正确" % sid, "none"
            if stt == "bad":
                return fail, "high", "[%s] 配平错：%s" % (sid, msg), "none"
            # unknown：元素或电荷解析不了，分不能定，交人
            return fail, "low", "[%s] %s，配平待人工确认" % (sid, msg), "none"
    return mx, "high", "全部步骤通过", "none"


NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def r_numeric(t, r):
    """数值相等，可去单位，可带容差。严格题按值判，不认近似小数。"""
    mx = r["max"]
    if not t:
        return 0, "high", "空白", "none"
    # require_pct：必须带百分号（老师 2026-12-18 定：16(3)② 只写 17.4 不给分）
    if r.get("require_pct") and "%" not in t:
        return 0, "high", "缺百分号（应写 %g%%）" % r["value"], "none"
    for u in r.get("strip", []):
        t = t.replace(u, "")
    nums = NUM_RE.findall(t)
    if not nums:
        return 0, "high", "未读出数字，回图核对", "image"
    v = float(nums[0])
    if abs(v - r["value"]) <= r.get("tol", 0):
        return mx, "high", "数值正确 %g" % v, "none"
    return 0, "high", "数值 %g 不符（应 %g）" % (v, r["value"]), "none"


COMBO_RE = re.compile(r"[A-F]")


def r_combo(t, r):
    """多选组合：全对满分，真子集部分分，错选 0。"""
    if not t:
        return 0, "high", "未作答", "none"
    picked = set(COMBO_RE.findall(t.upper()))
    corr = set(r["correct"])
    if picked == corr:
        return r["full"], "high", "全选对 %s" % "".join(sorted(picked)), "none"
    if picked and picked < corr:
        return r["partial"], "high", "少选 %s" % "".join(sorted(picked)), "none"
    return 0, "high", "错选 %s" % ("".join(sorted(picked)) or "无"), "none"


def r_manual(t, r):
    """强制交人。用于开放表述、画图、无法枚举的答案。"""
    if not t:
        return 0, "low", "空白（manual 规则仍交人确认）", "none"
    return 0, "low", "manual 规则：需人工定分", "none"


def r_model_image(t, r):
    """模型读图判定。用于画图题、结构简式、合成路线这类规则无法枚举的空。

    引擎本身**不给分**，只声明「这一空必须有人看原图」。和 `manual` 的区别：

    - `manual`：只能人来定，机器没有能力
    - `model_image`：机器能判，但要**看原图**——判据是结构式的取代基位置、
      合成路线的步骤，纯文本转录必然丢信息（见 references/subject_chemistry.md 五）

    返回 `need_image` 标记：分数暂记 0、`conf=low`，进「需回图」清单而不是
    「待人工定分」清单。B 轮（模型读图）看到这个标记就去切原图判，判完用
    `put` 覆盖 —— 这跟线上通道「模型读一题」是同一条路。
    """
    if not t:
        return 0, "low", "空白（model_image 仍要回图确认是否真空）", "image"
    return 0, "low", "model_image：需模型读原图定分（见 chemistry.md 五）", "image"


def r_n_of(t, r):
    """列举型：一组要点里命中至少 min_hits 个才给满分，否则不给分。

    生物「答出2点」类空专用（如 16(4) 生态学原理、17(1) 花椒的作用）。
    与 all_of 的区别：all_of 要求全齐，n_of 只要够数；
    与 split_points 的区别：split_points 按命中数给部分分，n_of 是够数才给。
    """
    mx = r["max"]
    if not t:
        return 0, "high", "空白", "none"
    bad = hit(t, r.get("reject", []))
    if bad:
        return 0, "high", "硬否决：出现 %s" % bad, "none"
    found = [p for p in r["points"] if _point_hit(t, p)]
    need = r.get("min_hits", len(r["points"]))
    if len(found) >= need:
        return mx, "high", "命中 %d 个要点（需 %d 个）%s" % (len(found), need, found), "none"
    return 0, "high", "只命中 %d 个要点（需 %d 个）%s" % (len(found), need, found), "none"


RATIO_EXPR = re.compile(r"\d+(?:\s*[:：∶比]\s*\d+)+")


def r_ratio(t, r):
    """比例空：只认两段的比（a:b）。三段以上的连比（如 1:1:1:1）不是本题答案，跳过，
    否则会被逐段匹配误判成命中。

    require_labels（老师 2026-12-18 定，15(2)③④）：
      * 必须带表型对象——「只写比值不能接受」；
      * 对象顺序与比值配对：正常∶矮小=1∶5 对；矮小∶正常=5∶1 等价对；
        正常∶矮小=5∶1 或 矮小∶正常=1∶5 方向错，0 分。
    """
    mx = r["max"]
    if not t:
        return 0, "high", "空白", "none"
    bad = hit(t, r.get("reject", []))
    if bad:
        return 0, "high", "含否决词 %s，判 0" % bad, "none"
    want = tuple(int(x) for x in re.findall(r"\d+", r["accept"][0]))[:2]
    labels = r.get("require_labels") or []
    ms = [m for m in RATIO_EXPR.finditer(t) if len(re.findall(r"\d+", m.group())) == 2]
    if not ms:
        return 0, "high", "未写出比例（应 %d:%d）" % (want[0], want[1]), "none"
    if labels:
        miss = [l for l in labels if l not in t]
        if miss:
            return 0, "high", "只写比值、没写表型对象（缺 %s），不给分" % "、".join(miss), "none"
    seen = []
    for m in ms:
        a, b = [int(x) for x in re.findall(r"\d+", m.group())][:2]
        seen.append("%d:%d" % (a, b))
        if not labels:
            if (a, b) == want:
                return mx, "high", "比例正确 %d:%d" % (a, b), "none"
            continue
        order = None
        prefix = t[:m.start()]
        pos = [prefix.rfind(l) for l in labels]
        if all(p >= 0 for p in pos):
            order = [l for _, l in sorted(zip(pos, labels))]
        else:
            suffix = t[m.end():]
            pos2 = [suffix.find(l) for l in labels]
            if all(p >= 0 for p in pos2):
                order = [l for _, l in sorted(zip(pos2, labels))]
        if order is None:
            continue
        ok = (a, b) == want if order == list(labels) else (a, b) == (want[1], want[0])
        if ok:
            return mx, "high", "比例正确且表型对象对（%s）%d:%d" % ("∶".join(order), a, b), "none"
    return 0, "high", "比例或对象方向不对（写的是 %s，应 正常∶矮小=%d:%d）" % (
        "、".join(seen), want[0], want[1]), "none"


def r_control(t, r):
    """空白对照液：要求 100μL + 培养基，且不能是「含抗生素」的培养基。

    对照组的作用是排除抗生素本身的影响，所以写成「含抗生素的培养基」是反的，
    必须判 0；「不含抗生素」「无抗生素」「纯培养基」都算对。
    """
    mx = r["max"]
    if not t:
        return 0, "high", "空白", "none"
    if "抗生素" in t and not re.search(r"(不含|无|不加|未加|没有|不添加|未添加|不加有)[^,，。;]{0,4}抗生素", t):
        return 0, "high", "写的是含抗生素的培养基；对照应为不含抗生素（或纯培养基）", "none"
    # 只认 μL（微升），不认 mL：100mL 与 100μL 差 1000 倍
    if not re.search(r"100\s*(?:μl|ul|μL|uL|微升)", t):
        return 0, "high", "未写 100μL（写成 mL 或其他体积均不给分）", "none"
    if "培养基" not in t:
        return 0, "high", "未写培养基", "none"
    # 生理盐水、清水不是培养基，加了也不是纯培养基对照
    if re.search(r"(生理盐水|清水|无菌水|蒸馏水)", t):
        return 0, "high", "对照须为不含抗生素的培养基或纯培养基；加生理盐水/清水不算", "none"
    # 「含…代谢产物 / 含产物」是实验组，不是空白对照；只有「不含/无…产物」才算
    if "代谢产物" in t and not re.search(r"(不含|无|不加|未加|没有|不添加|未添加|不加有)[^,，。;]{0,12}代谢产物", t):
        return 0, "high", "写的是含代谢产物的培养基，不是空白对照", "none"
    # 否定词与「产物」之间可能隔着定语（如「不含清酒乳杆菌代谢产物」），窗口放宽到 12 字
    if re.search(r"(含|加入|加了|加)", t) and "产物" in t and not re.search(r"(不含|无|不加|未加|没有|不添加|未添加|不加有)[^,，。;]{0,12}产物", t):
        return 0, "high", "写的是含产物的培养基，不是空白对照", "none"
    return mx, "high", "对照为 100μL 不含抗生素的液体培养基", "none"


RULES = {
    "must_phrase": r_must_phrase,
    "n_of": r_n_of,
    "any_of": r_any_of,
    "all_of": r_all_of,
    "exact_text": r_exact_text,
    "ratio": r_ratio,
    "control": r_control,
    "ordered": r_ordered,
    "numeric": r_numeric,
    "combo": r_combo,
    "manual": r_manual,
    "model_image": r_model_image,
}


# ================================================================ 逐空判定

def judge_rule(rubric, answers):
    """返回逐空结果。

    两个清单必须分开，这是严格口径的前提：
      * low        —— 分数不确定，需要人定分（严格空永远不进这里）
      * need_image —— 分数已定为 0，但可能看错了字，需要回图核对
    """
    total, mx_total, out = 0, 0, {}
    low, need_image = [], []
    for b in rubric["blanks"]:
        bid = str(b["id"])
        raw = answers.get(bid, "")
        t = norm(raw)
        fn = RULES.get(b["type"])
        if fn is None:
            s, c, why, flag = 0, "low", "未知规则类型 %s" % b["type"], "none"
        elif b["type"] == "ordered":
            # 只有顺序判定需要原始文本：配平校验要区分上下标，norm 会把它们压平
            s, c, why, flag = fn(t, b, raw)
        else:
            s, c, why, flag = fn(t, b)
        total += s
        mx_total += b["max"]
        out[bid] = {"raw": raw, "score": s, "max": b["max"], "conf": c,
                    "why": why, "flag": flag, "mode": mode_of(b)}
        if c == "low":
            low.append(bid)
        if flag == "image":
            need_image.append(bid)
    return {
        "driver": "rule",
        "total": total,
        "max": mx_total,
        "blanks": out,
        "tags": {k: v["score"] for k, v in out.items()},
        "low": low,
        "need_image": need_image,
        "gate": total == sum(v["score"] for v in out.values()),
    }


def detail_from(res):
    """生成 detail。不许模型手写——手写叙述是错分的主要来源。

    尾部 [[空:分 ...]] 之和必须等于提交分，这是到平台之前的最后一道机器闸门。
    """
    parts = []
    for k in sorted(res["blanks"], key=lambda x: int(x) if x.isdigit() else 99):
        v = res["blanks"][k]
        mark = "OK" if v["score"] == v["max"] else ("PART" if v["score"] else "X")
        parts.append("%s:%s(%s)" % (k, mark, v["raw"] or "空"))
    tags = " ".join("%s:%g" % (k, v) for k, v in
                    sorted(res["tags"].items(), key=lambda x: int(x[0])))
    return " ".join(parts) + " [[" + tags + "]]"


# ================================================================ 整体定档

WORD_RE = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)?")
SENT_SPLIT = re.compile(r"[.!?]+")
END_PUNCT = ".!?。！？\"'）”"

# 应用文的称呼与署名不是正文段落，必须剥掉再数段落、查标点。
# 不剥的后果：一封标准三段信会被数成五段，而「Yours,」会被判成句末缺标点。
SALUTATION_RE = re.compile(
    r"^(dear\b.*|hello\b.*|hi\b.*|to whom it may concern\b.*)[,:]?$", re.I)
CLOSING_RE = re.compile(
    r"^(yours\b.*|best wishes\b.*|sincerely\b.*|regards\b.*|"
    r"faithfully\b.*|li hua\b.*|yours ever\b.*)[,:]?$", re.I)


def _wc(text):
    return len(WORD_RE.findall(text))


def _paras(text):
    """按空行切段，并剥掉称呼行与署名行。"""
    out = []
    for p in re.split(r"\n\s*\n", text.strip()):
        p = p.strip()
        if not p:
            continue
        lines = [l.strip() for l in p.splitlines() if l.strip()]
        lines = [l for l in lines
                 if not SALUTATION_RE.match(l) and not CLOSING_RE.match(l)]
        if lines:
            out.append("\n".join(lines))
    return out


def _sents(text):
    return [s for s in SENT_SPLIT.split(text) if s.strip()]


def a_word_count(text, rule, facts):
    wc = _wc(text)
    facts["word_count"] = wc
    lo, hi = rule.get("min"), rule.get("max")
    if lo is not None and wc < lo:
        return False, "词数 %d，低于下限 %d" % (wc, lo), rule.get("deduct", 0), None
    if hi is not None and wc > hi:
        return False, "词数 %d，高于上限 %d" % (wc, hi), rule.get("deduct", 0), None
    return True, "词数 %d（要求 %s–%s）" % (wc, lo, hi), 0, None


def a_paragraphs(text, rule, facts):
    n = len(_paras(text))
    facts["paragraphs"] = n
    need = rule.get("min", 1)
    if n < need:
        return False, "只有 %d 段，少于 %d 段" % (n, need), rule.get("deduct", 0), rule.get("ceiling")
    return True, "%d 段" % n, 0, None


def _kw_hit(word, low):
    """关键词命中判定。写成 /正则/ 的按正则匹配，否则按子串。

    为什么需要正则：日期、人数、地点这类要点写不完——
    「next Friday」「last Sunday」「the 25th of June」列不尽，
    一条 /next (mon|tues|…|sun)day/ 就覆盖了。
    """
    w = word.strip()
    if len(w) >= 2 and w.startswith("/") and w.endswith("/"):
        try:
            return re.search(w[1:-1], low, re.I) is not None
        except re.error:
            return False
    return w.lower() in low


def a_keywords(text, rule, facts):
    low = text.lower()
    groups = rule["points"]
    got, missing = [], []
    for i, g in enumerate(groups, 1):
        if any(_kw_hit(w, low) for w in g):
            got.append(i)
        else:
            missing.append(i)
    facts["keywords"] = {"total": len(groups), "hit": len(got), "missing": missing}
    need = rule.get("min_hit", len(groups))
    if len(got) < need:
        return (False, "要点覆盖 %d/%d（需 %d，缺第 %s 组）"
                % (len(got), len(groups), need, missing),
                rule.get("deduct", 0), rule.get("ceiling"))
    return True, "要点覆盖 %d/%d" % (len(got), len(groups)), 0, None


def a_connectives(text, rule, facts):
    low = text.lower()
    hits = sorted({w for w in rule["list"]
                   if re.search(r"\b%s\b" % re.escape(w.lower()), low)})
    facts["connectives"] = hits
    need = rule.get("min", 0)
    if len(hits) < need:
        return (False, "连接成分 %d 处（需 %d）：%s"
                % (len(hits), need, "、".join(hits) or "无"),
                rule.get("deduct", 0), rule.get("ceiling"))
    return True, "连接成分 %d 处：%s" % (len(hits), "、".join(hits)), 0, None


def a_typos(text, rule, facts):
    low = text.lower()
    found = {}
    for wrong, right in rule.get("map", {}).items():
        n = len(re.findall(r"\b%s\b" % re.escape(wrong.lower()), low))
        if n:
            found[wrong] = {"right": right, "n": n}
    facts["typos"] = found
    if not found:
        return True, "未命中常见拼写错误表", 0, None
    total = sum(v["n"] for v in found.values())
    d = min(total * rule.get("per", 0), rule.get("cap", total))
    detail = "拼写疑似 %d 处：%s" % (
        total, "、".join("%s→%s" % (w, v["right"]) for w, v in found.items()))
    return False, detail, d, None


def a_sentence_len(text, rule, facts):
    sents = _sents(text)
    facts["sentences"] = len(sents)
    if not sents:
        facts["avg_sentence_len"] = 0
        return False, "未识别到句子", 0, None
    avg = _wc(text) / len(sents)
    facts["avg_sentence_len"] = round(avg, 1)
    msgs, ok = [], True
    if avg < rule.get("min_avg", 0):
        ok = False
        msgs.append("平均句长 %.1f 词，句式偏单调" % avg)
    if rule.get("max_avg") and avg > rule["max_avg"]:
        ok = False
        msgs.append("平均句长 %.1f 词，长句堆叠" % avg)
    return ok, ("；".join(msgs) or "平均句长 %.1f 词" % avg), 0, None


def a_punct(text, rule, facts):
    paras = _paras(text)
    bad = [i for i, p in enumerate(paras, 1) if p and p[-1] not in END_PUNCT]
    facts["paragraph_end_ok"] = not bad
    if bad:
        return False, "第 %s 段句末缺标点" % bad, rule.get("deduct", 0), None
    return True, "各段句末标点齐全", 0, None


AUDIT = {
    "word_count": a_word_count,
    "paragraphs": a_paragraphs,
    "keywords": a_keywords,
    "connectives": a_connectives,
    "typos": a_typos,
    "sentence_len": a_sentence_len,
    "punct": a_punct,
}


def band_index(rubric, label):
    for i, b in enumerate(rubric.get("bands", [])):
        if b.get("label") == label:
            return i
    return None


def audit_text(rubric, text):
    """只出事实与约束，不出档位。

    这是与 rule 驱动的根本区别：作文的档位不是算出来的，是读出来的。
    脚本能做的是把「词数够不够、要点齐不齐、连接成分有没有」这些
    可以数的事实摆出来，并给出「因此分数不可能高于第几档」的硬约束。
    """
    facts, checks, deductions, ceilings, flags = {}, [], [], [], []
    for rule in rubric.get("hard_rules", []):
        t = rule.get("type")
        fn = AUDIT.get(t)
        if fn is None:
            flags.append("未知体检项 %s（已跳过）" % t)
            continue
        try:
            ok, detail, deduct, ceil = fn(text, rule, facts)
        except Exception as e:  # 体检项写错不该让整批停下
            flags.append("体检项 %s 执行失败：%s" % (t, e))
            continue
        checks.append({"type": t, "ok": ok, "detail": detail})
        if deduct:
            deductions.append({"type": t, "pts": deduct,
                               "why": rule.get("why") or detail})
        if ceil:
            ceilings.append({"type": t, "band": ceil,
                             "why": rule.get("why") or detail})

    cap = rubric.get("total", 0)
    ceiling = cap
    for c in ceilings:
        i = band_index(rubric, c["band"])
        if i is not None:
            ceiling = min(ceiling, rubric["bands"][i]["max"])
    return {
        "driver": "audit",
        "total": None,
        "max": cap,
        "facts": facts,
        "checks": checks,
        "deductions": deductions,
        "hard_deduct": sum(d["pts"] for d in deductions),
        "ceilings": ceilings,
        "ceiling": ceiling,
        "flags": flags,
        "gate": True,
    }


# ================================================================ 规则体检

def check_rubric(rubric):
    """开批前的口径体检。它拦的是最贵的一类错误：
    标准答案没换，却把整批新卷按旧口径批完了。
    """
    errs, warns = [], []
    driver = rubric.get("driver", "rule")
    if not rubric.get("topicNum"):
        errs.append("缺 topicNum —— 换题后会被按旧标准批完整批")
    if not rubric.get("subject"):
        errs.append("缺 subject —— 多科综合体靠它路由细则")

    if driver == "rule":
        s = 0
        print("%-4s %-13s %-7s %-8s %s" % ("空", "类型", "满分", "口径", "说明"))
        print("-" * 72)
        for b in rubric.get("blanks", []):
            try:
                m = mode_of(b)
            except ValueError as e:
                errs.append(str(e))
                m = "?"
            s += b.get("max", 0)
            if b.get("type") not in RULES:
                errs.append("空 %s 的类型 %r 不存在" % (b.get("id"), b.get("type")))
            note = b.get("label", "")
            if b.get("mode") is None:
                note += "（未标注→默认严格）"
            if m == "loose" and not (b.get("near_miss") or b.get("points")):
                warns.append("空 %s 标了宽松，但没有可放宽的候选写法" % b["id"])
            print("%-4s %-13s %-7s %-8s %s" % (
                b.get("id"), b.get("type"), b.get("max"), m, note))
        print("-" * 72)
        total = rubric.get("total")
        if total is not None and s != total:
            errs.append("各空满分合计 %g ≠ total %g" % (s, total))
        n_loose = sum(1 for b in rubric.get("blanks", []) if mode_of(b) == "loose")
        n = len(rubric.get("blanks", []))
        print("合计 %g 分，%d 空：严格 %d 空，宽松 %d 空" % (s, n, n - n_loose, n_loose))

    elif driver == "audit":
        bands = rubric.get("bands", [])
        print("%-10s %-8s %s" % ("档次", "分值", "说明"))
        print("-" * 72)
        for b in bands:
            print("%-10s %-8s %s" % (b.get("label"), "%g-%g" % (b["min"], b["max"]),
                                     b.get("desc", "")))
        print("-" * 72)
        if bands and bands[-1]["max"] != rubric.get("total"):
            errs.append("最高档上限 %g ≠ total %g" % (bands[-1]["max"], rubric.get("total")))
        for a, b in zip(bands, bands[1:]):
            if b["min"] != a["max"] + 1:
                errs.append("档次不连续：%s(%g) 与 %s(%g)"
                            % (a["label"], a["max"], b["label"], b["min"]))
        for r in rubric.get("hard_rules", []):
            if r.get("type") not in AUDIT:
                errs.append("体检项 %r 不存在" % r.get("type"))
            if r.get("ceiling") and band_index(rubric, r["ceiling"]) is None:
                errs.append("体检项 %s 的 ceiling 档次 %r 不在 bands 里"
                            % (r.get("type"), r["ceiling"]))
        n = len(rubric.get("hard_rules", []))
        print("合计 %g 分，%d 档，%d 个体检项" % (rubric.get("total"), len(bands), n))
        print("注意：audit 驱动不由脚本定档，只给事实与上限。档位必须由模型给出。")

    else:
        errs.append("未知 driver %r（只接受 rule / audit）" % driver)

    for w in warns:
        print("WARN  " + w)
    for e in errs:
        print("ERROR " + e)
    if not errs:
        print("OK 口径体检通过")
    return 1 if errs else 0


# ================================================================ 自测
# 不写死用例，而是从 rubric 反推期望值。
# 好处：新增一科，只要写一份 rubric，自测自动覆盖它。

def _answer_for(b, kind):
    t = b["type"]
    if kind == "full":
        if t == "must_phrase":
            return b["phrase"]
        if t == "any_of":
            return b["points"][0][0]
        if t == "all_of":
            return "，".join(p[0] if isinstance(p, (list, tuple)) else p
                            for p in b["points"])
        if t == "exact_text":
            return b["accept"][0]
        if t == "ordered":
            # 顺序判定没有「标准答案」可反推，必须由 rubric 给出完整答案。
            # 给不出就只能拼要素，拼出来的东西不一定通过配平——所以优先 full_answer。
            if b.get("full_answer"):
                return b["full_answer"]
            toks = []
            for st in b.get("steps", []):
                toks += st.get("require_all", [])
                toks += st.get("require_any", [])[:1]
            return " ".join(toks)
        if t == "numeric":
            return str(b["value"]) + ("%" if b.get("require_pct") else "")
        if t == "ratio":
            lbl = b.get("require_labels") or []
            return ("∶".join(lbl) + "=" if lbl else "") + b["accept"][0]
        if t == "combo":
            return "".join(b["correct"])
    if kind == "blank":
        return ""
    if kind == "near":
        return (b.get("near_miss") or [""])[0]
    if kind == "misread":
        return (b.get("misread_like") or [""])[0]
    return ""


def selftest_rule(rubric):
    ok = total = 0
    for b in rubric["blanks"]:
        bid = str(b["id"])
        mode = mode_of(b)
        cases = []

        # model_image 空（画图、结构简式）引擎本来就不判分，只声明「要看原图」。
        # 给它造「全对期望满分」的用例必然失败——那不是代码错，是问题问错了。
        # 这类空只测两件事：不空时要进 need_image，空白时也要进 need_image。
        if b.get("type") == "model_image":
            total += 2
            res = judge_rule(rubric, {bid: "任意作答内容"})
            good1 = bid in res["need_image"] and res["tags"][bid] == 0
            ok += good1
            print("%s 空%-2s %-16s 进 need_image=%s" % (
                "PASS" if good1 else "FAIL", bid, "有作答",
                bid in res["need_image"]))
            res = judge_rule(rubric, {bid: ""})
            good2 = bid in res["need_image"] and res["tags"][bid] == 0
            ok += good2
            print("%s 空%-2s %-16s 进 need_image=%s" % (
                "PASS" if good2 else "FAIL", bid, "空白",
                bid in res["need_image"]))
            continue

        cases.append(("全对", {bid: _answer_for(b, "full")}, b["max"], None))
        cases.append(("空白", {bid: ""}, 0, None))
        if b.get("near_miss"):
            want = b["max"] if mode == "loose" else 0
            cases.append(("擦边[%s]" % b["near_miss"][0], {bid: _answer_for(b, "near")}, want, None))
        if b.get("misread_like"):
            cases.append(("疑似看错[%s]" % b["misread_like"][0],
                          {bid: _answer_for(b, "misread")}, 0, "flag"))
        if b["type"] == "numeric":
            cases.append(("数值错", {bid: str(b["value"] + 100)}, 0, None))
        if b["type"] == "combo" and len(b.get("correct", [])) > 1:
            cases.append(("少选一个", {bid: b["correct"][0]}, b["partial"], None))
        # 新类型的边界用例由 rubric 自带。引擎不猜「什么算错」——
        # 化学的「用箭头代等号」「草酸拆写」只有老师知道该判几分。
        for c in b.get("selftest_cases", []):
            cases.append((c.get("name", "自定义"), {bid: c["answer"]},
                          c["want"], c.get("mark")))

        for name, ans, want, mark in cases:
            res = judge_rule(rubric, ans)
            got = res["tags"][bid]
            good = got == want
            if mark == "flag" and mode == "strict":
                good = good and bid in res["need_image"]
            total += 1
            ok += good
            print("%s 空%-2s %-16s 得 %g / 期望 %g%s" % (
                "PASS" if good else "FAIL", bid, name, got, want,
                "" if good else "   <<< 不符"))
    return ok, total


def _literal(group):
    """取一组关键词里第一个可直写的写法（跳过 /正则/）。造样本用。"""
    for w in group:
        w = w.strip()
        if not (len(w) >= 2 and w.startswith("/") and w.endswith("/")):
            return w
    return ""


def _fill_text(rubric, short=False):
    """按 rubric 造一段文本：够字数、三段、含要点、含连接成分。

    三段且每段以句号收尾，是为了让「合格样本」真的合格——
    自测样本本身不合格，测出来的通过就没意义。
    """
    cfg = {r["type"]: r for r in rubric.get("hard_rules", [])}
    if short:
        return "Hello."
    kws = [_literal(g) for g in cfg.get("keywords", {}).get("points", [])]
    kws = [k for k in kws if k]
    conn = cfg.get("connectives", {})
    conns = conn.get("list", [])[:max(3, conn.get("min", 3))]
    need = cfg.get("word_count", {}).get("min", 0) + 8
    unit = "It is important for us to take part in it ."
    paras = [" ".join(kws + conns) + " " + " ".join([unit] * 3),
             " ".join([unit] * 3),
             " ".join([unit] * 3)]
    while _wc("\n\n".join(paras)) < need:
        paras[-1] += " " + unit
    return "\n\n".join(paras)


def selftest_audit(rubric):
    ok = total = 0

    good = audit_text(rubric, _fill_text(rubric))
    total += 1
    pass_good = good["hard_deduct"] == 0 and good["ceiling"] == rubric["total"]
    ok += pass_good
    print("%s 体检-合格样本      扣 %g 分，上限 %g" % (
        "PASS" if pass_good else "FAIL", good["hard_deduct"], good["ceiling"]))

    bad = audit_text(rubric, _fill_text(rubric, short=True))
    total += 1
    pass_bad = bad["hard_deduct"] > 0 and any(
        d["type"] == "word_count" for d in bad["deductions"])
    ok += pass_bad
    print("%s 体检-字数不足      扣 %g 分（应 > 0）" % (
        "PASS" if pass_bad else "FAIL", bad["hard_deduct"]))

    total += 1
    pass_ceil = bad["ceiling"] < rubric["total"]
    ok += pass_ceil
    print("%s 体检-给硬上限      %g 分（应 < %g）" % (
        "PASS" if pass_ceil else "FAIL", bad["ceiling"], rubric["total"]))

    total += 1
    no_kw = _fill_text(rubric)
    cfg = {r["type"]: r for r in rubric.get("hard_rules", [])}
    if "keywords" in cfg:
        for g in cfg["keywords"]["points"]:
            for w in g:
                no_kw = no_kw.replace(w, "something")
        miss = audit_text(rubric, no_kw)
        pass_miss = miss["facts"]["keywords"]["hit"] < cfg["keywords"].get("min_hit", 99)
    else:
        pass_miss = True
    ok += pass_miss
    print("%s 体检-要点缺失      能识别出缺要点" % ("PASS" if pass_miss else "FAIL"))
    return ok, total


def selftest(rubdir):
    names = [f for f in os.listdir(rubdir) if f.endswith(".json")]
    if any(f.startswith("rubric_") for f in names):
        names = [f for f in names if f.startswith("rubric_")]
    files = sorted(names)
    if not files:
        print("没有找到 rubric：%s" % rubdir)
        return 1
    ok = total = 0
    for f in files:
        p = os.path.join(rubdir, f)
        rubric = json.load(open(p, encoding="utf-8"))
        print("\n=== %s（%s / %s）===" % (f, rubric.get("subject"),
                                         rubric.get("driver", "rule")))
        rc = check_rubric(rubric)
        total += 1
        ok += (rc == 0)
        if rubric.get("driver", "rule") == "rule":
            a, b = selftest_rule(rubric)
        else:
            a, b = selftest_audit(rubric)
        ok += a
        total += b
    print("\n自测 %d/%d 通过" % (ok, total))
    return 0 if ok == total else 1


# ================================================================ 入口

def _load(path):
    return json.load(open(path, encoding="utf-8"))


SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUBJECTS = os.path.join(SKILL_DIR, "assets", "subjects.json")


def load_subjects():
    """读科目注册表。文件缺失时返回空表，不报错——注册表是便利层，不是必需品。"""
    try:
        data = _load(SUBJECTS)
    except (IOError, OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if not k.startswith("_")}


def resolve_rubric(arg):
    """把科目名或路径统一成 rubric 绝对路径。

    这一层存在的唯一理由：换科不该需要记住文件路径。
    `bio` 和 `assets/rubric_bio_r20.json` 必须等价，否则「切一科」
    的实际成本是「翻目录找路径」，用两次就会开始复制粘贴路径。
    """
    if not arg:
        raise SystemExit("缺 rubric（给科目名，如 bio，或给 .json 路径）")
    if arg.endswith(".json"):
        if not os.path.exists(arg):
            raise SystemExit("rubric 不存在：%s" % arg)
        return os.path.abspath(arg)
    subs = load_subjects()
    if arg in subs:
        p = os.path.join(SKILL_DIR, subs[arg]["rubric"])
        if not os.path.exists(p):
            raise SystemExit("科目 %s 的 rubric 丢失：%s" % (arg, p))
        return p
    raise SystemExit("未知科目 %r。已注册：%s" % (arg, "、".join(subs) or "（无）"))


def cmd_subjects():
    subs = load_subjects()
    if not subs:
        print("科目注册表为空：%s" % SUBJECTS)
        return 1
    print("%-10s %-8s %-6s %-8s %s" % ("科目键", "名称", "驱动", "满分", "说明"))
    print("-" * 74)
    for key, v in subs.items():
        try:
            r = _load(os.path.join(SKILL_DIR, v["rubric"]))
            total, subj = r.get("total", "?"), r.get("subject", "?")
        except (IOError, OSError, ValueError):
            total, subj = "缺失", "?"
        print("%-10s %-8s %-6s %-8s %s" % (
            key, v.get("name", ""), v.get("driver", ""), total, v.get("note", "")))
    print("\n用法：python grader.py rule <科目键> '<答案JSON>'")
    print("      python grader.py audit <科目键> --text essay.txt")
    return 0


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd = argv[1]

    if cmd == "selftest":
        here = os.path.dirname(os.path.abspath(__file__))
        d = argv[2] if len(argv) > 2 else os.path.join(here, "..", "assets")
        return selftest(os.path.abspath(d))

    if cmd == "subjects":
        return cmd_subjects()

    if len(argv) < 3:
        print(__doc__)
        return 1
    rubric = _load(resolve_rubric(argv[2]))

    if cmd == "check":
        return check_rubric(rubric)

    if cmd == "rule":
        if len(argv) < 4:
            print(__doc__)
            return 1
        if argv[3] == "--file":
            answers = _load(argv[4])
        else:
            answers = json.loads(argv[3])
        res = judge_rule(rubric, answers)
        for k in sorted(res["blanks"], key=int):
            v = res["blanks"][k]
            mark = "" if v["flag"] == "none" else "  [需回图]"
            print("  空%-2s %g/%g [%s|%s] %s%s  <- %r" % (
                k, v["score"], v["max"], v["mode"], v["conf"], v["why"], mark, v["raw"]))
        print("SUMMARY %g/%g" % (res["total"], res["max"]))
        if res["low"]:
            print("需人工定分：%s" % ",".join(res["low"]))
        if res["need_image"]:
            print("需回图核对：%s" % ",".join(res["need_image"]))
        print("detail: %s" % detail_from(res))
        return 0

    if cmd == "audit":
        if len(argv) < 4:
            print(__doc__)
            return 1
        if argv[3] == "--text":
            text = open(argv[4], encoding="utf-8").read()
        else:
            text = sys.stdin.read()
        res = audit_text(rubric, text)
        if "--json" in argv:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        print("【体检事实】")
        for k, v in res["facts"].items():
            print("  %-16s %s" % (k, v))
        print("【逐项】")
        for c in res["checks"]:
            print("  %s %-14s %s" % ("OK  " if c["ok"] else "FAIL", c["type"], c["detail"]))
        if res["deductions"]:
            print("【硬扣分】")
            for d in res["deductions"]:
                print("  -%g  %s" % (d["pts"], d["why"]))
        print("【硬约束】")
        print("  扣分合计 %g，分数上限 %g/%g" % (
            res["hard_deduct"], res["ceiling"], res["max"]))
        for c in res["ceilings"]:
            print("  不得高于 %s：%s" % (c["band"], c["why"]))
        if res["flags"]:
            print("【告警】")
            for f in res["flags"]:
                print("  " + f)
        print("\n档位由模型据上述事实给出。脚本不猜分。")
        return 0

    print("未知子命令：%s" % cmd)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
