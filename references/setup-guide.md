# 环境配置与功能降级指南

本 Skill 是本地 Python 工具集：核心判分只用 Python 标准库；PDF 切图、涂卡识别、批注卷生成另需 PyMuPDF、Pillow、NumPy；线上平台自动提交另需 Playwright + 本机 Edge + 已登录的阅卷页。无 API Key、无 MCP 配置。

## 依赖清单

| 依赖 id | 类型 | 必需 | 支撑功能 | 检查方式 | 降级 |
|---|---|---|---|---|---|
| `python-runtime` | runtime | 是 | 判分核、账本、评分标准与框位、切图、涂卡、输出 | `python scripts/check_environment.py` | 见下方功能降级表 |
| PyMuPDF（pip 包 `pymupdf`） | runtime 可选库 | 否 | PDF 渲染、切图、涂卡扫描、批注 PDF | `check_environment.py` 的 `pymupdf` 项 | 改用图片裁图、手填答案串、只出文本 |
| Pillow（pip 包 `pillow`） | runtime 可选库 | 否 | PNG/JPG 处理、批注叠图 | `check_environment.py` 的 `pillow` 项 | 不出图，保留文本结果 |
| NumPy（pip 包 `numpy`） | runtime 可选库 | 否 | 涂卡灰度统计、图像阵列运算 | `check_environment.py` 的 `numpy` 项 | 手填答案串 |
| Playwright + Edge（`pip install playwright` + 系统 Edge） | runtime 可选库 | 否 | `online_submit.py` / `online_browser.py` 自动填分并提交 | `check_environment.py` 的 `playwright` 项 | 用 `online.py commit` 打印得分/明细，人工在阅卷页提交 |

线上平台提交可选 `scripts/online_submit.py`（单份，基于本机 Edge + Playwright 的浏览器提交助手）或 `scripts/online_browser.py`（常驻线上内核：`serve` 起一次浏览器，`capture` / `submit` 单步驱动）——两者都需要 `pip install playwright` 与本机已登录的阅卷页。未安装 Playwright 时仍可本地判分并输出单份成绩与提交清单，由操作者在平台页面手动提交或回评。

## 安装步骤（Windows / macOS / Linux 通用）

1. 从官方渠道安装 Python 3.9 或更高版本：https://www.python.org/downloads/ （官方主页 https://www.python.org/ ，文档 https://docs.python.org/3/ ）。Windows 安装时勾选 `Add python.exe to PATH`。
2. 在命令行安装 PDF/图像可选库：
   ```bash
   python -m pip install pymupdf pillow numpy
   ```
3. 如需线上自动提交，再安装浏览器自动化库（使用本机 Edge，不需要另外下载浏览器）：
   ```bash
   python -m pip install playwright
   ```
   首次提交时加 `--yes`（或 `online_browser.py serve`）打开独立登录目录（默认 `~/.workbuddy/zhumo-edge-profile`），在打开的 Edge 窗口手动登录阅卷页；之后复用该目录登录态。
4. 进入本 Skill 目录运行环境检查：
   ```bash
   python scripts/check_environment.py
   ```
5. 验证核心判分：
   ```bash
   python scripts/grader.py selftest
   ```

## 验证与状态

`check_environment.py` 只读、不联网、不读取凭据，输出 `overall` 四种状态：

- `ready`：Python ≥ 3.9 且 `pymupdf`、`PIL`、`numpy`、`playwright` 均可导入 → 直接进入正常流程。
- `partial`：Python 可用，但缺少部分可选库 → 核心判分与评分标准生成可继续，受影响的切图/涂卡/输出/在线提交按降级表处理。
- `needs_setup`：Python 版本低于 3.9 或必需项缺失 → 只按缺失项展示安装步骤，完成后重检。
- `unavailable`：Runtime 异常且无安全降级 → 停止相关功能并说明恢复步骤。

## 权限、存储、轮换与撤销

- **权限**：只需要读取用户提供的 PDF/图片与当前工作目录读写权限；不需要管理员权限，不访问用户主目录以外的文件。
- **凭据**：核心判分不需要任何 Token、API Key 或账号。线上提交助手只用本机 Edge 的登录态（保存在 `--profile` 指定的独立目录中）；脚本不读取、不导出、不回显 Cookie/密码/Token，也不代用户登录。
- **存储**：无凭据存储；登录态由浏览器配置目录自行管理。
- **轮换 / 撤销**：在浏览器中退出平台登录或删除 `--profile` 目录即可撤销线上登录态；卸载可选库：`python -m pip uninstall pymupdf pillow numpy playwright`；移除本 Skill 即撤销全部功能。

## 功能降级矩阵

| 功能 | 失败条件 | 降级方式 | 用户补充 | 限制与证据标签 | 恢复方式 | 停止条件 |
|---|---|---|---|---|---|---|
| grade | Python 缺失或 < 3.9 | 停止判分，不给分 | 安装 Python 3.9+ | 无安全降级；未验证 | 安装后重检 | Python 不可用 |
| rubric-geometry | 依赖缺失或输入文件读不了 | 人工核对，不出自检 | 补齐文件与依赖 | 未完成运行验证；未验证 | 重跑对应脚本 | 无数据且无法人工核对 |
| paper-split | 缺 PyMuPDF/Pillow/NumPy 或 PDF 打不开 | 改用手动裁图（JPG/PNG） | 上传裁图或安装依赖 | 无自动切图与质检；未验证 | `pip install pymupdf pillow numpy` 后重检 | 无依赖且无图 |
| choice-scan | 缺 PyMuPDF/NumPy 或版式无定位块 | 用户手填每份答案串 | 提供答案串或涂卡图 | 无法自动质检，人工抽查；未验证 | 安装依赖后重跑 | 无数据且无法人工识别 |
| output | 缺 PyMuPDF/Pillow 或字体缺失 | 只出成绩单 Markdown/CSV | 安装依赖或确认纯文本 | 无批注 PDF，文本完整；未验证 | 安装后重跑 output.py | 必须批注 PDF 且依赖不可用 |
| online-submit | 缺 Playwright / Edge / 登录态，或页面改版 | 用 `online.py commit` 打印得分与明细，人工在阅卷页提交 | 登录阅卷页并按页面手动提交 | 不能自动提交，需人工核对；未验证 | `pip install playwright` 后重跑 `online_submit.py` / 重启 `online_browser.py serve`；页面改版则更新适配坐标 / 选择器 | 无法登录或页面结构不可用且不能人工提交 |

## 常见问题

- **PyMuPDF 导入失败**：确认安装的是 `pymupdf`（新版模块名为 `pymupdf`，旧导入名 `fitz` 也可用）。
- **批注 PDF 中文缺字**：检查系统字体（本 Skill 默认使用 Windows 黑体 `msyhbd.ttc`/`simsun.ttc`）；缺失时改用文本成绩单，或在支持该字体的环境运行。
- **线上交分**：先在本地判出单份成绩，用 `online_submit.py`（单份）或 `online_browser.py`（常驻内核 `serve` → `capture` / `submit`）填入并提交（未装 Playwright 或不想自动提交时，用 `online.py commit` 打印的分数/明细手动提交）；平台失败不影响本地结果，回评改分用 `online.py fix` 留痕。
