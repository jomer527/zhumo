#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""online_submit.py —— 线上通道的内置浏览器提交助手（半自动）。

职责：把已经过闸（READY）的一份卷，按适配配置在阅卷页上填入得分并点一次提交。
不做：取卷、判分、改分、翻页状态判定（这些由 online.py / 操作者负责）。

依赖（可选）：Playwright Python 包 + 本机 Microsoft Edge + 已登录的阅卷页。
    python -m pip install playwright

安全：默认是 dry-run（只打印将要做什么，不启动浏览器）；
      只有显式加 --yes 才会打开浏览器并点击提交一次。
用法：
    python scripts/online_submit.py run --work ./work --uc paper01 \
        --url "https://<阅卷页>" --adapter zhixue [--yes] [--profile <dir>]

交互假设（页面适配不同时改 assets/adapter_<id>.json，不改本文件）：
  actions.input  : 得分输入框的候选坐标 [[x,y], ...]
  actions.submit : 提交按钮的候选坐标 [[x,y], ...]
  actions.detail :（可选）明细输入框的候选坐标；没有就不填明细
  fallback       : 坐标全部失效时只给出人工提交提示，不盲点
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import suite  # noqa: E402


def _adapter(aid):
    p = os.path.join(HERE, "..", "assets", "adapter_" + aid + ".json")
    if not os.path.isfile(p):
        raise SystemExit("ERR 找不到适配配置：%s" % p)
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _ready_payload(work, uc):
    """返回 (score, detail, tags)；未过闸则抛 SystemExit(4)。"""
    recs = [r for r in suite._load(work) if r["uc"] == uc]
    st, sc, why = suite.verdict_of(recs)
    if st != "READY":
        print("HOLD %s  %s  %s" % (uc, st, why))
        print("     不提交。先让这份卷过闸（补充 B 轮或裁 C 轮），再用 online_submit.py。")
        raise SystemExit(4)
    tags = {}
    for r in recs:
        if r["pass"] in ("C", "A") and r.get("tags"):
            tags = r["tags"]
    detail = " ".join("%s:%g" % (k, float(v)) for k, v in
                      sorted(tags.items(), key=lambda x: str(x[0])))
    return sc, detail, tags


def _shot(page, shots_dir, name):
    os.makedirs(shots_dir, exist_ok=True)
    path = os.path.join(shots_dir, name)
    page.screenshot(path=path, full_page=False)
    return path


def _click_and_type(page, candidates, text, label):
    """按候选坐标依次尝试；点击后若 activeElement 可编辑就填字，否则试下一组。"""
    last_tag = ""
    for i, xy in enumerate(candidates or [], 1):
        try:
            page.mouse.click(float(xy[0]), float(xy[1]))
            page.wait_for_timeout(180)
            info = page.evaluate(
                "() => { const a = document.activeElement; return a ? "
                "(a.tagName + '|' + (a.isContentEditable ? '1' : '0')) : ''; }"
            )
            last_tag = str(info or "")
            editable = last_tag.startswith(("INPUT|", "TEXTAREA|")) or last_tag.endswith("|1")
            if editable:
                page.keyboard.press("Control+A" if sys.platform != "darwin" else "Meta+A")
                page.keyboard.press("Backspace")
                page.keyboard.type(str(text), delay=15)
                return True, i
        except Exception as exc:  # 单组候选失败继续下一组
            last_tag = "ERR:%s" % exc
    print("WARN  %s 输入框未命中（activeElement=%r），未盲填" % (label, last_tag))
    return False, 0


def cmd_run(args):
    sc, detail, tags = _ready_payload(args.work, args.uc)
    if not args.adapter:
        print("ERR 缺 --adapter：请指定平台适配（如 zhixue / yjzhixue，见 online.py adapter --list）")
        return 4
    ad = _adapter(args.adapter)
    acts = ad.get("actions") or {}
    timing = ad.get("timing") or {}
    vp = ad.get("viewport") or [1600, 900]
    plan = {
        "uc": args.uc, "score": sc, "detail": detail, "tags": tags,
        "url": args.url, "adapter": args.adapter, "viewport": vp,
        "input": acts.get("input"), "submit": acts.get("submit"),
        "detail_box": acts.get("detail"), "fallback": ad.get("fallback"),
    }
    print("提交计划：")
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    if not args.yes:
        print("\n[dry-run] 未启动浏览器、未点击。确认无误后加 --yes 执行真实提交。")
        return 0

    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("\nERR 未安装 Playwright，无法自动提交。")
        print("    安装：python -m pip install playwright（使用本机 Edge 不需要再下载浏览器）")
        print("    或直接用上面的得分/明细在阅卷页手动提交。")
        return 2

    shots = args.shots or os.path.join(args.work, "submit_shots")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    profile = os.path.expanduser(args.profile)
    os.makedirs(profile, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=profile, channel=args.channel, headless=False,
            viewport={"width": int(vp[0]), "height": int(vp[1])},
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(args.url, wait_until="domcontentloaded", timeout=args.timeout * 1000)
            page.wait_for_timeout(int(timing.get("settle_ms", 700)))
            before = _shot(page, shots, "%s_%s_before.png" % (args.uc, ts))
            print("截图（提交前）：%s" % before)

            ok, which = _click_and_type(page, acts.get("input"), "%g" % sc, "得分")
            if not ok:
                print("HOLD 未找到得分输入框，未提交。请检查页面布局 / 适配坐标，或手动提交。")
                return 4
            print("已填得分 %g（输入框候选 #%d）" % (sc, which))

            if acts.get("detail"):
                ok2, _ = _click_and_type(page, acts["detail"], detail, "明细")
                if not ok2:
                    print("WARN 明细框未命中，仅填总分继续？不会继续，请先核对页面。")
                    return 4

            filled = _shot(page, shots, "%s_%s_filled.png" % (args.uc, ts))
            print("截图（填写后）：%s" % filled)

            submitted = False
            for i, xy in enumerate(acts.get("submit") or [], 1):
                try:
                    page.mouse.click(float(xy[0]), float(xy[1]))
                    page.wait_for_timeout(int(timing.get("after_submit_ms", 1200)))
                    submitted = True
                    print("已点击提交（提交按钮候选 #%d）" % i)
                    break
                except Exception as exc:
                    print("WARN 提交候选 #%d 失败：%s" % (i, exc))
            if not submitted:
                print("HOLD 没有可用的提交按钮坐标，未提交。")
                return 4
            after = _shot(page, shots, "%s_%s_after.png" % (args.uc, ts))
            print("截图（提交后）：%s" % after)
            print("请核对：提交后页面是否翻到下一份（学号/题目已变）、是否需要等待。本脚本只点一次，不循环。")
            return 0
        finally:
            ctx.close()


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="zhumo 线上提交助手（半自动，需显式 --yes）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="提交一份已过闸的卷")
    r.add_argument("--work", required=True)
    r.add_argument("--uc", required=True)
    r.add_argument("--url", required=True, help="阅卷页地址（需已登录）")
    r.add_argument("--adapter", default=None, help="平台适配 id（如 zhixue / yjzhixue）")
    r.add_argument("--profile", default="~/.workbuddy/zhumo-edge-profile")
    r.add_argument("--channel", default="msedge")
    r.add_argument("--shots", default=None)
    r.add_argument("--timeout", type=int, default=30)
    r.add_argument("--yes", action="store_true", help="确认真正点击提交（默认只 dry-run）")
    r.set_defaults(func=cmd_run)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
