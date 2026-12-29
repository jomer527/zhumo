# 五岳阅卷（阅小二）平台适配（online 专属）

> 平台：**五岳阅卷**（常用名：**阅小二**），阅卷页域名 `www.haoyuejuan.com`（`https://www.haoyuejuan.com/yuejuan/#/reading`）。
> 历史文档里写的「好阅卷」经确认就是这个网站（`haoyuejuan.com`）；旧记录保留原文，不追改，新文档统一叫「五岳阅卷（阅小二）」。
> 适用：在五岳阅卷「正在评卷」页做一题 × 多份的线上批改。通用协议见 `references/online_adapter_guide.md`；本文件只记这个平台已验证的页面锚点和可复用范围。
> 验证记录：2026-12-24～25，湖南 T8 联考生物第 17 题，600 份线上批改与回评。

## 一、以后还能不能用

**能复用的是平台层，不是 Q17 的分数规则。**

| 层 | 内容 | 换题 / 换考试是否可用 |
|---|---|---|
| 平台适配（本文件） | 密号、正在评卷 `n / N`、题图、得分输入框 `input[placeholder*="满分"]`、分数回显 `.rawSoce`、提交按钮 `button.btnSubmit`、平均分、评卷历史结构 | 同一平台、同一页面版式下可用；页面改版要重新核对锚点 |
| 通用协议 | `state()` / `submit(score)` 返回结构、分阶段错误、只点一次、等密号变化 | 可用，换平台也不变 |
| 题目专属 | 满分、rubric、评分标准、判分阈值、空位结构 | **不可复用**，每道题另给 |

- `scripts/q17_fast_submit.js` 是 Q17 的 **12 分专用版**（硬编码 `满分12分` 与 `0..12`），保留作 12 分题快捷入口与历史兼容。
- **同平台新题用通用版** `scripts/wuyue_fast_submit.js`：`wuyueState()` / `wuyueSubmit(score)`，满分自动从输入框 placeholder「满分 N 分」读取；不同满分的题不用改代码。
- 页面改版（输入框、回显、提交按钮或进度文案变了）→ 不猜选择器，停下按 `online_adapter_guide.md` 重新找锚点。

## 二、已验证页面锚点（2026-12-24～25）

| 用途 | 锚点 / 文本 |
|---|---|
| 当前密号 | 正文 `密号：<数字>` |
| 当前进度 | 正文 `正在评卷：n / N` |
| 当前题图 | `img` 中 `naturalWidth >= 800` 且显示宽度 `> 200` 的那张；取 `currentSrc`/`src` |
| 得分输入框 | `input[placeholder*="满分"]`，页面实例为 `placeholder="满分12分"` |
| 分数回显 | `.rawSoce` |
| 平均分 | 正文 `平均分 <数值>` |
| 提交按钮 | `button.btnSubmit` |
| 评卷历史 | 任务完成后点「评卷历史」；页面可能有多个 `.el-dialog`，要取**包含 `.el-pager` 分页器**的那个弹窗 |
| 回评 | 历史表按密号找到行 → 点该行「回评」→ 确认顶部「正在回评」且密号一致 → 填总分、核对回显 → 提交 → 点「取消回评」退出 |

## 三、通用接口：`wuyueState()` / `wuyueSubmit(score)`

在 `omni_device_use` 的持久 JS REPL 中加载 `scripts/wuyue_fast_submit.js`（需先绑定当前 `tab`，且页面已打开五岳阅卷「正在评卷」页）。只做取态、填分、核对、提交、等翻页；**不做识别、不做判分、不用本地 OCR**。

- `wuyueState()` 返回 `{pid, index, total, url, input, raw, avg, max, hasSubmit}`
  - `pid`：当前密号；
  - `index / total`：当前序号 / 总份数；
  - `url`：当前题图 URL；
  - `input`：得分输入框当前值；`raw`：页面 `.rawSoce` 回显值；
  - `avg`：页面平均分；
  - `max`：从输入框 placeholder「满分 N 分」解析出的本题满分；
  - `hasSubmit`：提交按钮 `button.btnSubmit` 是否存在。
- `wuyueSubmit(score)`：先校验非负整数且不超过 `max` → 取 `before` 快照 → 填分 → 等 150ms 回读 `input` 与 `raw` 都等于目标分 → 只点一次 `button.btnSubmit` → 每 250ms 查一次、最多 32 次（约 8 秒）直到密号变化。
  - 成功：`{ok:true, submitted:{pid, score, max}, next:{...}}`
  - 失败：`{ok:false, stage:'validate'|'before'|'fill'|'verify'|'click'|'after_click', ...}`
  - `verify`：分数没填对，**尚未提交**，可停下修正；
  - `after_click`：已经点过提交但没确认翻页，**禁止自动重交**，先看当前密号/页面截图/评卷历史，人工确认。
  - `before` 里常见错误：`no paper id`、`score input / full-score placeholder not found` —— 说明不在「正在评卷」页或页面改版，停下核对。

### 典型调用

```js
st = await wuyueState()
// 确认 hasSubmit === true、max 等于本题满分；模型直接看 st.url 对应原图判分
res = await wuyueSubmit(总分)
```

## 四、接同平台新题时的验收

1. 先登录并打开五岳阅卷「正在评卷」页，加载 `scripts/wuyue_fast_submit.js`；
2. 连续调用 `wuyueState()` 3 次，确认 `pid`、题图 `url`、`max` 与页面/本题满分一致，`hasSubmit` 为 `true`；
3. 只试交 1 份已核对密号的卷：`wuyueSubmit(score)` 应返回 `ok:true` 且 `next.pid` 已变化；必要时到评卷历史核对最终分；
4. 确认无误后再铺量；每次提交只以当前 `before.pid` 为准，不靠缓存旧进度；
5. 若 `max` 为 `null`、找不到输入框/按钮或页面文案变化，停止并重做锚点，不沿用旧选择器。

## 五、纪律提醒

- 账号、密码、cookie 不写进脚本或文档，不回显；
- 不把识别/OCR/判分写进接口；分数由模型看原图、按该题 rubric 判出后，再由接口提交；
- 回评改分前先核对密号与旧分；只提交一次；提交后按密号在评卷历史确认最终分；
- 旧文档中的「好阅卷」与本文件的「五岳阅卷（阅小二）」指同一平台，遇到旧记录直接按本平台理解。