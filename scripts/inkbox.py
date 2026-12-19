#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""inkbox.py —— 按「墨迹实际占多大」定切分框

为什么不能照印刷横线定框：印刷线是**题目留给学生的位置**，不是**学生实际写的位置**。
学生写结构式会往上顶、往下拖，写长句会占两行，写公式会自己画一条线冒充横线。
照横线切，切掉的是答案的顶点和尾巴，而判分器不会报错——它只会照残缺内容给分。

做法：把同一版式的前 N 份叠起来看墨迹的包络。

    ① 以现有框为种子，上下各放宽 1.2% 页高（搜索带）
    ② 每页在带内取深色像素，排除宽度占比 >55% 的整行（那是印刷横线）
    ③ 每页得到一个墨迹上下沿，跨页取 10%/90% 分位（挡掉个别写飞了的）
    ④ 把框扩到「种子 ∪ 墨迹包络」，扩幅封顶 3% 页高

跨页取分位而不是取最大/最小：一个学生的涂改能把框拉歪整页。

用法：
    python scripts/inkbox.py report  --paper A.pdf --layout layout.json --pages 1-10
    python scripts/inkbox.py suggest --paper A.pdf --layout layout.json \
            --pages 1-10 --out layout_ink.json
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def _need_fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            raise SystemExit("ERR 需要 PyMuPDF：pip install pymupdf")
    return fitz


def _parse_pages(spec, npages):
    if not spec:
        return list(range(min(npages, 12)))
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part))
    return [i - 1 for i in out if 1 <= i <= npages]


def _profiles(fitz, src, pages, band, xr, thr=150):
    """把同一空的同一个裁切窗口，在多页上各算一遍行剖面。

    单页的剖面分不开「印刷点线」和「手写」——点线的暗像素也只占 4%~8%，
    和一行潦草的字差不多。跨页取中位数就分开了：印刷线每页都在同一行，
    手写每页位置不同，中位数会把字迹削掉，只剩线。
    """
    from PIL import Image
    fits = []
    for i in pages:
        pg = src[i]
        PW, PH = pg.rect.width, pg.rect.height
        clip = fitz.Rect(xr[0] * PW, band[0] * PH, xr[1] * PW, band[1] * PH)
        if clip.width < 8 or clip.height < 5:
            return None
        pix = pg.get_pixmap(clip=clip, dpi=90, colorspace=fitz.csGRAY)
        im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        w, h = im.size
        if not w or not h:
            return None
        px = im.load()
        prof = []
        for y in range(h):
            n = 0
            for x in range(w):
                if px[x, y] < thr:
                    n += 1
            prof.append(n / float(w))
        fits.append(prof)
    h = min(len(p) for p in fits)
    w = 1.0
    med = [sorted(p[y] for p in fits)[len(fits) // 2] for y in range(h)]
    return fits, med, h


def _ink_rows(fits, med, h, band):
    """排除印刷线后，这一空每页的墨迹上下沿（归一化）。

    只排「细」的线（≤5px）。手写字就压在印刷横线上，把线连同上下各一行一起
    排掉，等于把答案也排掉了——这也是第一版份数只有 2~3 份的原因。
    """
    line_rows = [y for y, v in enumerate(med) if v > 0.018]
    lines, k = set(), 0
    while k < len(line_rows):
        j = k
        while j + 1 < len(line_rows) and line_rows[j + 1] - line_rows[j] <= 1:
            j += 1
        if j - k + 1 <= 5:                    # 细 = 印刷线；粗 = 一横排字
            lines.update(line_rows[k:j + 1])
        k = j + 1
    tops, bots = [], []
    bh = band[1] - band[0]
    for prof in fits:
        keep = [y for y in range(min(len(prof), h))
                if prof[y] > 0.01 and y not in lines]
        if len(keep) < 3:
            continue
        tops.append(band[0] + keep[0] / float(h) * bh)
        bots.append(band[0] + (keep[-1] + 1) / float(h) * bh)
    return tops, bots


def _pct(vals, p):
    if not vals:
        return None
    vals = sorted(vals)
    k = min(len(vals) - 1, max(0, int(round((len(vals) - 1) * p))))
    return vals[k]


def _windows(items):
    """给每个空划一个「只属于它」的纵向窗口：上下各取到与邻空的中点。

    直接用「种子框 ±2%」当搜索带会把上一题的行、下一空的字一起框进来，
    结果每个空都报「超出原框」，表就没有信息量了。按邻空的中点切，
    越界的墨迹只可能来自这个空自己。
    """
    out = {}
    for it in items:
        bb = it["bbox"]
        top, bot = bb[1], bb[3]
        up, dn = None, None
        for other in items:
            if other is it:
                continue
            ob = other["bbox"]
            if not (ob[0] < bb[2] and ob[2] > bb[0]):     # 横向不重叠，不相邻
                continue
            oc = (ob[1] + ob[3]) / 2.0
            if oc < top:
                up = ob[3] if up is None else max(up, ob[3])
            elif oc > bot:
                dn = ob[1] if dn is None else min(dn, ob[1])
        # 上方没有邻空时只放宽 1.2%：再往上就是题号行和上一题的尾巴，
        # 那不属于这个空，框进来只会让每个空都报「超出原框」。
        w0 = (up + top) / 2.0 if up is not None else top - 0.012
        w1 = (bot + dn) / 2.0 if dn is not None else bot + 0.012
        out[(it["block"], it["id"])] = (max(0.0, w0), min(1.0, w1))
    return out


def analyze(paper, layout, pages=None, grow_max=0.03):
    fitz = _need_fitz()
    src = fitz.open(paper)
    lay = json.load(open(layout, encoding="utf-8"))
    picked = _parse_pages(pages, len(src))
    items = []
    for r in lay.get("regions", []):
        for bl in r.get("blanks") or []:
            if bl.get("bbox"):
                items.append({"block": str(r.get("id")), "id": str(bl.get("id")),
                              "label": bl.get("label", ""), "bbox": bl["bbox"]})
    wins = _windows(items)
    rows = []
    for it in items:
        bb = it["bbox"]
        win = wins[(it["block"], it["id"])]
        got = _profiles(fitz, src, picked, win, (bb[0], bb[2]))
        tops, bots = ([], [])
        if got:
            fits, med, h = got
            tops, bots = _ink_rows(fits, med, h, win)
        seed_h = bb[3] - bb[1]
        if len(tops) < max(2, len(picked) // 4):
            rows.append({"block": it["block"], "id": it["id"], "label": it["label"],
                         "n": len(tops), "seed": seed_h, "ink": None,
                         "top": bb[1], "bot": bb[3], "verdict": "基本空白"})
            continue
        t10, b90 = _pct(tops, 0.10), _pct(bots, 0.90)
        new_t = max(bb[1] - grow_max, min(bb[1], t10))
        new_b = min(bb[3] + grow_max, max(bb[3], b90))
        over = (bb[1] - t10) > 0.004 or (b90 - bb[3]) > 0.004
        rows.append({"block": it["block"], "id": it["id"], "label": it["label"],
                     "n": len(tops), "seed": seed_h, "ink": (t10, b90),
                     "top": new_t, "bot": new_b,
                     "verdict": "超出原框" if over else "在框内"})
    src.close()
    return lay, rows


def report(rows):
    print("%-6s %-4s %-26s %5s %8s %8s  %s"
          % ("题", "空", "说明", "份数", "原框高", "墨迹高", "判定"))
    for r in rows:
        ink = "%.1f%%" % ((r["ink"][1] - r["ink"][0]) * 100) if r["ink"] else "—"
        print("%-6s %-4s %-26s %5d %7.1f%% %8s  %s"
              % (r["block"], r["id"], r["label"][:26], r["n"],
                 r["seed"] * 100, ink, r["verdict"]))
    bad = [r for r in rows if r["verdict"] == "超出原框"]
    if bad:
        print("\n%d 个空的墨迹已经越出原框。照原框切会切掉答案，"
              "suggest 出来的框按墨迹包络放宽了（封顶 3%% 页高）。" % len(bad))


def suggest(lay, rows, out):
    idx = {(r["block"], r["id"]): r for r in rows}
    for reg in lay.get("regions", []):
        for bl in reg.get("blanks") or []:
            r = idx.get((str(reg.get("id")), str(bl.get("id"))))
            if not r or not bl.get("bbox"):
                continue
            bb = list(bl["bbox"])
            bb[1], bb[3] = r["top"], r["bot"]
            bl["bbox"] = [round(v, 4) for v in bb]
            if bl.get("bboxes"):            # 一空多行：整块扩，不逐行改
                bl["bboxes"] = None
                bl.pop("bboxes", None)
    json.dump(lay, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return out


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]

    def arg(k, d=None):
        return argv[argv.index(k) + 1] if k in argv and argv.index(k) + 1 < len(argv) else d

    paper, layout = arg("--paper"), arg("--layout")
    if not paper or not layout:
        print("ERR 需要 --paper 与 --layout")
        return 4
    lay, rows = analyze(paper, layout, arg("--pages"))
    report(rows)
    if cmd == "suggest":
        out = arg("--out", "layout_ink.json")
        print("\nOK 按墨迹放宽后的布局 → %s" % suggest(lay, rows, out))
        print("   改完记得再跑 output.py preview，框位要人看一眼")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
