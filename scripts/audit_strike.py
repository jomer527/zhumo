# -*- coding: utf-8 -*-
"""简单空「识别风险」机器筛查（strike-audit-v2）

对单空 1–2 分的简单空先做筛查，命中即放大回看原图核字：
  R1  1–2 分简单空同时出现一对相反词（促进+抑制、增多+减少、增大+减小、升高+降低、
      拮抗+协同、相同+相反、有氧+无氧、正反馈+负反馈、最强+最弱、大于+小于、
      增强+减弱、加快+减慢 等）
      → 极可能是学生划死了一个答案、识图没认出划痕，把两个答案都录了；
  R2  1–2 分简单空出现多个候选答案（带 ｜/| 或顿号/逗号/分号/斜杠分隔，
      如「100、10²、10³」「a、C」）→ 回看原图确认最终保留的是哪一个；
  R3  转录带 涂改／涂黑／涂死／划掉／划去／划死／已划／涂掉／重描／改写 等痕迹标注
      → 回看原图确认最终作答；
  R4  台账 flag 非 none（如 strike_ambiguous）→ 人工待核。

  R1–R4 对满分 ≤2 的空一律生效（v2 起取消「仅 1 分空」限制）；满分 >2 的空整条跳过。

用法：
  python -X utf8 scripts/audit_strike.py <ledger.json>
  python -X utf8 scripts/audit_strike.py <ledger.json> --out <audit.json>
默认输出到 ledger 同目录的 strike_audit.json。
"""
import argparse
import json
import os
import re

OPP_PAIRS = [
    ("促进", "抑制"), ("增多", "减少"), ("增大", "减小"), ("增加", "减少"),
    ("升高", "降低"), ("上升", "下降"), ("拮抗", "协同"), ("相同", "相反"),
    ("相似", "相反"), ("有氧", "无氧"), ("正反馈", "负反馈"), ("最强", "最弱"),
    ("大于", "小于"), ("增强", "减弱"), ("加快", "减慢"),
]
STRIKE_RE = re.compile(r"(涂改|涂黑|涂死|划掉|划去|划死|已划|涂掉|重描|改写)")


def scan(ledger):
    hits = []
    for tag in sorted(ledger):
        blanks = ledger[tag].get("blanks", {}) if isinstance(ledger[tag], dict) else {}
        for key, b in blanks.items():
            try:
                mx = int(b.get("max", 0) or 0)
            except (TypeError, ValueError):
                mx = 0
            if mx > 2:
                continue
            raw = str(b.get("raw", "") or "")
            rules = []
            for a, c in OPP_PAIRS:
                if a in raw and c in raw:
                    rules.append("R1:相反词 " + a + "+" + c)
            if "｜" in raw or "|" in raw:
                rules.append("R2:多候选答案")
            elif len([x for x in re.split(r"[、，,;；/]", raw) if x.strip()]) >= 2:
                rules.append("R2:多候选答案")
            if STRIKE_RE.search(raw):
                rules.append("R3:划改痕迹标注")
            if b.get("flag") not in (None, "none", ""):
                rules.append("R4:待核旗标")
            if rules:
                hits.append({
                    "tag": tag, "blank": key, "max": mx,
                    "score": b.get("score"), "raw": raw, "rules": rules,
                    "conf": b.get("conf"), "flag": b.get("flag"),
                })
    return hits


def main():
    ap = argparse.ArgumentParser(description="简单空识别风险筛查（strike-audit-v2）")
    ap.add_argument("ledger", help="阅卷账本 JSON 路径")
    ap.add_argument("--out", help="输出 JSON 路径（默认 ledger 同目录 strike_audit.json）")
    args = ap.parse_args()

    with open(args.ledger, encoding="utf-8") as f:
        ledger = json.load(f)
    hits = scan(ledger)
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(args.ledger)), "strike_audit.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"rule_version": "strike-audit-v2", "count": len(hits), "hits": hits},
                  f, ensure_ascii=False, indent=1)
    print("flagged", len(hits))
    for h in hits:
        print(h["tag"], h["blank"], h["score"], "/", h["max"], "|",
              ";".join(h["rules"]), "|", h["raw"])


if __name__ == "__main__":
    main()