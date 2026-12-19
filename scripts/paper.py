#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""paper.py —— 朱墨 · 线下答题卡通道

线上通道错在「交」，线下通道错在「切」。这个文件专门对付「切」。

为什么切图要单独一层：切错区域是最隐蔽的错。
    切到相邻题的一角，判分器照样给分，闸门照样放行，
    分数进了账本，没有任何信号提示你错了。
    ——线上交错的还能回评，切错的连是哪一块都说不清。

所以本层的重点不是「切」，是「切完敢不敢用」：
    qc            整卡体检（全白 / 黑边 / 框线出界 / 不闭合 / 比例不符）
    detect        自动发现题框（投影法，框线长而连续、笔画短而断续）
    layout check  模板体检（越界 / 重叠 / 面积过小）
    split         按模板切，逐块算质量指标；跨页题自动拼接
    sheet         整卷多题汇总成一个总分

用法：
    python paper.py qc      --dir ./cards --layout layout.json     # 先筛坏卡
    python paper.py detect  --card blank.png --out layout.json     # 自动找框
    python paper.py layout  --card card.png --out layout.json      # 等分格子（兜底）
    python paper.py check   --layout layout.json --card card.png   # 模板体检
    python paper.py split   --card card.png --layout layout.json --out ./cut
    python paper.py batch   --dir ./cards --layout layout.json --out ./cut
    python paper.py sheet   --dir ./cut --plan sheet.json           # 整卷汇总
    python paper.py selftest

退出码：0 正常 / 4 拒用（模板错、切图越界、区域重叠、有问题答题卡）
"""

import json
import os
import sys

try:
    from PIL import Image
except ImportError:
    Image = None

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# 判定阈值。写成常量是为了让它们可被审计——阈值藏在代码里，出了事没人知道该调哪个。
WHITE_LEVEL = 235      # 灰度 >= 此值算「白」
TOUCH_BAND = 6         # 距边缘多少像素内算「触边带」
LINE_COVER = 0.85      # 沿边覆盖率 >= 此值 → 整条连续暗线（框线/扫描黑边）
CUT_COVER = 0.02       # 覆盖率在此值与 LINE_COVER 之间 → 局部墨迹被边界截断
BLANK_RATIO = 0.995    # 留白率超过此值 → 这块基本是空的
OVERLAP_MAX = 0.02     # 两区域重叠面积 / 较小区域面积，超过即模板错
MIN_AREA = 0.004       # 区域面积下限（占整页比例），过小必是标错了

# 自动发现题框的阈值。答题卡本质是表格，框线是「长而连续」的暗线，
# 手写笔画是「短而断续」的——这条差异就是全部依据。
DETECT_RUN = 0.30      # 横线至少占页宽的比例，短于此算笔画不算线
DETECT_RUN_V = 0.15    # 竖线至少占页高的比例。框高通常远小于页高，阈值必须更低，
                       # 否则每题独立的方框（竖边只有框那么长）一条都检不出来
DETECT_INK = 0.004     # 框内墨迹率高于此值 → 有印刷内容（题号、答题横线）
DETECT_GAP = 6         # 相邻线合并距离（缩放坐标系像素），双线框/粗线要并成一条
DETECT_MIN_H = 0.022   # 候选格最小高度（占页高），再窄是装饰线不是答题区
DETECT_MIN_W = 0.055   # 候选格最小宽度（占页宽）
DETECT_MAXW = 900      # 检测前缩到这个宽度，版面结构不随分辨率变

# 整卡体检阈值。逐块质检看的是「这一块切得对不对」，
# 整卡体检看的是「这张卡还值不值得切」——两件事，不能混。
QC_EDGE_TOL = 3        # 线端点距画面边缘多少像素内算「顶到边了」
QC_DARK_EDGE = 6       # 边缘连续全暗多少像素算扫描黑边
QC_BLANK_PAGE = 0.999  # 整页留白率超过此值 = 白纸 / 扫描失败。
                       # 卡得这么死是因为：只有真的什么都没扫上才算废卷，
                       # 有一点印刷内容（哪怕只印了框线）就还能切。
QC_EDGE_LINE = 0.45    # 题框某条边的沿边覆盖率低于此值 = 这条边没框线
QC_ASPECT = 0.06       # 宽高比与模板相差超过此值 = 可能少扫了一条边

_SIDE_CN = {"top": "上", "bottom": "下", "left": "左", "right": "右"}

# 二值查找表：暗→255，白→0。用 point() 走 C 层，比逐像素循环快两个量级。
_INK = bytes(255 if i < WHITE_LEVEL else 0 for i in range(256))


# ================================================================ 图像工具

def _need_pil():
    if Image is None:
        raise SystemExit("ERR 需要 Pillow：pip install Pillow")


def _open_pages(path, only=None):
    """读图片或 PDF 的全部页。答题卡常是扫描 PDF，一道题可能跨两页，
    只读第一页会让跨页题永远读不到后半段。"""
    _need_pil()
    if path.lower().endswith(".pdf"):
        try:
            import pymupdf
        except ImportError:
            try:
                import fitz as pymupdf
            except ImportError:
                raise SystemExit("ERR 读 PDF 需要 PyMuPDF：pip install pymupdf")
        doc = pymupdf.open(path)
        idxs = [int(only) - 1] if only else range(len(doc))
        imgs = []
        for i in idxs:
            if i < 0 or i >= len(doc):
                continue
            pix = doc[i].get_pixmap(dpi=200)
            imgs.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
        doc.close()
        if not imgs:
            raise SystemExit("ERR PDF 没有可用页：%s（共 %d 页）" % (path, len(idxs)))
        return imgs
    return [Image.open(path).convert("RGB")]


def _open_any(path, page=1):
    """单页快捷方式。老调用方只用一张图，不必改。"""
    return _open_pages(path, page)[0]


def _gray(img):
    return img.convert("L")


def _row_dark(g, y):
    """某一行上暗像素的比例。用 histogram 算，比逐像素循环快两个量级。"""
    w = g.size[0]
    if y < 0 or y >= g.size[1]:
        return 0.0
    hist = g.crop((0, y, w, y + 1)).histogram()
    return sum(hist[:WHITE_LEVEL]) / w


def _col_dark(g, x):
    h = g.size[1]
    if x < 0 or x >= g.size[0]:
        return 0.0
    hist = g.crop((x, 0, x + 1, h)).histogram()
    return sum(hist[:WHITE_LEVEL]) / h


def _stats(img):
    """一块区域的墨迹统计。全部基于灰度，不做二值化——
    二值化会把铅笔淡痕抹掉，而铅笔淡痕正是「有答案」的证据。

    边缘判定分两种，这是本文件最关键的一处设计：
        整条连续暗线（覆盖率 >= LINE_COVER）→ 是答题卡的框线，不是内容
        局部墨迹（CUT_COVER ~ LINE_COVER）→ 字迹被边界截断，内容切掉了
    把两者混为一谈，正常切分会被全判成错——第一版就是这么挂的。
    """
    g = _gray(img)
    w, h = g.size
    total = w * h
    hist = g.histogram()
    dark = sum(hist[:WHITE_LEVEL])
    ink = dark / total if total else 0
    band = min(TOUCH_BAND, max(1, min(w, h) // 20))

    cover = {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}
    for k in range(band):
        cover["top"] = max(cover["top"], _row_dark(g, k))
        cover["bottom"] = max(cover["bottom"], _row_dark(g, h - 1 - k))
        cover["left"] = max(cover["left"], _col_dark(g, k))
        cover["right"] = max(cover["right"], _col_dark(g, w - 1 - k))
    cover = {k: round(v, 4) for k, v in cover.items()}

    lines = [k for k, v in cover.items() if v >= LINE_COVER]
    cuts = [k for k, v in cover.items() if CUT_COVER < v < LINE_COVER]
    return {
        "size": [w, h],
        "ink_ratio": round(ink, 4),          # 墨迹占比
        "blank_ratio": round(1 - ink, 4),    # 留白率
        "cover": cover,                      # 四边沿边覆盖率
        "line_edges": lines,                 # 像框线的边
        "cut_edges": cuts,                   # 像被截断的边
    }


# ================================================================ 版面模板

def _load_layout(path):
    if not os.path.exists(path):
        raise SystemExit("ERR 模板不存在：%s" % path)
    return json.load(open(path, encoding="utf-8"))


def _bbox_px(bbox, w, h):
    """相对比例 → 绝对像素。用比例存模板，是为了让同一模板
    套得住 150dpi 的扫描件和 300dpi 的手机照片。"""
    x0, y0, x1, y1 = bbox
    return (int(round(x0 * w)), int(round(y0 * h)),
            int(round(x1 * w)), int(round(y1 * h)))


def _area(bbox):
    return max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])


def _overlap(a, b):
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    small = min(_area(a), _area(b)) or 1e-9
    return inter / small


def cmd_layout(card, out, rows=0):
    """从一张空白答题卡生成初始模板。

    只做「等分格子」——真正的区域边界得人来调，因为题号位置、
    双栏还是单栏、有没有装订线，机器猜不准。
    但等分格子能把「从零标」变成「挪几条线」，这一步省的是最费眼的部分。
    """
    img = _open_any(card)
    w, h = img.size
    if rows <= 0:
        rows = 4
    regions = []
    top, bottom = 0.10, 0.95          # 留出页眉页脚
    gap = 0.012
    step = (bottom - top - gap * (rows - 1)) / rows
    for i in range(rows):
        y0 = top + i * (step + gap)
        regions.append({
            "id": str(i + 1),
            "label": "第%d题" % (i + 1),
            "page": 1,
            "bbox": [0.06, round(y0, 4), 0.94, round(y0 + step, 4)],
            "kind": "blank",
        })
    layout = {
        "id": "auto_%dx%d" % (w, h),
        "name": os.path.basename(card),
        "page_size": [w, h],
        "regions": regions,
        "note": "自动等分生成。请把 bbox 调到实际题框边界后再用，"
                "并跑 paper.py check 验证。",
    }
    json.dump(layout, open(out, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    print("OK 模板已生成 %s（%d 题，页面 %dx%d）" % (out, len(regions), w, h))
    print("   下一步：调 bbox → python paper.py check --layout %s --card %s"
          % (out, card))
    return 0


# ================================================================ 自动发现题框

def _mask(g):
    return g.convert("L").point(_INK)


def _axis_profile(m, axis):
    """沿 axis 扫一遍，返回每条扫描线的
        (最长连续暗段占比, 最长段起点, 最长段终点, 全部暗段的包络起, 包络止)

    只返回长度不够用——**框线和答题横线都很长**，光看长度分不开。
    分得开的是端点：框线两端接着竖线，答题横线两端悬空。
    所以必须把起止位置带出来。

    为什么还要包络：每题一个独立方框的答题卡，同一条竖线被框间空隙切成
    好几段，最长段只覆盖第一个框。用它校验后面的框，会全部判成「不闭合」，
    一道题都切不出来。包络覆盖整列，才是「这一列到底有没有竖线」的答案。
    """
    w, h = m.size
    n, span = (h, w) if axis == "h" else (w, h)
    prof = []
    for i in range(n):
        strip = (m.crop((0, i, w, i + 1)) if axis == "h"
                 else m.crop((i, 0, i + 1, h)))
        best, bs, pos, ea, eb = 0, 0, 0, None, None
        for seg in strip.tobytes().split(b"\x00"):
            L = len(seg)
            if L:
                if ea is None:
                    ea = pos
                eb = pos + L
                if L > best:
                    best, bs = L, pos
            pos += L + 1
        prof.append((best / float(span), bs, bs + best,
                     ea if ea is not None else 0, eb if eb is not None else 0))
    return prof


def _lines_from_profile(prof, thr=DETECT_RUN, gap=DETECT_GAP):
    """连续满足阈值的扫描线并成一条，取中心，带上端点与包络。

    粗线/双线框靠 gap 合并。合并后取最长的那个成员做端点代表——
    取平均会把「双线框中较淡的那条」的端点也算进来，端点就飘了。
    """
    cands = [i for i, p in enumerate(prof) if p[0] >= thr]
    if not cands:
        return []
    groups = [[cands[0]]]
    for c in cands[1:]:
        if c - groups[-1][-1] <= gap:
            groups[-1].append(c)
        else:
            groups.append([c])
    out = []
    for g in groups:
        best = max(g, key=lambda i: prof[i][0])
        out.append((int(round(sum(g) / float(len(g)))),
                    prof[best][1], prof[best][2],
                    min(prof[i][3] for i in g), max(prof[i][4] for i in g)))
    return out


def _closed_by_h(h, vs, tol):
    """横线两端是否各接着一条竖线（竖线的包络要覆盖这条横线的 y）。"""
    c, a, b = h[0], h[1], h[2]
    for v in vs:
        if v[3] - tol <= c <= v[4] + tol:
            if abs(v[0] - a) <= tol or abs(v[0] - b) <= tol:
                return True
    return False


def _closed_by_v(v, hs, tol):
    """竖线两端是否各接着一条横线（横线的包络要覆盖这条竖线的 x）。"""
    c, a, b = v[0], v[1], v[2]
    for h in hs:
        if h[3] - tol <= c <= h[4] + tol:
            if abs(h[0] - a) <= tol or abs(h[0] - b) <= tol:
                return True
    return False


def detect_regions(img, thr=DETECT_RUN, thr_v=None):
    """从一张空白答题卡上找出题框。

    依据有两条：
        1. **框线长而连续，手写笔画短而断续** → 逐行逐列找最长连续暗段
        2. **框线两端接着别的线，答题横线两端悬空** → 端点闭合校验

    只有第 1 条不够。答题卡框内印的「答题横线」也是长横线，长度只比框线
    短一点，用长度分不开；一分开，一道题就被切成三条。第 2 条才真正分开它们。

    横竖阈值不同：横线要跨页宽，竖线只需跨框高——每题一个独立方框的
    答题卡，竖边就只有框那么长，用同一个阈值会一条竖线都找不到。

    它解决的不是「自动标定」，是「从零画框」。表头、装订线、题间空白
    也会被切成格子——删掉几行比从零画省得多，这才是它的价值。
    """
    thr_v = thr * 0.5 if thr_v is None else thr_v
    W, H = img.size
    g = _gray(img)
    if g.size[0] > DETECT_MAXW:
        r = DETECT_MAXW / float(g.size[0])
        g = g.resize((DETECT_MAXW, max(1, int(round(g.size[1] * r)))),
                     Image.BILINEAR)
    m = _mask(g)
    sx, sy = W / float(m.size[0]), H / float(m.size[1])
    tol = max(4.0, m.size[0] * 0.008)

    hs = _lines_from_profile(_axis_profile(m, "h"), thr)
    vs = _lines_from_profile(_axis_profile(m, "v"), thr_v)

    # 端点闭合过滤。过滤过头（少于两条）说明这张卡本来就没竖线，
    # 那就退回不过滤——宁可多给格子让人删，也别一个格子都不给。
    if len(vs) >= 2:
        hs2 = [l for l in hs if _closed_by_h(l, vs, tol)]
        if len(hs2) >= 2:
            hs = hs2
    if len(hs) >= 2:
        vs2 = [l for l in vs if _closed_by_v(l, hs, tol)]
        if len(vs2) >= 2:
            vs = vs2

    ys = [int(round(l[0] * sy)) for l in hs]
    xs = [int(round(l[0] * sx)) for l in vs]

    if len(ys) < 2:                       # 没有横线：整页当一块
        ys = [int(H * 0.06), int(H * 0.96)]
    if len(xs) < 2:
        xs = [int(W * 0.05), int(W * 0.95)]

    regions, rid = [], 0
    for i in range(len(ys) - 1):
        y0, y1 = ys[i], ys[i + 1]
        if (y1 - y0) < H * DETECT_MIN_H:
            continue
        for j in range(len(xs) - 1):
            x0, x1 = xs[j], xs[j + 1]
            if (x1 - x0) < W * DETECT_MIN_W:
                continue
            rid += 1
            box = (x0, y0, x1, y1)
            # 算墨迹前先内缩，避开框线本身——不缩的话，题间空白格子
            # 会把上一条框线算成内容，整页全判成「有字」，kind 就失去意义了
            ix = max(3, int(min(x1 - x0, y1 - y0) * 0.02))
            inner = (x0 + ix, y0 + ix, x1 - ix, y1 - ix)
            ink = 0.0
            if inner[2] > inner[0] and inner[3] > inner[1]:
                ink = _stats(img.crop(inner))["ink_ratio"]
            thin = (y1 - y0) < H * 0.06
            regions.append({
                "id": str(rid),
                "label": "第%d区" % rid,
                "page": 1,
                "bbox": [round(x0 / W, 4), round(y0 / H, 4),
                         round(x1 / W, 4), round(y1 / H, 4)],
                # 空白卡上框内还有墨迹 → 是印刷内容（题号、答题横线）
                # 墨迹近零 → 多半是题间空白或页边，优先删
                "kind": "text" if ink > DETECT_INK else "blank",
                "ink": round(ink, 4),
                "hint": "矮条，多半是表头或题间空隙" if thin else "",
            })
    return regions, {"hlines": ys, "vlines": xs}


def _draw_preview(img, regions, path, max_w=1400):
    """把检测结果画回原图。自动发现的框不给人看一眼，等于没做——
    框错在哪，只有图上能看出来。"""
    from PIL import ImageDraw
    im = img.copy()
    if im.size[0] > max_w:
        r = max_w / float(im.size[0])
        im = im.resize((max_w, max(1, int(round(im.size[1] * r)))), Image.BILINEAR)
    W, H = im.size
    d = ImageDraw.Draw(im)
    lw = max(2, W // 500)
    font = None
    try:
        from PIL import ImageFont
        font = ImageFont.load_default(size=max(14, W // 55))
    except Exception:
        pass
    for r in regions:
        box = _bbox_px(r["bbox"], W, H)
        d.rectangle(box, outline=(214, 40, 40), width=lw)
        if font:
            d.text((box[0] + 6, box[1] + 4), r["id"],
                   fill=(214, 40, 40), font=font)
    im.save(path)
    return path


def cmd_detect(card, out, thr=DETECT_RUN, thr_v=None, page=1, preview=True):
    img = _open_any(card, page)
    regions, meta = detect_regions(img, thr, thr_v)
    layout = {
        "id": "detect_%dx%d" % tuple(img.size),
        "name": os.path.basename(card),
        "page_size": list(img.size),
        "regions": regions,
        "detect": {"page": page, "thr": thr,
                   "thr_v": round(thr * 0.5 if thr_v is None else thr_v, 3),
                   "hlines": len(meta["hlines"]), "vlines": len(meta["vlines"])},
        "note": "自动检测结果。表头/装订线/题间空白也会成为格子——"
                "删掉非答题区、核对 bbox，再跑 check 验证。"
                "kind=text 是框内有印刷内容，kind=blank 墨迹近零，优先删。",
    }
    json.dump(layout, open(out, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    ntext = len([r for r in regions if r["kind"] == "text"])
    nthin = len([r for r in regions if r.get("hint")])
    print("OK 检出 %d 个候选区（横线 %d 条 / 竖线 %d 条）→ %s"
          % (len(regions), len(meta["hlines"]), len(meta["vlines"]), out))
    print("   框内有印刷内容 %d 个；墨迹近零 %d 个；矮条 %d 个"
          "（后两类多半是表头/题间空隙，先删）"
          % (ntext, len(regions) - ntext, nthin))
    if preview:
        p = os.path.splitext(out)[0] + "_preview.png"
        _draw_preview(img, regions, p)
        print("OK 预览 %s —— 先看图，再改模板" % p)
    print("   下一步：核对 bbox → python paper.py check --layout %s --card %s"
          % (out, card))
    return 0


def _region_boxes(r):
    """一个 region 的全部 (页码, bbox)。跨页题返回多段，单页题返回一段。

    两种写法都认：
        单页  {"page": 1, "bbox": [...]}
        跨页  {"pages": [{"page":1,"bbox":[...]}, {"page":2,"bbox":[...]}]}
    """
    segs = r.get("pages")
    if segs:
        return [(int(s.get("page", 1)), s.get("bbox")) for s in segs]
    return [(int(r.get("page", 1)), r.get("bbox"))]


def check_layout(layout, card=None):
    """模板体检。三类硬错误都会让整批切错，必须在切之前拦住。"""
    errs, warns = [], []
    regions = layout.get("regions", [])
    if not regions:
        return ["模板里没有 regions"], []

    seen = set()
    for r in regions:
        rid = str(r.get("id"))
        if rid in seen:
            errs.append("区域 id 重复：%s" % rid)
        seen.add(rid)
        boxes = _region_boxes(r)
        if not boxes or not boxes[0][1]:
            errs.append("区域 %s 没有 bbox" % rid)
            continue
        for pg, bbox in boxes:
            if not bbox or len(bbox) != 4:
                errs.append("区域 %s 第 %d 页的 bbox 不是 4 个数" % (rid, pg))
                continue
            if any(v < 0 or v > 1 for v in bbox):
                errs.append("区域 %s 第 %d 页 bbox 超出 0~1（越界）" % (rid, pg))
            if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
                errs.append("区域 %s 第 %d 页 bbox 宽或高 <= 0" % (rid, pg))
                continue
            if _area(bbox) < MIN_AREA:
                errs.append("区域 %s 第 %d 页面积过小（%.4f < %.4f），多半标错了"
                            % (rid, pg, _area(bbox), MIN_AREA))

    # 重叠只在同一页内算——跨页的两段天然不重叠，不该报错
    for i in range(len(regions)):
        for j in range(i + 1, len(regions)):
            a, b = regions[i], regions[j]
            for pa, ba in _region_boxes(a):
                for pb, bb in _region_boxes(b):
                    if pa != pb or not ba or not bb:
                        continue
                    ov = _overlap(ba, bb)
                    if ov > OVERLAP_MAX:
                        errs.append("区域 %s 与 %s 在第 %d 页重叠 %.0f%%"
                                    "（会切到同一片内容）"
                                    % (a.get("id"), b.get("id"), pa, ov * 100))

    if card and os.path.exists(card):
        pages = _open_pages(card)
        w, h = pages[0].size
        if layout.get("page_size"):
            lw, lh = layout["page_size"]
            if abs(w / h - lw / lh) > 0.03:
                warns.append("页面宽高比不符（当前 %.3f，模板 %.3f），"
                             "比例模板能套，但请确认是同一版式" % (w / h, lw / lh))
        for r in regions:
            for pg, bbox in _region_boxes(r):
                if not bbox:
                    continue
                if pg < 1 or pg > len(pages):
                    errs.append("区域 %s 指定第 %d 页，但文件只有 %d 页"
                                % (r.get("id"), pg, len(pages)))
                    continue
                img = pages[pg - 1]
                box = _bbox_px(bbox, img.size[0], img.size[1])
                st = _stats(img.crop(box))
                if st["blank_ratio"] > BLANK_RATIO:
                    warns.append("区域 %s 第 %d 页在空白卡上就是空的（留白 %.1f%%），"
                                 "可能标到了页边" % (r.get("id"), pg,
                                                   st["blank_ratio"] * 100))
    return errs, warns


def cmd_check(layout_path, card=None):
    layout = _load_layout(layout_path)
    errs, warns = check_layout(layout, card)
    for e in errs:
        print("ERR  " + e)
    for w in warns:
        print("WARN " + w)
    if not errs and not warns:
        print("OK 模板体检通过（%d 个区域）" % len(layout.get("regions", [])))
    elif not errs:
        print("OK 模板可用（%d 条提示，不阻断）" % len(warns))
    return 4 if errs else 0


# ================================================================ 整卡体检

def _edge_black(g, side, limit=40):
    """某条边从外往内连续全暗的像素数。扫描黑边、阴影、书本中缝都长这样。"""
    w, h = g.size
    cap = min(limit, h if side in ("top", "bottom") else w)
    n = 0
    for k in range(cap):
        if side == "top":
            d = _row_dark(g, k)
        elif side == "bottom":
            d = _row_dark(g, h - 1 - k)
        elif side == "left":
            d = _col_dark(g, k)
        else:
            d = _col_dark(g, w - 1 - k)
        if d < 0.95:
            break
        n += 1
    return n


def card_health(img, layout=None, thr=DETECT_RUN, thr_v=None):
    """整卡体检：这张卡还值不值得切。

    和逐块质检是两件事。逐块问「这一块切得对不对」；整卡问「这张卡本身
    有没有扫好」。没扫好的卡，切出来每一块都是错的，却都长得像「学生没写」——
    判分器不会报错，它会照着一张残卷给一个像模像样的分。

    查五类：
        BLANK_PAGE  整页全白 —— 放反了 / 没扫上
        EDGE_BLACK  扫描黑边 —— 贴边内容被压掉
        FRAME_OUT   框线顶到画面边缘且无封口 —— 框线延展到画面外，被裁了
        FRAME_OPEN  题框边线不完整 —— 扫描不闭合、缺边
        SIZE_BAD    宽高比与模板差太多 —— 可能少扫了一条边
    返回 (errs, warns)，每项是 {"code","msg"}。
    """
    thr_v = thr * 0.5 if thr_v is None else thr_v
    W, H = img.size
    errs, warns = [], []

    def add(lst, code, msg):
        lst.append({"code": code, "msg": msg})

    # 1 整页全白
    st = _stats(img)
    if st["blank_ratio"] > QC_BLANK_PAGE:
        add(errs, "BLANK_PAGE", "整页近乎全白（留白 %.1f%%），放反了或没扫上"
            % (st["blank_ratio"] * 100))

    # 2 扫描黑边
    for side in ("top", "bottom", "left", "right"):
        n = _edge_black(_gray(img), side)
        if n >= QC_DARK_EDGE:
            add(errs, "EDGE_BLACK",
                "%s边连续 %d 像素全黑，扫描黑边/阴影，贴边内容可能被压掉"
                % (_SIDE_CN[side], n))

    # 3 框线出界
    gg = _gray(img)
    if gg.size[0] > DETECT_MAXW:
        r = DETECT_MAXW / float(gg.size[0])
        gg = gg.resize((DETECT_MAXW, max(1, int(round(gg.size[1] * r)))),
                       Image.BILINEAR)
    m = _mask(gg)
    sx, sy = W / float(m.size[0]), H / float(m.size[1])
    mw, mh = m.size
    tol = max(4.0, mw * 0.008)
    hs = _lines_from_profile(_axis_profile(m, "h"), thr)
    vs = _lines_from_profile(_axis_profile(m, "v"), thr_v)

    out = []
    for l in hs:
        for x, side in ((l[1], "左"), (l[2], "右")):
            if x <= QC_EDGE_TOL or x >= mw - QC_EDGE_TOL:
                sealed = any(abs(v[0] - x) <= tol and v[3] - tol <= l[0] <= v[4] + tol
                             for v in vs)
                if not sealed:
                    out.append("横线 y=%d %s端" % (int(l[0] * sy), side))
    for l in vs:
        for y, side in ((l[1], "上"), (l[2], "下")):
            if y <= QC_EDGE_TOL or y >= mh - QC_EDGE_TOL:
                sealed = any(abs(h[0] - y) <= tol and h[3] - tol <= l[0] <= h[4] + tol
                             for h in hs)
                if not sealed:
                    out.append("竖线 x=%d %s端" % (int(l[0] * sx), side))
    if out:
        add(errs, "FRAME_OUT",
            "%d 处框线顶到画面边缘且无封口（%s），框线已延展到画面外，内容被裁"
            % (len(out), "；".join(out[:3])))

    # 4 不闭合
    if layout:
        gaps = []
        for r in layout.get("regions", []):
            boxes = _region_boxes(r)
            if not boxes or not boxes[0][1]:
                continue
            pg, bbox = boxes[0]
            if pg != 1:
                continue
            # 外扩几像素再算覆盖率。模板的 bbox 记的是框线**中心**，
            # 而裁剪是左闭右开——不外扩，右边和下边那条线正好被切在外面，
            # 正常卡会被判成「缺下边缺右边」。这个坑只有在真实卡上才露出来。
            b = _bbox_px(bbox, W, H)
            pad = 4
            b = (max(0, b[0] - pad), max(0, b[1] - pad),
                 min(W, b[2] + pad), min(H, b[3] + pad))
            s = _stats(img.crop(b))
            miss = [k for k in ("top", "bottom", "left", "right")
                    if s["cover"][k] < QC_EDGE_LINE]
            if miss:
                gaps.append((r.get("id"), miss))
        if gaps:
            eg = "；".join("%s 缺%s边" % (g[0], "/".join(_SIDE_CN[k] for k in g[1]))
                          for g in gaps[:4])
            add(errs, "FRAME_OPEN",
                "%d 个题框边线不完整（%s），扫描不闭合或内容被裁"
                % (len(gaps), eg))
    else:
        # 没有模板时只能看长线两端有没有封口。单条开口可能只是表头装饰线，
        # 两处以上才是结构性问题——宁可漏报，也别让每张卡都报一遍。
        lh = [l for l in hs if (l[2] - l[1]) >= mw * 0.55]
        lv = [l for l in vs if (l[2] - l[1]) >= mh * 0.35]
        oh = [l for l in lh if not _closed_by_h(l, vs, tol)]
        ov = [l for l in lv if not _closed_by_v(l, hs, tol)]
        if len(oh) + len(ov) >= 2:
            add(errs, "FRAME_OPEN",
                "%d 处框线未闭合（横 %d / 竖 %d），扫描内容不闭合"
                % (len(oh) + len(ov), len(oh), len(ov)))

    # 5 宽高比
    if layout and layout.get("page_size"):
        lw, lh2 = layout["page_size"]
        cur, want = W / float(H), lw / float(lh2)
        if abs(cur - want) > QC_ASPECT:
            add(errs, "SIZE_BAD",
                "宽高比 %.3f 与模板 %.3f 相差 %.1f%%，可能少扫了一条边"
                % (cur, want, abs(cur - want) / want * 100))

    if min(W, H) < 600:
        add(warns, "SIZE_SMALL", "图像仅 %dx%d，分辨率偏低，字迹可能糊" % (W, H))
    return errs, warns


def cmd_qc(cards, layout_path=None, thr=DETECT_RUN, out="qc.json"):
    """整卡体检，把有问题的卡单独挑出来。**问题卡不要进 split。**"""
    layout = _load_layout(layout_path) if layout_path else None
    exts = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".pdf")
    if os.path.isdir(cards):
        files = [os.path.join(cards, f) for f in sorted(os.listdir(cards))
                 if f.lower().endswith(exts)]
    else:
        files = [cards]
    if not files:
        print("ERR 没有可检查的图片/PDF：%s" % cards)
        return 4

    res, bad = [], []
    for f in files:
        img = _open_any(f)
        errs, warns = card_health(img, layout, thr)
        res.append({"card": os.path.abspath(f), "size": list(img.size),
                    "errs": errs, "warns": warns})
        if errs:
            bad.append((f, errs))

    json.dump({"cards": res}, open(out, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    for r in res:
        name = os.path.basename(r["card"])
        if r["errs"]:
            print("E %-30s %s" % (name, "、".join(e["code"] for e in r["errs"])))
            for e in r["errs"]:
                print("    %-11s %s" % (e["code"], e["msg"]))
        elif r["warns"]:
            print("W %-30s %s" % (name, "、".join(w["code"] for w in r["warns"])))
            for w in r["warns"]:
                print("    %-11s %s" % (w["code"], w["msg"]))

    print()
    if bad:
        print("=== 有问题答题卡 %d / %d ===" % (len(bad), len(files)))
        for f, errs in bad:
            print("  %-30s %s" % (os.path.basename(f),
                                  "、".join(e["code"] for e in errs)))
        print("\n这些卡不要进 split，先重扫或人工处理。清单已写入 %s" % out)
        return 4
    print("OK %d 份卡全部通过整卡体检（清单 %s）" % (len(files), out))
    return 0


# ================================================================ 切分

def _vstack(pieces, seam=4):
    """垂直拼接跨页的几段。宽度对齐到最大，白底补边，接缝画一条浅灰线。

    接缝必须留痕。不留，模型会把上一页末尾的字和下一页开头的字连起来读，
    读出一个谁都没写过的答案——而账本上不会有任何记录说这里拼过。
    """
    w = max(p.size[0] for p in pieces)
    h = sum(p.size[1] for p in pieces) + seam * (len(pieces) - 1)
    canvas = Image.new("RGB", (w, h), "white")
    from PIL import ImageDraw
    d = ImageDraw.Draw(canvas)
    y = 0
    for i, p in enumerate(pieces):
        canvas.paste(p, (0, y))
        y += p.size[1]
        if i < len(pieces) - 1:
            d.line([(0, y + seam // 2), (w, y + seam // 2)],
                   fill=(205, 205, 205), width=1)
            y += seam
    return canvas


def split_card(card, layout, out_dir, tag=None):
    """按模板切一份卷，返回逐块元信息。

    每块都算质量指标。**切图不产出质量指标，等于没切**——
    后面判分器不会告诉你「这块不完整」，它只会照着残缺内容给分。

    跨页题（region 写了 pages）切成几段后垂直拼成一块，
    块上记 stitched/pages，读图时才知道中间有接缝。
    """
    pages = _open_pages(card)
    os.makedirs(out_dir, exist_ok=True)
    tag = tag or os.path.splitext(os.path.basename(card))[0]
    blocks = []
    for r in layout.get("regions", []):
        rid = str(r.get("id"))
        pieces, used, boxinfo, bad = [], [], [], None
        for pg, bbox in _region_boxes(r):
            if not bbox:
                bad = "区域没有 bbox"
                break
            if pg < 1 or pg > len(pages):
                bad = "指定第 %d 页，文件只有 %d 页" % (pg, len(pages))
                break
            img = pages[pg - 1]
            w, h = img.size
            box = _bbox_px(bbox, w, h)
            box = (max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3]))
            if box[2] <= box[0] or box[3] <= box[1]:
                bad = "第 %d 页裁剪框退化" % pg
                break
            pieces.append(img.crop(box))
            used.append(pg)
            boxinfo.append({"page": pg, "bbox_px": list(box)})
        if bad:
            blocks.append({"id": rid, "err": bad, "usable": False})
            continue
        piece = pieces[0] if len(pieces) == 1 else _vstack(pieces)
        name = "%s_%s.png" % (tag, rid)
        piece.save(os.path.join(out_dir, name))
        st = _stats(piece)
        flag, why = _judge_block(st, r)
        blocks.append({
            "id": rid, "label": r.get("label"), "kind": r.get("kind", "blank"),
            "file": name, "bbox_px": boxinfo[0]["bbox_px"], "segs": boxinfo,
            "pages": used, "stitched": len(pieces) > 1, "size": st["size"],
            "ink_ratio": st["ink_ratio"], "blank_ratio": st["blank_ratio"],
            "cover": st["cover"], "line_edges": st["line_edges"],
            "cut_edges": st["cut_edges"],
            "flag": flag, "why": why, "usable": flag != "err",
        })
    return {"card": os.path.abspath(card), "page_size": list(pages[0].size),
            "n_pages": len(pages), "layout": layout.get("id"), "blocks": blocks}


def _judge_block(st, region):
    """给一块切图定性。三种：ok / warn / err。

    err 的判据只有一条：有边出现「局部墨迹截断」。
    这条背后的场景是——学生的答案写到了框线外，
    模板按框线切，末尾几个字被切掉，判分器看到的是残缺答案。
    它不会报错，它会给你一个错分。
    """
    if st["blank_ratio"] > BLANK_RATIO:
        return "warn", "近乎空白（留白 %.1f%%）" % (st["blank_ratio"] * 100)
    if st["cut_edges"]:
        side = max(st["cut_edges"], key=lambda k: st["cover"][k])
        return "err", ("%s 边覆盖率 %.0f%%，局部墨迹被截断，疑似切掉内容"
                       % (side, st["cover"][side] * 100))
    return "ok", ""


def cmd_split(card, layout_path, out_dir):
    layout = _load_layout(layout_path)
    errs, _ = check_layout(layout, card)
    if errs:
        for e in errs:
            print("ERR  " + e)
        return 4
    res = split_card(card, layout, out_dir)
    _write_cut(out_dir, res)
    _print_cut(res)
    bad = [b for b in res["blocks"] if b.get("flag") == "err"]
    return 4 if bad else 0


def _write_cut(out_dir, res):
    p = os.path.join(out_dir, "cut.json")
    old = []
    if os.path.exists(p):
        try:
            old = json.load(open(p, encoding="utf-8")).get("cards", [])
        except Exception:
            old = []
    tag = os.path.splitext(os.path.basename(res["card"]))[0]
    old = [c for c in old if os.path.basename(c.get("card", "")) !=
           os.path.basename(res["card"])]
    old.append(res)
    json.dump({"cards": old}, open(p, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)


def _print_cut(res):
    print("切分 %s（%d 块）" % (os.path.basename(res["card"]), len(res["blocks"])))
    for b in res["blocks"]:
        if b.get("err"):
            print("  空%-3s ERR  %s" % (b["id"], b["err"]))
            continue
        mark = {"ok": "  ", "warn": "W ", "err": "E "}[b["flag"]]
        size = "%dx%d" % tuple(b["size"])
        if b.get("stitched"):
            size += " 拼%d页" % len(b["pages"])
        cover = b.get("cover") or {}
        if b.get("cut_edges"):
            # 有截断时必须显示被截断的那条边，显示最大值会被框线的 100% 盖住
            side = max(b["cut_edges"], key=lambda k: cover.get(k, 0))
            label, cov = "%s边" % side, cover.get(side, 0)
        else:
            label, cov = "最大边", max(cover.values()) if cover else 0
        print("  %s空%-3s %-14s 墨迹 %4.1f%%  %s %3.0f%%  %s"
              % (mark, b["id"], size,
                 b["ink_ratio"] * 100, label, cov * 100, b["why"]))


def cmd_batch(cards_dir, layout_path, out_dir):
    layout = _load_layout(layout_path)
    exts = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".pdf")
    files = sorted(f for f in os.listdir(cards_dir)
                   if f.lower().endswith(exts))
    if not files:
        print("ERR %s 下没有可处理的图片/PDF" % cards_dir)
        return 4
    bad_cards = 0
    for f in files:
        res = split_card(os.path.join(cards_dir, f), layout, out_dir)
        _write_cut(out_dir, res)
        errs = [b for b in res["blocks"] if b.get("flag") == "err"]
        warns = [b for b in res["blocks"] if b.get("flag") == "warn"]
        bad_cards += 1 if errs else 0
        print("%-28s %d 块  err %d  warn %d"
              % (f, len(res["blocks"]), len(errs), len(warns)))
    print("\n合计 %d 份，其中 %d 份有需回图的块" % (len(files), bad_cards))
    return 0


# ================================================================ 整卷汇总

def cmd_sheet(cut_dir, plan_path):
    """整卷汇总：把一份答题卡的多个题合成一个总分。

    plan.json 说明这份卷有哪些题、每题用哪份标准：
      {"total": 40,
       "items": [{"region":"17","subject":"chem","max":8},
                 {"region":"18","subject":"bio","max":12}]}
    分数来自账本（suite.py 的 ledger.jsonl），不在本文件里重算——
    重算就意味着两套账，迟早对不上。
    """
    cut = json.load(open(os.path.join(cut_dir, "cut.json"), encoding="utf-8"))
    plan = json.load(open(plan_path, encoding="utf-8"))
    ledger_path = os.path.join(cut_dir, "ledger.jsonl")
    ledger = []
    if os.path.exists(ledger_path):
        for line in open(ledger_path, encoding="utf-8"):
            line = line.strip()
            if line:
                try:
                    ledger.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    rows, total, mx = [], 0.0, 0.0
    for it in plan.get("items", []):
        rid = str(it.get("region"))
        m = float(it.get("max", 0))
        mx += m
        # 两种写法都认：paper 自己写的 ledger 用 region，
        # suite.py put 写的是 uc。线下通道的自然做法是把题号当 uc 传进去，
        # 只认一种的话，另一边就永远读不到分。
        def _key(r):
            v = r.get("region")
            return str(v) if v is not None else str(r.get("uc"))
        hit = [r for r in ledger if _key(r) == rid
               and r.get("pass") in ("C", "A")]
        sc = None
        if hit:
            hit.sort(key=lambda r: (r.get("pass") != "C", r.get("ts", "")))
            sc = float(hit[-1].get("score", 0))
        rows.append((rid, it.get("subject"), sc, m))
        total += sc or 0
    print("整卷汇总  %s" % os.path.basename(cut_dir))
    for rid, sub, sc, m in rows:
        print("  空%-3s %-10s %s / %g"
              % (rid, sub or "-", "未判" if sc is None else ("%g" % sc), m))
    print("  总分 %g / %g" % (total, mx if mx else plan.get("total", 0)))
    return 0


# ================================================================ 自测

def _make_card(path, w=800, h=1100, boxes=None):
    """造一张合成答题卡：白底 + 灰框 + 框内断续笔画。

    笔画刻意画成**断续短横**而不是整条长线：整条长线的沿边覆盖率
    接近 100%，会被判成框线，测不出「字迹被切断」这个用例。
    真实手写本来就是断续的，合成数据也该照着这个特征造。
    """
    _need_pil()
    from PIL import ImageDraw
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    for (x0, y0, x1, y1) in (boxes or []):
        d.rectangle([x0, y0, x1, y1], outline=(200, 200, 200), width=2)
        for k in range(3):
            yy = y0 + 30 + k * 26
            if yy >= y1 - 10:
                continue
            x = x0 + 20
            while x < x1 - 60:
                d.line([x, yy, x + 36, yy], fill=(40, 40, 40), width=3)
                x += 80
    img.save(path)
    return path


def _layout_for(boxes, w, h):
    regs = []
    for i, b in enumerate(boxes):
        regs.append({"id": str(i + 1), "label": "第%d题" % (i + 1), "page": 1,
                     "bbox": [b[0] / w, b[1] / h, b[2] / w, b[3] / h],
                     "kind": "blank"})
    return {"id": "test", "page_size": [w, h], "regions": regs}


def selftest():
    import tempfile
    ok = 0
    total = 0

    def chk(name, cond, detail=""):
        nonlocal ok, total
        total += 1
        ok += 1 if cond else 0
        print("%s %-28s %s" % ("PASS" if cond else "FAIL", name, detail))

    tmp = tempfile.mkdtemp()
    w, h = 800, 1100
    boxes = [(60, 120, 740, 320), (60, 360, 740, 560),
             (60, 600, 740, 800), (60, 840, 740, 1040)]
    card = _make_card(os.path.join(tmp, "card.png"), w, h, boxes)
    layout = _layout_for(boxes, w, h)
    lp = os.path.join(tmp, "layout.json")
    json.dump(layout, open(lp, "w", encoding="utf-8"), ensure_ascii=False)

    errs, warns = check_layout(layout, card)
    chk("正常模板体检通过", not errs, "%d err" % len(errs))

    # 越界
    bad = json.loads(json.dumps(layout))
    bad["regions"][0]["bbox"] = [-0.1, 0.1, 0.5, 0.3]
    e2, _ = check_layout(bad)
    chk("越界被拦", any("越界" in x for x in e2), e2[0] if e2 else "")

    # 重叠
    bad2 = json.loads(json.dumps(layout))
    bad2["regions"][1]["bbox"] = bad2["regions"][0]["bbox"][:]
    e3, _ = check_layout(bad2)
    chk("区域重叠被拦", any("重叠" in x for x in e3), e3[0] if e3 else "")

    # 面积过小
    bad3 = json.loads(json.dumps(layout))
    bad3["regions"][2]["bbox"] = [0.1, 0.1, 0.11, 0.11]
    e4, _ = check_layout(bad3)
    chk("面积过小被拦", any("面积过小" in x for x in e4), e4[0] if e4 else "")

    # 正常切分
    out = os.path.join(tmp, "cut")
    res = split_card(card, layout, out, tag="S1")
    _write_cut(out, res)
    flags = [b["flag"] for b in res["blocks"]]
    chk("正常切分无 err", "err" not in flags,
        "%s | 首块 %s" % (flags, res["blocks"][0].get("why") or "ok"))
    chk("框线不被误判为截断",
        all(not b.get("cut_edges") for b in res["blocks"]),
        str([b.get("cut_edges") for b in res["blocks"]]))
    chk("切出 4 块且文件都在",
        len(res["blocks"]) == 4
        and all(os.path.exists(os.path.join(out, b["file"]))
                for b in res["blocks"]))

    # 关键用例：框顶切在第一行字迹中间，字迹被截断
    cut_layout = _layout_for(boxes, w, h)
    b = boxes[0]
    cut_layout["regions"][0]["bbox"] = [b[0] / w, (b[1] + 31) / h,
                                        b[2] / w, b[3] / h]
    res2 = split_card(card, cut_layout, os.path.join(tmp, "cut2"), tag="S2")
    blk = res2["blocks"][0]
    chk("切掉内容被判 err", blk["flag"] == "err", blk["why"])

    # 空白块：框标到页边
    blank_layout = _layout_for(boxes, w, h)
    blank_layout["regions"][3]["bbox"] = [0.06, 0.96, 0.94, 0.99]
    res3 = split_card(card, blank_layout, os.path.join(tmp, "cut3"), tag="S3")
    chk("空白块被判 warn", res3["blocks"][3]["flag"] == "warn",
        res3["blocks"][3]["why"])

    # cut.json 累积
    p = os.path.join(out, "cut.json")
    chk("cut.json 落盘", os.path.exists(p)
        and len(json.load(open(p, encoding="utf-8"))["cards"]) == 1)

    # 比例模板抗分辨率：同一模板套 2 倍尺寸的图
    big = _make_card(os.path.join(tmp, "big.png"), w * 2, h * 2,
                     [(x * 2, y * 2, x2 * 2, y2 * 2)
                      for (x, y, x2, y2) in boxes])
    res4 = split_card(big, layout, os.path.join(tmp, "cut4"), tag="S4")
    chk("比例模板抗分辨率", "err" not in [b["flag"] for b in res4["blocks"]],
        str([b["flag"] for b in res4["blocks"]]))

    # ---- 自动发现题框 ----
    det, meta = detect_regions(Image.open(card).convert("RGB"))
    texts = [r for r in det if r["kind"] == "text"]
    chk("detect 找出 4 个答题区", len(texts) == 4,
        "共 %d 格 / text %d" % (len(det), len(texts)))
    chk("detect 找到 8 条横线", len(meta["hlines"]) == 8, str(meta["hlines"]))
    chk("detect 找到 2 条竖线", len(meta["vlines"]) == 2, str(meta["vlines"]))
    chk("detect 框位置准", texts
        and abs(texts[0]["bbox"][1] * h - 120) <= 4
        and abs(texts[0]["bbox"][3] * h - 320) <= 4,
        str(texts[0]["bbox"]) if texts else "无")
    dl = {"id": "det", "page_size": [w, h], "regions": det}
    e5, _ = check_layout(dl, card)
    chk("detect 模板可直接体检通过", not e5, e5[0] if e5 else "")
    pv = _draw_preview(Image.open(card).convert("RGB"), det,
                       os.path.join(tmp, "pv.png"))
    chk("预览图落盘", os.path.exists(pv))

    # ---- 跨页拼接 ----
    i1 = Image.open(_make_card(os.path.join(tmp, "p1.png"), w, h,
                               [(60, 100, 740, 400)])).convert("RGB")
    i2 = Image.open(_make_card(os.path.join(tmp, "p2.png"), w, h,
                               [(60, 100, 740, 300)])).convert("RGB")
    _saved = globals()["_open_pages"]
    globals()["_open_pages"] = lambda p, only=None: [i1, i2]
    try:
        xl = {"id": "x", "page_size": [w, h], "regions": [
            {"id": "18", "label": "第18题", "kind": "blank",
             "pages": [{"page": 1, "bbox": [60 / w, 100 / h, 740 / w, 400 / h]},
                       {"page": 2, "bbox": [60 / w, 100 / h, 740 / w, 300 / h]}]}]}
        e6, _ = check_layout(xl, card)
        chk("跨页模板体检通过", not e6, e6[0] if e6 else "")
        rs = split_card(card, xl, os.path.join(tmp, "cut5"), tag="X1")
        b = rs["blocks"][0]
        chk("跨页块被拼接", b.get("stitched") and b.get("pages") == [1, 2],
            "stitched=%s pages=%s" % (b.get("stitched"), b.get("pages")))
        chk("拼接高度=两段之和+接缝", b.get("size", [0, 0])[1] == 300 + 200 + 4,
            "实际 %s" % (b.get("size") or [0, 0])[1])
        chk("拼接块文件已落盘",
            os.path.exists(os.path.join(tmp, "cut5", b.get("file", ""))))

        bad_x = {"id": "x", "page_size": [w, h], "regions": [
            {"id": "19", "kind": "blank",
             "pages": [{"page": 3, "bbox": [0.1, 0.1, 0.5, 0.3]}]}]}
        e7, _ = check_layout(bad_x, card)
        chk("跨页页码越界被拦", any("只有" in x for x in e7), e7[0] if e7 else "")
        rs2 = split_card(card, bad_x, os.path.join(tmp, "cut6"), tag="X2")
        chk("越界页在切图时也报错", rs2["blocks"][0].get("err") is not None,
            rs2["blocks"][0].get("err") or "未报错")
    finally:
        globals()["_open_pages"] = _saved

    # ---- 整卡体检 ----
    from PIL import ImageDraw
    blank_img = Image.new("RGB", (w, h), "white")

    e8, _ = card_health(Image.open(card).convert("RGB"), layout)
    chk("正常卡整卡体检通过", not e8, "；".join(x["code"] for x in e8))

    e9, _ = card_health(blank_img)
    chk("全白卡判 BLANK_PAGE", any(x["code"] == "BLANK_PAGE" for x in e9),
        "；".join(x["code"] for x in e9) or "未报")

    blk = blank_img.copy()
    ImageDraw.Draw(blk).rectangle([0, 0, w - 1, 14], fill=(0, 0, 0))
    e10, _ = card_health(blk)
    chk("扫描黑边判 EDGE_BLACK", any(x["code"] == "EDGE_BLACK" for x in e10),
        "；".join(x["code"] for x in e10) or "未报")

    out_img = blank_img.copy()
    ImageDraw.Draw(out_img).line([0, 500, w - 1, 500], fill=(20, 20, 20), width=3)
    e11, _ = card_health(out_img)
    chk("框线出界判 FRAME_OUT", any(x["code"] == "FRAME_OUT" for x in e11),
        "；".join(x["code"] for x in e11) or "未报")

    gap = blank_img.copy()
    gd = ImageDraw.Draw(gap)
    gd.rectangle([100, 200, 700, 500], outline=(20, 20, 20), width=3)
    gd.line([700, 200, 700, 500], fill=(255, 255, 255), width=8)   # 擦掉右边
    gl = {"id": "g", "page_size": [w, h], "regions": [
        {"id": "1", "kind": "blank",
         "bbox": [100 / w, 200 / h, 700 / w, 500 / h]}]}
    e12, _ = card_health(gap, gl)
    chk("题框缺边判 FRAME_OPEN", any(x["code"] == "FRAME_OPEN" for x in e12),
        "；".join(x["code"] for x in e12) or "未报")

    # qc 批量：好卡 + 黑边卡，应返回 4 并列出坏卡
    qd = os.path.join(tmp, "qc_cards")
    os.makedirs(qd, exist_ok=True)
    _make_card(os.path.join(qd, "good.png"), w, h, boxes)
    blk.save(os.path.join(qd, "bad.png"))
    qp = os.path.join(tmp, "qc.json")
    rc = cmd_qc(qd, lp, DETECT_RUN, qp)
    chk("qc 批量有错卡返回 4", rc == 4, "rc=%s" % rc)
    qc = json.load(open(qp, encoding="utf-8"))["cards"]
    chk("qc 清单含两份且标出坏卡",
        len(qc) == 2 and sum(1 for c in qc if c["errs"]) == 1,
        "共 %d 份，坏 %d" % (len(qc), sum(1 for c in qc if c["errs"])))

    print("\n自测 %d/%d 通过" % (ok, total))
    return 0 if ok == total else 1


# ================================================================ 入口

def _arg(argv, key, default=None):
    if key in argv:
        i = argv.index(key)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def _opt_float(argv, key):
    v = _arg(argv, key)
    return float(v) if v is not None else None


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd = argv[1]
    if cmd == "selftest":
        return selftest()
    if cmd == "layout":
        return cmd_layout(_arg(argv, "--card"), _arg(argv, "--out", "layout.json"),
                          int(_arg(argv, "--rows", "0")))
    if cmd == "detect":
        return cmd_detect(_arg(argv, "--card"),
                          _arg(argv, "--out", "layout.json"),
                          float(_arg(argv, "--thr", str(DETECT_RUN))),
                          _opt_float(argv, "--thr-v"),
                          int(_arg(argv, "--page", "1")),
                          "--no-preview" not in argv)
    if cmd == "check":
        return cmd_check(_arg(argv, "--layout"), _arg(argv, "--card"))
    if cmd == "qc":
        return cmd_qc(_arg(argv, "--dir") or _arg(argv, "--card"),
                      _arg(argv, "--layout"),
                      float(_arg(argv, "--thr", str(DETECT_RUN))),
                      _arg(argv, "--out", "qc.json"))
    if cmd == "split":
        return cmd_split(_arg(argv, "--card"), _arg(argv, "--layout"),
                         _arg(argv, "--out", "./cut"))
    if cmd == "batch":
        return cmd_batch(_arg(argv, "--dir"), _arg(argv, "--layout"),
                         _arg(argv, "--out", "./cut"))
    if cmd == "sheet":
        return cmd_sheet(_arg(argv, "--dir"), _arg(argv, "--plan"))
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
