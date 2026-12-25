# AGENTS.md

你在协助开发或部署 **Moku English**（松果 CAM / MaixCAM2 液态宠物全双工英语语伴）。开工前先读 [docs/MVP.md](docs/MVP.md)。

## 已实测的松果 CAM 真机事实（1 GB 版，MaixPy 4.12.6，suite 1.1.12）

- SSH 访问：`ssh root@<板子IP>`（默认密码 `sipeed`；联网与 MAP 扫码绑定需用户在板子屏幕上操作）。
- 内存约束：Linux OS `447 MB` + Axera CMM `512 MB`，**无 Swap**。不要在板子上常驻大语言模型或 Node/Django 服务。
- `--headless` 共存实测已通过：
  - `o5-harness-rs --headless` **不打开 `/dev/dri`、`VO` 或 `/dev/input`**，可与 MaixPy 全屏 GUI 同时运行；
  - `audio` 模式仅占 **`3 MB RAM / 0 MB CMM`**；`omni` 模式（拉起 `feeder_camera.py` `512×384`）仅占 **`27 MB RAM / 22 MB CMM`**；
  - 自动复用 `/root/.config/modelbest/binding.json`（无需 `main.py` 包装），退出时 `SIGTERM` 零孤儿进程。
  - 首次 TLS 建连约 `16s`，UI 需用过渡动画覆盖。
- MaixPy 4.12.6 编码规范：
  - 使用 `image.Format.FMT_RGB888`（没有 `image.FMT_RGB888`）；
  - 使用 `image.Fit.FIT_CONTAIN`、`audio.Format.FMT_S16_LE`；
  - 中文字体：`/maixapp/share/font/SourceHanSansCN-Regular.otf`；
  - 使用摄像头/麦克风/会话期间写 PID 到 `/maixapp/modelbest/run/busy`，退出务必清理；
  - **严禁修改 `/maixapp/modelbest/` 目录内容**；改 `/root/o5_config.json` 必须先退出 Harness，并以 `config.example.json` 为底表完整合并。
- 静音开发红线：用户在工位时**严禁在自动化测试中触发扬声器播放**（`audio.outputVolume` 设为 `0` 或不调用 `audio.Player`）。
- 安全红线：仓库内严禁提交 `.env`、`o5_config.json`、`binding.json`、任何 API Key 或个人私有数据。
