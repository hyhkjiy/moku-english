# Moku English — Style Reference

> 唯一设计事实源。覆盖板端 MaixPy 640×480 触控屏（`device/app/main.py`）、3D 液态引擎暖纸舞台（`device/app/moku3d/moku3d_engine.cpp`）与自托管 Web 复习本（`server/web_ui.py`）。

## Tokens — Colors

| Role | Token | Value | Where it's used |
|---|---|---|---|
| Background (warm paper) | `--bg` / `c["bg"]` | `#FAF6EE` (`rgb(250, 246, 238)`) | 全屏底色、3D 舞台背景、Web 页面底色 |
| Surface | `--surface` / `c["surface"]` | `#F2EBDF` (`rgb(242, 235, 223)`) | 气泡底、顶栏胶囊、次级按钮、表头 |
| Surface pressed | `c["surface_press"]` | `#E4D9C8` (`rgb(228, 217, 200)`) | 板端次级按钮按压反馈 |
| Card | `--card` / `c["card"]` | `#FFFDF8` (`rgb(255, 253, 248)`) | 闪卡卡片、控制面板主体、Web 卡片与弹窗 |
| Border | `--border` / `c["border"]` | `#D8CEC0` (`rgb(216, 206, 192)`) | 所有容器描边、分割线、离线阴影 |
| Primary text | `--ink` / `c["ink"]` | `#18191C` (`rgb(24, 25, 28)`) | 标题、正文、英文短语、Moku 墨色主轮廓 |
| Muted text | `--muted` / `c["muted"]` | `#6C6862` (`rgb(108, 104, 98)`) | 提示文案、副标题、时间戳、本地模式状态点 |
| Dark action | `--charcoal` / `c["charcoal"]` | `#2F3238` (`rgb(47, 50, 56)`) | 板端主行动按钮（语伴闲聊 / 拍物开聊 / 完成）、Web 激活筛选胶囊 |
| Brand / Accent (flame) | `--flame` / `c["flame"]` | `#E26236` (`rgb(226, 98, 54)`) | 唯一强调色：闪卡入口、魂火连胜数字、主提交按钮、离线/待同步指示点 |
| Accent soft | `--flame-soft` / `c["flame_soft"]` | `#F9E6DF` (`rgb(249, 230, 223)`) | 生词徽标底、闪卡捕捉特效腮红 |
| Success | `--sage` / `c["sage"]` | `#369466` (`rgb(54, 148, 102)`) | 已同步状态点、「记住了」按钮、已掌握态 |
| Success soft | `--sage-soft` | `#E1F2EA` | Web 已掌握/在线徽标底 |
| Danger | `--danger` / `c["danger"]` | `#C24844` (`rgb(194, 72, 68)`) | 结束对话、退出文字、Token 错误红点、Web 删除二次确认 |
| Sparkle gold | `c["gold"]` | `#F2B840` (`rgb(242, 184, 64)`) | 捕捉词卡动画星芒（仅装饰特效，不作文本色） |
| White ink | `c["white"]` | `#FFFDF9` (`rgb(255, 253, 249)`) | 深色按钮与徽标上的前景字 |

## Tokens — Typography

- **板端字体**：`/maixapp/share/font/SourceHanSansCN-Regular.otf`（基字号 `28px`）。
  - 闪卡主词：`scale 0.84–1.18`（单行优先，最多 2 行）
  - 气泡 / 字幕：`scale 0.54–0.86`（会话字幕自动缩放与分页，绝不截断单词）
  - 底部大按钮：`scale 0.72–0.80`
  - 顶栏与胶囊：`scale 0.54–0.62`
  - 辅助提示：`scale 0.44–0.52`
- **Web 字体**：`-apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans CJK SC", sans-serif`；代码与路径用 `ui-monospace, SFMono-Regular, Menlo, monospace`。
  - 页标题 `22px`（`-0.02em`），区块标题 `16px`，正文/表格 `14px`，按钮/辅助 `12–13px`，KPI 数字 `28px` 且必须开启 `font-variant-numeric: tabular-nums`。

## Tokens — Spacing & Shapes

- **板端（640×480 2.4 寸屏）**：
  - 外边距 `24px`，顶栏高 `44px`，底部主按钮高 `68px`（≥ 44px 触控安全区），闪卡卡距 `CARD_GAP = 14px`。
  - 边框统一 `2px`（`border` 或 `ink`）；实心直角/轻阴影以适配 MaixPy 轻量绘制。
- **Web 复习本**：
  - 容器最大宽度 `960px`，内边距 `24px 18px 64px`；卡片间距 `12px–14px`，内边距 `16px 18px`。
  - 圆角：卡片/弹窗 `--radius: 12px`，按钮/输入框 `8px`，胶囊/徽标 `999px`；边框统一 `1px solid var(--border)`。

## Components

- **板端顶栏状态点（五态诚实指示）**：绿（`synced`）、橙 + `待同步N`（`pending`）、橙 + `离线`（`offline`）、红 + `Token错`（`auth_error`）、灰（`local_only`）。
- **板端按钮**：高 `68px`，按压态立即可见（`*_press`），主按钮每屏只给 1 个 `--flame` 强调色。
- **板端闪卡**：支持左右跟手滑动、快甩切换与临界阻尼回弹；顶栏右侧提供次级「归档」按钮（与「返回」同高同描边），一键将不需要再复习的卡片收起并平滑切向下一张（同时支持英文语音口令归档）；点「记住了」按三段轻量 SRS（`+1天 → +3天 → +7天 → 彻底掌握`）排期复查并弹出顶部轻提示，仅在当日待复习卡清零时返回桌面放魂火庆祝。
- **桌面 0dB 呼吸词卡与拍物「识别中」反馈**：桌面空闲态气泡每 8 分钟静默轮播一张当日待复习词卡（`词条 · 中文`），点击气泡直跳该张闪卡；拍物识图调用 VLM 期间，3D Moku 自动切 `curious` 姿态且取景平板左上角显示 `--flame` 徽标 `识别中...`。
- **Web 词卡表与话题源标签**：词卡表支持活跃/待复习/已掌握/已归档与类型双筛选、行内归档/取消归档、就地模态框编辑、两步「删除 → 确认删」防误删（3s 自动复位），操作后保持原滚动位置；「练习话题」页以自然中文胶囊区分来源（`Riffle 简报` 使用 `--flame-soft`/`--flame`，`HN 热门` 与 `内置精选` 使用次级灰底，`自定义` 使用鼠尾草绿）。
- **Web Vault 预览**：点击 `.md` 胶囊在当前页模态框只读预览，不跳转新标签页。
- **调试信息折叠**：`curl` 命令、裸 JSON Payload 收进 `<details class="debug-box">`，不污染业务主视图。

## Layout

- **板端固定 `640×480`**：
  - `desk`：顶栏（`0..44`）→ 3D 舞台（`300×260`）→ 气泡（`314..382`）→ 三等分底部大按钮（`396..464`）。
  - `session (audio)`：顶栏 → 3D 舞台（`300×208`）→ 多行自动分页字幕（`256..388`）→ 左提示 + 右「结束对话」。
  - `session (omni)`：顶栏 → 左 3D 侧身 Moku（`240×208`）+ 右实时取景平板（`200×150`）→ 字幕 → 底部操作。
  - `flashcard`：顶栏 → 滑动卡片区（`592×328`，边缘微露相邻卡）→ 三按钮（`聊这个` / `记住了` / `下一张`）。
- **Web 响应式**：单列居中（`max-width: 960px`），KPI 用 `repeat(auto-fit, minmax(150px, 1fr))` 自适应桌面与移动端。

## Do's and Don'ts

- **Do**：用自然中文面向用户命名（`语伴闲聊`、`拍物开聊`、`今日复盘`、`开心 / 犯困 / 融化中`）。
- **Do**：系统状态必须诚实表达（如待同步语速标 `*`、对话记录标明不含全量用户 ASR、离线队列显示待同步条数）。
- **Do**：小幅编辑与 Markdown 查看用模态框就地完成，保持滚动位置不回顶。
- **Don't**：不要在用户可见界面暴露内部技术枚举或协议名（`Audio`、`Omni`、`happy`、`opener_vibe`）。
- **Don't**：不要在 2.4 寸屏堆叠小字段落或卡片套娃；不要把调试用 `curl` / 原始 JSON 放在业务主屏。
- **Don't**：不要为了美化引入与暖纸色板冲突的纯黑/霓虹渐变或外网字体依赖。

## Agent Prompt Guide

修改任何板端 UI（`device/app/main.py`）或 Web UI（`server/web_ui.py`、`tools/moku_studio.py`）前，先读本文件：严格复用表中的暖纸色板、字号层级和中文业务命名，避免引入新颜色或重复样式定义；改完后检查状态切换是否诚实、无滚动/位置抖动。

## Open questions

- `tools/moku_studio.py` 作为本地开发调试台目前使用深色画布辅助看粒子，是否保留深色调试外壳（与业务暖纸屏分层）？建议保留。
- 设备配对页后续可补纯 SVG 二维码（零外网依赖）供板端扫码直连。
