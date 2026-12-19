#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""online_browser.py —— 朱墨 · 线上内核（会话层 + 取卷层 + 提交层）

和 online_submit.py 的区别：不是「一份卷开一次浏览器」，而是常驻一个浏览器进程，
由单步命令驱动：capture（取卷）→ 判分/过闸（grader / suite / online）→ submit（提交）。

三个部件：
  会话层  serve  ：开一次 Edge（独立持久 profile，或 --cdp 接管已开的 Edge），检测登录态；
                  未登录就在同一窗口等人扫码，登录好了自动继续。URL 只给一次，记在 work/session.json。
  取卷层  capture：截当前这份卷 → work/inbox/<uc>.png；uc 优先取页面学号（selectors.student_id）。
  提交层  submit ：过闸（READY）+ 学号一致 + 只点一次 + 等翻页信号 → submitlog.jsonl。
另有 体检 doctor（临时开一次浏览器看登录态）和 selftest（本地 mock 阅卷页全流程自测，不碰真平台）。

用法（先起 serve，另开一个终端跑单步命令；--adapter 取 assets/ 里的平台 id：zhixue / yjzhixue，或直接给 json 路径）：
    python scripts/online_browser.py serve   --work ./work --adapter zhixue --url "https://<阅卷页>"
    python scripts/online_browser.py status  --work ./work
    python scripts/online_browser.py capture --work ./work
    python scripts/online_browser.py submit  --work ./work --uc <学号>
    python scripts/online_browser.py stop    --work ./work

    python scripts/online_browser.py doctor  --adapter zhixue --url "https://<阅卷页>"
    python scripts/online_browser.py selftest

退出码：0 放行 / 4 拦截或需人工处理
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import suite  # noqa: E402

ADAPTER_DIR = os.path.join(HERE, "..", "assets")
SESSION = "session.json"
SUBMITLOG = "submitlog.jsonl"
DEFAULT_PROFILE = "~/.workbuddy/zhumo-edge-profile"
DEFAULT_LOGIN_MARKERS = ["url:login", "url:passport", "url:signin", "url:sso",
                         "text:扫码登录", "text:验证码登录", "text:账号登录"]

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ================================================================ 小工具

def _now():
    return datetime.now().isoformat(timespec="seconds")


def _norm(s):
    return " ".join(str(s or "").split())


def _safe_name(s):
    return re.sub(r'[\\/:*?"<>|\s]+', "_", str(s)).strip("_") or "uc"


def _adapter(aid):
    # 允许直接传一个 adapter json 的路径（试新平台/自测时不用改 assets）
    if str(aid).lower().endswith(".json") and os.path.isfile(aid):
        with open(aid, encoding="utf-8") as f:
            return json.load(f)
    p = os.path.join(ADAPTER_DIR, "adapter_" + str(aid) + ".json")
    if not os.path.isfile(p):
        raise SystemExit("ERR 找不到适配配置：%s（可用：%s）"
                         % (os.path.abspath(p), "、".join(_adapter_ids()) or "无"))
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _adapter_ids():
    d = os.path.abspath(ADAPTER_DIR)
    if not os.path.isdir(d):
        return []
    return [f[len("adapter_"):-len(".json")] for f in sorted(os.listdir(d))
            if f.startswith("adapter_") and f.endswith(".json")]


def _load_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _append_jsonl(path, rec):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _marker(page, m):
    """marker 语法：url:子串 / text:子串 / selector:css。任何异常都当没命中。"""
    try:
        kind, _, val = str(m).partition(":")
        val = val.strip()
        if not val:
            return False
        if kind == "url":
            return val.lower() in (page.url or "").lower()
        if kind == "text":
            return page.get_by_text(val, exact=False).count() > 0
        if kind == "selector":
            return page.locator(val).count() > 0
    except Exception:
        return False
    return False


def probe(page, ad):
    """登录态探针 → {"state": READY|LOGIN_REQUIRED|UNKNOWN, url, title, hits}。

    LOGIN_REQUIRED 只要命中任一 login_marker；READY 要命中任一 ready_marker；
    ready_markers 没配时，退而用 selectors 里配了的 score_input / answer_img / student_id。
    """
    auth = ad.get("auth") or {}
    login_m = auth.get("login_markers") or DEFAULT_LOGIN_MARKERS
    ready_m = list(auth.get("ready_markers") or [])
    if not ready_m:
        sel = ad.get("selectors") or {}
        for k in ("score_input", "answer_img", "student_id"):
            if sel.get(k):
                ready_m.append("selector:" + sel[k])
    hits = {"login": [], "ready": []}
    for m in login_m:
        if _marker(page, m):
            hits["login"].append(m)
    for m in ready_m:
        if _marker(page, m):
            hits["ready"].append(m)
    if hits["login"]:
        state = "LOGIN_REQUIRED"
    elif hits["ready"]:
        state = "READY"
    else:
        state = "UNKNOWN"
    try:
        url = page.url or ""
    except Exception:
        url = ""
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    return {"state": state, "url": url, "title": title, "hits": hits}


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


# ================================================================ 浏览器 + 三个动作

class Browser:
    """一份浏览器会话：开一次，capture / submit 反复用。"""

    def __init__(self, ad, work, *, url=None, profile=None, channel="msedge",
                 cdp=None, headless=False, timeout=30):
        self.ad = ad
        self.work = work
        self.url = url
        self.profile = os.path.expanduser(profile or DEFAULT_PROFILE)
        self.channel = channel or None
        self.cdp = cdp
        self.headless = bool(headless)
        self.timeout = int(timeout or 30)
        self.page = None
        self._pw = None
        self._ctx = None
        self._browser = None

    # ---------- 会话层 ----------

    def open(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        vp = self.ad.get("viewport") or [1600, 900]
        viewport = {"width": int(vp[0]), "height": int(vp[1])}
        if self.cdp:
            self._browser = self._pw.chromium.connect_over_cdp(self.cdp)
            ctxs = self._browser.contexts
            self._ctx = ctxs[0] if ctxs else self._browser.new_context()
            match = None
            if self.url:
                host = self.url.split("://", 1)[-1].split("/", 1)[0]
                for pg in self._ctx.pages:
                    try:
                        if host and host in (pg.url or ""):
                            match = pg
                            break
                    except Exception:
                        continue
            if match is None:
                match = self._ctx.new_page()
                if self.url:
                    match.goto(self.url, wait_until="domcontentloaded", timeout=self.timeout * 1000)
            self.page = match
        else:
            self._ctx = self._pw.chromium.launch_persistent_context(
                user_data_dir=self.profile, channel=self.channel,
                headless=self.headless, viewport=viewport)
            self.page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
            if self.url:
                self.page.goto(self.url, wait_until="domcontentloaded", timeout=self.timeout * 1000)
        try:
            self.page.set_default_timeout(8000)
        except Exception:
            pass
        return self

    def goto(self, url):
        self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout * 1000)

    def close(self):
        try:
            if self.cdp:
                pass  # 接管来的浏览器不关，断开就行
            elif self._ctx is not None:
                self._ctx.close()
        except Exception:
            pass
        finally:
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
            self._pw = None
            self._ctx = None
            self._browser = None
            self.page = None

    def title(self):
        try:
            return self.page.title() or ""
        except Exception:
            return ""

    def current_url(self):
        try:
            return self.page.url or ""
        except Exception:
            return ""

    # ---------- 取卷层 ----------

    def _read_sid(self):
        sel = (self.ad.get("selectors") or {}).get("student_id")
        if not sel:
            return None
        try:
            loc = self.page.locator(sel)
            if loc.count() == 0:
                return None
            txt = _norm(loc.first.inner_text(timeout=2000))
            return txt or None
        except Exception:
            return None

    def _shot(self, name):
        shots = os.path.join(self.work, "submit_shots")
        os.makedirs(shots, exist_ok=True)
        path = os.path.join(shots, name)
        self.page.screenshot(path=path, full_page=False)
        return path

    def capture(self, uc=None):
        """截当前这份卷 → work/inbox/<uc>.png，并记 inbox/index.jsonl。"""
        sel = self.ad.get("selectors") or {}
        acts = self.ad.get("actions") or {}
        inbox = os.path.join(self.work, "inbox")
        os.makedirs(inbox, exist_ok=True)
        stu = self._read_sid() if sel.get("student_id") else None
        if not uc:
            uc = stu or self._next_auto_uc(inbox)
        uc = _norm(uc)
        shot = os.path.join(inbox, "%s.png" % _safe_name(uc))
        how = None
        if sel.get("answer_img"):
            try:
                loc = self.page.locator(sel["answer_img"])
                if loc.count() > 0:
                    loc.first.screenshot(path=shot)
                    how = "selector"
            except Exception as exc:
                print("WARN  answer_img 选择器截图失败：%s；改试 clip" % exc)
        if how is None and acts.get("clip"):
            try:
                x, y, w, h = [int(v) for v in acts["clip"]]
                self.page.screenshot(path=shot, clip={"x": x, "y": y, "width": w, "height": h})
                how = "clip"
            except Exception as exc:
                print("WARN  clip 截图失败：%s；改试 viewport" % exc)
        if how is None:
            self.page.screenshot(path=shot)
            how = "viewport"
        rec = {"ts": _now(), "uc": uc, "shot": shot, "how": how,
               "url": self.current_url(), "title": self.title(), "student_text": stu}
        _append_jsonl(os.path.join(inbox, "index.jsonl"), rec)
        return {"ok": True, "code": 0, "uc": uc, "shot": shot, "how": how,
                "student_text": stu, "url": rec["url"], "ts": rec["ts"]}

    @staticmethod
    def _next_auto_uc(inbox):
        n = len(_load_jsonl(os.path.join(inbox, "index.jsonl"))) + 1
        while os.path.exists(os.path.join(inbox, "%s.png" % ("auto-%04d" % n))):
            n += 1
        return "auto-%04d" % n

    # ---------- 提交层 ----------

    def _fill(self, selector, coords, text, label):
        if selector:
            try:
                loc = self.page.locator(selector)
                if loc.count() > 0:
                    loc.first.click(timeout=3000)
                    self.page.wait_for_timeout(120)
                    self.page.keyboard.press("Control+A" if sys.platform != "darwin" else "Meta+A")
                    self.page.keyboard.press("Backspace")
                    self.page.keyboard.type(str(text), delay=15)
                    return True, "selector"
            except Exception as exc:
                print("WARN  %s 选择器填写失败：%s；改试坐标" % (label, exc))
        if coords:
            ok, which = _click_and_type(self.page, coords, text, label)
            if ok:
                return True, "coord#%d" % which
        return False, ""

    def _click_submit(self, selector, coords):
        if selector:
            try:
                loc = self.page.locator(selector)
                if loc.count() > 0:
                    loc.first.click(timeout=3000)
                    return True, "selector"
            except Exception as exc:
                print("WARN  提交按钮选择器点击失败：%s；改试坐标" % exc)
        for i, xy in enumerate(coords or [], 1):
            try:
                self.page.mouse.click(float(xy[0]), float(xy[1]))
                return True, "coord#%d" % i
            except Exception as exc:
                print("WARN  提交按钮候选 #%d 失败：%s" % (i, exc))
        return False, ""

    def _log(self, rec):
        _append_jsonl(os.path.join(self.work, SUBMITLOG), rec)

    def submit(self, uc):
        """过闸 → 学号一致 → 填分 → 只点一次 → 等翻页信号 → submitlog。

        返回 {"ok", "code", "hold"?, "status"?, ...}；code=4 表示被拦或需人工处理。
        """
        uc = _norm(uc)
        t = self.ad.get("timing") or {}
        sel = self.ad.get("selectors") or {}
        acts = self.ad.get("actions") or {}
        if not uc:
            return {"ok": False, "code": 4, "hold": "NO_UC", "msg": "缺 --uc"}
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")

        # 1) 闸门：没过闸绝不交
        recs = [r for r in suite._load(self.work) if r.get("uc") == uc]
        st, sc, why = suite.verdict_of(recs)
        if st != "READY":
            return {"ok": False, "code": 4, "hold": "NOT_READY", "uc": uc,
                    "msg": "%s %s（%s）—— 不提交。先补 B 轮或裁 C 轮。" % (uc, st, why)}

        # 2) 幂等：同一 uc 已提交过 / 上次结果未确认 → 拒绝，绝不重点
        for r in _load_jsonl(os.path.join(self.work, SUBMITLOG)):
            if r.get("uc") == uc and r.get("status") in ("OK", "UNKNOWN"):
                return {"ok": False, "code": 4, "hold": "ALREADY_SUBMITTED", "uc": uc,
                        "msg": "%s 已有提交记录（status=%s，%s）。连点两次会让下一份报「步骤1分数有误」，拒绝重复提交。"
                               % (uc, r.get("status"), r.get("ts"))}

        tags = {}
        for r in recs:
            if r.get("pass") in ("C", "A") and r.get("tags"):
                tags = r["tags"]
        detail = " ".join("%s:%g" % (k, float(v)) for k, v in
                          sorted(tags.items(), key=lambda x: str(x[0])))

        # 3) 学号一致：提交前最后一道保险
        guard = "skipped"
        cur_stu = None
        sid_sel = sel.get("student_id")
        if sid_sel:
            cur_stu = self._read_sid()
            if cur_stu is None:
                return {"ok": False, "code": 4, "hold": "STUDENT_ID_NOT_FOUND", "uc": uc,
                        "msg": "页面上读不到学号（%s），不敢交。" % sid_sel}
            if _norm(cur_stu) != uc:
                return {"ok": False, "code": 4, "hold": "STUDENT_MISMATCH", "uc": uc,
                        "msg": "页面上是「%s」，账本里是「%s」—— 不是同一份卷，拒绝提交。"
                               % (cur_stu, uc)}
            guard = "ok"

        before = self._shot("%s_%s_before.png" % (_safe_name(uc), ts))

        # 4) 填分
        ok, how_in = self._fill(sel.get("score_input"), acts.get("input"), "%g" % sc, "得分")
        if not ok:
            self._log({"ts": _now(), "uc": uc, "score": float(sc), "status": "FAIL",
                       "stage": "fill_score", "shots": {"before": before}})
            return {"ok": False, "code": 4, "hold": "SCORE_INPUT_NOT_FOUND", "uc": uc,
                    "msg": "找不到得分输入框，未提交。"}

        # 明细框：配了就必须填成功；没配就跳过
        if sel.get("detail_input") or acts.get("detail"):
            ok2, _ = self._fill(sel.get("detail_input"), acts.get("detail"), detail, "明细")
            if not ok2:
                self._log({"ts": _now(), "uc": uc, "score": float(sc), "status": "FAIL",
                           "stage": "fill_detail", "shots": {"before": before}})
                return {"ok": False, "code": 4, "hold": "DETAIL_INPUT_NOT_FOUND", "uc": uc,
                        "msg": "明细框未命中，未提交。"}

        self.page.wait_for_timeout(int(t.get("settle_ms", 300)))
        filled = self._shot("%s_%s_filled.png" % (_safe_name(uc), ts))

        # 5) 提交：只点一次
        clicked, how_btn = self._click_submit(sel.get("submit_btn"), acts.get("submit"))
        if not clicked:
            self._log({"ts": _now(), "uc": uc, "score": float(sc), "status": "FAIL",
                       "stage": "click_submit", "shots": {"before": before, "filled": filled}})
            return {"ok": False, "code": 4, "hold": "SUBMIT_BUTTON_NOT_FOUND", "uc": uc,
                    "msg": "没有可用的提交按钮，未提交。"}

        self.page.wait_for_timeout(int(t.get("after_submit_ms", 1200)))
        after = self._shot("%s_%s_after.png" % (_safe_name(uc), ts))

        # 6) 等翻页信号：学号变了才算交上了
        verified = None
        next_uc = None
        note = ""
        status = "OK"
        if sid_sel:
            vto = int(t.get("verify_timeout_ms", 10000))
            deadline = time.time() + vto / 1000.0
            changed = False
            while time.time() < deadline:
                now = self._read_sid()
                if _norm(now) != _norm(cur_stu):
                    changed = True
                    next_uc = now
                    break
                self.page.wait_for_timeout(250)
            if changed:
                verified = True
                if next_uc is None:
                    note = "学号已清空：可能已交完或暂时无阅卷任务"
            else:
                verified = False
                status = "UNKNOWN"
                note = "提交后学号未变化：可能未翻页/无下一份——看 after 截图人工核对，勿重复提交"
            after = self._shot("%s_%s_after.png" % (_safe_name(uc), ts))
        else:
            verified = None
            note = "适配未配置 student_id 选择器：学号一致与翻页未校验，看截图人工核对"

        rec = {"ts": _now(), "uc": uc, "score": float(sc), "status": status,
               "verified": verified, "next_uc": next_uc, "guard": guard,
               "fill": how_in, "click": how_btn, "note": note,
               "shots": {"before": before, "filled": filled, "after": after},
               "url": self.current_url(), "adapter": self.ad.get("id")}
        self._log(rec)
        return {"ok": status == "OK", "code": 0 if status == "OK" else 4,
                "status": status, "uc": uc, "score": float(sc),
                "verified": verified, "next_uc": next_uc,
                "guard": guard, "note": note, "shots": rec["shots"]}


# ================================================================ serve：常驻 + 本地 HTTP

def _session_path(work):
    return os.path.join(work, SESSION)


def _load_session(work):
    p = _session_path(work)
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def _save_session(work, data):
    os.makedirs(work, exist_ok=True)
    with open(_session_path(work), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path.rstrip("/") != "/cmd":
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            res = self.server.owner.call(data.get("cmd") or "", data.get("args") or {})
        except Exception as exc:
            res = {"ok": False, "code": 4, "error": "%s: %s" % (type(exc).__name__, exc)}
        body = json.dumps(res, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):  # 静默
        pass


class _KernelServer:
    """HTTP 线程只负责收命令；页面动作全部排队回主线程执行（sync Playwright 只能主线程用）。"""

    def __init__(self, br, ad, work):
        self.br = br
        self.ad = ad
        self.work = work
        self.q = queue.Queue()
        self.stop_flag = False

    def call(self, cmd, params):
        box = {}
        ev = threading.Event()
        self.q.put((cmd, params, box, ev))
        if not ev.wait(180):
            return {"ok": False, "code": 4, "error": "kernel 无响应"}
        return box.get("result")

    def run_forever(self):
        while not self.stop_flag:
            try:
                cmd, params, box, ev = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                box["result"] = self._exec(cmd, params)
            except Exception as exc:
                box["result"] = {"ok": False, "code": 4,
                                 "error": "%s: %s" % (type(exc).__name__, exc)}
            finally:
                ev.set()
                if cmd == "stop":
                    self.stop_flag = True

    def _exec(self, cmd, params):
        br = self.br
        if cmd == "ping":
            st = probe(br.page, self.ad)
            return {"ok": True, "code": 0, "state": st["state"], "url": st["url"], "title": st["title"]}
        if cmd == "status":
            st = probe(br.page, self.ad)
            cur = br._read_sid()
            return {"ok": True, "code": 0, "state": st["state"], "url": st["url"],
                    "title": st["title"], "student": cur, "adapter": self.ad.get("id"),
                    "hits": st.get("hits")}
        if cmd == "capture":
            r = br.capture(uc=params.get("uc"))
            print("[capture] uc=%s how=%s shot=%s" % (r.get("uc"), r.get("how"), r.get("shot")))
            return r
        if cmd == "submit":
            r = br.submit(params.get("uc") or "")
            print("[submit] %s" % json.dumps(
                {k: r.get(k) for k in ("ok", "code", "status", "uc", "score", "next_uc", "hold", "note")},
                ensure_ascii=False))
            return r
        if cmd == "goto":
            br.goto(params.get("url"))
            st = probe(br.page, self.ad)
            return {"ok": True, "code": 0, "state": st["state"], "url": st["url"]}
        if cmd == "stop":
            return {"ok": True, "code": 0, "msg": "stopping"}
        return {"ok": False, "code": 4, "error": "未知命令: %s" % cmd}


def cmd_serve(args):
    work = args.work
    os.makedirs(work, exist_ok=True)
    sess = _load_session(work) or {}
    ad_id = args.adapter or sess.get("adapter")
    if not ad_id:
        print("ERR 缺 --adapter。可用适配：" + ("、".join(_adapter_ids()) or "（assets/ 下没有 adapter_*.json）"))
        return 4
    ad = _adapter(ad_id)
    url = args.url or sess.get("url")
    if not url:
        print('ERR 还没有阅卷页地址。第一次请带 --url "https://<阅卷页>"，之后记在 work/session.json，不用再给。')
        return 4
    if sess.get("port") and _ping(int(sess["port"])).get("alive"):
        print("ERR 已经有一个 serve 在跑（pid=%s port=%s）。先 stop，或换一个 --work。"
              % (sess.get("pid"), sess.get("port")))
        return 4
    profile = os.path.expanduser(args.profile or sess.get("profile") or DEFAULT_PROFILE)
    br = Browser(ad, work, url=url, profile=profile, channel=args.channel,
                 cdp=args.cdp, headless=args.headless, timeout=args.timeout)
    print("正在启动浏览器（%s）..." % (("接管 CDP: " + args.cdp) if args.cdp else ("profile: " + profile)))
    try:
        br.open()
    except Exception as exc:
        print("ERR 启动浏览器/打开页面失败：%s: %s" % (type(exc).__name__, exc))
        try:
            br.close()
        except Exception:
            pass
        return 4
    st = probe(br.page, ad)
    print("登录态：%s  (%s)" % (st["state"], st["url"]))
    if st["state"] == "LOGIN_REQUIRED":
        wait_s = args.wait_login or int((ad.get("auth") or {}).get("wait_login_sec") or 300)
        print("NEED_LOGIN  请在弹出的 Edge 窗口里完成登录（扫码/验证码均可）。")
        print("            每 2 秒检查一次，最多等 %d 秒；登录成功自动继续。" % wait_s)
        deadline = time.time() + wait_s
        while time.time() < deadline:
            br.page.wait_for_timeout(2000)
            st = probe(br.page, ad)
            if st["state"] != "LOGIN_REQUIRED":
                break
        if st["state"] == "LOGIN_REQUIRED":
            print("HOLD 等待登录超时（%ds）。浏览器已关闭，重跑 serve 再来。" % wait_s)
            br.close()
            return 4
        print("登录成功：%s" % st["state"])
    elif st["state"] == "UNKNOWN":
        print("WARN 无法自动判断登录态（适配里没配 ready_markers / selectors）。"
              "如果当前是登录页，请先在窗口里登录；否则继续。")

    srv = _KernelServer(br, ad, work)
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), _Handler)
    httpd.daemon_threads = True
    httpd.owner = srv
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
    sess.update({"adapter": ad_id, "url": url, "profile": profile, "cdp": args.cdp,
                 "port": port, "pid": os.getpid(), "running": True,
                 "started_at": _now(), "login_state": st["state"]})
    sess.pop("stopped_at", None)
    _save_session(work, sess)
    print("SERVING  port=%d  adapter=%s  work=%s" % (port, ad_id, work))
    print("         单步命令：status / capture / submit --uc <学号> / stop（都要带 --work %s）" % work)
    try:
        srv.run_forever()
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，停止。")
    finally:
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass
        br.close()
        sess["running"] = False
        sess.pop("port", None)
        sess.pop("pid", None)
        sess["stopped_at"] = _now()
        _save_session(work, sess)
        print("STOPPED")
    return 0


# ================================================================ 客户端（单步命令）

def _call(work, cmd, params=None, timeout=240):
    sess = _load_session(work) or {}
    port = sess.get("port")
    if not port:
        hint = "" if sess.get("url") else ' --url "https://<阅卷页>"'
        print("ERR 没有正在运行的 online_browser serve（work/session.json 里没有 port）。")
        print("    先在另一个终端运行：")
        print("    python scripts/online_browser.py serve --work %s --adapter %s%s"
              % (work, sess.get("adapter") or "<平台id>", hint))
        return None
    req = urllib.request.Request(
        "http://127.0.0.1:%s/cmd" % port,
        data=json.dumps({"cmd": cmd, "args": params or {}}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with _opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as exc:
        print("ERR 连不上 serve（port=%s）：%s。它可能已经退出了，重新 serve。" % (port, exc))
        return None


def _ping(port):
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:%s/cmd" % port,
            data=json.dumps({"cmd": "ping", "args": {}}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with _opener.open(req, timeout=3) as r:
            return {"alive": True, "resp": json.loads(r.read().decode("utf-8"))}
    except Exception:
        return {"alive": False}


def cmd_status(args):
    r = _call(args.work, "status")
    if r is None:
        return 4
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 4


def cmd_capture(args):
    r = _call(args.work, "capture", {"uc": args.uc})
    if r is None:
        return 4
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 4


def cmd_submit(args):
    r = _call(args.work, "submit", {"uc": args.uc})
    if r is None:
        return 4
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if (r.get("ok") and r.get("code", 0) == 0) else 4


def cmd_stop(args):
    r = _call(args.work, "stop", timeout=30)
    if r is None:
        return 4
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 4


# ================================================================ doctor

def cmd_doctor(args):
    try:
        import playwright  # noqa: F401
    except Exception:
        print("ERR 未安装 Playwright：python -m pip install playwright")
        return 4
    sess = (_load_session(args.work) if args.work else None) or {}
    ad_id = args.adapter or sess.get("adapter")
    if not ad_id:
        print("ERR 缺 --adapter。可用适配：" + ("、".join(_adapter_ids()) or "（assets/ 下没有 adapter_*.json）"))
        return 4
    ad = _adapter(ad_id)
    url = args.url or sess.get("url")
    if not url:
        print('ERR 需要阅卷页地址：--url "https://<阅卷页>"')
        return 4
    profile = os.path.expanduser(args.profile or sess.get("profile") or DEFAULT_PROFILE)
    print("doctor：adapter=%s  profile=%s" % (ad_id, profile))
    br = Browser(ad, args.work or os.getcwd(), url=url, profile=profile,
                 channel=args.channel, cdp=args.cdp, headless=args.headless, timeout=args.timeout)
    t0 = time.time()
    try:
        br.open()
        st = probe(br.page, ad)
    except Exception as exc:
        print("ERR 打开浏览器/页面失败：%s: %s" % (type(exc).__name__, exc))
        try:
            br.close()
        except Exception:
            pass
        return 4
    print("耗时 %.1fs   url=%s   title=%s" % (time.time() - t0, st["url"], st["title"]))
    print("登录态：%s" % st["state"])
    print("  命中 login: %s" % (st["hits"]["login"] or "-"))
    print("  命中 ready: %s" % (st["hits"]["ready"] or "-"))
    if st["state"] == "READY":
        print("OK  登录态有效，可以直接 serve。")
    elif st["state"] == "LOGIN_REQUIRED":
        print("NEED_LOGIN  登录态无效/未登录：直接 serve，它会在窗口里等你登录。")
    else:
        print("WARN  无法判断登录态：适配缺 ready_markers（可在 adapter 的 selectors / auth.ready_markers 里补）。")
    br.close()
    return 0 if st["state"] in ("READY", "UNKNOWN") else 4


# ================================================================ selftest（本地 mock 阅卷页）

_MOCK_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="200">'
             '<rect width="320" height="200" fill="#fff" stroke="#333"/>'
             '<text x="16" y="110" font-size="24">2Na + Cl2 = 2NaCl</text></svg>')

_MOCK_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>模拟阅卷</title></head>
<body>
  <div>学生：<span id="stu">__STU__</span> 第20题</div>
  <img id="answer" src="/answer.svg" width="320" height="200">
  <div><input id="score" placeholder="得分"><input id="detail" placeholder="明细"></div>
  <button id="submit" onclick="doSub()">提交分数</button>
  <div id="msg"></div>
  <script>
  function doSub() {
    const s = document.getElementById('score').value.trim();
    const msg = document.getElementById('msg');
    if (!s) { msg.textContent = '请输入分数'; return; }
    fetch('/api/submit', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({uc: document.getElementById('stu').textContent.trim(),
                            score: s,
                            detail: document.getElementById('detail').value})})
      .then(r => r.json()).then(j => {
        if (!j.ok) { msg.textContent = j.msg || '提交失败'; return; }
        if (j.next === null) {
          document.getElementById('stu').textContent = '';
          msg.textContent = '暂时无阅卷任务';
        } else {
          document.getElementById('stu').textContent = j.next;
          document.getElementById('score').value = '';
          document.getElementById('detail').value = '';
          msg.textContent = '已提交';
        }
      });
  }
  </script>
</body></html>"""

_MOCK_LOGIN = """<!doctype html>
<html><head><meta charset="utf-8"><title>登录</title></head>
<body><h1>扫码登录</h1><p>账号登录</p></body></html>"""


class _MockState:
    def __init__(self):
        self.students = ["S001", "9002"]
        self.idx = 0
        self.flip = True      # 提交后是否翻到下一份
        self.subs = []
        self.lock = threading.Lock()


class _MockHandler(BaseHTTPRequestHandler):
    def _send(self, body, ctype):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        st = self.server.state
        path = self.path.split("?", 1)[0]
        if path == "/review":
            with st.lock:
                cur = st.students[st.idx] if st.idx < len(st.students) else ""
            self._send(_MOCK_PAGE.replace("__STU__", cur), "text/html; charset=utf-8")
        elif path == "/login":
            self._send(_MOCK_LOGIN, "text/html; charset=utf-8")
        elif path == "/answer.svg":
            self._send(_MOCK_SVG, "image/svg+xml")
        else:
            self.send_error(404)

    def do_POST(self):
        st = self.server.state
        if self.path != "/api/submit":
            self.send_error(404)
            return
        n = int(self.headers.get("Content-Length") or 0)
        data = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        with st.lock:
            cur = st.students[st.idx] if st.idx < len(st.students) else None
            if cur is None or data.get("uc") != cur:
                res = {"ok": False, "msg": "不是当前学生"}
            else:
                st.subs.append({"uc": data.get("uc"), "score": data.get("score"),
                                "detail": data.get("detail")})
                if st.flip and st.idx + 1 < len(st.students):
                    st.idx += 1
                    nxt = st.students[st.idx]
                elif st.flip:
                    st.idx = len(st.students)
                    nxt = None
                else:
                    nxt = cur      # 模拟「提交后不翻页」
                res = {"ok": True, "next": nxt}
        body = json.dumps(res, ensure_ascii=False).encode("utf-8")
        self._send(body, "application/json; charset=utf-8")

    def log_message(self, fmt, *args):
        pass


class _MockServer:
    def __init__(self):
        self.state = _MockState()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        self.httpd.daemon_threads = True
        self.httpd.state = self.state
        self.port = self.httpd.server_address[1]

    def start(self):
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        return self

    def url(self, path):
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def stop(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


def selftest():
    tmp = tempfile.mkdtemp(prefix="zhumo_ob_selftest_")
    ok = total = 0

    def chk(name, cond, detail=""):
        nonlocal ok, total
        total += 1
        ok += 1 if cond else 0
        print("%s %-30s %s" % ("PASS" if cond else "FAIL", name, str(detail)[:70]))

    mock = _MockServer().start()
    br = None
    try:
        work = os.path.join(tmp, "work")
        rp = os.path.join(tmp, "rubric_mock.json")
        with open(rp, "w", encoding="utf-8") as f:
            json.dump({"id": "mock_bio", "subject": "bio", "driver": "rule", "total": 12,
                       "blanks": [{"id": "1", "max": 6, "type": "numeric", "value": 6},
                                  {"id": "2", "max": 6, "type": "numeric", "value": 6}]}, f)
        suite.cmd_init(work, rp)
        suite.cmd_put(work, "S001", "A", 10, tags={"1": 6, "2": 4})
        suite.cmd_put(work, "S001", "B", 10, tags={"1": 6, "2": 4})
        ad = {
            "id": "mock", "name": "模拟阅卷页", "mode": "dom",
            "viewport": [1200, 800],
            "selectors": {"answer_img": "#answer", "student_id": "#stu",
                          "score_input": "#score", "detail_input": "#detail",
                          "submit_btn": "#submit"},
            "actions": {"input": [[10, 10]], "submit": [[10, 10]], "clip": [0, 0, 100, 100]},
            "auth": {"login_markers": ["url:login", "text:扫码登录"],
                     "ready_markers": ["selector:#score", "selector:#stu"],
                     "wait_login_sec": 5},
            "timing": {"settle_ms": 150, "after_submit_ms": 200, "verify_timeout_ms": 900},
            "fallback": "dom",
        }
        br = Browser(ad, work, url=mock.url("/review"), profile=os.path.join(tmp, "profile"),
                     headless=True)
        br.open()
        st = probe(br.page, ad)
        chk("mock 阅卷页判定 READY", st["state"] == "READY", st["state"])
        cap = br.capture()
        chk("capture 取到学号 S001", cap.get("uc") == "S001", cap.get("uc"))
        chk("capture 用选择器截到答案图",
            cap.get("how") == "selector" and os.path.isfile(cap.get("shot", "")), cap.get("how"))

        br.goto(mock.url("/login"))
        chk("登录页判定 LOGIN_REQUIRED", probe(br.page, ad)["state"] == "LOGIN_REQUIRED")
        br.goto(mock.url("/review"))

        suite.cmd_put(work, "9002", "A", 12, tags={"1": 6, "2": 6})
        r = br.submit("9002")
        chk("未过闸(WAIT)被拦", (not r.get("ok")) and r.get("hold") == "NOT_READY", r.get("hold"))

        suite.cmd_put(work, "S999", "A", 12, tags={"1": 6, "2": 6})
        suite.cmd_put(work, "S999", "B", 12, tags={"1": 6, "2": 6})
        r = br.submit("S999")
        chk("学号不一致被拦", (not r.get("ok")) and r.get("hold") == "STUDENT_MISMATCH", r.get("hold"))
        chk("被拦时平台没收到提交", len(mock.state.subs) == 0, len(mock.state.subs))

        r = br.submit("S001")
        chk("S001 提交成功(OK)", r.get("ok") and r.get("status") == "OK", r.get("status"))
        chk("提交后翻到下一份 9002", r.get("next_uc") == "9002", r.get("next_uc"))
        chk("平台收到 10 分", any(s["uc"] == "S001" and s["score"] == "10" for s in mock.state.subs),
            mock.state.subs)
        slog = os.path.join(work, SUBMITLOG)
        chk("submitlog 已留痕", os.path.isfile(slog) and "S001" in open(slog, encoding="utf-8").read())

        r = br.submit("S001")
        chk("同卷重复提交被拒", (not r.get("ok")) and r.get("hold") == "ALREADY_SUBMITTED", r.get("hold"))

        # 不翻页场景：9002 过闸，但 mock 不翻页 → UNKNOWN，且之后不许再点
        suite.cmd_put(work, "9002", "B", 12, tags={"1": 6, "2": 6})
        mock.state.flip = False
        r = br.submit("9002")
        chk("不翻页 → UNKNOWN", (not r.get("ok")) and r.get("status") == "UNKNOWN", r.get("status"))
        chk("UNKNOWN 后重复提交被拒", br.submit("9002").get("hold") == "ALREADY_SUBMITTED")
        chk("平台只收到 1 次 9002", sum(1 for s in mock.state.subs if s["uc"] == "9002") == 1,
            len(mock.state.subs))

        # 无 selectors 的适配（只有坐标）→ capture 走 clip 兜底
        # （Playwright sync API 同线程起第二个实例会报 asyncio loop，所以这里换 ad 复用同一个 br）
        ad2 = {"id": "mock2", "name": "无选择器", "viewport": [1200, 800],
               "actions": {"input": [[10, 10]], "submit": [[10, 10]], "clip": [0, 0, 300, 200]},
               "auth": {"login_markers": ["url:login"]}, "timing": {"settle_ms": 100}}
        saved_ad = br.ad
        br.ad = ad2
        try:
            c2 = br.capture()
        finally:
            br.ad = saved_ad
        chk("无选择器 → clip 兜底 + auto uc",
            c2.get("how") == "clip" and str(c2.get("uc", "")).startswith("auto-"), c2.get("uc"))
    finally:
        if br is not None:
            try:
                br.close()
            except Exception:
                pass
        mock.stop()

    print("\n自测 %d/%d 通过" % (ok, total))
    return 0 if ok == total else 1


# ================================================================ 入口

def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="zhumo 线上内核：常驻浏览器 + 单步 capture/submit")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="常驻：开 Edge、验登录、等单步命令")
    s.add_argument("--work", required=True)
    s.add_argument("--adapter", default=None, help="平台适配 id（如 zhixue / yjzhixue）或 adapter json 路径；首次必给，之后记在 session.json")
    s.add_argument("--url", default=None, help="阅卷页地址（首次给，之后记在 work/session.json）")
    s.add_argument("--profile", default=None)
    s.add_argument("--channel", default="msedge")
    s.add_argument("--cdp", default=None, help="接管已开的 Edge/Chromium：http://127.0.0.1:9222")
    s.add_argument("--headless", action="store_true")
    s.add_argument("--port", type=int, default=0, help="本地控制端口（默认 0=自动挑）")
    s.add_argument("--timeout", type=int, default=30)
    s.add_argument("--wait-login", type=int, default=0, help="等登录秒数（默认取 adapter auth.wait_login_sec 或 300）")
    s.set_defaults(func=cmd_serve)

    p = sub.add_parser("status", help="看登录态 + 当前卷学号")
    p.add_argument("--work", required=True)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("capture", help="截当前这份卷 → work/inbox/<uc>.png")
    p.add_argument("--work", required=True)
    p.add_argument("--uc", default=None, help="不给就取页面学号（没配 student_id 选择器则 auto-0001）")
    p.set_defaults(func=cmd_capture)

    p = sub.add_parser("submit", help="过闸 + 学号一致 → 填分 → 点一次提交 → 验翻页")
    p.add_argument("--work", required=True)
    p.add_argument("--uc", required=True)
    p.set_defaults(func=cmd_submit)

    p = sub.add_parser("stop", help="停掉常驻 serve")
    p.add_argument("--work", required=True)
    p.set_defaults(func=cmd_stop)

    p = sub.add_parser("doctor", help="环境 + 登录态体检（临时开一次浏览器，不常驻）")
    p.add_argument("--adapter", default=None, help="平台适配 id（如 zhixue / yjzhixue）或 adapter json 路径")
    p.add_argument("--url", default=None)
    p.add_argument("--work", default=None)
    p.add_argument("--profile", default=None)
    p.add_argument("--channel", default="msedge")
    p.add_argument("--cdp", default=None)
    p.add_argument("--headless", action="store_true")
    p.add_argument("--timeout", type=int, default=30)
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("selftest", help="本地 mock 阅卷页全流程自测（不碰真平台）")
    p.set_defaults(func=lambda a: selftest())

    args = ap.parse_args()
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())