#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""chembal.py —— 化学方程式配平校验（轻量版）

只做一件事：判断等号两边的**元素个数**与**电荷数**是否相等。
不做：判断反应能否发生、产物是否正确、条件是否合理。
那些是 rubric 的事，不是算术的事。

## 为什么保留上下标信息

`NH₄⁺` 与 `Fe³⁺` 平铺成 `NH4+` / `Fe3+` 之后无法区分：
  NH4+ 的 4 是 H 的下标，电荷只有 +1
  Fe3+ 的 3 是电荷量 +3
两者字符串形式相同，语义相反。

所以归一化时不把上标转成普通数字，而转成 `{4}` `{+}` 这种带标记的形式。
代价是**转录必须保留上标**——这条要写进 rubric，不能靠脚本猜。
猜错的后果是「把 +3 当成 +4」，而它会被判成配平错、给 1 分，没人看得出来。

## 和早期单科实现的关系

早期单科版约 456 行，实测「拦截 1 次、纠正判分 0 次」后整体删除。
本文件只保留其中真正会被用到的部分：元素计数 + 电荷守恒。
没有做「电极式相加」「氧化数推算」——本题用不到，加了就是死代码。

用法：
    python chembal.py "2MnO4- + 5H2C2O4 + 6H+ = 2Mn2+ + 10CO2 + 8H2O"
    python chembal.py --selftest
"""

import re
import sys

# 上标 → 带标记；下标 → 普通数字（下标没有歧义）
SUP_MAP = {
    "⁰": "{0}", "¹": "{1}", "²": "{2}", "³": "{3}", "⁴": "{4}",
    "⁵": "{5}", "⁶": "{6}", "⁷": "{7}", "⁸": "{8}", "⁹": "{9}",
    "⁺": "{+}", "⁻": "{-}",
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "＋": "+", "－": "-", "＝": "=", "→": "=", "⇌": "=", "≒": "=",
}

_PROTECT = {"{+}": "\x01", "{-}": "\x02"}


def normalize(s):
    for k, v in SUP_MAP.items():
        s = s.replace(k, v)
    # NFKC 会把 ⁻ 变成 U+2212 减号，不是 ASCII 连字符，必须统一
    s = s.replace("−", "-").replace("–", "-")
    # 去掉气体/沉淀箭头、空格、脱字符
    return s.replace("↑", "").replace("↓", "").replace(" ", "").replace("^", "")


def _unprotect(s):
    return s.replace("\x01", "{+}").replace("\x02", "{-}")


def split_terms(side):
    """按分隔符 + 切分物种。

    分隔符的判定：**前后都紧邻空格的 +**。
    不能用「任意 +」——`2Mn²⁺ + 10CO₂` 里第一个 + 是电荷，第二个才是分隔符；
    用 `\\s*\\+\\s*` 会把 `Mn2+` 切成 `Mn2` 和 `10CO2`，于是 Mn 被数成 4 个，
    而结果看起来只是「配平错」，没人能发现是切错了。
    （这个 bug 在自测第一条就炸了：标准答案被判成 bad。）

    上标的 + 已被保护成 \\x01，不受影响。
    """
    for k, v in _PROTECT.items():
        side = side.replace(k, v)
    parts = re.split(r"(?<=\s)\+(?=\s)", side)
    if len(parts) == 1:
        # 无空格写法 A+B：退化为「+ 后紧跟新物种」
        parts = re.split(r"\+(?=\s*[0-9A-Z(])", side)
    return [_unprotect(p.strip()) for p in parts if p.strip()]


def expand_parens(s):
    """Ca(OH)2 → CaO2H2；Al2(SO4)3 → Al2S3O12。"""
    for _ in range(10):
        m = re.search(r"\(([^()]*)\)(\d*)", s)
        if not m:
            break
        inner, n = m.group(1), int(m.group(2) or 1)
        s = s[:m.start()] + inner * n + s[m.end():]
    return s


def parse_species(s):
    """返回 (元素计数, 电荷) 或 None。系数已乘进元素数与电荷。"""
    s = expand_parens(s)
    m = re.match(r"(\d*)", s)
    coef = int(m.group(1)) if m.group(1) else 1
    s = s[m.end():]

    charge = 0
    # 优先：上标电荷 {n}{+} / {+}
    m = re.search(r"(\{\d*\})?\{([+-])\}$", s)
    if m:
        g = m.group(1)
        q = int(g[1:-1]) if g and g != "{}" else 1
        charge = q if m.group(2) == "+" else -q
        s = s[:m.start()]
    else:
        # 退化：平铺 [数字][+-]
        m = re.search(r"(\d*)([+-])$", s)
        if m:
            body = s[:m.start()]
            n_el = len(re.findall(r"[A-Z][a-z]?", body))
            q = int(m.group(1)) if m.group(1) else 1
            sign = 1 if m.group(2) == "+" else -1
            if m.group(1) and n_el > 1:
                # 多元素离子 + 数字：数字更可能是下标，电荷记 ±1
                charge = sign
                s = s[:m.start()] + m.group(1)
            else:
                charge = sign * q
                s = body

    els = {}
    for el, n in re.findall(r"([A-Z][a-z]?)(\d*)", s):
        els[el] = els.get(el, 0) + (int(n) if n else 1) * coef
    if not els:
        return None
    return els, charge * coef


def parse_side(side):
    total, chg = {}, 0
    for term in split_terms(side):
        r = parse_species(term)
        if r is None:
            return None
        els, q = r
        for k, v in els.items():
            total[k] = total.get(k, 0) + v
        chg += q
    return total, chg


def check(eq):
    """返回 (status, msg)。status ∈ ok / bad / unknown。

    unknown 的三种成因都会明确说出来，因为它决定要不要回图：
      没等号、无法解析、元素个数异常（上下标丢失的典型症状）
    """
    if "=" not in eq:
        return "unknown", "没找到等号"
    lhs, rhs = eq.split("=", 1)
    L, R = parse_side(lhs), parse_side(rhs)
    if L is None or R is None:
        return "unknown", "无法解析化学式"
    (le, lq), (re_, rq) = L, R

    counts = list(le.values()) + list(re_.values())
    if counts and max(counts) > 40:
        # 单侧某元素超过 40 个，几乎必然是上下标丢失（SO42- 被读成 O42）
        # 阈值取 40 而不是 30：12CO2 + 8H2O 的右侧 O 是 32，那是真实配平错，不该算异常
        return "unknown", "元素个数异常（疑似上下标丢失）"

    diffs = []
    for el in sorted(set(le) | set(re_)):
        a, b = le.get(el, 0), re_.get(el, 0)
        if a != b:
            diffs.append("%s 左%d右%d" % (el, a, b))
    if lq != rq:
        diffs.append("电荷 左%+d右%+d" % (lq, rq))
    if diffs:
        return "bad", "；".join(diffs)
    return "ok", "元素与电荷守恒"


# ---------------------------------------------------------------- 自测

CASES = [
    # (方程, 期望 status, 说明)
    ("2MnO4- + 5H2C2O4 + 6H+ = 2Mn2+ + 10CO2 + 8H2O", "ok", "标准答案"),
    ("2MnO₄⁻ + 5H₂C₂O₄ + 6H⁺ = 2Mn²⁺ + 10CO₂↑ + 8H₂O", "ok", "带上下标与箭头"),
    ("2MnO4- + 5H2C2O4 + 6H+ = 2Mn2+ + 12CO2 + 8H2O", "bad", "CO2 系数错（C、O 不平）"),
    ("2MnO4- + 5H2C2O4 = 2Mn2+ + 10CO2 + 8H2O", "bad", "漏 H+（电荷不平）"),
    ("MnO4- + H2C2O4 + H+ = Mn2+ + CO2 + H2O", "bad", "未配平"),
    ("2MnO4- + 5H2C2O4 + 6H+ = 2Mn2+ + 10CO2 + 8H2O", "ok", "无箭头"),
    ("Ca(OH)2 + 2HCl = CaCl2 + 2H2O", "ok", "括号展开"),
    ("Al2(SO4)3 + 6NaOH = 2Al(OH)3 + 3Na2SO4", "ok", "两组括号"),
    ("2MnO4- + 5H2C2O4 + 6H+ 2Mn2+ + 10CO2 + 8H2O", "unknown", "没等号"),
    ("乱写的东西", "unknown", "无法解析"),
]


def selftest():
    ok = 0
    for eq, want, note in CASES:
        got, msg = check(normalize(eq))
        good = got == want
        ok += good
        print("%s %-22s %-7s %s" % ("PASS" if good else "FAIL", note, got, msg))
    print("\n自测 %d/%d 通过" % (ok, len(CASES)))
    return 0 if ok == len(CASES) else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv or len(sys.argv) < 2:
        sys.exit(selftest())
    st, msg = check(normalize(sys.argv[1]))
    print("%s  %s" % (st, msg))
    sys.exit(0 if st == "ok" else 1)
