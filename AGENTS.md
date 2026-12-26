# AGENTS.md

你在协助开发或部署 **Moku English**（松果 CAM / MaixCAM2 液态宠物全双工英语语伴）。开工前先读 [docs/MVP.md](docs/MVP.md)；修改任何端侧或 Web UI 前先读 [DESIGN.md](DESIGN.md)（唯一设计事实源，不在本文件重复样式规则）。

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

## 复杂变更记录

- 涉及核心流程、状态语义、授权、持久化、跨模块契约、依赖、核心重构或多轮排查的修改，须记录到 `changelogs/`，让审阅者直接看到改动理由、设计变化与完成依据。局部样式、文案及不改变业务语义的低风险前端/API 调整可跳过；按行为风险判断，不按文件位置或 diff 大小判断。
- 使用北京时间，每天一个 `changelogs/YYYY-MM-DD.md`。条目标题为 `## HH:mm 事项标题`，时间表示当天最后更新时刻，最新条目放最上面。同一事项当天更新原条目并调整排序；跨天续做只记录当天实质进展，并链接前序条目。
- 开始复杂修改时简记原因、目标和拟采用方案，状态设为“进行中”；重要方案变化、交付或阻塞时更新同一条目。方案最终保留实际采用的处理方式；放弃的方案只保留能解释关键取舍或避免重复踩坑的理由。记录不增加逐次人工审批。
- 每条固定五项：**状态**（进行中／完成／阻塞）、**原因**（问题及依据）、**目标**（预期行为与需保护的约定）、**方案**（规则或状态归属如何变化；新增概念为何必要，合并或删除什么旧机制，临时机制何时退出）、**结果与验证**（目标完成情况、实际检查及证据、剩余事项）。仅写本次相关内容，不要求为了填字段新增抽象或删除代码。
- 目标达成且必要验证完成后才标“完成”；实现完成但必要验收受阻时标“阻塞”，写清已完成部分、阻塞影响和解除条件。验证对应最终修改，区分测试、构建、真实运行及未验证结果；修 bug 保留旧缺陷失败、新行为通过的依据。按现有规则需要独立 review 时，记录结论及未关闭阻塞项。
- 每条以一屏内可审阅为目标，关键代码、测试和证据用链接定位，不写操作流水、完整日志或敏感信息。继续相关工作时按问题或模块检索日志，避免全量加载历史。日志保存变化与理由，模块文档保存当前有效规则；契约变化同步更新对应文档。只记录可核实的事实，不追补无法确认的历史。
