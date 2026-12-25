# Moku English

把原创液态电子宠物 **Moku** 装进 **松果 CAM（PineaCam / MaixCAM2）**，做一台**白天工位静音陪写、回家脱手机全双工聊英文**的桌面英语语伴。

> 基于 OpenBMB **MiniCPM-o 5**（通过 O5 Harness `--headless` 运行实时全双工语音/视觉与回声消除）+ 可选 **MiniCPM5-15B-A2.5B**（会话复盘与明日追问）+ 零依赖自托管 Web 复习本（SQLite + Markdown/Obsidian）。

## 架构总览

```text
  你拿实物 / 说话
         │
         ▼
┌─ 松果 CAM（MaixCAM2 1GB / Ubuntu 22.04）───────────────────────┐
│  1. MaixPy Moku 全屏 App（640×480，独占 Display + TouchScreen） │
│     • 工位：0 分贝桌宠 + 大字闪卡复习                           │
│     • 居家：拉起 --headless，建连时播 sleepy→happy 起床过渡      │
│        ▲                                                       │
│        │ 本地状态桥 (127.0.0.1:18790)                           │
│  2. o5-harness-rs --headless（零显示冲突，独立配置不碰系统文件） │
│     • audio：纯语音全双工闲聊                                   │
│     • omni ：背面镜头实物 Show & Tell                            │
└────────────────────────────────────────────────────────────────┘
         │ 局域网 / 公网 HTTP（离线自动入 outbox.jsonl 补传）
         ▼
  自托管 Moku Server + Web 复习本（Python 3 标准库 + SQLite + Obsidian）
```

## 快速启动

### 1. 启动自托管服务端 & Web 复习本

```bash
cp .env.example .env   # 可选：按需配置 MOKU_AUTH_TOKEN / LLM_API_KEY
python3 server/app.py --host 0.0.0.0 --port 18790
```

浏览器打开 `http://127.0.0.1:18790` 即可使用三个核心页面：
- **Today & Review**：魂火连胜、纠错本（`你说的` vs `地道表达` + 掌握状态 + 添加闪卡）、历史会话与 `vault/` Markdown 文件。
- **Topics**：今日主线话题、一键拉取免费 Hacker News 英文话题、自定义话题。
- **Device Pairing**：查看局域网服务端地址、配对 Payload 与一键烧录命令。

也可使用 Docker Compose：

```bash
docker compose up -d --build
```

### 2. 一键烧录到松果 CAM（MaixCAM2）

```bash
./device/deploy_mvp.sh --server-url http://<你的电脑局域网IP>:18790 --launch
```

- 默认导出 11 套 `260×260` 暖纸底 `#FAF6EE` PNG 序列帧 + `128×128` Launcher 图标。
- 在板端 `/root/.config/moku_english/` 独立写入 `device_config.json` 与 `o5_moku_config.json`（**不改动 `/maixapp/modelbest/`，也不覆盖 `/root/o5_config.json`**）。
- 可通过 `--volume 0` 生成静音测试配置；默认音量 `14`。

### 3. 本地测试与 3D 状态 Web 预览调试

```bash
# 运行单元测试
python3 -m unittest discover -s tests -v

# 启动本地 Moku 3D Studio（实时预览 18 种情绪 / 9×15 底层矩阵 / 拖拽撸头 / 热重编译 C++）
python3 tools/moku_studio.py --host 127.0.0.1 --port 18799
```

打开 `http://127.0.0.1:18799` 即可切换「3D 舞台 300×260」和「松果 CAM 模拟屏 640×480」，支持鼠标拖拽旋转、轻搓撸头、猛晃致晕、锁定态检视与一键热重编译 `moku3d_engine.cpp`。

### 4. 板端快速联调（SSH）

```bash
# 健康检查（含实时 FPS、连胜、同步状态、可用内存）
curl -s http://127.0.0.1:18790/health

# 实时切换 Moku 表情与底部大字短语
curl -s -X POST http://127.0.0.1:18790/tools/set_moku_mood \
  -H "Content-Type: application/json" \
  -d '{"mood":"cheer","phrase":"Nailed it!"}'
```

## 目录结构

```text
moku-english/
├── assets/
│   ├── moku/                   # 11 套哑光线条版 Moku 透明底 GIF（源自 moku-ip）
│   └── build_device_frames.py  # 预合成到暖纸底并导出板端 PNG 序列帧 + 图标
├── device/
│   ├── app/                    # MaixPy 全屏应用、LRU 帧缓存、状态桥、离线同步与 O5 生命周期
│   ├── harness/                # 英语语伴人设、4 工具模板与安全合并脚本 apply_config.py
│   ├── deploy_m1.sh            # M1 轻量部署脚本
│   └── deploy_mvp.sh           # 完整 MVP 一键烧录与配对脚本
├── server/                     # 零依赖 SQLite + Obsidian 导出 + 3 页 Web 复习本
├── docs/MVP.md                 # MVP 方案、状态机映射与工具契约
├── tests/                      # 资产、状态机、桥接、服务端与 O5 生命周期单元测试
└── docker-compose.yml          # 可选容器化部署
```

## 关联与致谢

- 角色 IP 资产：`moku-ip`（本地源自 `~/work/moku-ip/styles/matte-line/`，哑光线条版原创形象 **Moku**）。
- 硬件与模型指南：[pineacam-docs](https://github.com/TheNight-Watch/pineacam-docs) · [OpenBMB 文档](https://openbmb.cn/docs/) · [MAP 平台](https://platform.modelbest.cn/)
