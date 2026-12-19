#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""zhumo 环境检查（只读）：Python 版本 + PyMuPDF / Pillow / NumPy 可用性。

用法：
    python scripts/check_environment.py
    python scripts/check_environment.py --json

只检查，不安装、不联网、不读取凭据、不写文件。
退出码：0 = ready 或 partial；1 = unavailable（Python 版本过低）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

MIN_PY = (3, 9)
ROOT = Path(__file__).resolve().parents[1]


def has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def build_report():
    py_ver = "%d.%d.%d" % sys.version_info[:3]
    py_ok = sys.version_info[:3] >= MIN_PY
    has_pdf = has_module("pymupdf") or has_module("fitz")
    has_pil = has_module("PIL")
    has_np = has_module("numpy")
    has_pw = has_module("playwright")
    edge_candidates = [
        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Microsoft/Edge/Application/msedge.exe",
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ]
    has_edge = any(p.exists() for p in edge_candidates)
    checks = [
        {"id": "python", "ok": py_ok, "detail": "Python %s（最低 %d.%d）" % (py_ver, MIN_PY[0], MIN_PY[1]), "required": True},
        {"id": "pymupdf", "ok": has_pdf, "detail": "PyMuPDF（PDF 渲染 / 切图 / 批注）", "required": False},
        {"id": "pillow", "ok": has_pil, "detail": "Pillow（PNG / JPG 图像处理）", "required": False},
        {"id": "numpy", "ok": has_np, "detail": "NumPy（灰度统计 / 涂卡）", "required": False},
        {"id": "playwright", "ok": has_pw, "detail": "Playwright（线上提交助手 / 线上内核）", "required": False},
        {"id": "edge", "ok": has_edge, "detail": "Microsoft Edge（线上提交助手 / 内核使用的浏览器）", "required": False},
    ]
    missing = [c["id"] for c in checks if not c["ok"] and not c["required"]]
    capabilities = {
        "grade": py_ok,
        "rubric-geometry": py_ok,
        "paper-split": py_ok and has_pdf and has_pil and has_np,
        "choice-scan": py_ok and has_pdf and has_np,
        "output": py_ok and has_pdf and has_pil,
        "online-submit": py_ok and has_pw and has_edge,
    }
    if not py_ok:
        overall = "unavailable"
        next_step = "安装 Python 3.9+ 后重新运行本检查。"
    elif not missing:
        overall = "ready"
        next_step = "直接进入正常流程。"
    else:
        overall = "partial"
        next_step = "核心判分可继续；缺失 %s，受影响的切图/涂卡/输出功能按降级表处理。" % ", ".join(missing)

    if not missing:
        install_hint = None
    else:
        pkgs = []
        for m in missing:
            if m in ("pymupdf", "pillow", "numpy", "playwright"):
                pkgs.append(m)
        install_hint = ("python -m pip install " + " ".join(pkgs)) if pkgs else None
        if "edge" in missing and install_hint:
            install_hint += "；并安装 Microsoft Edge"
    return {
        "skill": "zhumo",
        "root": str(ROOT),
        "overall": overall,
        "python": py_ver,
        "checks": checks,
        "capabilities": capabilities,
        "missing_optional": missing,
        "install_hint": install_hint,
        "next": next_step,
    }


def main():
    ap = argparse.ArgumentParser(description="zhumo 环境检查（只读）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    args = ap.parse_args()
    report = build_report()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("zhumo 环境检查：%s" % report["overall"])
        print("  Python：%s" % report["python"])
        for c in report["checks"]:
            mark = "OK " if c["ok"] else "缺 "
            tag = "必需" if c["required"] else "可选"
            print("  [%s] %-8s %s" % (mark, c["id"], c["detail"]))
        print("  可继续的功能：%s" % ", ".join(k for k, v in report["capabilities"].items() if v))
        if report["install_hint"]:
            print("  安装缺失库：%s" % report["install_hint"])
        print("  下一步：%s" % report["next"])
    return 0 if report["overall"] != "unavailable" else 1


if __name__ == "__main__":
    sys.exit(main())
