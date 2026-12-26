// Q17 好阅卷快速提交接口（在 omni_device_use 的持久 REPL 中加载；不调用本地 OCR）
// 用法：st = await q17State()  →  看原图判分  →  res = await q17Submit(分数)
// 只负责：取密号/题图、填分、校验输入框与 .rawSoce、点击提交、等翻页；分数由模型看原图给出。

q17State = async () => await tab.evaluate(String.raw`
  const body = document.body.innerText;
  const pid = body.match(/密号[：:]\s*(\d+)/)?.[1] || null;
  const m = body.match(/正在评卷[：:]\s*(\d+)\s*\/\s*(\d+)/);
  const im = [...document.querySelectorAll('img')].find(i => {
    const r = i.getBoundingClientRect();
    return i.naturalWidth >= 800 && r.width > 200;
  });
  const inp = document.querySelector('input[placeholder="满分12分"]');
  return {
    pid,
    index: m ? Number(m[1]) : null,
    total: m ? Number(m[2]) : null,
    url: im ? (im.currentSrc || im.src) : null,
    input: inp ? inp.value : null,
    raw: document.querySelector('.rawSoce')?.innerText?.trim() || null,
    avg: (body.match(/平均分\s*([\d.]+)/) || [])[1] || null
  };
`);

q17Submit = async (score) => {
  const n = Number(score);
  if (!Number.isInteger(n) || n < 0 || n > 12) return { ok: false, stage: 'validate', err: 'score must be integer 0..12' };

  const before = await q17State();
  if (!before.pid) return { ok: false, stage: 'before', err: 'no paper id', before };

  const fill = await tab.evaluate(String.raw`
    const inp = document.querySelector('input[placeholder="满分12分"]');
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
  const mid = await q17State();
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
    after = await q17State();
    if (after.pid && after.pid !== before.pid) {
      return { ok: true, submitted: { pid: before.pid, score: n }, next: after };
    }
  }
  return { ok: false, stage: 'after_click', err: 'page did not advance; inspect before retry', before, mid, after };
};