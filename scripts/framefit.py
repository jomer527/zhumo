# -*- coding: utf-8 -*-
"""框线贴边器：把「按印刷横线定的 bbox」改成「按手写贴边的 bbox」，并自检重叠。

背景与实测数据见 references/frame-fit.md。核心四条：
  1. 下边界 = 横线 + pad_b，且不越过下一行 y0 + next_gap（学生骑线写，垂笔在横线下）；
  2. 右边界 = 右邻格起点 - 0.004（长答格放到栏内），行尾常顶到线端甚至越线；
  3. 左边界内收 pad_l、上边界下移 pad_t，让出邻行的垂笔；
  4. 生成后必须重叠自检 = 0。

用法：
    from framefit import fit, overlaps
    v2 = fit(frames, right_caps={0: 0.212, ...})
    assert not overlaps(v2)

frames 每项：(label, x0, y0, x1, y1, score)，坐标均为 0~1 的归一化值。
right_caps：{索引: 右邻格起点}。不给则右边界只放 pad_r。
"""
from __future__ import annotations


def _next_row_y(frames, i, y1):
    """同一页里、本格下方最近一行的 y0（不看 x，下一行常常跨列）。"""
    best = None
    for j, (_l, _x0, y0, _x1, _y1, _s) in enumerate(frames):
        if j == i or y0 < y1 - 0.002:
            continue
        if best is None or y0 < best:
            best = y0
    return best


def fit(frames, right_caps=None, pad_b=0.012, pad_t=0.004, pad_r=0.030,
        pad_l=0.002, next_gap=0.003, cap_gap=0.004, long_frac=0.12):
    """返回贴边后的新 frames（结构同入参）。"""
    right_caps = right_caps or {}
    out = []
    for i, (lab, x0, y0, x1, y1, score) in enumerate(frames):
        nx0 = max(0.0, x0 - pad_l)
        ny0 = y0 + pad_t
        cap = right_caps.get(i)
        if cap is not None:
            cap = cap - cap_gap
            nx1 = cap if (x1 - x0) >= long_frac else min(x1 + pad_r, cap)
        else:
            nx1 = x1 + pad_r
        ny1 = y1 + pad_b
        nxt = _next_row_y(frames, i, y1)
        if nxt is not None:
            ny1 = min(ny1, nxt + next_gap)
        out.append((lab, round(nx0, 4), round(ny0, 4), round(nx1, 4), round(ny1, 4), score))
    return out


def overlaps(frames, tol=0.001):
    """两两重叠对：[(label_a, label_b, ox, oy), ...]；tol 以内不算。"""
    bad = []
    for i, (a, x0, y0, x1, y1, _s) in enumerate(frames):
        for j in range(i + 1, len(frames)):
            b, x2, y2, x3, y3, _t = frames[j]
            ox = min(x1, x3) - max(x0, x2)
            oy = min(y1, y3) - max(y0, y2)
            if ox > tol and oy > tol:
                bad.append((a, b, round(ox, 4), round(oy, 4)))
    return bad


def selfcheck(frames):
    """出报表：重叠数量 + 每格右/下扩量中位数。"""
    import statistics
    bad = overlaps(frames)
    return {'n': len(frames), 'overlaps': bad}


def selftest():
    # 两行两列的示意用例（坐标仅示意版式，不对应任何真实卷面）：
    # v1 的框底压在横线上，v2 要往下、往右放且不互压
    v1 = [
        ('L1', 0.070, 0.4980, 0.166, 0.5289, 1),
        ('L2', 0.216, 0.4980, 0.314, 0.5289, 1),
        ('L3', 0.066, 0.5329, 0.160, 0.5776, 1),
        ('L4', 0.212, 0.5329, 0.310, 0.5776, 1),
    ]
    caps = {0: 0.212, 1: 0.362, 2: 0.212, 3: 0.362}
    v2 = fit(v1, caps)
    bad = overlaps(v2)
    assert not bad, bad
    # 下边界必须比 v1 低、且不超过下一行 y0+gap
    assert v2[0][4] > v1[0][4]
    assert v2[0][4] <= 0.5329 + 0.003 + 1e-9
    # 右边不得超过右邻起点 - cap_gap
    assert v2[0][3] <= 0.212 - 0.004 + 1e-9
    # 左邻格（①）与右邻格（②）之间不该有交叠
    assert v2[1][1] > v2[0][3]
    print('framefit selftest OK  n=%d  overlaps=%d' % (len(v2), len(bad)))
    for r in v2:
        print('  %-8s x %.4f-%.4f  y %.4f-%.4f' % (r[0], r[1], r[3], r[2], r[4]))


if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == 'selftest':
        selftest()
    else:
        print('usage: python framefit.py selftest')
