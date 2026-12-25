# Moku English — MVP 方案（V0.1）

> 目标：在 **3–4 天** 内交付一套**零外设、可开源复刻、真机辨识度高**的 V0.1，先稳稳通过 **OpenBMB 火种计划 S2（2027-01-15 截稿）** 初审留板；同时底座结构一步到位，留板后可持续演进为你工位 + 居家真正会天天用的个人英语语伴。

---

## 1. 产品定位与核心闭环

**一句话定位**：把原创液态电子宠物 **Moku** 装进松果 CAM——**白天在工位 0 分贝陪写 + 闪卡轻复习，回家脱手机全双工聊英文 + 拿实物 Show & Tell，聊完自动沉淀中式英语纠错本与明日任务**。

```text
  白天（工位，0 分贝）                 晚上 / 居家（脱手机，3–5 分钟）
  ──────────────────                 ──────────────────────────────────
  全屏 Moku 静默呼吸陪写              点大按钮拉起 MiniCPM-o 5 全双工
  轻触屏幕 → 1 张超大字复习闪卡        聊今日英文话题 / 背面镜头拿实物开聊
  点「记住了」→ Moku cheer 撒花        说得地道→cheer / 卡壳→dizzy给提示
                                      偷说中文→angry催你 / 聊完自动落盘
                └──────────┬──────────┘
                           ▼
             自托管 Server + Web 复习本
       （SQLite + Markdown/Obsidian + 魂火连胜）
```

### 为什么这条路线能打穿「初审留板 + 长期自用 + 开源传播」？
1. **屏幕素质扬长避短**：2.4 寸（48.8 × 36.6 mm，333 PPI）屏绝不拿来硬塞小字文章，而是全屏显示高对比度哑光线条 **Moku** + 底部最多 **1 句超大号英文短语**。
2. **背面镜头有了真用途**：不用强行拍密集文档 OCR；拿起板子对准咖啡杯、键盘、书封面或窗外做 **Show & Tell**，`MiniCPM-o 5` 默认 `512×384` 视频流绰绰有余。
3. **完全命中火种计划硬指标**：
   - 硬件深度参与（触控屏 + 背面镜头 + 双麦 + 扬声器）；
   - 模型驱动真实结果（`MiniCPM-o 5` 实时调工具控制表情 + 写入纠错记录 + `MiniCPM5-15B-A2.5B` 生成复盘与次日情景复习）；
   - 零私有依赖（默认 Demo + 免费 Hacker News 英文话题，扫码配对即用）。

---

## 2. MVP 范围边界

### In-Scope（V0.1 必做）
- **板端全屏 Moku App（`device/app/`）**：
  - 暖纸底 `#FAF6EE` + 11 套哑光线条 Moku 序列帧播放；
  - 底部大号单句气泡（英文短语 ≤ 32 字符，50 cm 可辨）；
  - 工位静音首页：1 张昨日复习闪卡 + 3 个大触控按钮（`开始闲聊 audio` / `看物开聊 omni` / `下一张闪卡`）；
  - 居家全双工会话态：本地 `127.0.0.1:18790` 状态桥 + 后台拉起 `o5-harness-rs --headless`；建连期播 `sleepy → happy` 揉眼起床过渡动画；会话中实时响应表情与短语更新；右下角醒目 `结束对话` 大按钮（`SIGTERM` 干净退出零孤儿）。
- **O5 Harness 配置套件（`device/harness/`）**：
  - 针对英语语伴调教的 `taskPrompt.en-coach.txt`（严格控制短句回复、鼓励输出、主动纠错调工具）；
  - `apply_config.py`（基于板端最新 `config.example.json` 安全合并 `/root/o5_config.json`，不碰 `/maixapp/modelbest/`）。
- **自托管 Server + Web 复习本（`server/`）**：
  - **零重依赖**：Python 3 标准库 `http.server` + `sqlite3` + 原生 HTML/CSS/JS 单页，一条命令 `python3 server/app.py` 即可跑通（同时提供 `Dockerfile` / `docker-compose.yml`）；
  - **3 个核心页面**：
    1. `Today & Review`：魂火连胜天数、会话记录、中式英语纠错对比（`你说的` vs `地道表达` + 掌握状态 + 导出 Obsidian `.md`）；
    2. `Topics`：今日免费英文话题（默认抓 Hacker News 标题摘要，带离线内置示例兜底），可手动加自定义话题；
    3. `Device Pairing`：生成配对二维码（包含 `server_url` + `token`），板端扫一下即可绑定（或先支持配置文件直填作为 M1 过渡）。

### Non-Goals（V0.1 明确不做，留到 V2）
- 不自写 WebSocket 全双工音频/AEC 协议栈（直接复用 O5 Harness）；
- 不做多用户注册登录与复杂云端权限；
- 不在板端塞 8MP 长文档 OCR 流程；
- 不做 20 元舵机云台（留作 V2 加分项，状态桥接口保持可扩展）；
- 不强绑 Riffle（V2 再以可选 Topic Adapter 形式接入）。

---

## 3. 11 套 Moku 表情 → 英语语伴状态机映射

全部复用 `assets/moku/` 中已有的 11 套哑光线条动图，**零美术返工**：

| `mood` | 对应动图 | 触发场景 | 底部气泡示例 |
|---|---|---|---|
| `idle` | `moku_ok` / `moku_sleepy`（按活跃度） | 工位静音待机 / 等待开聊 | `Tap to practice 3 min` |
| `sleepy` | `moku_sleepy.gif` | 超过 24h 未开口 / 建连冷启动前半段 | `Waking up...` |
| `melt` | `moku_melt.gif` | 超过 48h 未练（魂火濒灭提醒） | `Feed me English!` |
| `hug` | `moku_hug.gif` | 会话刚就绪打招呼 / 欢迎回来 | `Hey! Ready to chat?` |
| `happy` | `moku_happy.gif` | 正常愉快聊天 / 建连成功唤醒瞬间 | `Nice! Tell me more` |
| `cheer` | `moku_cheer.gif` | 说了地道表达 / 完成今日 3 分钟目标 | `Nailed it! +1 Flame` |
| `ok` | `moku_ok.gif` | 听懂指令 / 跟读纠正成功 / 闪卡标记记住 | `Got it! Well said` |
| `blush` | `moku_blush.gif` | 被用户夸奖 / 聊到轻松日常话题 | `Aww, thanks!` |
| `sorry` | `moku_sorry.gif` | 温和纠正中式英语（Chinglish） | `Try: "I'm swamped"` |
| `cry` | `moku_cry.gif` | 连续卡壳 / 网络断开 / 请求重试 | `Oops, try again?` |
| `angry` | `moku_angry.gif` | 用户偷懒直接讲了一整句中文 | `No Chinese! Try EN` |
| `thanks` | `moku_thanks.gif` | 会话收尾总结完成 | `Great talk today!` |

*(注：如需补充专属 `listening` 耳朵声波与 `dizzy` 蚊香眼动图，可后续在 `moku-ip` 按同一风格补绘，直接丢进 `assets/moku/` 重跑 `build_device_frames.py` 即自动生效。)*

---

## 4. 技术架构与精确接口契约

### 4.1 真机已验证基线（2026-12-25 实测，`192.168.12.190`）
- `o5-harness-rs --headless` **不占用 `/dev/dri`、`VO` 或 `/dev/input`**（`O5_DEV_FDS: []`），可与 MaixPy 全屏 GUI 无缝共存。
- 资源占用（1 GB 版，OS `447 MB` + CMM `512 MB`）：
  - `--mode audio`：仅增 **`3 MB RAM / 0 MB CMM`**，不拉起摄像头；
  - `--mode omni`：仅增 **`27 MB RAM / 22 MB CMM`**，拉起 `feeder_camera.py`（`512×384`，`10.1 fps`）。
- 鉴权：直接复用 `/root/.config/modelbest/binding.json`（已实测到达 `session.created` → `Ready` → 全双工 AEC 就绪 → `unit_001` 首包 ACK）。
- 退出：`SIGTERM` 后干净 `exit=0`，零孤儿进程，RAM/CMM 全量归还。
- 已知时延：首次 TLS 建连约 `16s`，期间屏幕播 `sleepy → happy` 起床过渡动画；检测到日志出现 `session.created` 即切入 `hug`。

### 4.2 O5 Harness 的 4 个自定义 HTTP 工具（板端本地状态桥 `127.0.0.1:18790`）

> 全部工具返回体严控 **≤ 1200 字符**（远低于 Harness 默认 4000 字符上限），且统一经过本地状态桥转发给服务端（断网时先落板端 SQLite/JSONL 队列，恢复后补传）。

1. **`set_moku_mood`**（`foreground: true`, `background: false`, `timeoutSeconds: 3`）
   - 作用：毫秒级切换屏幕上的 Moku 表情与底部大字短语气泡。
   - 入参：
     ```json
     {
       "type": "object",
       "properties": {
         "mood": {
           "type": "string",
           "enum": ["happy", "cheer", "ok", "blush", "sorry", "cry", "angry", "hug", "thanks", "sleepy", "melt"]
         },
         "phrase": {
           "type": "string",
           "description": "可选，显示在屏幕底部的简短英文短语（不超过 32 个字符）"
         }
       },
       "required": ["mood"]
     }
     ```
2. **`get_today_mission`**（`foreground: true`, `background: true`, `timeoutSeconds: 6`）
   - 作用：开聊时拉取今日英文话题、昨天未掌握的 2 条错题短语和当前魂火连胜天数。
   - 入参：`{ "type": "object", "properties": {} }`
3. **`log_english_tip`**（`foreground: true`, `background: true`, `timeoutSeconds: 5`）
   - 作用：实时记录一条用户的中式英语/卡壳表达及更地道的说法（供 Web 复习本和次日重考）。
   - 入参：
     ```json
     {
       "type": "object",
       "properties": {
         "user_said": { "type": "string" },
         "native_way": { "type": "string" },
         "reason": { "type": "string", "description": "简短中文解释，<= 40 字" }
       },
       "required": ["user_said", "native_way"]
     }
     ```
4. **`finish_session`**（`foreground: true`, `background: true`, `timeoutSeconds: 6`）
   - 作用：对话结束时打卡今日练口语连胜 +1、触发 Moku `thanks` 动画，并由服务端异步生成本次复盘 Markdown 文件写入 `vault/`。
   - 入参：
     ```json
     {
       "type": "object",
       "properties": {
         "summary": { "type": "string", "description": "本次练习简短总结（<= 120 字）" },
         "mode": { "type": "string", "enum": ["audio", "omni"] }
       },
       "required": ["summary"]
     }
     ```

### 4.3 服务端 REST API（`server/app.py`，默认端口 `18790`）
- `GET  /health` — 健康检查与魂火连胜摘要
- `GET  /api/mission` — 获取今日话题 + 待复习错题（最多 3 条）+ 魂火状态
- `GET  /api/flashcards` / `POST /api/flashcards/:id/master` — 工位静音闪卡拉取与标记已掌握
- `POST /api/tips` — 新增一条纠错/地道表达（写 SQLite + 追加导出 Markdown）
- `POST /api/sessions/finish` — 结束会话，更新连胜，可选调 `MiniCPM5-15B-A2.5B` 生成复盘笔记写入 `vault/`
- `GET  /api/reviews` — Web 端查看全部历史会话与纠错列表
- `GET  /api/topics` / `POST /api/topics` — 拉取免费英文话题（HN）与手动新增话题
- `GET  /api/pairing` — 返回配对二维码 JSON payload（`url` + `token`）

---

## 5. 开发里程碑与验收判据

### M1：板端视觉闭环（半天，全程静音可验收）
- 跑通 `assets/build_device_frames.py` 导出 11 套 `260×260` 暖纸底 PNG 序列帧；
- 实现 `device/app/main.py`：全屏暖纸底 Moku 动画 + 底部大字气泡 + 工位静音闪卡切换 + 本地 `127.0.0.1:18790` 状态桥；
- **验收判据**：
  1. 在 `192.168.12.190` 屏幕上流畅播放动画（目标 ≥ 8 FPS，无闪烁、无内存持续增长）；
  2. 通过 `curl -X POST http://127.0.0.1:18790/tools/set_moku_mood -d '{"mood":"cheer","phrase":"Nailed it!"}'` 能立刻让屏幕上的 Moku 变脸并刷新大字短语。

### M2：服务端 + Web 复习本 + O5 Harness 工具挂载（1 天，静音开发）
- 实现 `server/app.py`（SQLite + 免费 HN 话题 + Obsidian Markdown 导出 + 单页 Web UI）与单元测试；
- 实现 `device/harness/task_prompt.txt`、`tools.template.json`、`apply_config.py` 与 `install.sh`；
- **验收判据**：
  1. `python3 -m unittest discover tests` 全绿；
  2. 板端 Moku App 可拉取真实 `mission` 与闪卡，并能通过 `log_english_tip` / `finish_session` 实时把 `.md` 复盘写入电脑端 `vault/`；
  3. 静音拉起 `o5-harness-rs --headless --mode audio`（`outputVolume=0`）时，屏幕 Moku 正确播放起床过渡动画并在 `session.created` 后切 `hug`，点 `结束对话` 零孤儿退出。

### M3：真机全双工联调 + 开源文档 + 演示视频（1–1.5 天）
- 在方便出声的环境实测 `audio` 闲聊与 `omni` 拿实物 Show & Tell，调优人设回复长度、纠正语气和音量（建议 `outputVolume: 12–18`）；
- 验证 `set_moku_mood` / `log_english_tip` 在真实对话中被稳定触发；
- 录制 60–90 秒一镜到底真机演示视频，补齐中英 README 与动图，**提交火种计划 S2 初审**。

---

## 6. 实机防坑清单
- **绝不碰 `/maixapp/modelbest/`**：所有应用代码放 `/maixapp/apps/moku_english/`，状态放 `/root/.config/moku_english/`。
- **注意 `o5_config.json` 覆盖**：写入前务必确保没有 `o5-harness-rs` 在跑，且永远以板端最新 `config.example.json` 为底表合并。
- **硬件独占**：`o5-harness-rs --headless --mode omni` 启动后摄像头归 `feeder_camera.py`，App 本身不得同时打开 `maix.camera`。
- **帧率与内存**：1 GB 版板子上预加载当前活跃 `mood`（或最近 3 个 `mood`）的 `maix.image.Image` 缓存即可，避免启动时把 11 套全部解码常驻占用过多 RAM。
