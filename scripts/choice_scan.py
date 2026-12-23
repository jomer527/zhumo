"""选择题（涂卡区）自动识别与判分。

三条硬经验，来自线下答题卡实测：

1. **用定位块校准，不用固定坐标。** 每页有 7 个印刷黑块：左侧 5 个（逐行各一）、
   右侧 2 个（选择题区首行、末行）、外加一个标题块在 x≈0.60 处干扰。
   左侧黑块的 x 在各页之间从 0.035 漂到 0.050（扫描 App 每页裁边不同），
   而选择题行高只有 26px，1% 页高就跨行——不做校准必错行。

2. **格子坐标不能拿"涂黑块"反推。** A 列几乎没人涂（答案里只有两题选 A），
   按涂黑块聚类，第一簇会落在 B 格上，整列偏一格。这里的 12 个列坐标是
   20 页 238 个涂黑块归一化后聚出来的（每格被涂 3~31 次），稳定到 ±5px。

3. **涂黑判据看格内非白占比，不分离字母。** 格子里印着 A/B/C/D，字母顺序
   固定，直接按整格的暗度判断涂没涂。钢笔/2B 涂黑非白占比 0.85~1.0；
   铅笔涂的黑不实，0.55~0.75；空白格只有印刷字母和边框，0.15~0.35。

单选区里涂了两个及以上选项的，直接判错（多选不给分）。

用法：
    python scripts/choice_scan.py scan --paper A.pdf --pages 1-52 \
        --key CCBDADDBDADBCD --out marks.json
    python scripts/choice_scan.py diag --paper A.pdf --pages 1-10   # 看读数分布
"""
import sys
import os
import json

# ---- 12 列（归一化：以左黑块 x=0、右黑块 x=1 的线性坐标）----
# 左栏 1-5、中栏 6-10、右栏 11-14，各 4 个选项；实测列距 0.0348
COL_NX = [0.1348, 0.1702, 0.2050, 0.2399,
          0.3432, 0.3774, 0.4125, 0.4464,
          0.5507, 0.5845, 0.6191, 0.6547]

CELL_W = 0.01694          # 42px / 2480px（A4 @300dpi）
CELL_H = 0.00741          # 26px / 3509px
# 内缩比例：横向要躲开左右两条 2~3px 粗的边框（格子位置有 ±5px 误差，
# 留 7px 余量），纵向只需 2px——字母高度几乎顶满格高，纵向多缩会把字切掉。
INSET_X = 0.17
INSET_Y = 0.08

DARK = 120                # 深色（钢笔/2B）
MID = 100                # 灰区下界：铅笔涂出来的大片灰在这个区间
WHITE = 190               # 非白上限（铅笔灰也算）
DARK_FILL = 0.55          # 深色占比下限：钢笔墨黑/2B 涂黑判据（实测涂黑最低 0.65）
MID_FILL = 0.30           # 中间灰度占比：铅笔涂是成片的灰，空白格只有白底+黑笔画
UNSURE_MID = 0.22         # 介于两者之间 → 报"待确认"，不自己定

TOTAL_Q = 14              # 单选 1-14


def _need_fitz():
    try:
        import fitz  # noqa
        return fitz
    except Exception:
        raise SystemExit("需要 PyMuPDF：pip install pymupdf")


def _page_gray(fitz, doc, page_no, dpi):
    pix = doc[page_no].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    import numpy as np
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)


def _integral(m):
    import numpy as np
    I = np.zeros((m.shape[0] + 1, m.shape[1] + 1), np.float64)
    I[1:, 1:] = m.cumsum(0).cumsum(1)
    return I


def _solid_rects(g, thr=110, ratio=0.86):
    """找实心矩形块（定位块、涂黑的格子），返回 (x, y, w, h, 分数)。"""
    import numpy as np
    H, W = g.shape
    w = max(20, int(0.0161 * W))
    h = max(14, int(0.0068 * H))
    m = (g < thr).astype(np.float32)
    I = _integral(m)
    S = I[h:, w:] - I[:-h, w:] - I[h:, :-w] + I[:-h, :-w]
    R = S / float(w * h)
    ys, xs = np.nonzero(R > ratio)
    if not len(ys):
        return []
    order = np.argsort(-R[ys, xs])
    taken = np.zeros_like(R, bool)
    out = []
    for k in order:
        y, x = int(ys[k]), int(xs[k])
        if taken[max(0, y - 14):y + 14, max(0, x - 14):x + 14].any():
            continue
        taken[y, x] = True
        out.append((x, y, w, h, float(R[y, x])))
    return out


def find_anchors(g, band=(0.20, 0.37)):
    """定位 7 个锚块：返回 (xL, xR, span, 5 行 y) 或 (None, 原因)。"""
    import numpy as np
    H, W = g.shape
    rects = [r for r in _solid_rects(g) if band[0] < r[1] / H < band[1]]
    # 必须按 y 排序：同一列的 x 只差 0.0005，按 (x,y) 排会把行序打乱
    left = sorted(((r[0] / W, r[1] / H) for r in rects
                   if r[0] / W < 0.10 and r[1] / H > 0.25), key=lambda t: t[1])
    right = sorted(((r[0] / W, r[1] / H) for r in rects
                    if r[0] / W > 0.80 and r[1] / H > 0.25), key=lambda t: t[1])
    if len(left) < 5:
        return None, "左侧定位块只找到 %d 个（要 5 个）" % len(left)
    if len(right) < 2:
        return None, "右侧定位块只找到 %d 个（要 2 个）" % len(right)
    left = left[-5:]                      # 多余的是标题块，y 更小
    xL = float(np.median([a for a, b in left]))
    xR = float(np.median([a for a, b in right]))
    rows = [b for a, b in left]
    # 右侧两块应落在首行、末行上；偏差大说明锚点有误
    if abs(right[0][1] - rows[0]) > 0.006 or abs(right[-1][1] - rows[-1]) > 0.006:
        return None, "右侧锚块与左侧行位不一致（首 %.3f/%.3f 末 %.3f/%.3f）" % (
            right[0][1], rows[0], right[-1][1], rows[-1])
    return (xL, xR, xR - xL, rows), ""


def cell_fill(g, x0, y0, w, h, inset_x=INSET_X, inset_y=INSET_Y):
    """格内采样，返回 (非白占比 <190, 深色占比 <120)。

    空白格这两项都不为 0：格内印着字母，笔画粗、占格面积 1/4 上下，
    <120 就能到 0.34。所以判"涂没涂"不能只看"有没有黑"，要看
    黑到什么程度——涂黑时字母被盖住，深色占比会从 0.34 跳到 0.65+。
    """
    import numpy as np
    H, W = g.shape
    dx = int(w * inset_x)
    dy = int(h * inset_y)
    xa, xb = int(x0) + dx, int(x0 + w) - dx
    ya, yb = int(y0) + dy, int(y0 + h) - dy
    if xb <= xa or yb <= ya:
        return 0.0, 0.0
    sub = g[max(0, ya):yb, max(0, xa):xb]
    if sub.size == 0:
        return 0.0, 0.0
    pale = float((sub < WHITE).mean())
    deep = float((sub < DARK).mean())
    mid = float(((sub >= MID) & (sub < WHITE)).mean())
    return pale, deep, mid


def scan_page(g):
    """读一页：返回 (14×4 的 (非白, 深) 矩阵, 诊断信息 dict)。"""
    import numpy as np
    H, W = g.shape
    got, why = find_anchors(g)
    if not got:
        return None, {"err": why}
    xL, xR, span, rows = got
    mat = [[(0.0, 0.0)] * 4 for _ in range(TOTAL_Q)]
    for qi in range(TOTAL_Q):
        col = qi // 5 if qi < 10 else 2
        row = qi % 5 if qi < 10 else qi - 10
        if row >= len(rows):
            continue
        for oi in range(4):
            x = (xL + COL_NX[col * 4 + oi] * span) * W
            y = rows[row] * H
            mat[qi][oi] = cell_fill(g, x, y, CELL_W * W, CELL_H * H)
    return mat, {"anchors": got}


def verdict(pale, deep, mid):
    """单格判"涂/空/待确认"。

    三条实测边界（560 格，10 页）：
      空白格  deep 0.33~0.50  mid ≤0.20   —— 格内只有印刷字母的粗笔画
      涂黑格  deep 0.65~1.00  mid 0.12~0.48
      铅笔涂  deep 偏低但 mid 成片偏高（这批没遇到，留判据）
    deep 与 paper 底色无关，mid 与笔画粗细无关，两个一起看才不误判。
    """
    if deep >= DARK_FILL:
        return "涂"
    if mid >= MID_FILL and pale >= 0.55:      # 成片的灰：铅笔
        return "涂"
    if deep >= 0.45 or mid >= UNSURE_MID:     # 落在缝里，交给人看
        return "待确认"
    return "空白"


def marks_of(mat):
    """从读数矩阵判出每题涂了哪几个选项；第二个返回值是待确认项。"""
    out, unsure = [], []
    for qi in range(len(mat)):
        hits = []
        for oi in range(4):
            v = verdict(*mat[qi][oi])
            if v == "涂":
                hits.append(oi)
            elif v == "待确认":
                unsure.append((qi + 1, LETTERS[oi],
                               [round(x, 2) for x in mat[qi][oi]]))
        out.append(hits)
    return out, unsure


LETTERS = "ABCD"


def grade(marks, key, multi_ok=False, each=2):
    """判分。返回每题的 (选中字母串, 判定, 得分)。

    multi_ok=False（单选区）：涂 2 个及以上直接判错，0 分。
    each 是每题分值——各地不同（湖南卷单选常见 3 分/题），别写死。
    """
    out = []
    for i, hits in enumerate(marks):
        sel = "".join(LETTERS[h] for h in hits) or "-"
        k = key[i] if i < len(key) else "?"
        if not hits:
            out.append((sel, "未作答", 0))
        elif len(hits) >= 2:
            out.append((sel, "多选判错" if not multi_ok else "多选", 0))
        elif LETTERS[hits[0]] == k:
            out.append((sel, "对", each))
        else:
            out.append((sel, "错", 0))
    return out


def _parse_pages(spec, n):
    if not spec:
        return list(range(n))
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part))
    return [i - 1 for i in out if 1 <= i <= n]


def cmd_scan(paper, pages=None, key="", out="marks.json", dpi=300, multi_ok=False,
             each=2):
    fitz = _need_fitz()
    doc = fitz.open(paper)
    picked = _parse_pages(pages, len(doc))
    res, bad = [], []
    for i in picked:
        g = _page_gray(fitz, doc, i, dpi)
        mat, info = scan_page(g)
        if mat is None:
            bad.append({"page": i + 1, "err": info["err"]})
            continue
        marks, unsure = marks_of(mat)
        rec = {"page": i + 1,
               "sel": ["".join(LETTERS[h] for h in m) or "-" for m in marks],
               "fill": [[round(mat[q][o][0], 2) for o in range(4)] for q in range(TOTAL_Q)]}
        if key:
            gd = grade(marks, key, multi_ok, each)
            rec["grade"] = [{"sel": s, "verdict": v, "score": sc} for s, v, sc in gd]
            rec["score"] = sum(sc for _, v, sc in gd)
        if unsure:
            rec["unsure"] = unsure
        res.append(rec)
        doc.close() if False else None
    doc.close()
    payload = {"paper": os.path.basename(paper), "key": key,
               "multi_ok": multi_ok, "each": each, "total_max": TOTAL_Q * each,
               "dark_fill": DARK_FILL, "mid_fill": MID_FILL,
               "students": res, "failed": bad}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    print("识别 %d 页，失败 %d 页 → %s" % (len(res), len(bad), out))
    for b in bad:
        print("  ERR p%d %s" % (b["page"], b["err"]))
    if key:
        for r in res:
            line = " ".join("%2d%s%s" % (i + 1, r["sel"][i],
                                         {"对": "✓", "错": "✗", "未作答": "·",
                                          "多选判错": "×2"}.get(r["grade"][i]["verdict"], ""))
                            for i in range(TOTAL_Q))
            print("  p%-3d %d/%d  %s" % (r["page"], r["score"], TOTAL_Q * each, line))
            if r.get("unsure"):
                print("       ? 待确认 %s" % r["unsure"])
    return 0


def cmd_diag(paper, pages=None, dpi=300):
    """打印每格的读数分布，用来核对阈值。"""
    fitz = _need_fitz()
    doc = fitz.open(paper)
    picked = _parse_pages(pages, len(doc))
    allv = []
    for i in picked:
        g = _page_gray(fitz, doc, i, dpi)
        mat, info = scan_page(g)
        if mat is None:
            print("p%d ERR %s" % (i + 1, info["err"]))
            continue
        for q in range(TOTAL_Q):
            for o in range(4):
                allv.append(mat[q][o])
    doc.close()
    import numpy as np
    v = np.array(allv)
    print("采样 %d 格" % len(v))
    for name, idx in (("非白<190", 0), ("深色<120", 1), ("灰 100-190", 2)):
        col = v[:, idx]
        print("  %-11s 分位 5%%/25%%/50%%/75%%/95%%/99%% = %s" % (
            name, np.round(np.percentile(col, [5, 25, 50, 75, 95, 99]), 2)))
    for name, idx in (("深色<120", 1), ("灰 100-190", 2)):
        h, edges = np.histogram(v[:, idx], bins=20, range=(0, 1))
        print("直方图 %s：" % name)
        for k in range(20):
            print("  %.2f~%.2f  %s %d" % (edges[k], edges[k + 1], "#" * (h[k] // 2), h[k]))
    return 0


def selftest():
    import numpy as np
    ok = 0

    def chk(name, cond, extra=""):
        nonlocal ok
        if cond:
            ok += 1
            print("  ok   %s" % name)
        else:
            print("  FAIL %s %s" % (name, extra))

    # 1) 列坐标必须单调递增，且 12 个
    chk("12 个列坐标", len(COL_NX) == 12, str(len(COL_NX)))
    chk("列坐标递增", all(COL_NX[i] < COL_NX[i + 1] for i in range(11)))
    # 栏内四列等距约 0.035；跨栏的那一段是栏间距（0.10），不参与
    gaps = [COL_NX[i + 1] - COL_NX[i] for i in (0, 1, 2, 4, 5, 6, 8, 9, 10)]
    chk("栏内列距约 0.035", all(0.025 < g < 0.045 for g in gaps),
        str([round(g, 4) for g in gaps]))
    chk("三栏起点递增", COL_NX[0] < COL_NX[4] < COL_NX[8])

    # 2) cell_fill 在纯白/纯黑/半灰上
    white = np.full((60, 80), 255, np.uint8)
    black = np.zeros((60, 80), np.uint8)
    gray = np.full((60, 80), 175, np.uint8)
    chk("纯白 0", cell_fill(white, 10, 10, 42, 26)[0] == 0.0)
    chk("纯黑 1", cell_fill(black, 10, 10, 42, 26)[0] == 1.0)
    chk("灰铅笔非白占比高", cell_fill(gray, 10, 10, 42, 26)[0] > 0.9)
    chk("灰铅笔深色占比低", cell_fill(gray, 10, 10, 42, 26)[1] == 0.0)

    # 3) 涂没涂：深色占比 / 中间灰度成片 / 落在缝里报待确认
    mat = [[(0.42, 0.34, 0.12)] * 4 for _ in range(TOTAL_Q)]
    mat[0][2] = (0.70, 0.20, 0.45)   # 铅笔涂 C：深色少，但灰成片
    mat[1][0] = (0.95, 0.96, 0.15)   # 钢笔涂 A
    mat[3][1] = (0.55, 0.52, 0.18)   # 模糊：深色刚过线，灰不成片
    mk2, uns = marks_of(mat)
    chk("钢笔涂能识别", 0 in mk2[1], str(mk2[1]))
    chk("铅笔涂能识别", 2 in mk2[0], str(mk2[0]))
    chk("空白格不误判", mk2[2] == [], str(mk2[2]))
    chk("模糊格报待确认", any(u[0] == 4 for u in uns), str(uns))
    chk("待确认不算作答", 1 not in mk2[3], str(mk2[3]))
    chk("纯黑判涂", verdict(1.0, 1.0, 0.0) == "涂")
    chk("纯白判空", verdict(0.0, 0.0, 0.0) == "空白")

    # 4) 判分口径
    mk = [[0], [2], [0, 1], [], [1]]
    key = "ADBAD"
    g5 = grade(mk, key)
    chk("单选取对", g5[0][1] == "对" and g5[0][2] == 2)
    chk("分值可配（3 分/题）", grade([[0]], "A", each=3)[0][2] == 3)
    chk("单选取错", g5[1][1] == "错" and g5[1][2] == 0)
    chk("多选判错", g5[2][1] == "多选判错" and g5[2][2] == 0)
    chk("未作答", g5[3][1] == "未作答" and g5[3][2] == 0)
    chk("选中字母串", g5[2][0] == "AB" and g5[1][0] == "C")

    # 5) 页码解析
    chk("页码解析", _parse_pages("1-3,5", 10) == [0, 1, 2, 4])
    print("自测 %d 条" % ok)
    return 0 if ok == 22 else 1


def _arg(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    if cmd == "selftest":
        return selftest()
    if cmd == "diag":
        return cmd_diag(_arg(argv, "--paper"), _arg(argv, "--pages"),
                        int(_arg(argv, "--dpi", 300)))
    if cmd == "scan":
        return cmd_scan(_arg(argv, "--paper"), _arg(argv, "--pages"),
                        _arg(argv, "--key", ""), _arg(argv, "--out", "marks.json"),
                        int(_arg(argv, "--dpi", 300)),
                        multi_ok=("--multi" in argv),
                        each=int(_arg(argv, "--each", 2)))
    print("未知命令 %s" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
