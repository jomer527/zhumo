// 五岳阅卷（阅小二，www.haoyuejuan.com）页面内快速提交接口（omni_device_use 持久 REPL；不调用本地 OCR）
// 用法：st = await wuyueState()  →  看原图判分  →  res = await wuyueSubmit(总分)
// 平台级通用版：满分自动从 input[placeholder*="满分"] 的「满分N分」读取；Q17 的 12 分专用旧接口见 q17_fast_submit.js。
// 只负责：取密号/题图/满分、填分、校验输入框与 .rawSoce、只点一次提交、等密号变化；分数由模型看原图给出。

wuyueState = async () => await tab.evaluate(String.raw`
  const body = document.body.innerText;
  const pid = body.match(/密号[：:]\s*(\d+)/)?.[1] || null;
  const m = body.match(/正在评卷[：:]\s*(\d+)\s*\/\s*(\d+)/);
  const im = [...document.querySelectorAll('img')].find(i => {
    const r = i.getBoundingClientRect();
    return i.naturalWidth >= 800 && r.width > 200;
  });
  const inp = document.querySelector('input[placeholder*="满分"]');
  const ph = inp ? (inp.getAttribute('placeholder') || '') : '';
  const fm = ph.match(/满分\s*(\d+(?:\.\d+)?)\s*分/);
  return {
    pid,
    index: m ? Number(m[1]) : null,
    total: m ? Number(m[2]) : null,
    url: im ? (im.currentSrc || im.src) : null,
    input: inp ? inp.value : null,
    raw: document.querySelector('.rawSoce, .rawScore')?.innerText?.trim() || null,
    avg: (body.match(/平均分\s*([\d.]+)/) || [])[1] || null,
    max: fm ? Number(fm[1]) : null,
    hasSubmit: !!document.querySelector('button.btnSubmit')
  };
`);

wuyueSubmit = async (score) => {
  const n = Number(score);
  if (!Number.isInteger(n) || n < 0) return { ok: false, stage: 'validate', err: 'score must be a non-negative integer' };

  const before = await wuyueState();
  if (!before.pid) return { ok: false, stage: 'before', err: 'no paper id', before };
  if (before.max == null) return { ok: false, stage: 'before', err: 'score input / full-score placeholder not found', before };
  if (n > before.max) return { ok: false, stage: 'validate', err: 'score must be 0..' + before.max, before };

  const fill = await tab.evaluate(String.raw`
    const inp = document.querySelector('input[placeholder*="满分"]');
    if (!inp) return { ok: false, err: 'score input not found' };
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    inp.focus();
    setter.call(inp, SCORE);
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    inp.dispatchEvent(new Event('change', { bubbles: true }));
    return { ok: true };
  `.replace('SCORE', JSON.stringify(String(n))));
  if (!fill.ok) return { ok: false, stage: 'fill', err: fill.err, before };

  await new Promise(r => setTimeout(r, 150));
  const mid = await wuyueState();
  if (String(mid.input) !== String(n) || String(mid.raw) !== String(n)) {
    return { ok: false, stage: 'verify', err: 'score field mismatch, not submitted', target: n, mid };
  }

  const click = await tab.evaluate(String.raw`
    const btn = document.querySelector('button.btnSubmit');
    if (!btn) return { ok: false, err: 'submit button not found' };
    btn.click();
    return { ok: true };
  `);
  if (!click.ok) return { ok: false, stage: 'click', err: click.err, mid };

  let after = null;
  for (let i = 0; i < 32; i++) {
    await new Promise(r => setTimeout(r, 250));
    after = await wuyueState();
    if (after.pid && after.pid !== before.pid) {
      return { ok: true, submitted: { pid: before.pid, score: n, max: before.max }, next: after };
    }
  }
  return { ok: false, stage: 'after_click', err: 'page did not advance; inspect before retry', before, mid, after };
};