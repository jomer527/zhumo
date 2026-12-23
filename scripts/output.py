#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""output.py —— 朱墨 · 输出端

判分结束之后的两张脸。同一本账，两种交付：

    report  普通模式：逐题分 + 总分 + 学科针对性批注 + 复习建议（Markdown）
    mark    智能批改：批注层 PDF（✗ / ⍻ / 分段分 / 卷首总分）→ 与答题卡合成
    review  复核工作台：待复核格 + 人工改分记录 + 逐题争议排行 + 每份卷状态（只读账本）
    plan    从 rubric 生成卷面布局骨架（bbox 留空，等人填）

为什么输出端也要独立成一层：判分核只回答「这一空几分」，它不知道
这张答题卡长什么样、也不知道老师要拿这份结果做什么。成绩单和批注卡
是两种完全不同的消费方式——一个给人读，一个给卡看。

三条硬纪律：

1. **不重算分。** 分数一律从账本读。重算就有两套账，
   交到家长手里两个数对不上，比算错更糟。
2. **批注层和答题卡分开存。** 先生成「只有批注」的 PDF，再叠到答题卡上。
   分开存的好处是：批注错了可以只重生成批注，答题卡一个字节都没动；
   `xx批注.pdf` 还能单独打印，按 100% 实际大小套印到答题卡上，
   得到一份和老师手批差不多的卡。
3. **符号分三档，不是两档。** 0 分纯叉、部分分 `⍻`（NOT CHECK MARK，
   勾+横杠）、满分不标。只用叉的话，「答对一半」和「全错」在卷面上
   长得一模一样，学生看不出自己差在哪一半——而那正是他要补的地方。

用法：
    # 题框直接复用 paper 的 layout，不标第二遍
    python output.py check  --layout layout.json --sheet sheet.json --paper 卡.jpg
    python output.py report --layout layout.json --sheet sheet.json --ledger ./cut
    python output.py mark   --paper 卡.jpg --layout layout.json --ledger ./cut

    # 一卷分多面：A 面写合计，B 面不写总分
    python output.py mark --paper A.jpg --plan planA.json --ledger ./work15
    python output.py mark --paper B.jpg --plan planB.json --ledger ./work17 --no-total

    # 勾模式：对的打勾、半对打 ⍻、全错留白（默认是错的打叉）
    python output.py mark --paper 卡.jpg --plan plan.json --ledger ./cut --mark-right
    python output.py mark --paper 卡.pdf --layout layout.json --ledger ./cut \\
            --choice marks.json --mark-right              # 连涂卡区一起标

    # 开批前的框位确认件（判断框有没有切在字上，只能看图）
    python output.py preview --paper 卡.pdf --layout layout.json --pages 1-3 --out 框位.pdf

    # 复核工作台：只读账本，不改分、不重算（可给多个 --work / --ledger）
    python output.py review --work ./work --out 复核清单.md
    python output.py review --work ./work15 --work ./work17 --out 复核清单.md
    python output.py review --ledger ./cut/ledger.jsonl --top 20

    # 多页扫描件 / 手写 plan
    python output.py mark   --paper s1.jpg --paper s2.jpg --plan plan.json --dpi 300
    python output.py plan   --rubric assets/rubric_bio_r20.json --paper 卡.jpg
    python output.py selftest

退出码：0 正常 / 4 拒做（plan 有问题、页码越界、没给答题卡、review 没给账本）
"""

import json
import os
import re
import sys
from collections import Counter
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

# 状态机必须和工程壳共用一套。各写一份的话，会出现
# 「report 说 READY、gate 说 CONFLICT」这种谁都不信的场面。
try:
    from suite import verdict_of as _verdict_suite
except Exception:                                    # 单文件拷走时不崩
    _verdict_suite = None


# ================================================================ 外观

RED = (0.86, 0.13, 0.13)      # 错叉
DEEP = (0.62, 0.07, 0.07)     # 分数
GREY = (0.45, 0.45, 0.45)     # 待核
CROSS_W = 1.5                 # 叉的线宽，pt
FONT_CN = "china-s"           # PyMuPDF 内置简体中文字体，不依赖系统装没装字体
FONT_NUM = "helv"

# 默认放在表头下方靠右，不是最右上角——答题卡最右上角通常是姓名/班级栏，
# 分数盖上去正好把学生名字糊掉，那是家长第一眼要看的地方。
DEFAULT_TOTAL_AT = [0.66, 0.072, 0.965, 0.115]
SCORE_SIZE_MAX = 15
SCORE_SIZE_MIN = 9

# 画图/结构式的空：框高至少要占页高这么多。
# 一行文字约 2.3%~2.6% 页高；手绘六边形、合成路线通常占 6%~12%。
# 卡在 5% 是因为「三四行才够画」——低于 5% 的框一定只框住了横线，
# 学生画在外面的部分全部丢失。实测过：那样切出来的小图只覆盖墨迹的一小部分。
DRAW_MIN_H = 0.05
DRAW_MIN_W = 0.45             # 画图题一般占大半页宽，太窄多半是只框了左半栏

# 按题型给复习建议。学科差异靠 assets/advice.json 覆盖，
# 代码里只放一份「不看科目也说得通」的兜底。
# 键要和 rubric 的 type 字段对齐——对不上的会掉进 other，
# 报告里就会变成一句没有信息量的「对照标准逐空复核」。
TYPE_ADVICE = {
    "must_phrase": ("术语准确性", "按定义判分，只写俗称、半截词或擦边写法不给分。"),
    "any_of": ("踩分点覆盖", "命中任一规定踩分点即可，写偏了不得分。"),
    "all_of": ("要点完整性", "几个要点要全写到才给满分，缺一项按缺项扣。"),
    "exact_text": ("书写精度", "有效数字、末位 0、单位都要照标准写，少一位就是 0 分。"),
    "numeric": ("数值计算", "结果对但过程错不给分；量级差一位是最常见的错。"),
    "ordered": ("步骤顺序", "判分是有序的：前一步没过，后面写得再对也不往下判。"),
    "combo": ("组合选择", "多选漏选按半分给，错选不得分。"),
    "choice": ("选项判定", "多选漏选按半分给，错选不得分。"),
    "other": ("未归类失分", "该空没有可归类的题型（rubric 未配或 type 缺失），只能给分、给不出原因。"),
}


# ================================================================ 小工具

def _arg(argv, key, default=None):
    if key in argv:
        i = argv.index(key)
        if i + 1 < len(argv):
            return argv[i + 1]
    return default


def _args(argv, key):
    """同一参数给多次 → 取全部。整卷的分数常常散在多个工作目录里。"""
    out = []
    for i, a in enumerate(argv):
        if a == key and i + 1 < len(argv):
            out.append(argv[i + 1])
    return out


def _need_fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            raise SystemExit("ERR 输出批注需要 PyMuPDF：pip install pymupdf")
    return fitz


def _page_from_image(fitz, path, dpi=None):
    """图片 → 单页文档。返回 (doc, 用的 dpi)。

    不能让 PyMuPDF 直接开图。它只在图片带 DPI 元数据时才算得出正确页面尺寸，
    没有元数据时按 72dpi 换算——一张 A4 扫描件会变成 A2 大小，
    打印出来批注全挤在左上角，还没法调。所以像素到 pt 的换算自己做。
    """
    from PIL import Image
    im = Image.open(path)
    w_px, h_px = im.size
    d = dpi
    if not d:
        meta = im.info.get("dpi") or (0, 0)
        d = meta[0] if meta and meta[0] else 300
    d = float(d)
    if d < 40:          # 有些扫描仪写 1 或 0，当真了会算出几米大的页面
        d = 300.0
    doc = fitz.open()
    page = doc.new_page(width=w_px / d * 72.0, height=h_px / d * 72.0)
    page.insert_image(page.rect, filename=path)
    return doc, d


def _open_paper(fitz, paths, dpi=None):
    """把一份答题卡的所有输入合成一个多页文档。

    一份答题卡可能是：一个多页 PDF、几张 JPG、或者 PDF 和 JPG 混着。
    统一成文档之后，后面的逻辑只认页号，不用关心来源。
    """
    if isinstance(paths, str):
        paths = [paths]
    doc = fitz.open()
    info = []
    for p in paths:
        if not os.path.exists(p):
            raise SystemExit("ERR 文件不存在：%s" % p)
        ext = os.path.splitext(p)[1].lower()
        if ext == ".pdf":
            src = fitz.open(p)
            if src.needs_pass:
                src.close()
                raise SystemExit("ERR %s 是加密 PDF，先解密再批注" % p)
            n = len(src)
            doc.insert_pdf(src)
            src.close()
            info.append((p, "pdf", n, None))
        else:
            one, d = _page_from_image(fitz, p, dpi)
            doc.insert_pdf(one)
            one.close()
            info.append((p, "img", 1, d))
    return doc, info


def _base_name(paths, prefix=None):
    """输出文件名的主干。

    单张卡用它自己的名字；多张（scan_001.jpg、scan_002.jpg）去掉尾号，
    免得输出叫「scan_001批注.pdf」——一份卷三个文件叫三个名字，
    老师还得自己认哪个是哪个。
    """
    if isinstance(paths, str):
        paths = [paths]
    if prefix:
        return prefix
    stem = os.path.splitext(os.path.basename(paths[0]))[0]
    if len(paths) == 1:
        return stem
    stripped = re.sub(r"[_\-]?\d{1,4}$", "", stem)
    return stripped or "答题卡"


_CJK_RE = re.compile(
    r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]+")


def _segs(s):
    """把一段混排文本切成 (片段, 字体) 序列。

    china-s 会把数字排成全角，'78/100' 渲染成 '7 8 / 1 0 0'，
    看着像一串编号而不是分数。所以数字必须走 helv。
    """
    out, i = [], 0
    for m in _CJK_RE.finditer(s):
        if m.start() > i:
            out.append((s[i:m.start()], FONT_NUM))
        out.append((m.group(), FONT_CN))
        i = m.end()
    if i < len(s):
        out.append((s[i:], FONT_NUM))
    return [x for x in out if x[0]]


def _tw(fitz, s, size, font):
    try:
        return fitz.get_text_length(s, fontname=font, fontsize=size)
    except Exception:
        # 中文字体测不出宽度时按全角估算。宁可估宽一点，也别让字叠在一起。
        return len(s) * size * (1.0 if font == FONT_CN else 0.55)


def _draw(fitz, page, xy, s, size, color, align="left"):
    """分段渲染一行字，返回总宽度。"""
    segs = _segs(s)
    if not segs:
        return 0.0
    w = sum(_tw(fitz, t, size, f) for t, f in segs)
    x, y = xy
    if align == "center":
        x -= w / 2.0
    elif align == "right":
        x -= w
    for t, f in segs:
        page.insert_text((x, y), t, fontname=f, fontsize=size, color=color)
        x += _tw(fitz, t, size, f)
    return w


def _ink_cx(fitz, src, page_no, rect, thr=125, bbox_center=False):
    """学生在这一空里实际写到哪一段，返回墨迹的横向中心（归一化）。

    为什么要这一步：叉默认画在**框**的中心，而学生写字往往靠左。
    框宽半页、字只占左边一小段时，叉就落在右边的空白上，视觉上像是
    划到了别处——甚至压到上一行，让人以为「对的答案也被划了」。
    对齐到字上，叉才是「这一空错了」而不是「这一行错了」。

    印刷的答题横线是浅灰，手写是深色，用阈值就能分开；保险起见
    再把「几乎整行都是暗」的行当横线排除。
    """
    try:
        pg = src[page_no - 1]
        # rect 是归一化的（0~1），必须乘页面尺寸才能当裁剪框用。
        # 早先直接把它们当 pt 传进去，clip 只有 0.7×0.15 pt，永远返回 None——
        # 也就是说「对齐到字迹」这个功能一直没跑，叉全落在框中心，
        # 只是恰好看起来像对上了。
        PW, PH = pg.rect.width, pg.rect.height
        clip = fitz.Rect(rect[0] * PW, rect[1] * PH,
                         rect[2] * PW, rect[3] * PH)
        if clip.width < 8 or clip.height < 5:
            return None
        pix = pg.get_pixmap(clip=clip, dpi=100, colorspace=fitz.csGRAY)
        from PIL import Image
        im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    except Exception:
        return None

    w, h = im.size
    px = im.load()
    if not w or not h:
        return None

    rows = []
    for y in range(h):
        n = sum(1 for x in range(w) if px[x, y] < thr)
        rows.append(n)
    line_rows = {y for y, n in enumerate(rows) if n > w * 0.55}

    xs = []
    for y in range(h):
        if y in line_rows:
            continue
        for x in range(w):
            if px[x, y] < thr:
                xs.append(x)
    if len(xs) < 15:            # 这一空基本是空的，交给框中心
        return None

    xs.sort()
    if bbox_center:
        # 画图类（结构式、合成路线）：墨迹铺得宽、中间常有空白，
        # 取 10%~90% 分位会被密集的那一侧拉偏，叉落到结构旁边的空白上。
        # 包围盒中心才是「这一团东西」的中心。
        cx = (xs[0] + xs[-1]) / 2.0 / float(w)
    else:
        lo = xs[int(len(xs) * 0.10)]
        hi = xs[int(len(xs) * 0.90)]
        cx = (lo + hi) / 2.0 / float(w)
    return rect[0] + cx * (rect[2] - rect[0])


def _ink_right(fitz, src, page_no, rect, thr=125):
    """墨迹右沿（归一化）。勾模式要把勾打在答案末尾，靠它找位置。"""
    try:
        pg = src[page_no - 1]
        PW, PH = pg.rect.width, pg.rect.height
        clip = fitz.Rect(rect[0] * PW, rect[1] * PH, rect[2] * PW, rect[3] * PH)
        if clip.width < 8 or clip.height < 5:
            return None
        pix = pg.get_pixmap(clip=clip, dpi=100, colorspace=fitz.csGRAY)
        from PIL import Image
        im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    except Exception:
        return None
    w, h = im.size
    if not w or not h:
        return None
    px = im.load()
    rows = [sum(1 for x in range(w) if px[x, y] < thr) for y in range(h)]
    line_rows = {y for y, n in enumerate(rows) if n > w * 0.55}
    xs = [x for y in range(h) if y not in line_rows for x in range(w) if px[x, y] < thr]
    if len(xs) < 15:
        return None
    xs.sort()
    hi = xs[int(len(xs) * 0.90)]
    return rect[0] + (hi / float(w)) * (rect[2] - rect[0])


def _snap_plan_to_ink(fitz, src, plan):
    """把每个空框的横向中心挪到学生字迹上（只动 x，y 和尺寸都不变）。"""
    n = 0
    for b in plan.get("blocks") or []:
        pg = int(b.get("page", 1))
        for bl in b.get("blanks") or []:
            # 画图类的框有半个小问大，横向对字迹对不准，也对不上——
            # 而且它比字迹宽得多，平移一下只会让框和题号错位。
            if str(bl.get("kind")) in ("draw", "figure", "structure"):
                continue
            for key in ("bbox", "bboxes"):
                boxes = bl.get(key)
                if not boxes:
                    continue
                multi = (key == "bboxes")
                for i, bb in enumerate(boxes if multi else [boxes]):
                    if not bb or len(bb) != 4:
                        continue
                    if key == "bbox":
                        xr = _ink_right(fitz, src, pg, bb)
                        if xr is not None:
                            bl["ink_x1"] = xr
                    cx = _ink_cx(fitz, src, pg, bb)
                    if cx is None:
                        continue
                    w = bb[2] - bb[0]
                    x0 = max(0.0, min(1.0 - w, cx - w / 2.0))
                    nb = [x0, bb[1], x0 + w, bb[3]]
                    if multi:
                        boxes[i] = nb
                    else:
                        bl[key] = nb
                    n += 1
    return n


def _cross(fitz, page, rect, color=RED, width=CROSS_W):
    """在 rect 里画一个正方形的叉。

    填空框通常是「一行高、半页宽」，照框连对角线会被压成一条几乎水平的线，
    看着像划线不像打叉。所以固定成正方形，边长取行高的 62%（封顶 20pt），
    就是老师手批那种小叉，不会糊住整行字。
    """
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if w < 4 or h < 4:
        return
    size = max(min(h * 0.62, 20), 6)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    a, b = cx - size / 2.0, cx + size / 2.0
    c, d = cy - size / 2.0, cy + size / 2.0
    page.draw_line((a, c), (b, d), color=color, width=width)
    page.draw_line((a, d), (b, c), color=color, width=width)


def _half(fitz, page, rect, color=RED, width=CROSS_W):
    """半对符号 ⍻（NOT CHECK MARK）：一个勾，右上加一条横杠。

    「答对一半、且没说错」用这个，和「全错」的纯叉分开。
    勾占主体，横杠压在勾的右上臂上——就是这个符号的本义：
    「勾了，但不完全对」。

    每一笔先描一道白边再画红线：长句答案常常写满整行，符号必然压在字上，
    不描边的话红线叠在黑字里，勾就看不清了。
    """
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if w < 6 or h < 4:
        return
    size = max(min(h * 0.92, 26), 9)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    s = size

    def seg(p1, p2, lw):
        page.draw_line(p1, p2, color=(1, 1, 1), width=lw + 4.0)
        page.draw_line(p1, p2, color=color, width=lw)

    # 勾：左上起笔 → 底部拐点 → 右上收笔
    ax = cx - s * 0.46
    seg((ax, cy + s * 0.10), (ax + s * 0.22, cy + s * 0.42), width)
    seg((ax + s * 0.22, cy + s * 0.42), (cx + s * 0.26, cy - s * 0.44), width)

    # 横杠：压在勾的右上臂上，从左向右
    seg((cx - s * 0.30, cy - s * 0.26), (cx + s * 0.26, cy - s * 0.26), width)


def _check(fitz, page, rect, color=RED, width=CROSS_W):
    """正对的空打一个勾 ✓。

    叉模式和勾模式的区别不是审美：打叉是「指出错在哪」，学生一眼看到
    一版红叉，注意力全在错处；打勾是「确认对的」，同样一份卷，学生先
    看到自己拿到的分。两种都有用，但一份卷只能用一种，混着用就变成
    「对的打勾、错的也打叉」，等于把满卷都标满了。

    勾和 ⍻ 复用同一条笔迹（同一个起笔点、同一个拐点），只差右上那条横杠——
    这样「勾」和「勾了但不完全对」在卷面上是同一支笔的两种收笔，不是两个符号。
    """
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    if w < 6 or h < 4:
        return
    size = max(min(h * 0.92, 26), 9)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    s = size

    def seg(p1, p2, lw):
        page.draw_line(p1, p2, color=(1, 1, 1), width=lw + 4.0)
        page.draw_line(p1, p2, color=color, width=lw)

    ax = cx - s * 0.46
    seg((ax, cy + s * 0.10), (ax + s * 0.22, cy + s * 0.42), width)
    seg((ax + s * 0.22, cy + s * 0.42), (cx + s * 0.26, cy - s * 0.44), width)


def _mark_rect(rect, kind=None, side=26):
    """画图/结构类的空：符号锚在框左上角，不落框中心。

    这类框有半个小问那么大（结构式、合成路线），中心点常常落在下一个小问的
    内容上——勾或叉画在那儿，看着像标错了对象。老师批这种题也都标在题号旁。
    """
    if str(kind) not in ("draw", "figure", "structure"):
        return rect
    x0, y0 = rect[0], rect[1]
    s = min(side, (rect[2] - x0) * 0.9, (rect[3] - y0) * 0.9)
    return (x0 + 4, y0 + 4, x0 + 4 + s, y0 + 4 + s)


def _follow_ink(r, bl, W):
    """勾往右让：落到答案末尾，而不是框的右框线。

    框比答案宽是常态（题干给一整行，学生只写半行）。勾打在框线内侧时，
    离答案十万八千里，看着像给下一空打的。这里把它拉到墨迹右沿再留 5pt。
    """
    xr = bl.get("ink_x1")
    h = r[3] - r[1]
    if not xr or h <= 0:
        return r
    want = min(r[2] - h / 2.0, xr * W + h / 2.0 + 5)
    d = want - (r[0] + r[2]) / 2.0
    return (r[0] + d, r[1], r[2] + d, r[3])


def _blank_mark_rect(bb, W, H, kind=None, right=False):
    """一空一符号的坐标总入口：归一化 → pt → 锚点。
    三处画符号的地方都走这里，免得「勾靠右、叉居中、画图靠左上」散在循环里。"""
    r = _mark_rect((bb[0] * W, bb[1] * H, bb[2] * W, bb[3] * H), kind)
    if right and str(kind) not in ("draw", "figure", "structure"):
        r = _right_rect(r)
    return r


def _right_rect(rect):
    """勾模式：符号靠右，落在答案末尾的空白处。

    答案都从左边写起，行尾通常是空的；勾打在那里既不压字，也正是老师
    手批的习惯位置。居中打勾会正好压在「羰基」「硝基」这类词中间，
    白边一描，字就被切断了。
    """
    x0, y0, x1, y1 = rect
    h = y1 - y0
    if h <= 0:
        return rect
    return (max(x0, x1 - h), y0, x1, y1)


def _box(fitz, page, rect, color=RED, width=1.1):
    page.draw_rect(rect, color=color, width=width)


def _fit_size(rect, text, cap=SCORE_SIZE_MAX, floor=SCORE_SIZE_MIN):
    """字号跟着框高走，但不超过上限。小框里塞大字号会盖住题干。"""
    h = rect[3] - rect[1]
    return max(floor, min(cap, h * 0.42))


# ================================================================ plan

def load_plan(path):
    if not os.path.exists(path):
        raise SystemExit("ERR plan 不存在：%s" % path)
    return json.load(open(path, encoding="utf-8"))


def resolve_plan(plan_path=None, layout_path=None, sheet_path=None):
    """plan 从哪来：直接给一份，或从 paper 的答题卡模板派生。

    用户标定答题卡时已经在 paper.py 里标过一次题框了。输出端再让他标
    第二次是浪费，而且两份坐标一旦不一致，批注就会落在切块之外的区域——
    切的是这块、批的是那块，谁都没错，但结果对不上。
    所以 layout 的 region 直接当 block，只补上满分。
    """
    if plan_path:
        return load_plan(plan_path)
    if not layout_path:
        raise SystemExit("ERR 需要 --plan，或 --layout（从答题卡模板派生）")
    if not os.path.exists(layout_path):
        raise SystemExit("ERR 模板不存在：%s" % layout_path)

    lay = json.load(open(layout_path, encoding="utf-8"))
    items, total = {}, None
    if sheet_path and os.path.exists(sheet_path):
        sp = json.load(open(sheet_path, encoding="utf-8"))
        for it in sp.get("items", []):
            items[str(it.get("region"))] = it
        total = sp.get("total")

    blocks = []
    for r in lay.get("regions", []):
        rid = str(r.get("id"))
        it = items.get(rid, {})
        blocks.append({
            "id": rid,
            # 答题卡模板里 region id 就是账本的 uc（paper 通道拿题号当 uc）。
            # 不写死的话，一旦 plan 里有 student，所有块都会去查同一个密号，
            # 17 题的分就跑到 18 题上了。region 自带 uc 时可覆盖。
            "uc": str(r.get("uc") or rid),
            "label": r.get("label") or it.get("label") or ("第%s题" % rid),
            "kind": r.get("kind") if r.get("kind") in ("choice", "fill") else "fill",
            "max": it.get("max") or r.get("max") or 0,
            "page": r.get("page", 1),
            "bbox": r.get("bbox"),
            "subject": it.get("subject") or r.get("subject"),
            "rubric": it.get("rubric") or r.get("rubric"),
            "blanks": r.get("blanks") or [],
            "subs": r.get("subs") or [],
            "score_at": r.get("score_at"),
        })
    if not blocks:
        raise SystemExit("ERR 模板里没有 regions：%s" % layout_path)
    return {
        "schema": "zhumo/plan/1",
        "paper": os.path.basename(layout_path),
        "title": lay.get("title") or lay.get("id"),
        "student": lay.get("student"),
        "total": total or (sum(float(b["max"] or 0) for b in blocks) or None),
        "total_at": lay.get("total_at") or DEFAULT_TOTAL_AT,
        "dual": lay.get("dual", False),
        "blocks": blocks,
    }


def _bbox_ok(bb):
    if not bb or len(bb) != 4:
        return "bbox 不是 4 个数"
    if any(v < 0 or v > 1 for v in bb):
        return "bbox 超出 0~1"
    if bb[2] <= bb[0] or bb[3] <= bb[1]:
        return "bbox 宽或高 <= 0"
    return None


def check_plan(plan, npages=None):
    """体检 plan。错的拦下，可疑的只提示。

    这里拦的是「会让整份批注错位」的问题：坐标越界、页码越界、
    满分对不上。批注一旦错位，老师看到的红叉就落在别的题上，
    比不批还糟——他会以为学生那道题错了。
    """
    errs, warns = [], []
    blocks = plan.get("blocks") or []
    if not blocks:
        return ["plan 里没有 blocks"], []

    seen = set()
    for b in blocks:
        bid = str(b.get("id"))
        if bid in seen:
            errs.append("block id 重复：%s" % bid)
        seen.add(bid)
        if b.get("bbox"):
            why = _bbox_ok(b["bbox"])
            if why:
                errs.append("block %s：%s" % (bid, why))
        if b.get("score_at"):
            p = b["score_at"]
            if len(p) != 2 or any(v < 0 or v > 1 for v in p):
                errs.append("block %s 的 score_at 不是 0~1 的两个数" % bid)
        pg = int(b.get("page", 1))
        if pg < 1:
            errs.append("block %s 的页码 %d 不合法" % (bid, pg))
        if npages and pg > npages:
            errs.append("block %s 在第 %d 页，原卷只有 %d 页" % (bid, pg, npages))
        for bl in b.get("blanks") or []:
            if bl.get("bbox"):
                why = _bbox_ok(bl["bbox"])
                if why:
                    errs.append("block %s 空%s：%s" % (bid, bl.get("id"), why))
            for k, bb in enumerate(bl.get("bboxes") or []):
                why = _bbox_ok(bb)
                if why:
                    errs.append("block %s 空%s 第%d行：%s"
                                % (bid, bl.get("id"), k + 1, why))
            # 画图/结构式的空：框必须真的装得下答案。
            # 逐空坐标通常是照「印刷答题横线」定的，而画结构式的学生不写在
            # 横线上——他会占三四行高。框只有一行高时，切出来的小图里
            # 只剩一个横条，六边形的顶点全在框外，判分只能靠猜。
            # 这个坑实测过：bbox 只覆盖学生墨迹高度的一小部分。
            if str(bl.get("kind")) in ("draw", "figure", "structure"):
                bb = bl.get("bbox") or (bl.get("bboxes") or [None])[0]
                if bb:
                    h = bb[3] - bb[1]
                    w = bb[2] - bb[0]
                    if h < DRAW_MIN_H:
                        errs.append(
                            "block %s 空%s 标了画图类，但框高只有页高 %.1f%%"
                            "（应 ≥%.0f%%）——按答题横线定的框装不下手绘结构，"
                            "请改用「整块可用区」：题干下方到下一题之前的全部空白"
                            % (bid, bl.get("id"), h * 100, DRAW_MIN_H * 100))
                    elif h < DRAW_MIN_H * 1.6:
                        warns.append("block %s 空%s 框高 %.1f%% 偏紧，"
                                     "确认没切掉学生画的外沿"
                                     % (bid, bl.get("id"), h * 100))
                    if w < DRAW_MIN_W:
                        warns.append("block %s 空%s 框宽只占 %.0f%%，画图题通常要"
                                     "大半页宽" % (bid, bl.get("id"), w * 100))

    if plan.get("total_at"):
        why = _bbox_ok(plan["total_at"])
        if why:
            errs.append("total_at：%s" % why)

    s = sum(float(b.get("max") or 0) for b in blocks)
    if plan.get("total") and abs(s - float(plan["total"])) > 1e-6:
        warns.append("blocks 满分合计 %g ≠ plan.total %g（只输出部分题时正常）"
                     % (s, float(plan["total"])))
    if not plan.get("total") and s:
        warns.append("plan 没写 total，总分按 blocks 合计 %g 算" % s)
    return errs, warns


# ================================================================ 取分

def _read_ledger(path):
    if os.path.isdir(path):
        path = os.path.join(path, "ledger.jsonl")
    recs = []
    if not os.path.exists(path):
        return recs
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            recs.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return recs


def _verdict(recs):
    if _verdict_suite is not None:
        return _verdict_suite(recs)
    if not recs:
        return "NONE", None, "无记录"
    r = sorted(recs, key=lambda x: x.get("ts", ""))[-1]
    return "READY", r.get("score"), "退化判定（未加载 suite）"


def _pick_rec(recs):
    """同一密号多轮时，取放行的那一轮的明细（tags/answers）。

    顺序：C 轮裁决 > A 轮 > 最后一条。和 suite 的优先级保持一致，
    否则会出现「总分按 A 轮、逐空分按 B 轮」这种自相矛盾的成绩单。
    """
    if not recs:
        return None
    c = [r for r in recs if r.get("pass") == "C"]
    a = [r for r in recs if r.get("pass") == "A"]
    pool = c or a or recs
    pool = sorted(pool, key=lambda r: (r.get("pass") != "C", r.get("ts", "")))
    return pool[-1]


_RUBRIC_CACHE = {}


def _rubric_of(block):
    p = block.get("rubric")
    if p:
        p = p if os.path.isabs(p) else os.path.join(ROOT, p)
        if os.path.exists(p):
            if p not in _RUBRIC_CACHE:
                _RUBRIC_CACHE[p] = json.load(open(p, encoding="utf-8"))
            return _RUBRIC_CACHE[p]
    subj = block.get("subject")
    if subj:
        reg = os.path.join(ROOT, "assets", "subjects.json")
        if os.path.exists(reg):
            e = json.load(open(reg, encoding="utf-8")).get(subj)
            if e:
                rp = os.path.join(ROOT, e["rubric"])
                if os.path.exists(rp):
                    if rp not in _RUBRIC_CACHE:
                        _RUBRIC_CACHE[rp] = json.load(open(rp, encoding="utf-8"))
                    return _RUBRIC_CACHE[rp]
    return None


def collect(plan, ledger_paths):
    """把 plan + 账本合成一份「这份卷考了多少」的事实表。

    每块可以自带 ledger：线上通道一题一个工作目录，不这么写的话
    同一密号在不同题下的记录会混成一锅，17 题的分跑到 18 题上。
    """
    student = plan.get("student")
    rows = []
    for b in plan.get("blocks", []):
        paths = [b["ledger"]] if b.get("ledger") else ledger_paths
        pool = []
        for p in paths:
            pool.extend(_read_ledger(p))
        key = str(b.get("uc") or student or b.get("id"))
        mine = [r for r in pool if str(r.get("uc")) == key]
        st, sc, why = _verdict(mine)
        rec = _pick_rec(mine)
        # 闸门不放行 ≠ 没有分。WAIT（只有 A 轮）和 CONFLICT（A/B 分歧）
        # 在 verdict 里都返回 None，因为那是「能不能交分」的判断。
        # 输出端问的是另一个问题：「已经判出多少」。
        # 线下通道本来就只跑一轮，照闸门口径的话成绩单永远出不来。
        # 所以这里退回原始分，但把状态一路带到报告和批注上（待核 / 有分歧），
        # 让看的人知道这个数还没盖章。
        if sc is None and rec is not None:
            sc = rec.get("score")
        rub = _rubric_of(b)
        bl_map = {}
        if rub:
            for rb in rub.get("blanks", []):
                bl_map[str(rb.get("id"))] = rb
        rows.append({
            "id": str(b.get("id")),
            "label": b.get("label") or ("第%s题" % b.get("id")),
            "kind": b.get("kind", "fill"),
            "max": float(b.get("max") or 0),
            "score": sc, "status": st, "why": why,
            "subject": b.get("subject") or (rub or {}).get("subject"),
            "subjectName": b.get("subjectName"),
            "tags": (rec or {}).get("tags") or {},
            "answers": (rec or {}).get("answers") or {},
            "sub_tags": (rec or {}).get("sub_tags") or {},
            "note": (rec or {}).get("note") or "",
            "bbox": b.get("bbox"), "page": int(b.get("page", 1)),
            "blanks": b.get("blanks") or [],
            "subs": b.get("subs") or [],
            "score_at": b.get("score_at"),
            "rubric": rub, "rubricBlanks": bl_map,
        })
    got = sum(r["score"] or 0 for r in rows)
    mx = sum(r["max"] for r in rows)
    return {"blocks": rows, "got": got, "max": mx,
            "rate": (got / mx) if mx else 0.0,
            "total": float(plan.get("total") or mx)}


def _blank_max(row, bid):
    """一个空的满分从哪来：plan 显式给 > rubric 给 > 按空数均分。"""
    for bl in row["blanks"]:
        if str(bl.get("id")) == str(bid) and bl.get("max") is not None:
            return float(bl["max"])
    rb = row["rubricBlanks"].get(str(bid))
    if rb and rb.get("max") is not None:
        return float(rb["max"])
    n = len(row["blanks"]) or len(row["rubricBlanks"]) or 1
    return row["max"] / float(n)


# ================================================================ report

def _advice_table():
    """复习建议表。assets/advice.json 存在就覆盖代码里的兜底。"""
    tbl = dict(TYPE_ADVICE)
    p = os.path.join(ROOT, "assets", "advice.json")
    if os.path.exists(p):
        try:
            d = json.load(open(p, encoding="utf-8"))
            for k, v in (d.get("types") or {}).items():
                if isinstance(v, list) and len(v) == 2:
                    tbl[k] = tuple(v)
        except Exception:
            pass
    return tbl


def _subject_name(s):
    if not s:
        return ""
    reg = os.path.join(ROOT, "assets", "subjects.json")
    if os.path.exists(reg):
        e = json.load(open(reg, encoding="utf-8")).get(s)
        if e:
            return e.get("name") or s
    return {"biology": "生物", "chemistry": "化学", "english": "英语"}.get(s, s)


def render_report(plan, res):
    L = []
    title = plan.get("title") or "批改报告"
    L.append("# %s · 批改报告" % title)
    L.append("")
    head = []
    if plan.get("student"):
        head.append("密号 **%s**" % plan["student"])
    if plan.get("grade"):
        head.append(str(plan["grade"]))
    head.append(datetime.now().strftime("%Y-%m-%d %H:%M"))
    L.append("　·　".join(head))
    L.append("")

    got, mx = res["got"], res["max"]
    rate = res["rate"]
    L.append("## 总分")
    L.append("")
    L.append("### %g / %g　（得分率 %.1f%%）" % (got, mx, rate * 100))
    L.append("")
    band = ("掌握扎实" if rate >= 0.85 else
            "基本掌握" if rate >= 0.7 else
            "部分掌握" if rate >= 0.5 else "基础薄弱")
    L.append("> 本次整体判断：**%s**。" % band)
    L.append("")

    # 线下通道只跑一轮，WAIT 就是终态；只有声明了 dual 的批才叫「待核」。
    # 不区分的话，每张单轮成绩单都挂一排「待核」，看的人以为流程没走完。
    dual = bool(plan.get("dual"))

    def st_of(r):
        return {"READY": "已定", "CONFLICT": "有分歧", "NONE": "未判",
                "WAIT": "待核" if dual else "已判"}.get(r["status"], r["status"])

    # ---- 分段 ----
    L.append("## 分段得分")
    L.append("")
    L.append("| 部分 | 得分 | 满分 | 得分率 | 状态 |")
    L.append("|---|---|---|---|---|")
    for r in res["blocks"]:
        st = st_of(r)
        if r["subs"]:
            L.append("| **%s** | **%s** | **%g** | — | %s |"
                     % (r["label"], "—" if r["score"] is None else "%g" % r["score"],
                        r["max"], st))
            for s in r["subs"]:
                sid = str(s.get("id"))
                v = r["tags"].get(sid)
                sm = float(s.get("max") or 0)
                L.append("| 　%s | %s | %g | %s | |" % (
                    s.get("label") or sid,
                    "—" if v is None else "%g" % float(v), sm,
                    "—" if (v is None or not sm) else "%.0f%%" % (float(v) / sm * 100)))
        else:
            L.append("| %s | %s | %g | %s | %s |" % (
                r["label"],
                "—" if r["score"] is None else "%g" % r["score"], r["max"],
                "—" if (r["score"] is None or not r["max"])
                else "%.0f%%" % (r["score"] / r["max"] * 100), st))
    L.append("")

    # ---- 逐空 ----
    detail = [r for r in res["blocks"] if r["tags"] and not r["subs"]]
    if detail:
        L.append("## 逐空得分")
        L.append("")
        L.append("| 题号 | 空 | 学生答案 | 得分 | 满分 |")
        L.append("|---|---|---|---|---|")
        for r in detail:
            ids = sorted(r["tags"].keys(), key=lambda x: (len(x), x))
            for bid in ids:
                v = float(r["tags"][bid])
                bm = _blank_max(r, bid)
                ans = r["answers"].get(bid)
                ans = "" if ans is None else str(ans).replace("|", "\\|")
                L.append("| %s | %s | %s | %g | %g |" % (
                    r["id"], bid, ans or "—", v, bm))
        L.append("")

    # ---- 学科针对性批注 ----
    L.append("## 针对性批注")
    L.append("")
    lost_total = 0.0
    any_note = False
    for r in res["blocks"]:
        if r["subs"] or not r["tags"]:
            continue
        lost = [(bid, float(v)) for bid, v in r["tags"].items()
                if float(v) < _blank_max(r, bid) - 1e-9]
        if not lost:
            continue
        any_note = True
        sn = r.get("subjectName") or _subject_name(
            r.get("subject") or (r["rubric"] or {}).get("subject"))
        L.append("### %s%s" % (r["label"], ("（%s）" % sn) if sn else ""))
        L.append("")
        for bid, v in sorted(lost, key=lambda x: (len(x[0]), x[0])):
            rb = r["rubricBlanks"].get(str(bid)) or {}
            title_b = "第%s空" % bid
            label = (rb.get("label") or "").strip()
            bm = _blank_max(r, bid)
            lost_total += bm - v
            ans = r["answers"].get(bid)
            # rubric 的 label 常以「第3空」开头，直接拼会变成「第3空「第3空」」
            head = ("**%s**「%s」" % (title_b, label)) if label and label != title_b \
                else ("**%s**" % title_b)
            L.append("- %s　你的答案：`%s`　得分 %g/%g" % (
                head, "（空）" if ans in (None, "") else str(ans), v, bm))
            why = rb.get("advice") or rb.get("note")
            if why:
                L.append("  > %s" % why)
        L.append("")

    if not any_note:
        L.append("本次没有失分空，无需针对性批注。")
        L.append("")

    # ---- 复习建议 ----
    L.append("## 复习建议")
    L.append("")
    tbl = _advice_table()
    by_type, lost_by_type = {}, {}
    for r in res["blocks"]:
        if r["subs"] or not r["tags"]:
            continue
        for bid, v in r["tags"].items():
            rb = r["rubricBlanks"].get(str(bid)) or {}
            d = _blank_max(r, bid) - float(v)
            # 只统计失分的空。把满分空也列进「涉及」，
            # 老师照着去复习会复习到已经会的地方。
            if d <= 1e-9:
                continue
            t = rb.get("type") or "other"
            by_type.setdefault(t, []).append("第%s题第%s空" % (r["id"], bid))
            lost_by_type[t] = lost_by_type.get(t, 0.0) + d
    if lost_by_type:
        items = sorted(lost_by_type.items(), key=lambda kv: -kv[1])
        for i, (t, d) in enumerate(items, 1):
            name, hint = tbl.get(t, TYPE_ADVICE["other"])
            L.append("%d. **%s**（%s）失 %g 分，占失分总量 %.0f%%。%s"
                     % (i, name, t, d,
                        (d / lost_total * 100) if lost_total else 0, hint))
            where = by_type.get(t) or []
            if where:
                more = "…" if len(where) > 8 else ""
                L.append("   　涉及：%s%s" % ("、".join(where[:8]), more))
        L.append("")
        L.append("> 优先补失分占比最高的那一类。同一类错三处以上，"
                 "说明是方法问题，不是粗心。")
    else:
        L.append("本次全对。保持，重点转到速度与书写规范上。")
    L.append("")
    return "\n".join(L)


def cmd_report(plan, ledger_paths, out_path=None):
    errs, warns = check_plan(plan)
    if errs:
        return 4, "ERR plan 有问题：\n  " + "\n  ".join(errs)
    res = collect(plan, ledger_paths)
    md = render_report(plan, res)
    for w in warns:
        print("WARN %s" % w)
    if out_path:
        open(out_path, "w", encoding="utf-8").write(md)
        print("OK 成绩单 → %s（%g/%g，得分率 %.1f%%）"
              % (out_path, res["got"], res["max"], res["rate"] * 100))
    else:
        print(md)
    return 0, ""


# ================================================================ review（复核工作台）

def _load_json_file(path):
    if path and os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return None


def _load_jsonl_file(path):
    out = []
    if path and os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _md(v):
    return str("" if v is None else v).replace("|", "\\|").replace("\n", " ").strip()


def _num(v):
    if v is None:
        return "—"
    try:
        return "%g" % float(v)
    except (TypeError, ValueError):
        return str(v)


def _last_pass(recs, pas):
    """同一轮多条（--force 回评）时取最后一条：账本语义是后写覆盖前写。"""
    same = [r for r in recs if r.get("pass") == pas]
    if not same:
        return None
    return sorted(same, key=lambda r: str(r.get("ts") or ""))[-1]


def _meta_blank_max(meta, bid):
    rp = (meta or {}).get("rubric")
    if not rp:
        return None
    p = rp if os.path.isabs(rp) else os.path.join(ROOT, rp)
    rub = _load_json_file(p)
    if isinstance(rub, dict):
        for b in rub.get("blanks", []):
            if str(b.get("id")) == str(bid):
                return b.get("max")
    return None


def _work_bundle(path):
    """一个工作目录（或直接给 ledger.jsonl 文件）→ 复核所需的全部素材。"""
    p = os.path.abspath(path)
    if os.path.isdir(p):
        work_dir, ledger_file = p, os.path.join(p, "ledger.jsonl")
    else:
        work_dir, ledger_file = os.path.dirname(p), p
    meta = _load_json_file(os.path.join(work_dir, "meta.json")) or {}
    title = (meta.get("title") or meta.get("name") or meta.get("id")
             or (("第%s题" % meta["topicNum"]) if meta.get("topicNum") else None)
             or os.path.basename(work_dir) or "账本")
    return {
        "dir": work_dir,
        "ledger": ledger_file,
        "exists": os.path.exists(ledger_file),
        "recs": _read_ledger(ledger_file) if os.path.exists(ledger_file) else [],
        "meta": meta,
        "title": str(title),
        "fixlog": _load_jsonl_file(os.path.join(work_dir, "fixlog.jsonl")),
        "strike": _load_json_file(os.path.join(work_dir, "strike_audit.json")),
    }


def _review_item(level, work, uc, blank, score, mx, reason, note=""):
    return {"level": level, "work": work, "uc": str(uc), "blank": str(blank),
            "score": score, "max": mx, "reason": reason, "note": note or ""}


def analyze_work(b):
    """一个工作目录 → 复核队列 + 人工改分 + 逐题争议 + 每份卷状态。

    只读账本与它的旁路文件（meta.json / fixlog.jsonl / strike_audit.json），
    不重算分：最终分与状态一律走 `_verdict` / `_pick_rec`，和 report 同一口径。
    """
    recs = b["recs"]
    meta = b.get("meta") or {}
    title = b["title"]
    total = meta.get("total")
    dual = any(r.get("pass") == "B" for r in recs)
    total_s = _num(total) if total is not None else "—"

    def blank_mx(bid):
        v = _meta_blank_max(meta, bid)
        return _num(v) if v is not None else "—"

    by_uc = {}
    for r in recs:
        by_uc.setdefault(str(r.get("uc")), []).append(r)

    queue, roster, fixes = [], [], []
    blank_disputes = Counter()
    st_count = {"READY": 0, "WAIT": 0, "CONFLICT": 0, "NONE": 0, "problem": 0, "low": 0}

    for uc, rs in by_uc.items():
        rs = sorted(rs, key=lambda r: str(r.get("ts") or ""))
        st, sc, why = _verdict(rs)
        rec = _pick_rec(rs)
        final = sc if sc is not None else (rec or {}).get("score")
        st_count[st] = st_count.get(st, 0) + 1
        status_cn = {"READY": "已定", "CONFLICT": "有分歧",
                     "WAIT": "待核" if dual else "已判", "NONE": "未判"}.get(st, st)
        marks = []

        a = _last_pass(rs, "A")
        bp = _last_pass(rs, "B")
        c = _last_pass(rs, "C")

        # 1) 有分歧（CONFLICT）：能定位到空就逐空列 A/B 分差，定位不到再列整份
        if st == "CONFLICT":
            marks.append("有分歧")
            listed = 0
            if a and bp and isinstance(a.get("tags"), dict) and isinstance(bp.get("tags"), dict):
                keys = sorted(set(a["tags"]) | set(bp["tags"]),
                              key=lambda x: (len(str(x)), str(x)))
                for bid in keys:
                    av, bv = a["tags"].get(bid), bp["tags"].get(bid)
                    if av is None and bv is None:
                        continue
                    if av is not None and bv is not None and abs(float(av) - float(bv)) < 1e-6:
                        continue
                    cv = (c.get("tags") or {}).get(bid) if c else None
                    queue.append(_review_item(
                        "必看", title, uc, bid,
                        "A %s / B %s" % (_num(av), _num(bv)), blank_mx(bid),
                        "A/B 分歧%s" % (("；C 裁 %s" % _num(cv)) if cv is not None else "，未裁"),
                        (c or {}).get("note") or ""))
                    blank_disputes[str(bid)] += 1
                    listed += 1
            if not listed:
                queue.append(_review_item(
                    "必看", title, uc, "—", _num(final), total_s,
                    "有分歧：%s" % why, (rec or {}).get("note") or ""))

        # 2) 双轮/双读流程里只跑了一轮（WAIT）；单轮线下 WAIT 是常态，不进队列
        if st == "WAIT" and dual:
            marks.append("待核")
            reason = "待核：%s" % why
            if rec and rec.get("conf") == "low":
                marks.append("低置信")
                st_count["low"] += 1
                reason += "；confidence=low"
            queue.append(_review_item(
                "建议看", title, uc, "—", _num(final), total_s, reason,
                (rec or {}).get("note") or ""))

        # 3) 低置信（待人工定分）
        if rec and rec.get("conf") == "low":
            if st != "CONFLICT" and not (st == "WAIT" and dual):
                st_count["low"] += 1
                marks.append("低置信")
                queue.append(_review_item(
                    "建议看", title, uc, "—", _num(final), total_s,
                    "低置信（待人工定分）", rec.get("note") or ""))

        # 4) 问题卷（按 0 分交，进复核清单）
        notes_all = " ".join(str(r.get("note") or "") for r in rs)
        if "问题卷" in notes_all:
            st_count["problem"] += 1
            marks.append("问题卷")
            queue.append(_review_item(
                "必看", title, uc, "—", _num(final), total_s,
                "问题卷（按 0 分交，进复核清单）", notes_all.strip()))

        # 5) 转录里的 __待核__ / 逐空 flag / 逐空 low（同一空合并成一条）
        blank_reasons = {}
        if rec and isinstance(rec.get("answers"), dict):
            for bid, ans in rec["answers"].items():
                if isinstance(ans, str) and "待核" in ans:
                    blank_reasons.setdefault(str(bid), []).append(
                        "转录标「%s」" % ans.strip())
        if rec and isinstance(rec.get("flags"), dict):
            for bid, fl in rec["flags"].items():
                if fl not in (None, "", "none"):
                    blank_reasons.setdefault(str(bid), []).append("待核旗标：%s" % fl)
        if rec and isinstance(rec.get("blanks"), dict):
            for bid, bi in rec["blanks"].items():
                if not isinstance(bi, dict):
                    continue
                fl = bi.get("flag")
                if fl not in (None, "", "none"):
                    blank_reasons.setdefault(str(bid), []).append("待核旗标：%s" % fl)
                if bi.get("conf") == "low":
                    blank_reasons.setdefault(str(bid), []).append("低置信")
        for bid, reasons in blank_reasons.items():
            uniq = []
            for x in reasons:
                if x not in uniq:
                    uniq.append(x)
            queue.append(_review_item(
                "建议看", title, uc, bid,
                _num((rec.get("tags") or {}).get(bid)), blank_mx(bid),
                "；".join(uniq)))
            blank_disputes[str(bid)] += 1

        # 6) 同轮多次入账（--force 回评）：逐条记原分 → 新分
        for pas in ("A", "B", "C"):
            same = sorted([r for r in rs if r.get("pass") == pas],
                          key=lambda r: str(r.get("ts") or ""))
            if len(same) > 1:
                for prev, cur in zip(same, same[1:]):
                    fixes.append({
                        "ts": cur.get("ts") or "", "work": title, "uc": uc,
                        "blank": "—", "from": prev.get("score"),
                        "to": cur.get("score"),
                        "why": cur.get("note") or "同轮重复入账（--force）",
                    })
        # 7) C 轮备注写了「回评改分」但没 fixlog（例如手跑 suite put --pass C）
        if c and "回评改分" in str(c.get("note") or ""):
            has_fix = any(str(f.get("uc")) == uc for f in (b.get("fixlog") or []))
            if not has_fix:
                base = a or bp
                fixes.append({
                    "ts": c.get("ts") or "", "work": title, "uc": uc,
                    "blank": "—", "from": base.get("score") if base else None,
                    "to": c.get("score"), "why": c.get("note"),
                })

        roster.append({"uc": uc, "score": final, "status": status_cn, "marks": marks,
                       "sort": (0 if ("有分歧" in marks or "问题卷" in marks)
                                else 1 if marks else 2, uc)})

    for f in b.get("fixlog") or []:
        fixes.append({
            "ts": f.get("ts") or "", "work": title, "uc": f.get("uc") or "",
            "blank": "—" if f.get("blank") in (None, "") else str(f.get("blank")),
            "from": f.get("from"), "to": f.get("to"), "why": f.get("why") or "",
        })

    # 8) 简单空筛查（audit_strike.py 的 strike_audit.json）
    strike_hits = 0
    sa = b.get("strike")
    raw_hits = (sa.get("hits") if isinstance(sa, dict) else sa) or []
    for h in raw_hits:
        if not isinstance(h, dict):
            continue
        strike_hits += 1
        bid = str(h.get("blank") or "—")
        rules = h.get("rules") or []
        queue.append(_review_item(
            "建议看", title, str(h.get("tag") or "—"), bid,
            _num(h.get("score")), _num(h.get("max")),
            "简单空筛查：%s" % "；".join(str(x) for x in rules),
            "转录：%s" % (h.get("raw") or "")))
        if bid != "—":
            blank_disputes[bid] += 1

    queue.sort(key=lambda q: 0 if q["level"] == "必看" else 1)
    return {
        "work": b["dir"], "title": title,
        "n_records": len(recs), "n_papers": len(by_uc), "dual": dual,
        "stats": st_count, "queue": queue, "fixes": fixes, "roster": roster,
        "strike_loaded": sa is not None, "strike_hits": strike_hits,
        "top_blanks": blank_disputes.most_common(3),
    }


def render_review(analyses, top=None):
    L = []
    L.append("# 复核工作台")
    L.append("")
    L.append("> 只读账本，不改分、不重算。生成时间：%s"
             % datetime.now().strftime("%Y-%m-%d %H:%M"))
    L.append("")

    queue = []
    for a in analyses:
        queue.extend(a["queue"])
    queue.sort(key=lambda q: 0 if q["level"] == "必看" else 1)
    fixes = []
    for a in analyses:
        fixes.extend(a["fixes"])
    fixes.sort(key=lambda f: str(f.get("ts") or ""))
    st_sum = Counter()
    for a in analyses:
        for k, v in a["stats"].items():
            st_sum[k] += v
    n_papers = sum(a["n_papers"] for a in analyses)
    n_recs = sum(a["n_records"] for a in analyses)
    n_must = sum(1 for q in queue if q["level"] == "必看")
    n_strike_loaded = sum(1 for a in analyses if a["strike_loaded"])
    n_strike_hits = sum(a["strike_hits"] for a in analyses)

    L.append("## 总览")
    L.append("")
    L.append("- 账本：%d 个（%s）" % (len(analyses), "、".join(a["title"] for a in analyses)))
    L.append("- 份数：%d 份，记录 %d 条；已定 %d · 待核 %d · 有分歧 %d · 未判 %d"
             % (n_papers, n_recs, st_sum["READY"], st_sum["WAIT"],
                st_sum["CONFLICT"], st_sum["NONE"]))
    L.append("- 待复核队列：%d 条（必看 %d / 建议看 %d）；人工改分 %d 次；"
             "问题卷 %d 份；低置信 %d 份"
             % (len(queue), n_must, len(queue) - n_must, len(fixes),
                st_sum["problem"], st_sum["low"]))
    if n_strike_loaded:
        L.append("- 简单空筛查：%d 个账本已加载 strike_audit.json，命中 %d 处"
                 % (n_strike_loaded, n_strike_hits))
    else:
        L.append("- 简单空筛查：未生成 strike_audit.json"
                 "（可先跑 `scripts/audit_strike.py <ledger.json>`）")
    L.append("")

    L.append("## 一、需要重新看的（复核队列）")
    L.append("")
    if not queue:
        L.append("无。所有卷已定，没有待复核格。")
        L.append("")
    else:
        L.append("| 级别 | 题 | 密号 | 空 | 当前分 | 满分 | 原因 | 复核结论（手填） |")
        L.append("|---|---|---|---|---|---|---|---|")
        shown = queue[:top] if top else queue
        for q in shown:
            L.append("| %s | %s | %s | %s | %s | %s | %s |  |" % (
                _md(q["level"]), _md(q["work"]), _md(q["uc"]), _md(q["blank"]),
                _md(q["score"]), _md(q["max"]), _md(q["reason"])))
        L.append("")
        if top and len(queue) > top:
            L.append("> 只列了前 %d 条，共 %d 条；去掉 `--top` 看全部。" % (top, len(queue)))
            L.append("")

    L.append("## 二、逐题争议排行")
    L.append("")
    L.append("| 题目 | 份数 | 已定 | 待核/有分歧 | 待复核格 | 人工改分 | 争议最多的空 |")
    L.append("|---|---|---|---|---|---|---|")
    for a in sorted(analyses, key=lambda x: -(len(x["queue"]) + len(x["fixes"]))):
        st = a["stats"]
        topb = "、".join("空%s×%d" % (bid, n) for bid, n in a["top_blanks"]) or "—"
        L.append("| %s | %d | %d | %d | %d | %d | %s |" % (
            _md(a["title"]), a["n_papers"], st["READY"], st["WAIT"] + st["CONFLICT"],
            len(a["queue"]), len(a["fixes"]), _md(topb)))
    L.append("")

    L.append("## 三、人工修改记录")
    L.append("")
    if not fixes:
        L.append("暂无人工改分记录。")
        L.append("")
    else:
        L.append("| 时间 | 题 | 密号 | 空 | 原分 → 新分 | 原因 |")
        L.append("|---|---|---|---|---|---|")
        for f in fixes:
            L.append("| %s | %s | %s | %s | %s → %s | %s |" % (
                _md(f.get("ts")), _md(f.get("work")), _md(f.get("uc")),
                _md(f.get("blank")), _num(f.get("from")), _num(f.get("to")),
                _md(f.get("why"))))
        L.append("")

    L.append("## 四、每份卷状态")
    L.append("")
    L.append("| 题 | 密号 | 最终分 | 状态 | 复核标记 |")
    L.append("|---|---|---|---|---|")
    for a in analyses:
        for r in sorted(a["roster"], key=lambda x: x.get("sort", (2, ""))):
            L.append("| %s | %s | %s | %s | %s |" % (
                _md(a["title"]), _md(r["uc"]), _num(r["score"]),
                _md(r["status"]), _md("、".join(r["marks"]) or "—")))
    L.append("")
    L.append("> 状态口径与 `suite.verdict_of` / `report` 一致；分数只读账本。"
             "复核改分走 `online.py fix` 或 `suite.py put --pass C --note`，改完重跑本清单。")
    L.append("")
    return "\n".join(L)


def cmd_review(paths, out_path=None, top=None):
    bundles, missing = [], []
    for p in paths or []:
        b = _work_bundle(p)
        if b["exists"]:
            bundles.append(b)
        else:
            missing.append(p)
    for m in missing:
        print("WARN 没找到 ledger.jsonl：%s" % m)
    if not bundles:
        return 4, "ERR 没有可读的账本（给 --work 工作目录或 --ledger ledger.jsonl）"
    analyses = [analyze_work(b) for b in bundles]
    md = render_review(analyses, top=top)
    n_q = sum(len(a["queue"]) for a in analyses)
    n_f = sum(len(a["fixes"]) for a in analyses)
    n_p = sum(a["n_papers"] for a in analyses)
    if out_path:
        open(out_path, "w", encoding="utf-8").write(md)
        print("OK 复核清单 → %s（%d 份，待复核 %d 条，人工改分 %d 次）"
              % (out_path, n_p, n_q, n_f))
    else:
        print(md)
    return 0, ""


# ================================================================ mark

def _score_text(row, dual=False):
    if row["score"] is None:
        return None
    s = "%g/%g" % (row["score"], row["max"])
    # 问号只在双轮流程里才有意义（表示「A 轮判了、模型还没核」）。
    # 线下通道本来就单轮，加了问号等于每道题都挂一个没走完的标记。
    if row["status"] == "WAIT" and dual:
        s += "?"
    elif row["status"] == "CONFLICT":
        s += "!"
    return s


def _qno_center(g, xa, ya, yb, W, H, thr=150):
    """检测题号字符的中心（归一化）。选择题的勾要压在题号上，不是压在选项上。

    题号位置不能按固定偏移算：左栏是个位数、右栏是两位数（11~14），
    固定偏移会把两位数的勾打到左边的空隙里。这里直接在 A 格左侧那一条
    窄带里找暗像素的包围盒，找到什么就打在哪里。
    """
    x0, x1 = int((xa - 0.030) * W), int((xa - 0.004) * W)
    y0, y1 = int(ya * H), int(yb * H)
    if x1 - x0 < 5 or y1 - y0 < 5:
        return None
    sub = g[max(0, y0):y1, max(0, x0):x1]
    dark = sub < thr
    if dark.sum() < 12:
        return None
    cols = dark.sum(axis=0)
    rows = dark.sum(axis=1)
    cx = [i for i, v in enumerate(cols) if v > 0]
    cy = [i for i, v in enumerate(rows) if v > 0]
    if not cx or not cy:
        return None
    return (x0 + (cx[0] + cx[-1]) / 2.0) / W, (y0 + (cy[0] + cy[-1]) / 2.0) / H, \
           (cx[-1] - cx[0] + 1) / W


def _choice_marks(fitz, page, src_page, rec, mark_right=True):
    """在选择题区逐题打符号，返回打了几处。

    对 → 勾（压在题号上）；错 → 勾模式留白、叉模式打叉；
    多选 → 打叉并注「×2」（单选区涂两个以上直接判错，得让学生看见为什么错）；
    未作答 → 打一个小圆点（不判分，但也不能让空白看着像漏批）。
    """
    import numpy as np
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        from choice_scan import find_anchors, COL_NX, CELL_H, LETTERS
    except Exception:
        return 0

    W, H = page.rect.width, page.rect.height
    dpi = 200
    # 锚点要从**原卷**取：批注层是空页，全白，找不出印刷黑块。
    pix = src_page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    g = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    PW, PH = float(pix.width), float(pix.height)
    got, _why = find_anchors(g)
    if not got:
        return 0
    xL, xR, span, rows = got

    n = 0
    for qi, gd in enumerate(rec.get("grade") or []):
        col = qi // 5 if qi < 10 else 2
        row = qi % 5 if qi < 10 else qi - 10
        if row >= len(rows):
            continue
        xa = (xL + COL_NX[col * 4] * span)
        ya, yb = rows[row] - CELL_H * 0.15, rows[row] + CELL_H * 1.15
        c = _qno_center(g, xa, ya, yb, PW, PH)
        # 题号只有 6pt 高、行距 13pt，勾压在题号上会把数字整个盖掉。
        # 勾打在题号**左侧**的空白：题号留着看得见，勾也和这一行对得齐。
        s = max(7.5, min(11.0, CELL_H * H * 1.35))
        if c:
            qx, qy, qw = c
            cx = (qx - qw / 2.0) * W - s / 2.0 - 1.0
            cy = qy * H
        else:
            cx = (xa - 0.030) * W
            cy = (rows[row] + CELL_H * 0.5) * H
        cx += s * 0.04                  # 勾的笔迹重心偏左，补一点
        box = (cx - s / 2, cy - s / 2, cx + s / 2, cy + s / 2)
        v = gd.get("verdict")
        if v == "对":
            _check(fitz, page, box)
            n += 1
        elif v == "多选判错":
            _cross(fitz, page, box)
            _draw(fitz, page, (box[2] + 1, box[1] - 1), "2", 7, RED)
            n += 1
        elif v == "错":
            if not mark_right:
                _cross(fitz, page, box)
                n += 1
        elif v == "未作答":
            _draw(fitz, page, (cx - 1.5, cy - 2), "·", 9, GREY)
    return n


def _choice_total(fitz, page, src_page, rec, total_max=28):
    """在选择题框右侧空白写一行总分。"""
    import numpy as np
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    try:
        from choice_scan import find_anchors
    except Exception:
        return False
    W, H = page.rect.width, page.rect.height
    pix = src_page.get_pixmap(dpi=200, colorspace=fitz.csGRAY)
    g = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    got, _ = find_anchors(g)
    if not got:
        return False
    xL, xR, span, rows = got
    # 右侧那一列有印刷的"填涂示例"灰块（正对第 3 行），单行横排会压上去；
    # 拆两行右对齐，落在第 1~2 行之间的空白带里
    xr = 0.928 * W
    got = int(rec.get("score") or 0)
    _draw(fitz, page, (xr, (rows[1] - 0.002) * H), "选择题", 9, RED, align="right")
    _draw(fitz, page, (xr, (rows[1] + 0.010) * H), "%d/%d" % (got, total_max),
          10, RED, align="right")
    return True


def draw_annotations(fitz, ann, plan, res, draw_total=True):
    """把批注画到空白页上。返回画了多少个叉、多少处分数。

    只画批注，不画底——批注层必须能单独打开看，也必须能叠回去。
    """
    n_cross = n_score = 0
    for row in res["blocks"]:
        pg = row["page"] - 1
        if pg < 0 or pg >= len(ann):
            continue
        page = ann[pg]
        W, H = page.rect.width, page.rect.height

        # 未判的块不画叉：没定分就标红，等于替学生认错。
        if row["status"] == "NONE":
            continue

        bb = row["bbox"]
        box = (bb[0] * W, bb[1] * H, bb[2] * W, bb[3] * H) if bb else None

        # ---- 选择题：打单选、多选两个总分 ----
        if row["subs"]:
            if box:
                # 分数写在框内下沿，从左往右排，避免压住题干
                base_y = box[3] - max(6, (box[3] - box[1]) * 0.06)
                x = box[0] + 6
                for s in row["subs"]:
                    sid = str(s.get("id"))
                    v = row["tags"].get(sid)
                    sm = float(s.get("max") or 0)
                    if v is None:
                        txt = "%s 未判" % (s.get("label") or sid)
                        col = GREY
                    else:
                        txt = "%s %g/%g" % (s.get("label") or sid, float(v), sm)
                        col = DEEP if float(v) < sm - 1e-9 else GREY
                    size = max(SCORE_SIZE_MIN, min(13, (box[3] - box[1]) * 0.09))
                    w = _draw(fitz, page, (x, base_y), txt, size, col)
                    x += w + 18
                    n_score += 1
            continue

        # ---- 填空/解答：错处打叉（默认）或对处打勾（mark_mode=right）----
        if row["blanks"]:
            right = str(plan.get("mark_mode") or "wrong") == "right"
            # 有逐空坐标就精确打在该空上
            for bl in row["blanks"]:
                bid = str(bl.get("id"))
                if bid not in row["tags"]:
                    continue
                bm = _blank_max(row, bid)
                v = float(row["tags"][bid])
                if not right and v >= bm - 1e-9:
                    continue
                if right and v <= 1e-9:
                    continue
                # 一空占多行（如「两个离子方程式」合成一个 2 分空）。
                boxes = bl.get("bboxes") or ([bl["bbox"]] if bl.get("bbox") else [])
                if not boxes:
                    continue

                # 账本里有逐行得分（sub_tags）就按行标：符号只落在该落的那一行。
                # 只按总分标会标错位置——两行里第一行对、第二行错，合并分是 1，
                # 「标第一行」就把叉打在了对的式子上，看着像判错了。
                sub = (row.get("sub_tags") or {}).get(bid) or {}
                if sub and len(boxes) > 1:
                    per = bm / float(len(boxes))
                    for i, bb2 in enumerate(boxes):
                        vv = sub.get(str(i + 1))
                        if vv is None:
                            continue
                        r2 = _blank_mark_rect(bb2, W, H, bl.get("kind"), right)
                        if right:
                            r2 = _follow_ink(r2, bl, W)
                            # 勾模式：对的那行打勾，半对的那行打 ⍻，全错不标
                            if float(vv) >= per - 1e-9:
                                _check(fitz, page, r2)
                                n_cross += 1
                            elif float(vv) > 1e-9:
                                _half(fitz, page, r2)
                                n_cross += 1
                            continue
                        if float(vv) >= per - 1e-9:
                            continue
                        _mk = _half if float(vv) > 1e-9 else _cross
                        _mk(fitz, page, r2)
                        n_cross += 1
                    continue

                if right:
                    # 勾模式：全对一个勾；半对一个 ⍻；全错留白。
                    # 一空多行时只标第一行——打满分说明整空都对，没必要两行各盖一个。
                    bb2 = boxes[0]
                    r2 = _blank_mark_rect(bb2, W, H, bl.get("kind"), right)
                    r2 = _follow_ink(r2, bl, W)
                    if v >= bm - 1e-9:
                        _check(fitz, page, r2)
                        n_cross += 1
                    elif v > 1e-9:
                        _half(fitz, page, r2)
                        n_cross += 1
                    continue

                if v > 1e-9:
                    boxes = boxes[:1]
                for bb2 in boxes:
                    _mk = _half if v > 1e-9 else _cross
                    _mk(fitz, page, _blank_mark_rect(bb2, W, H,
                                                     bl.get("kind"), False))
                    n_cross += 1
        elif box and row["score"] is not None \
                and (row["score"] < row["max"] - 1e-9
                     or str(plan.get("mark_mode") or "wrong") == "right"):
            # 答题卡只知道整块、不知道每空在哪（layout 只有 region）。
            # 整块失分就打一个叉——老师批改也是「这题错了，答题区打个叉」。
            # 但叉不能撑满整块：一道题占半页时，撑满的叉会把学生写的字全盖掉。
            # 勾模式下反过来：整块满分才标勾，半对 ⍻，全错留白。
            size = min(max(min(box[2] - box[0], box[3] - box[1]) * 0.34, 18), 54)
            cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
            r2 = (cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2)
            if str(plan.get("mark_mode") or "wrong") == "right":
                if row["score"] >= row["max"] - 1e-9:
                    _check(fitz, page, r2)
                    n_cross += 1
                elif row["score"] > 1e-9:
                    _half(fitz, page, r2)
                    n_cross += 1
            else:
                _mk = _half if row["score"] > 1e-9 else _cross
                _mk(fitz, page, r2)
                n_cross += 1

        # ---- 本题总分 ----
        txt = _score_text(row, bool(plan.get("dual")))
        if txt:
            at = row.get("score_at")
            if at:
                x, y = at[0] * W, at[1] * H
                _draw(fitz, page, (x, y), txt, 12, DEEP, align="right")
            elif box:
                size = _fit_size(box, txt)
                _draw(fitz, page, (box[2] - 6, box[1] + size + 2),
                      txt, size, DEEP, align="right")
            n_score += 1

    # ---- 卷首右上角总分 ----
    ta = plan.get("total_at") or DEFAULT_TOTAL_AT
    if draw_total and len(ann) > 0:
        page = ann[0]
        W, H = page.rect.width, page.rect.height
        r = (ta[0] * W, ta[1] * H, ta[2] * W, ta[3] * H)
        # 一卷分几面批时，总分要跨面累加：A 面写总分，B 面只写本面小计。
        # plan 里用 total_extra 带进另一面的得分，否则 A 面会显示成「9/30」，
        # 家长看到会以为整卷只有 30 分。
        ex = plan.get("total_extra") or {}
        got = res["got"] + float(ex.get("got") or 0)
        mx = res["max"] + float(ex.get("max") or 0)
        # 满分是常识（整卷 100）时只写得分，别把 63/100 这种冗余再写一遍；
        # 满分不规整（如分面批的 59）才写成分数，否则家长会误读。
        if str(plan.get("total_style") or "") == "score":
            txt = "%g" % got
        else:
            txt = "%g/%g" % (got, mx)
        size = max(16, min(34, (r[3] - r[1]) * 0.72))
        # 只写得分时不必再套框：框是给"x/y"这种要圈起来的比值用的，
        # 一个孤零零的分数周围画个红框，看着像还要人填什么
        if plan.get("total_box", True):
            _box(fitz, page, r, color=DEEP, width=1.4)
        _draw(fitz, page, ((r[0] + r[2]) / 2.0, r[3] - (r[3] - r[1]) * 0.22),
              txt, size, DEEP, align="center")
        n_score += 1
    return n_cross, n_score


def cmd_mark(paper_paths, plan_path=None, ledger_paths=None, out_dir=None,
             prefix=None, layout_path=None, sheet_path=None, dpi=None,
             no_total=False, mark_right=False, choice_json=None):
    fitz = _need_fitz()
    if isinstance(paper_paths, str):
        paper_paths = [paper_paths]
    if not paper_paths:
        return 4, "ERR 没给答题卡（--paper 扫描件或 PDF）"

    plan = resolve_plan(plan_path, layout_path, sheet_path)
    # 勾模式：符号反过来用——对的打勾、半对打 ⍻、全错留白。
    # 交给 plan 里的 mark_mode 统一表达，画的时候只看这一个开关。
    if mark_right:
        plan["mark_mode"] = "right"
    src, info = _open_paper(fitz, paper_paths, dpi)
    errs, warns = check_plan(plan, len(src))
    if errs:
        src.close()
        return 4, "ERR plan 有问题：\n  " + "\n  ".join(errs)
    res = collect(plan, ledger_paths or [])
    # 叉对齐到学生实际字迹（只动横向中心）。设 ZHUMO_NO_SNAP=1 可关掉对比。
    if os.environ.get("ZHUMO_NO_SNAP") != "1":
        _snap_plan_to_ink(fitz, src, plan)

    out_dir = out_dir or os.path.dirname(os.path.abspath(paper_paths[0]))
    os.makedirs(out_dir, exist_ok=True)
    base = _base_name(paper_paths, prefix)
    ann_path = os.path.join(out_dir, base + "批注.pdf")
    mix_path = os.path.join(out_dir, base + "批注合成.pdf")

    # 批注层：按答题卡逐页建同尺寸空页。空页没有内容 = 透明，
    # 打印时套在答题卡上只有叉和分数，不会盖住学生的字。
    ann = fitz.open()
    for sp in src:
        ann.new_page(width=sp.rect.width, height=sp.rect.height)
    n_cross, n_score = draw_annotations(fitz, ann, plan, res,
                                        draw_total=not no_total)

    # ---- 选择题涂卡区：逐题打符号 + 右侧写总分 ----
    n_choice = 0
    if choice_json and os.path.exists(choice_json):
        try:
            cd = json.load(open(choice_json, encoding="utf-8"))
        except Exception as e:
            print("WARN 选择题结果读不了：%s" % e)
            cd = None
        if cd:
            by_page = {r.get("page"): r for r in cd.get("students", [])}
            for i in range(len(ann)):
                rec = by_page.get(i + 1)
                if not rec:
                    continue                      # 没有这份的选择题数据就不碰
                n_choice += _choice_marks(fitz, ann[i], src[i], rec,
                                          mark_right=mark_right)
                _choice_total(fitz, ann[i], src[i], rec,
                              total_max=int(cd.get("total_max") or 28))
            print("OK 选择题标了 %d 处" % n_choice)

    ann.save(ann_path, garbage=3, deflate=True)
    ann.close()

    # 合成：把批注层叠到答题卡上。overlay=True 是叠在上面，不是替换。
    doc = src
    a = fitz.open(ann_path)
    for i in range(len(doc)):
        if i < len(a):
            doc[i].show_pdf_page(doc[i].rect, a, i, overlay=True)
    doc.save(mix_path, garbage=3, deflate=True)
    pages = len(doc)
    size = doc[0].rect if pages else None
    doc.close()
    a.close()

    for w in warns:
        print("WARN %s" % w)
    if n_cross == 0 and n_score <= 1:
        print("WARN 一个叉都没打，确认账本里真的有分（--ledger 指对了吗）")

    src_desc = "、".join(os.path.basename(p) for p in paper_paths[:3])
    if len(paper_paths) > 3:
        src_desc += " 等 %d 个文件" % len(paper_paths)
    dimg = [d for _, _, _, d in info if d]
    print("输入 %s → %d 页%s" % (
        src_desc, pages,
        "，图片按 %g dpi 换算（页面 %.1f×%.1f pt）" % (dimg[0], size.width, size.height)
        if dimg and size else ""))
    print("OK 批注层 → %s" % ann_path)
    print("   　（只含批注，无底图；打印时按 100% 实际大小套印）")
    print("OK 合成件 → %s" % mix_path)
    print("   总分 %g/%g　得分率 %.1f%%"
          % (res["got"], res["max"], res["rate"] * 100))
    return 0, ""


# ================================================================ preview

def _parse_pages(spec, npages):
    """'1-10' / '3' / '1,3,5' → 0 基页码列表。不给就全给。"""
    if not spec:
        return list(range(npages))
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part))
    return [i - 1 for i in out if 1 <= i <= npages]


def cmd_preview(paper_paths, plan_path=None, layout_path=None, out_path=None,
                pages=None, dpi=None, png=False, sheet_path=None):
    """把每个空的框画到原卷上，出一份「框位确认件」。

    这一步存在的理由：`check` 能验越界、能验画图框过矮，**验不了「框切在字上」**。
    切掉的结构顶点、切在上一问的作答线上，脚本一个信号都没有——判分器照样
    按残缺内容给分。唯一能发现的办法就是渲染出来看一眼。
    所以它必须是开批前的闸门，不是出件后的补救。
    """
    fitz = _need_fitz()
    if isinstance(paper_paths, str):
        paper_paths = [paper_paths]
    if not paper_paths:
        return 4, "ERR 没给答题卡"
    plan = resolve_plan(plan_path, layout_path, sheet_path)
    errs, warns = check_plan(plan)
    src, _ = _open_paper(fitz, paper_paths, dpi)
    npages = len(src)
    blocks = plan.get("blocks") or []
    # 一份卷重复多页（一叠答题卡）时，每页都画同一套框；
    # 一份卷分多页时，只画属于该页的框。
    repeated = max(int(b.get("page", 1)) for b in blocks) == 1

    out = fitz.open()
    picked = _parse_pages(pages, npages)
    nbox = 0
    for i in picked:
        sp = src[i]
        page = out.new_page(width=sp.rect.width, height=sp.rect.height)
        page.show_pdf_page(page.rect, src, i)
        W, H = page.rect.width, page.rect.height
        for b in blocks:
            if repeated and int(b.get("page", 1)) != 1:
                continue
            if not repeated and int(b.get("page", 1)) != i + 1:
                continue
            bb = b.get("bbox")
            if bb:
                page.draw_rect(fitz.Rect(bb[0] * W, bb[1] * H, bb[2] * W, bb[3] * H),
                               color=(0.16, 0.36, 0.72), width=1.6)
                _draw(fitz, page, (bb[0] * W + 3, bb[1] * H + 10),
                      str(b.get("id")), 11, (0.16, 0.36, 0.72))
            for bl in b.get("blanks") or []:
                for bb2 in (bl.get("bboxes") or ([bl["bbox"]] if bl.get("bbox") else [])):
                    if not bb2:
                        continue
                    page.draw_rect(fitz.Rect(bb2[0] * W, bb2[1] * H,
                                             bb2[2] * W, bb2[3] * H),
                                   color=(0.86, 0.13, 0.13), width=1.2)
                    _draw(fitz, page, (bb2[0] * W + 2, bb2[1] * H + 9),
                          "%s%s" % (b.get("id"), bl.get("id")), 8,
                          (0.86, 0.13, 0.13))
                    nbox += 1

    out_path = out_path or "框位.pdf"
    if png:                                    # 只出第一张，方便贴到聊天里
        p = out[0].get_pixmap(dpi=170)
        p.save(out_path if out_path.lower().endswith(".png") else out_path + ".png")
    else:
        out.save(out_path, garbage=3, deflate=True)
    n = len(out)
    out.close(); src.close()
    for w in warns:
        print("WARN %s" % w)
    print("OK 框位确认件 → %s（%d 页，%d 个空框）" % (out_path, n, nbox))
    print("   看完再开批：框切在字上，判分器不会报错，只会照残缺内容给分")
    return 0, ""


# ================================================================ plan 模板

def cmd_plan(rubric_paths, paper, out_path):
    """从 rubric 生成卷面布局骨架。

    只填「有什么题、每题几个空、各多少分」，bbox 一律留空。
    题框位置机器猜不准——版式是排版约定，不是图像特征。
    让人拖一次比让机器猜十次可靠。
    """
    blocks = []
    for rp in rubric_paths:
        if not os.path.exists(rp):
            return 4, "ERR rubric 不存在：%s" % rp
        r = json.load(open(rp, encoding="utf-8"))
        blanks = []
        for b in r.get("blanks", []):
            blanks.append({"id": str(b.get("id")),
                           "label": b.get("label"),
                           "max": b.get("max"),
                           "bbox": None})
        blocks.append({
            "id": r.get("topicNum") or r.get("id"),
            "label": r.get("title") or r.get("id"),
            "kind": "choice" if r.get("driver") == "choice" else "fill",
            "subject": r.get("subject"),
            "rubric": os.path.relpath(os.path.abspath(rp), ROOT).replace("\\", "/"),
            "max": r.get("total"),
            "page": 1,
            "bbox": None,
            "score_at": None,
            "blanks": blanks,
        })
    plan = {
        "schema": "zhumo/plan/1",
        "paper": os.path.basename(paper) if paper else None,
        "title": None,
        "student": None,
        "total": sum(float(b["max"] or 0) for b in blocks) or None,
        "total_at": DEFAULT_TOTAL_AT,
        "blocks": blocks,
    }
    open(out_path, "w", encoding="utf-8").write(
        json.dumps(plan, ensure_ascii=False, indent=2))
    print("OK 布局骨架 → %s（%d 块）" % (out_path, len(blocks)))
    print("   下一步：给每块填 page 和 bbox（0~1 归一化），再跑 check")
    return 0, ""


# ================================================================ 自测

def _make_paper(path, pages=2):
    """造一份模拟试卷 PDF：卷头 + 题号 + 答题横线。

    不用真实试卷是因为自测要能离线跑、能重复跑。
    合成卷只能验证「流程通不通」，验证不了「版式准不准」——
    后者必须拿真卷试，这一点写在文档里，不靠自测兜。
    """
    fitz = _need_fitz()
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=595, height=842)     # A4，pt
        p.insert_text((60, 55), "XX中学 高二生物 期中试卷", fontname=FONT_CN, fontsize=14)
        p.insert_text((60, 75), "第 %d 页 / 共 %d 页" % (i + 1, pages),
                      fontname=FONT_CN, fontsize=9, color=(0.4, 0.4, 0.4))
        if i == 0:
            p.draw_rect((48, 95, 547, 380), color=(0.6, 0.6, 0.6), width=0.8)
            p.insert_text((60, 115), "一、选择题（40分）", fontname=FONT_CN, fontsize=11)
            for k in range(6):
                p.insert_text((60, 145 + k * 38), "%d." % (11 + k),
                              fontname=FONT_NUM, fontsize=9)
                p.insert_text((82, 145 + k * 38), "题干内容……（　）",
                              fontname=FONT_CN, fontsize=9)
        else:
            for k in range(3):
                y = 110 + k * 230
                p.draw_rect((48, y, 547, y + 200), color=(0.6, 0.6, 0.6), width=0.8)
                p.insert_text((60, y + 22), "%d." % (17 + k),
                              fontname=FONT_NUM, fontsize=11)
                p.insert_text((84, y + 22), "简答题（12分）",
                              fontname=FONT_CN, fontsize=11)
                for j in range(4):
                    p.draw_line((70, y + 55 + j * 32), (520, y + 55 + j * 32),
                                color=(0.8, 0.8, 0.8), width=0.5)
    doc.save(path)
    doc.close()


def _demo_plan(paper, ledger):
    """两页模拟卷的布局：选择题一块（含单选/多选），第 17、18 题各一块。"""
    return {
        "schema": "zhumo/plan/1",
        "paper": os.path.basename(paper),
        "title": "高二生物 期中试卷",
        "student": "S001",
        "total": 58,
        "total_at": [0.62, 0.02, 0.96, 0.075],
        "blocks": [
            {
                "id": "choice", "label": "选择题", "kind": "choice", "max": 40,
                "page": 1, "bbox": [0.081, 0.113, 0.919, 0.451],
                "ledger": ledger,
                "subs": [{"id": "single", "label": "单选题", "max": 32, "count": 16},
                         {"id": "multi", "label": "多选题", "max": 8, "count": 4}],
            },
            {
                "id": "17", "label": "第17题", "kind": "fill", "max": 12,
                "page": 2, "bbox": [0.081, 0.131, 0.919, 0.368],
                "ledger": ledger,
                "rubric": "assets/rubric_bio_r20.json",
                "blanks": [
                    {"id": "1", "max": 2, "bbox": [0.12, 0.20, 0.45, 0.24]},
                    {"id": "2", "max": 2, "bbox": [0.12, 0.26, 0.45, 0.30]},
                    {"id": "3", "max": 2, "bbox": [0.12, 0.32, 0.45, 0.36]},
                    {"id": "4", "max": 2, "bbox": [0.50, 0.20, 0.88, 0.24]},
                    {"id": "5", "max": 2, "bbox": [0.50, 0.26, 0.88, 0.30]},
                    {"id": "6", "max": 2, "bbox": [0.50, 0.32, 0.88, 0.36]},
                ],
            },
            {
                # 第 18 题故意不配 rubric：演示「只给分、不给学科批注」的降级形态。
                "id": "18", "label": "第18题", "kind": "fill", "max": 6,
                "page": 2, "bbox": [0.081, 0.404, 0.919, 0.641],
                "ledger": ledger,
                "blanks": [
                    {"id": "1", "max": 3, "bbox": [0.12, 0.47, 0.88, 0.51]},
                    {"id": "2", "max": 3, "bbox": [0.12, 0.53, 0.88, 0.57]},
                ],
            },
        ],
    }


def _demo_ledger(path):
    """三个账本，刻意造出两种状态：

    选择题 A+B 双轮一致 → READY（可以交分）
    第 17、18 题只有 A 轮 → WAIT（规则判完，模型未核，仍要能出成绩单）
    线下通道本来就只跑一轮，WAIT 是常态而不是异常。
    """
    recs = [
        [
            {"ts": "2026-12-09T10:00:00", "uc": "S001", "pass": "A", "score": 38,
             "tags": {"single": 30, "multi": 8}, "conf": "high", "subject": "biology"},
            {"ts": "2026-12-09T10:00:05", "uc": "S001", "pass": "B", "score": 38,
             "tags": {"single": 30, "multi": 8}, "conf": "high", "subject": "biology"},
        ],
        [
            {"ts": "2026-12-09T10:00:01", "uc": "S001", "pass": "A", "score": 9,
             "tags": {"1": 2, "2": 2, "3": 0, "4": 1, "5": 2, "6": 2},
             "answers": {"1": "S型", "2": "种间竞争", "3": "次生", "4": "因为它",
                         "5": "1200", "6": "B"},
             "conf": "high", "subject": "biology"},
        ],
        [
            {"ts": "2026-12-09T10:00:02", "uc": "S001", "pass": "A", "score": 4,
             "tags": {"1": 3, "2": 1},
             "answers": {"1": "初生演替从裸岩开始", "2": "略"},
             "conf": "high", "subject": "biology"},
        ],
    ]
    out = []
    for i, group in enumerate(recs):
        p = "%s_%d.jsonl" % (path, i)
        with open(p, "w", encoding="utf-8") as f:
            for r in group:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        out.append(p)
    return out


def selftest():
    ok = total = 0

    def chk(name, cond, extra=""):
        nonlocal ok, total
        total += 1
        ok += bool(cond)
        print("%s %-34s %s" % ("PASS" if cond else "FAIL", name, extra))

    import tempfile
    fitz = _need_fitz()
    tmp = tempfile.mkdtemp(prefix="zhumo-out-")
    paper = os.path.join(tmp, "试卷.pdf")
    _make_paper(paper)
    chk("造模拟试卷", os.path.exists(paper))

    d = fitz.open(paper)
    npages = len(d)
    d.close()
    chk("试卷页数", npages == 2, str(npages))

    plan = _demo_plan(paper, None)
    lp = _demo_ledger(os.path.join(tmp, "led"))
    plan["blocks"][0]["ledger"] = lp[0]
    plan["blocks"][1]["ledger"] = lp[1]
    plan["blocks"][2]["ledger"] = lp[2]
    plan_path = os.path.join(tmp, "plan.json")
    json.dump(plan, open(plan_path, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    # ---- plan 体检 ----
    errs, warns = check_plan(plan, npages)
    chk("plan 体检通过", not errs, str(errs[:1]))
    bad = json.loads(json.dumps(plan))
    bad["blocks"][0]["bbox"] = [0.9, 0.1, 0.2, 0.5]
    chk("bbox 反向被拦", check_plan(bad)[0] != [])
    bad = json.loads(json.dumps(plan))
    bad["blocks"][0]["page"] = 9
    chk("页码越界被拦", check_plan(bad, npages)[0] != [])

    # ---- 画图类空：框只有一行高 → 拦下 ----
    # 这是「结构式判错 3 份」的回归用例。按答题横线定的框只有 2.6% 页高，
    # 而学生画的六边形占 15%，切出来只覆盖墨迹的 19%。
    def _draw_plan(h):
        return {"blocks": [{"id": "x", "max": 5, "blanks": [
            {"id": "1", "max": 5, "kind": "draw",
             "bbox": [0.10, 0.20, 0.90, 0.20 + h]}]}]}
    e_bad, _ = check_plan(_draw_plan(0.026))
    chk("画图类框只有一行高被拦", bool(e_bad), str(e_bad[:1]))
    chk("拦下时说清怎么改", any("整块可用区" in x for x in e_bad), str(e_bad[:1]))
    e_ok, _ = check_plan(_draw_plan(0.15))
    chk("画图类整块区通过", not e_ok, str(e_ok[:1]))
    # 填空类（没标 kind）同样的高度不该被拦——否则每份卷都报一遍
    plain = {"blocks": [{"id": "x", "max": 2, "blanks": [
        {"id": "1", "max": 2, "bbox": [0.10, 0.20, 0.90, 0.226]}]}]}
    chk("填空类一行高不拦", check_plan(plain)[0] == [])
    bad = json.loads(json.dumps(plan))
    bad["blocks"][0]["bbox"] = [0.1, 0.1, 1.4, 0.5]
    chk("bbox 越界被拦", check_plan(bad)[0] != [])

    # ---- 取分 ----
    res = collect(plan, [])
    chk("总分 38+9+4", abs(res["got"] - 51) < 1e-6, "%g" % res["got"])
    chk("满分 40+12+6", abs(res["max"] - 58) < 1e-6, "%g" % res["max"])
    chk("状态 A/B 双轮 → READY", res["blocks"][0]["status"] == "READY",
        res["blocks"][0]["status"])
    chk("状态 单 A 轮 → WAIT", res["blocks"][1]["status"] == "WAIT",
        res["blocks"][1]["status"])
    chk("WAIT 仍给分", res["blocks"][1]["score"] == 9,
        "%s" % res["blocks"][1]["score"])
    chk("单选分读到", res["blocks"][0]["tags"].get("single") == 30)
    chk("逐空分读到", res["blocks"][1]["tags"].get("3") == 0)

    # ---- report ----
    md = render_report(plan, res)
    chk("报告含总分", "51 / 58" in md, "")
    chk("报告含得分率", "87.9%" in md, "")
    chk("报告含分段表", "| 选择题 |" in md or "| **选择题** |" in md)
    chk("报告含失分批注", "演替" in md or "第3空" in md)
    chk("报告含复习建议", "## 复习建议" in md)
    chk("报告含学生答案", "次生" in md)

    # ---- mark ----
    rc, msg = cmd_mark(paper, plan_path, [])
    chk("mark 退出 0", rc == 0, msg[:40])
    ann_p = os.path.join(tmp, "试卷批注.pdf")
    mix_p = os.path.join(tmp, "试卷批注合成.pdf")
    chk("批注层已生成", os.path.exists(ann_p))
    chk("合成件已生成", os.path.exists(mix_p))

    a = fitz.open(ann_p)
    chk("批注层页数一致", len(a) == npages, "%d" % len(a))
    txt = "".join(a[i].get_text() for i in range(len(a)))
    chk("批注含总分", "51/58" in txt, txt[:40].replace("\n", " "))
    chk("批注含单选分", "单选题" in txt and "30/32" in txt)
    chk("批注含多选分", "多选题" in txt and "8/8" in txt)
    chk("批注含第17题分", "9/12" in txt)
    drw = sum(len(a[i].get_drawings()) for i in range(len(a)))
    chk("批注层有红叉线条", drw >= 4, "%d 条" % drw)
    # 批注层不能有底：只该有线条和文字，不该有整页白底图
    chk("批注层不含图像", sum(len(a[i].get_images()) for i in range(len(a))) == 0)
    a.close()

    m = fitz.open(mix_p)
    chk("合成件页数一致", len(m) == npages, "%d" % len(m))
    chk("合成件保留原卷文字", "高二生物" in m[0].get_text())
    mtxt = "".join(m[i].get_text() for i in range(len(m)))
    chk("合成件含批注文字", "51/58" in mtxt)
    m.close()

    # ---- 未判块不打叉 ----
    plan2 = json.loads(json.dumps(plan))
    plan2["blocks"] = [plan2["blocks"][1]]
    plan2["blocks"][0]["ledger"] = os.path.join(tmp, "nope.jsonl")
    p2 = os.path.join(tmp, "plan2.json")
    json.dump(plan2, open(p2, "w", encoding="utf-8"), ensure_ascii=False)
    res2 = collect(plan2, [])
    chk("无账本 → NONE", res2["blocks"][0]["status"] == "NONE")
    a2 = fitz.open()
    src = fitz.open(paper)
    for sp in src:
        a2.new_page(width=sp.rect.width, height=sp.rect.height)
    c2, _ = draw_annotations(fitz, a2, plan2, res2)
    chk("未判块不打叉", c2 == 0, "%d 个叉" % c2)
    a2.close()
    src.close()

    # ---- 一空多行（bboxes）：全错每行打叉，部分对只标第一行 ----
    def _cross_count(tags, bboxes):
        p3 = {"title": "t", "total": 4, "blocks": [{
            "id": "1", "label": "第1题", "max": 4, "page": 1,
            "bbox": [0.1, 0.1, 0.9, 0.5],
            "blanks": [{"id": "1", "max": 4, "bbox": bboxes[0],
                        "bboxes": bboxes}],
            "ledger": os.path.join(tmp, "multi.jsonl")}]}
        with open(p3["blocks"][0]["ledger"], "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"uc": "1", "pass": "A", "score": sum(tags.values()),
                                 "tags": tags}, ensure_ascii=False) + "\n")
        r3 = collect(p3, [])
        d3 = fitz.open()
        d3.new_page(width=400, height=600)
        c3, _ = draw_annotations(fitz, d3, p3, r3)
        d3.close()
        return c3

    two = [[0.1, 0.15, 0.9, 0.22], [0.1, 0.25, 0.9, 0.32]]
    chk("一空两行全错 → 2 个叉", _cross_count({"1": 0}, two) == 2,
        "%d" % _cross_count({"1": 0}, two))
    chk("一空两行部分对 → 1 个叉", _cross_count({"1": 2}, two) == 1,
        "%d" % _cross_count({"1": 2}, two))
    chk("一空两行全对 → 0 个叉", _cross_count({"1": 4}, two) == 0,
        "%d" % _cross_count({"1": 4}, two))
    bad2 = json.loads(json.dumps(plan))
    bad2["blocks"][1]["blanks"][0]["bboxes"] = [[0.1, 0.1, 0.5, 0.2],
                                                [0.9, 0.1, 0.2, 0.2]]
    chk("bboxes 反向被拦", check_plan(bad2)[0] != [])

    # ---- 勾模式（mark_mode=right）：对的打勾、半对 ⍻、全错留白 ----
    # 只数「画了几个符号」不够——勾和 ⍻ 都算一个。按笔画数分：
    # 勾 2 笔（每笔白边+红线=2 次绘制）→ 4 个 drawing；⍻ 3 笔 → 6 个。
    def _mark_probe(tags, mode):
        p5 = {"title": "t", "total": 4, "mark_mode": mode, "blocks": [{
            "id": "1", "label": "第1题", "max": 4, "page": 1, "blanks": [
                {"id": "1", "max": 4, "bbox": two[0], "bboxes": two}],
            "ledger": os.path.join(tmp, "probe.jsonl")}]}
        with open(p5["blocks"][0]["ledger"], "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"uc": "1", "pass": "A", "score": tags["1"],
                                 "tags": tags}, ensure_ascii=False) + "\n")
        r5 = collect(p5, [])
        d5 = fitz.open()
        d5.new_page(width=400, height=600)
        c5, _ = draw_annotations(fitz, d5, p5, r5, draw_total=False)
        nd = len(d5[0].get_drawings())
        d5.close()
        return c5, nd

    chk("勾模式 全对 → 1 个符号 4 笔绘制", _mark_probe({"1": 4}, "right") == (1, 4),
        "%s" % (_mark_probe({"1": 4}, "right"),))
    chk("勾模式 半对 → 1 个 ⍻ 6 笔绘制", _mark_probe({"1": 2}, "right") == (1, 6),
        "%s" % (_mark_probe({"1": 2}, "right"),))
    chk("勾模式 全错 → 留白不标", _mark_probe({"1": 0}, "right") == (0, 0),
        "%s" % (_mark_probe({"1": 0}, "right"),))
    chk("默认模式不变：全对仍不标", _mark_probe({"1": 4}, None) == (0, 0))

    # ---- 画图类的空：符号锚在框左上角，不落框中心 ----
    p6 = {"title": "t", "total": 3, "mark_mode": "right", "blocks": [{
        "id": "17", "label": "第17题", "max": 3, "page": 1, "blanks": [
            {"id": "7", "max": 3, "kind": "draw",
             "bbox": [0.10, 0.10, 0.90, 0.50]}],
        "ledger": os.path.join(tmp, "draw.jsonl")}]}
    with open(p6["blocks"][0]["ledger"], "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"uc": "17", "pass": "A", "score": 3,
                             "tags": {"7": 3}}, ensure_ascii=False) + "\n")
    r6 = collect(p6, [])
    d6 = fitz.open()
    d6.new_page(width=400, height=600)
    draw_annotations(fitz, d6, p6, r6, draw_total=False)
    ds = d6[0].get_drawings()
    chk("画图空有符号", len(ds) >= 1, "%d" % len(ds))
    if ds:
        pts = [p for d in ds for p in (d["rect"].tl, d["rect"].br)]
        cy = sum(p.y for p in pts) / len(pts)
        chk("画图空符号锚在左上（不落框中心）", cy < 600 * 0.25,
            "y≈%.0f（框中心 180）" % cy)
    d6.close()

    # ---- 扫描件输入：JPG / 多文件 / 无 DPI ----
    from PIL import Image
    d0 = fitz.open(paper)
    scans = []
    for i in range(len(d0)):
        pth = os.path.join(tmp, "scan_%03d.jpg" % (i + 1))
        d0[i].get_pixmap(dpi=300).pil_save(pth, dpi=(300, 300))
        scans.append(pth)
    d0.close()
    chk("造两张 300dpi 扫描图",
        len(scans) == 2 and all(os.path.exists(p) for p in scans))

    rc, msg = cmd_mark(scans, plan_path, [])
    chk("多图输入退出 0", rc == 0, msg[:40])
    jp = os.path.join(tmp, "scan批注.pdf")
    chk("多图按首名去尾号命名", os.path.exists(jp),
        os.path.basename(jp))
    jd = fitz.open(jp)
    chk("多图批注层页数", len(jd) == 2, "%d" % len(jd))
    chk("300dpi 图 → A4 尺寸",
        abs(jd[0].rect.width - 595) < 6 and abs(jd[0].rect.height - 842) < 8,
        "%.0f×%.0f pt" % (jd[0].rect.width, jd[0].rect.height))
    jtxt = "".join(jd[i].get_text() for i in range(len(jd)))
    chk("多图批注含总分", "51/58" in jtxt, jtxt[:26].replace("\n", " "))
    jd.close()

    # 无 DPI 元数据的图：不能让 PyMuPDF 按 72dpi 算成 A2
    raw = os.path.join(tmp, "nodpi.jpg")
    Image.open(scans[0]).save(raw)          # PIL 不带 dpi 保存
    chk("确认无 dpi 元数据", not Image.open(raw).info.get("dpi"))
    plan1 = {"student": "S001", "total": 40,
             "blocks": [{"id": "choice", "max": 40, "page": 1,
                         "bbox": [0.081, 0.113, 0.919, 0.451],
                         "subs": [{"id": "single", "label": "单选题", "max": 32},
                                  {"id": "multi", "label": "多选题", "max": 8}]}]}
    p1 = os.path.join(tmp, "plan1.json")
    json.dump(plan1, open(p1, "w", encoding="utf-8"), ensure_ascii=False)
    rc, msg = cmd_mark([raw], p1, [lp[0]], out_dir=os.path.join(tmp, "nodpi"))
    chk("无 dpi 图退出 0", rc == 0, msg[:40])
    nd = fitz.open(os.path.join(tmp, "nodpi", "nodpi批注.pdf"))
    chk("无 dpi 图仍按 A4",
        abs(nd[0].rect.width - 595) < 6, "%.0f pt" % nd[0].rect.width)
    nd.close()

    # ---- 框位确认件：页码解析 + 出件 ----
    chk("页码 1-3 → 0,1,2", _parse_pages("1-3", 10) == [0, 1, 2])
    chk("页码越界被剔除", _parse_pages("9-12", 10) == [8, 9])
    pv = os.path.join(tmp, "pv.pdf")
    pl2 = os.path.join(tmp, "plan_pv.json")
    json.dump(plan, open(pl2, "w", encoding="utf-8"), ensure_ascii=False)
    rc, msg = cmd_preview([paper], pl2, None, pv, pages="1")
    chk("框位件出件成功", rc == 0 and os.path.exists(pv), msg[:40])
    d = fitz.open(pv)
    chk("框位件画了框", len(d[0].get_drawings()) >= 2, "%d" % len(d[0].get_drawings()))
    d.close()

    # ---- 从 paper 的 layout 派生 plan，不让人标第二遍 ----
    lay = {"id": "答题卡A", "student": "S001",
           "regions": [
               {"id": "choice", "page": 1,
                "bbox": [0.081, 0.113, 0.919, 0.451]},
               {"id": "17", "page": 2,
                "bbox": [0.081, 0.131, 0.919, 0.368]}]}
    sheet = {"total": 52, "items": [
        {"region": "choice", "subject": "biology", "max": 40},
        {"region": "17", "subject": "biology", "max": 12}]}
    layp = os.path.join(tmp, "layout.json")
    shp = os.path.join(tmp, "sheet.json")
    json.dump(lay, open(layp, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(sheet, open(shp, "w", encoding="utf-8"), ensure_ascii=False)

    p4 = resolve_plan(None, layp, shp)
    chk("layout 派生块数", len(p4["blocks"]) == 2)
    chk("layout 派生满分", p4["blocks"][1]["max"] == 12)
    chk("layout 派生 subject", p4["blocks"][0]["subject"] == "biology")
    chk("layout 派生 total", p4["total"] == 52)
    chk("layout 派生 uc=region", p4["blocks"][1]["uc"] == "17")

    # 答题卡的账本 uc 就是题号，和 plan 的 student 不是一回事
    l4a = os.path.join(tmp, "l4a.jsonl")
    l4b = os.path.join(tmp, "l4b.jsonl")
    with open(l4a, "w", encoding="utf-8") as f:
        f.write(json.dumps({"ts": "1", "uc": "choice", "pass": "A", "score": 38,
                            "tags": {"single": 30, "multi": 8}},
                           ensure_ascii=False) + "\n")
    with open(l4b, "w", encoding="utf-8") as f:
        f.write(json.dumps({"ts": "2", "uc": "17", "pass": "A", "score": 9,
                            "tags": {"1": 2, "2": 2, "3": 0, "4": 1,
                                     "5": 2, "6": 2}},
                           ensure_ascii=False) + "\n")
    res4 = collect(p4, [l4a, l4b])
    chk("layout 派生能取分", abs(res4["got"] - 47) < 1e-6, "%g" % res4["got"])

    rc, msg = cmd_mark(paper, None, [l4a, l4b],
                       out_dir=os.path.join(tmp, "fromlay"),
                       layout_path=layp, sheet_path=shp)
    chk("mark 走 layout 退出 0", rc == 0, msg[:40])
    chk("mark 走 layout 出件",
        os.path.exists(os.path.join(tmp, "fromlay", "试卷批注.pdf")))

    # ---- plan 模板 ----
    tp = os.path.join(tmp, "tpl.json")
    rub = os.path.join(ROOT, "assets", "rubric_bio_r20.json")
    rc, msg = cmd_plan([rub], paper, tp)
    chk("plan 模板生成", rc == 0 and os.path.exists(tp), msg[:30])
    tpl = json.load(open(tp, encoding="utf-8"))
    chk("模板含 6 空", len(tpl["blocks"][0]["blanks"]) == 6)
    chk("模板 bbox 留空", tpl["blocks"][0]["bbox"] is None)
    chk("模板满分取 rubric", abs(float(tpl["total"]) - 12) < 1e-6)

    # ---- 目录账本：paper 的 cut 目录，uc 就是题号 ----
    cut = os.path.join(tmp, "cut")
    os.makedirs(cut, exist_ok=True)
    with open(os.path.join(cut, "ledger.jsonl"), "w", encoding="utf-8") as f:
        for r in [
            {"ts": "1", "uc": "17", "pass": "A", "score": 9,
             "tags": {"1": 2, "2": 2, "3": 0, "4": 1, "5": 2, "6": 2}},
            {"ts": "2", "uc": "18", "pass": "A", "score": 4,
             "tags": {"1": 3, "2": 1}},
        ]:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    plan3 = {"blocks": [{"id": "17", "max": 12}, {"id": "18", "max": 6}]}
    res3 = collect(plan3, [cut])
    chk("目录账本按题号匹配", abs(res3["got"] - 13) < 1e-6, "%g" % res3["got"])
    chk("目录账本状态 WAIT", res3["blocks"][0]["status"] == "WAIT",
        res3["blocks"][0]["status"])

    # ---- 跨面总分：A 面写合计，B 面不写总分 ----
    # 这两条是实战里最容易出错的地方：数字本身都对，只是放错了位置。
    p5 = json.loads(json.dumps(plan))
    p5["total"] = 59
    p5["total_extra"] = {"got": 17, "max": 29}
    p5["blocks"] = [dict(p5["blocks"][1])]          # 只留一道填空
    p5["blocks"][0]["uc"] = "17"                    # 账本的键是题号
    res5 = collect(p5, [l4b])
    d5 = os.path.join(tmp, "cross")
    p5p = os.path.join(tmp, "p5.json")
    json.dump(p5, open(p5p, "w", encoding="utf-8"), ensure_ascii=False)
    rc, msg = cmd_mark(paper, p5p, [l4b], out_dir=d5)
    chk("跨面 mark 退出 0", rc == 0, msg[:40])
    doc5 = fitz.open(os.path.join(d5, "试卷批注.pdf"))
    t5 = doc5[0].get_text().replace("\n", " ")
    got5 = res5["got"] + 17
    chk("跨面总分含另一面", ("%g/%g" % (got5, res5["max"] + 29)) in t5, t5.strip())
    doc5.close()

    d6 = os.path.join(tmp, "nototal")
    rc, msg = cmd_mark(paper, p5p, None, out_dir=d6, no_total=True)
    chk("--no-total 退出 0", rc == 0, msg[:40])
    doc6 = fitz.open(os.path.join(d6, "试卷批注.pdf"))
    t6 = doc6[0].get_text().replace("\n", " ")
    chk("--no-total 不写总分", "/%g" % (res5["max"] + 29) not in t6, t6.strip())
    doc6.close()

    # ---- 一空多行：逐行标，叉不落在写对的那行 ----
    # 这是「叉打在对的式子上」那次事故的回归用例。
    p7 = json.loads(json.dumps(p5))
    p7.pop("total_extra", None)
    blk7 = p7["blocks"][0]
    blk7["uc"] = "17"
    blk7.pop("ledger", None)          # 块自带 ledger 会盖掉命令行给的，清掉
    blk7["blanks"] = [{"id": "1", "max": 2,
                       "bbox": [0.12, 0.20, 0.86, 0.24],
                       "bboxes": [[0.12, 0.20, 0.86, 0.215],
                                  [0.12, 0.22, 0.86, 0.238]]}]
    l7 = os.path.join(tmp, "led7.jsonl")
    with open(l7, "w", encoding="utf-8") as f:
        f.write(json.dumps({"ts": "1", "uc": "17", "pass": "A", "score": 1,
                            "tags": {"1": 1},
                            "sub_tags": {"1": {"1": 1, "2": 0}}},
                           ensure_ascii=False) + "\n")
    p7p = os.path.join(tmp, "p7.json")
    json.dump(p7, open(p7p, "w", encoding="utf-8"), ensure_ascii=False)
    d7 = os.path.join(tmp, "subtags")
    rc, msg = cmd_mark(paper, p7p, [l7], out_dir=d7)
    chk("sub_tags mark 退出 0", rc == 0, msg[:40])
    doc7 = fitz.open(os.path.join(d7, "试卷批注.pdf"))
    pg7 = doc7[blk7["page"] - 1]          # 这块在第 2 页，叉也画在第 2 页
    # 逐行标 → 只有第二行（y 0.22~0.238）有标记，第一行（0.20~0.215）干净
    H7 = pg7.rect.height
    ys = sorted({round(dr["rect"].y0 / H7, 3) for dr in pg7.get_drawings()
                 if dr["rect"].width < pg7.rect.width * 0.5})
    chk("sub_tags 只标错行", all(y > 0.216 for y in ys) and len(ys) >= 1, str(ys))
    doc7.close()

    # ---- 复核工作台：待复核 / 人工改分 / 争议排行 / 每份卷状态 ----
    rwork = os.path.join(tmp, "review_work")
    os.makedirs(rwork, exist_ok=True)
    json.dump({"id": "bio-r20", "subject": "biology", "topicNum": "20", "total": 12,
               "blank_ids": ["1", "2"],
               "rubric": os.path.join(ROOT, "assets", "rubric_bio_r20.json")},
              open(os.path.join(rwork, "meta.json"), "w", encoding="utf-8"),
              ensure_ascii=False)
    rrecs = [
        {"ts": "2026-12-23T10:00:01", "uc": "S001", "pass": "A", "score": 12,
         "tags": {"1": 6, "2": 6}, "conf": "high"},
        {"ts": "2026-12-23T10:00:02", "uc": "S001", "pass": "B", "score": 12,
         "tags": {"1": 6, "2": 6}, "conf": "high"},
        {"ts": "2026-12-23T10:00:03", "uc": "S002", "pass": "A", "score": 12,
         "tags": {"1": 6, "2": 6}, "conf": "high"},
        {"ts": "2026-12-23T10:00:04", "uc": "S002", "pass": "B", "score": 6,
         "tags": {"1": 6, "2": 0}, "conf": "high"},
        {"ts": "2026-12-23T10:00:05", "uc": "S003", "pass": "A", "score": 6,
         "tags": {"1": 6, "2": 0}, "answers": {"1": "对", "2": "__待核__"},
         "conf": "high"},
        {"ts": "2026-12-23T10:00:06", "uc": "S004", "pass": "A", "score": 5,
         "tags": {"1": 5, "2": 0}, "conf": "low"},
        {"ts": "2026-12-23T10:00:07", "uc": "S005", "pass": "A", "score": 12,
         "tags": {"1": 6, "2": 6}, "conf": "high"},
        {"ts": "2026-12-23T10:00:08", "uc": "S005", "pass": "B", "score": 12,
         "tags": {"1": 6, "2": 6}, "conf": "high"},
        {"ts": "2026-12-23T10:00:09", "uc": "S005", "pass": "A", "score": 10,
         "tags": {"1": 6, "2": 4}, "conf": "high", "note": "回评改分：第2空扣2"},
    ]
    with open(os.path.join(rwork, "ledger.jsonl"), "w", encoding="utf-8") as f:
        for r in rrecs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(rwork, "fixlog.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps({"ts": "2026-12-23T11:00:00", "uc": "S001",
                            "from": 10, "to": 12, "why": "回图后第2空改分",
                            "blank": "2", "tags": {"1": 6, "2": 6}},
                           ensure_ascii=False) + "\n")
    json.dump({"rule_version": "strike-audit-v2", "count": 1, "hits": [
        {"tag": "S001", "blank": "2", "max": 2, "score": 0, "raw": "促进、抑制",
         "rules": ["R1:相反词 促进+抑制"], "conf": "high", "flag": "none"}]},
              open(os.path.join(rwork, "strike_audit.json"), "w", encoding="utf-8"),
              ensure_ascii=False)
    rmd_path = os.path.join(tmp, "复核清单.md")
    rc, msg = cmd_review([rwork], rmd_path)
    rmd = open(rmd_path, encoding="utf-8").read() if os.path.exists(rmd_path) else ""
    chk("review 退出 0", rc == 0, msg[:40])
    chk("review 出复核队列", "复核队列" in rmd and "A 6 / B 0" in rmd, "逐空 A/B 分差")
    chk("review 标 __待核__", "转录标「__待核__」" in rmd)
    chk("review 标低置信", "低置信" in rmd and "confidence=low" in rmd)
    chk("review 读 fixlog", "回图后第2空改分" in rmd and "10 → 12" in rmd)
    chk("review 读 strike_audit", "R1:相反词 促进+抑制" in rmd)
    chk("review 识别同轮改分", "12 → 10" in rmd and "回评改分：第2空扣2" in rmd)
    chk("review 缺账本被拦", cmd_review([os.path.join(tmp, "no_such")], None)[0] == 4)

    # ---- 退化路径 ----
    chk("空账本不崩", collect({"blocks": [{"id": "x", "max": 5}]}, [])["got"] == 0)
    chk("缺 max 不崩", collect({"blocks": [{"id": "x"}]}, [])["max"] == 0)

    print("\n自测 %d/%d 通过" % (ok, total))
    return 0 if ok == total else 4


# ================================================================ main

def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[0]
    dpi = _arg(argv, "--dpi")
    dpi = float(dpi) if dpi else None

    if cmd == "selftest":
        return selftest()

    if cmd == "report":
        plan = resolve_plan(_arg(argv, "--plan"), _arg(argv, "--layout"),
                            _arg(argv, "--sheet"))
        return cmd_report(plan, _args(argv, "--ledger"), _arg(argv, "--out"))[0]

    if cmd == "review":
        top = _arg(argv, "--top")
        try:
            top = int(top) if top else None
        except ValueError:
            print("ERR --top 必须是非负整数")
            return 4
        return cmd_review(_args(argv, "--work") + _args(argv, "--ledger"),
                          _arg(argv, "--out"), top)[0]

    if cmd == "mark":
        return cmd_mark(_args(argv, "--paper"), _arg(argv, "--plan"),
                        _args(argv, "--ledger"),
                        _arg(argv, "--out-dir"), _arg(argv, "--prefix"),
                        _arg(argv, "--layout"), _arg(argv, "--sheet"), dpi,
                        no_total=("--no-total" in argv),
                        mark_right=("--mark-right" in argv))[0]

    if cmd == "preview":
        return cmd_preview(_args(argv, "--paper"), _arg(argv, "--plan"),
                           _arg(argv, "--layout"), _arg(argv, "--out"),
                           _arg(argv, "--pages"), dpi,
                           png=("--png" in argv),
                           sheet_path=_arg(argv, "--sheet"))[0]

    if cmd == "plan":
        return cmd_plan(_args(argv, "--rubric"), _arg(argv, "--paper"),
                        _arg(argv, "--out", "plan.json"))[0]

    if cmd == "check":
        plan = resolve_plan(_arg(argv, "--plan"), _arg(argv, "--layout"),
                            _arg(argv, "--sheet"))
        npages = None
        papers = _args(argv, "--paper")
        if papers:
            fitz = _need_fitz()
            d, _ = _open_paper(fitz, papers, dpi)
            npages = len(d)
            d.close()
        errs, warns = check_plan(plan, npages)
        for e in errs:
            print("E %s" % e)
        for w in warns:
            print("W %s" % w)
        if errs:
            print("\n%d 处错误，先修再跑 report/mark" % len(errs))
            return 4
        print("OK plan 体检通过（%d 块%s）"
              % (len(plan.get("blocks", [])),
                 "，%d 页" % npages if npages else ""))
        return 0

    print("ERR 未知命令 %s，可用：report / mark / review / preview / plan / check / selftest" % cmd)
    return 4


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
