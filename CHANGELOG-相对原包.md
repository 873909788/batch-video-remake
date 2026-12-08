# 相对原包的改动对照

原包：`batch-video-remake-常识锁定+四维复刻版-20261208`
本包：`batch-video-remake-rea-plus`（豆包生态版）

原则：**原包的约束一条不删、不放松**。改动只有两类——把跑不通的地方改成豆包能跑，以及从 rea-video 里补上原包缺的拆解维度。

---

## 一、结构性修复（不改判定，只改是否跑得通）

| # | 原状 | 问题 | 本包处理 |
|---|---|---|---|
| 1 | 音频链路读 `../voiceover-remake-skill/SKILL.md` | 豆包内没有这个包，装了必断链 | 内联为 `references/音频链路.md` |
| 2 | 画面链路读 `../product-replace-video-remake/SKILL.md` | 同上 | 内联为 `references/画面链路.md` |
| 3 | 拼接/混轨/烧字幕用 `mediakit-cli editing concat-video` 等 | `editing` 域不在已披露 MediaKit 白名单 | 改本地 `ffmpeg`；新增 `scripts/subs_to_srt.py` 把字幕 JSON 转 SRT |
| 4 | 4s 裸露硬扫用 `mediakit-cli video segment-scenes` | 该工具不在 video 域白名单 | `verify_video.py` 改本地 `ffmpeg -f segment` 等长切片，逐段仍送 `video-understand-router` |
| 5 | 1fps 密采用 `mediakit-cli video extract-frames` | 同上 | `verify_video.py` 改本地 `ffmpeg -vf fps=1` 抽帧 |
| 6 | 未约束生成批次规模 | 豆包 `video_generation` 每批最多 2 项任务 | 新增「每批 2 段、逐批确认」纪律 |
| 7 | 未说明豆包生成必须确认 | 豆包要求确认后才可生成 | 新增**批级一次确认**：模型/时长/比例/条数/预估额度 + `interaction.ask`，中途不逐行打扰 |
| 8 | 未说明产物交付方式 | 豆包要求媒体用 RichMediaCard 原始链接直交 | 新增交付规则：只认原始链接，核验用临时副本不算交付 |
| 9 | 未说明开工前置 | 工具缺失会导致半跑 | 新增四项自检：`mediakit-cli` / `lark-cli` / `ffmpeg` / `python` |
| 10 | 工具面散落在各节 | 容易越界调清单外工具 | 新增 `references/豆包工具矩阵.md` 作为唯一执行面 |

## 二、REA 加法（只加列与判定输入，不加门槛放松）

| # | 新增 | 来源 | 解决什么 |
|---|---|---|---|
| 1 | `src_class` 11 类来源判定 | rea-video 的 11 类画面分类 | 原来一律图生视频，遇到 MG / 录屏 / 定格 / 静帧镜必崩；现在按类别分派路线 |
| 2 | 生成路线判定表 | rea 的「每镜给路线与工具」 | 静帧镜改用单帧 + 最小运动，省额度且几何稳 |
| 3 | `ai_edit` 5 类加工标签 | rea 的 ai_edits | 原片是数字人口播时，防止把假口型当实拍照抄 |
| 4 | `conf` + `evidence` | rea 的「每个结论都要有证据」 | 拿猜出来的对照表去生成，V0 必 FAIL |
| 5 | 低置信熔断（0.1s 抽帧复核） | rea 的「确定不了写待确认」 | 不许猜着生成；补不实就整行转人工确认 |
| 6 | `narrative` 叙事作用 | rea 的叙事线 | 文案重塑时不许把「给证据」镜改成纯种草 |
| 7 | `layers` 叠层清单 | rea 的字幕/花字/贴纸/常驻图层拆解 | 原片 AI 声明角标被继承是真实 bug 源；现在登记后才决定复刻还是剥离 |
| 8 | `sfx` 音效清单 | rea 的音效卡点分析 | 成片听感差一档会被用户读成「不像」 |
| 9 | `same_clip_as` 片段复用 | rea 的同片段登记 | 开头预告 + 结尾完整放只生成一次，省额度且两处一致 |
| 10 | 拆片包分层落盘 | rea 的 VIDEO.md 分层省 token | 批量几十行时上下文不被单行吃光 |
| 11 | `scripts/build_shot_table.py` | 新写（REA 列 + 原四维） | router 结果直接生成对照表骨架；`--validate` 卡缺列/未判定/conf=low，把「我看着填全了」变成退出码 |
| 12 | 镜头对照表模板 +7 列 | 派生 | 模板与校验脚本同源，避免两边口径漂移 |

## 三、明确不采纳（保持边界，不把分析工具塞进生产线）

- **不装 rea-video CLI**：它是独立 Python 仓库（pip + 外部模型端点），与豆包 mediakit 能力重叠；装了反而出现两套拆解口径。只取其方法论。
- **不做 `report.html` / PDF 报告**：本包交付物是成片 + 表格回填，报告会变成额外交付物噪音。
- **不接 ChatCut / capsule-cinema 付费生成**：豆包侧统一走 `video_generation`，避免双通道计费。
- **不做魔术揭秘、高光时刻、跨片角色一致性**：与带货批量任务无关，属于 rea 的另一条产品线。
- **不搬 11 类的全部判断长文**：只留可执行的速查表 + 路线映射，长文会挤占执行注意力。

## 四、原包约束保持不变的清单（抽查用）

写死 `seedance_2.0_fast`、单段 ≤15 秒、`input_video_urls` / `input_audio_urls` 恒为空、画幅取原片实测、禁止 AI 声明角标、一条视频一个新画布、四维一比一复刻（画面/动作/镜头/钩子）、时长偏差 ≤5%、幂等整行跳过、重复项跳过、只认表格行、V0–V8 九道门、V7 功能归属、V8 商品形状、4s 分段裸露硬扫、人审必须真人签字、核验不得用目检替代、翻车必须记 `bug-日志.md`。

以上一条未删、一条未放松。
