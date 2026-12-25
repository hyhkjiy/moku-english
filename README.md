# Moku English

把原创液态电子宠物 **Moku** 装进 **松果 CAM（PineaCam / MaixCAM2）**，做一台**白天工位静音陪写、回家脱手机全双工聊英文**的桌面英语语伴。

> 基于 OpenBMB **MiniCPM-o 5**（通过 O5 Harness `--headless` 运行实时全双工语音/视觉与回声消除）+ **MiniCPM5-15B-A2.5B**（会话复盘与间隔重复）+ 自托管 Web 复习本（兼容 Markdown / Obsidian）。

## 为什么是这个形态？

- **2.4 寸屏不强行塞小字新闻**：48.8 × 36.6 mm 的 IPS 屏全屏放一只高对比度哑光线条 **Moku** 动图，底部最多显示 **1 句超大号地道英文短语**，50 cm 外也一眼看得清。
- **工位与居家双模解耦**：
  - **工位静音模式（0 分贝）**：不拉起语音进程，全屏播放 Moku 陪写状态，伸手点一下弹 1 张昨日复盘闪卡。
  - **居家全双工模式**：一键拉起 `o5-harness-rs --headless`（支持 `audio` 纯语音闲聊与 `omni` 拿身边实物 Show & Tell），模型通过本地 HTTP 工具实时切换 Moku 的 11 种表情与短语气泡，并把你的中式英语（Chinglish）纠错记录推回服务端。
- **零美术返工、支持换皮肤**：内置源自 `moku-ip`（`styles/matte-line/`）的 11 套透明底 GIF，按同样命名规范替换即可换肤。

## 架构总览

```text
  你拿实物 / 说话
         │
         ▼
┌─ 松果 CAM（MaixCAM2 1GB / Ubuntu 22.04）───────────────────────┐
│  1. MaixPy Moku 全屏 App（640×480，独占 Display + TouchScreen） │
│     • 工位：0 分贝桌宠 + 大字闪卡点击                           │
│     • 居家：拉起 --headless，建连时播 sleepy→happy 起床过渡      │
│        ▲                                                       │
│        │ 本地状态桥 (127.0.0.1:18790)                           │
│  2. o5-harness-rs --headless（零显示冲突，已真机实测）           │
│     • audio：+3 MB RAM / 0 MB CMM（纯语音全双工）                │
│     • omni ：+27 MB RAM / +22 MB CMM（带 512×384 背面镜头）     │
└────────────────────────────────────────────────────────────────┘
         │ 局域网 / 公网 HTTP（设备扫码配对）
         ▼
  自托管 Moku Server + Web 复习本（Python 3 标准库 + SQLite + Markdown/Obsidian）
```

## 目录结构

```text
moku-english/
├── assets/
│   ├── moku/                   # 11 套哑光线条版 Moku 透明底 GIF（源自 moku-ip）
│   └── build_device_frames.py  # 将透明 GIF 预合成到暖纸底并导出板端轻量 PNG 序列帧
├── device/
│   ├── app/                    # [M1] MaixPy 全屏 Moku 应用与本地状态桥
│   └── harness/                # [M2] O5 Harness 人设、工具模板与安全合并部署脚本
├── server/                     # [M2] 自托管复习本服务端与零依赖 Web UI
├── docs/
│   └── MVP.md                  # 完整 MVP 方案、状态机映射、工具契约与实机验收标准
├── tests/                      # 本地单元测试
├── AGENTS.md                   # 给 AI 编程助手的部署与开发指引
└── .env.example                # 零密钥环境变量模板
```

## 快速预览（资产预处理）

当前仓库处于 **骨架 + MVP 方案阶段**，可直接测试动图序列帧导出：

```bash
pip3 install pillow
python3 assets/build_device_frames.py
```

详细实现方案、11 套表情映射、4 个 O5 Harness 自定义工具契约与分阶段里程碑见 [docs/MVP.md](docs/MVP.md)。

## 关联与致谢

- 角色 IP 资产：`moku-ip`（本地源自 `~/work/moku-ip/styles/matte-line/`，哑光线条版原创形象 **Moku**）。
- 硬件与模型指南：[pineacam-docs](https://github.com/TheNight-Watch/pineacam-docs) · [OpenBMB 文档](https://openbmb.cn/docs/) · [MAP 平台](https://platform.modelbest.cn/)
