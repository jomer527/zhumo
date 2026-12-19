# -*- coding: utf-8 -*-
"""双读—冲突合图：A/B 双读比对与评分（clean 归一化 / 冲突清单 / 完全匹配率 / CER）。

方法说明见 references/dual-read-adjudication.md。三个子命令：

    python dualread.py compare --a A.txt --b B.txt [--map map.json] [--out conflict.csv]
    python dualread.py score  --pred final.txt --gt gt.txt [--out score.json]
    python dualread.py selftest

输入格式（每行一个空）：
    A: 编号<TAB>文本      B: 编号|文本
    空白写「空」；看不清写「[?]」；多行用「 / 」连接。
映射表 map.json（可选）：{"A01": "14-1", "B01": "14-1", ...}，把匿名编号归到同一空位。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata


# ---------------------------------------------------------------- clean()

def clean(s):
    """把 GT 与预测都归一化到可比较的形式（口径见 dual-read-adjudication.md 第六节）。"""
    s = (s or '').strip()
    if s in ('[?]', '？', '?', '看不清'):
        return '[?]'
    if s in ('空', ''):
        return ''
    # LaTeX 常见写法
    s = s.replace('\\times', '×')
    s = re.sub(r'\\text\{([^{}]*)\}', r'\1', s)
    s = re.sub(r'\\frac\{([^{}]*)\}\{([^{}]*)\}', r'\1/\2', s)
    s = s.replace('^{', '^').replace('{', '').replace('}', '').replace('\\', '')
    # NFKC：Na⁺→Na+、⁶→6、全角括号→半角
    s = unicodedata.normalize('NFKC', s)
    s = s.replace('^', '')
    # 分值标注 (2分) 与行首题号 (1) / 1) —— 不剥裸数字（避免把 1000 剥成 0）
    s = re.sub(r'\(\s*\d+\s*分\s*\)', '', s)
    s = re.sub(r'^\s*(?:\(\s*\d+\s*\)|\d+\s*\))', '', s)
    s = re.sub(r'[−–—]', '-', s)
    s = s.replace('_', '')
    # 空白与标点、多行连接符
    s = re.sub(r'[\s\u3000]+', '', s)
    s = re.sub(r'[，。、；：！？,.;:!?\"\'“”‘’（）()【】\[\]《》<>|·•/／]', '', s)
    # 连字符（含印刷横线噪声）
    s = s.replace('-', '')
    s = s.lower()
    # 只剩噪声符号 → 空
    if not s:
        return ''
    return s


# ---------------------------------------------------------------- parse

def _split_line(line):
    for sep in ('\t', '|', '：', ':'):
        if sep in line:
            k, v = line.split(sep, 1)
            return k.strip(), v.strip()
    return None


def parse_reads(text):
    """解析 编号<TAB>文本 / 编号|文本；忽略空行、``` 围栏、无法识别表头的行。"""
    out = {}
    for raw in (text or '').splitlines():
        line = raw.strip().lstrip('\ufeff')
        if not line or line.startswith('```'):
            continue
        kv = _split_line(line)
        if not kv:
            continue
        k, v = kv
        if not re.match(r'^[A-Za-z]?\d+$', k):
            continue
        out[k] = v
    return out


def _canon(mapping):
    mapping = mapping or {}
    return {k: str(mapping.get(k, k)) for k in mapping} if mapping else {}


# ---------------------------------------------------------------- compare

def compare(a, b, mapping=None):
    """A/B 双读比对。返回 (rows, summary)。row: slot/status/a/b/a_clean/b_clean/flags。"""
    mapping = mapping or {}
    am, bm = {}, {}
    for k, v in (a or {}).items():
        am[str(mapping.get(k, k))] = v
    for k, v in (b or {}).items():
        bm[str(mapping.get(k, k))] = v
    slots = sorted(set(am) | set(bm), key=_slot_key)
    rows = []
    agree = conflict = 0
    for s in slots:
        va, vb = am.get(s, ''), bm.get(s, '')
        ca, cb = clean(va), clean(vb)
        ok = (ca == cb)
        agree += ok
        conflict += (not ok)
        flags = []
        if ok and ca:
            if len(ca) <= 4:
                flags.append('short')          # 五类复核：短词
            if re.search(r'\d', ca) or re.search(r'[a-z]', ca):
                flags.append('num')            # 五类复核：数字/字母/单位
        rows.append({'slot': s, 'status': 'agree' if ok else 'conflict',
                     'a': va, 'b': vb, 'a_clean': ca, 'b_clean': cb,
                     'flags': ';'.join(flags)})
    return rows, {'n': len(slots), 'agree': agree, 'conflict': conflict}


def _slot_key(s):
    m = re.match(r'^([A-Za-z]*)(\d+)$', s)
    return (m.group(1), int(m.group(2))) if m else (s, 0)


# ---------------------------------------------------------------- score

def _ed(a, b):
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def score(pred, gt):
    """按 clean 后口径评分。返回 dict：完全匹配率 / CER / 短长空 CER / 空白判对。"""
    gt = {str(k): v for k, v in (gt or {}).items()}
    pred = {str(k): v for k, v in (pred or {}).items()}
    nonempty = [k for k, v in gt.items() if clean(v)]
    blank = [k for k, v in gt.items() if not clean(v)]
    exact = sum(1 for k in nonempty if clean(pred.get(k, '')) == clean(gt[k]))
    blank_ok = sum(1 for k in blank if clean(pred.get(k, '')) == '')

    def _cer(keys):
        ed = tot = 0
        for k in keys:
            g = clean(gt[k])
            p = clean(pred.get(k, ''))
            if len(p) > 60:
                p = p[:60]
            ed += _ed(g, p)
            tot += len(g)
        return round(ed / tot, 4) if tot else None

    short = [k for k in nonempty if len(clean(gt[k])) <= 4]
    long_ = [k for k in nonempty if len(clean(gt[k])) > 4]
    n = len(nonempty)
    return {
        'n_nonempty': n, 'n_blank': len(blank),
        'exact': exact, 'exact_rate': round(exact / n, 4) if n else None,
        'blank_ok': blank_ok, 'blank_rate': round(blank_ok / len(blank), 4) if blank else None,
        'cer': _cer(nonempty), 'cer_short': _cer(short), 'cer_long': _cer(long_),
        'n_short': len(short), 'n_long': len(long_),
    }


# ---------------------------------------------------------------- cli

def _load_text(path):
    with open(path, encoding='utf-8-sig') as f:
        return f.read()


def _load_map(path):
    if not path:
        return {}
    with open(path, encoding='utf-8-sig') as f:
        return json.load(f)


def cmd_compare(args):
    a = parse_reads(_load_text(args.a))
    b = parse_reads(_load_text(args.b))
    rows, sm = compare(a, b, _load_map(args.map))
    if args.out:
        with open(args.out, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['slot', 'status', 'a', 'b', 'a_clean', 'b_clean', 'flags'])
            w.writeheader()
            w.writerows(rows)
    print('双读比对 %d 空：一致 %d，冲突 %d' % (sm['n'], sm['agree'], sm['conflict']))
    for r in rows:
        if r['status'] == 'conflict':
            print('  冲突 %-8s A=%-16s B=%-16s' % (r['slot'], r['a'] or '空', r['b'] or '空'))
    flags = [r for r in rows if r['flags']]
    if flags:
        print('一致但需五类复核（短词/数字字母）：')
        for r in flags:
            print('  复核 %-8s %-12s [%s]' % (r['slot'], r['a'] or '空', r['flags']))
    if args.out:
        print('已写 %s' % args.out)
    return 0


def cmd_score(args):
    pred = parse_reads(_load_text(args.pred))
    gt = parse_reads(_load_text(args.gt))
    sm = score(pred, gt)
    print(json.dumps(sm, ensure_ascii=False, indent=2))
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump(sm, f, ensure_ascii=False, indent=2)
    return 0


def selftest():
    # clean 等价规则
    assert clean('Na⁺') == clean('Na+') == 'na+'
    assert clean('10^6') == clean('10⁶') == '106'
    assert clean('a / b') == clean('a/b') == 'ab'
    assert clean('（2分）abc') == 'abc'
    assert clean('(1)abc') == 'abc' and clean('1)abc') == 'abc'
    assert clean('1000') == '1000'            # 裸数字不剥
    assert clean('——') == '' and clean('空') == ''
    assert clean('[?]') == '[?]'
    assert clean('ＡＢＣ') == 'abc'           # 全角 + 转小写

    # 双读比对：一致 / 冲突
    a = {'A01': 'Na⁺', 'A02': '空', 'A03': '10^6', 'A04': '协同', 'A05': 'abc'}
    b = {'B01': 'Na+', 'B02': '空', 'B03': '10⁶', 'B04': '拮抗', 'B05': 'abc'}
    rows, sm = compare(a, b, {'A01': '1', 'B01': '1', 'A02': '2', 'B02': '2',
                              'A03': '3', 'B03': '3', 'A04': '4', 'B04': '4',
                              'A05': '5', 'B05': '5'})
    st = {r['slot']: r['status'] for r in rows}
    assert st == {'1': 'agree', '2': 'agree', '3': 'agree', '4': 'conflict', '5': 'agree'}, st
    assert sm['agree'] == 4 and sm['conflict'] == 1, sm
    # 一致项里的短词 / 数字字母要被标记
    fl = {r['slot']: r['flags'] for r in rows}
    assert 'num' in fl['1'] and 'short' in fl['1'] and 'num' in fl['3']

    # 评分：空白判对 + 完全匹配 + CER
    gt = {'1': 'Na+', '2': 'abc', '3': '', '4': '10^6', '5': '抑制'}
    pred = {'1': 'Na⁺', '2': 'abc', '3': '空', '4': '10⁶', '5': '促进'}
    sc = score(pred, gt)
    assert sc['n_nonempty'] == 4 and sc['exact'] == 3, sc
    assert sc['blank_ok'] == 1 and sc['blank_rate'] == 1.0, sc
    assert sc['cer'] == round(2 / (3 + 3 + 3 + 2), 4), sc  # 「抑制」→「促进」编辑距离 2
    print('dualread selftest OK  compare(4 agree / 1 conflict)  score(exact 3/4, blank 1/1)')
    return 0


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except Exception:
            pass
    ap = argparse.ArgumentParser(description='双读—冲突合图：双读比对与评分')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p1 = sub.add_parser('compare', help='A/B 双读比对')
    p1.add_argument('--a', required=True)
    p1.add_argument('--b', required=True)
    p1.add_argument('--map')
    p1.add_argument('--out')
    p1.set_defaults(func=cmd_compare)
    p2 = sub.add_parser('score', help='对 GT 评分')
    p2.add_argument('--pred', required=True)
    p2.add_argument('--gt', required=True)
    p2.add_argument('--out')
    p2.set_defaults(func=cmd_score)
    p3 = sub.add_parser('selftest', help='自测')
    p3.set_defaults(func=lambda a: selftest())
    args = ap.parse_args()
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
