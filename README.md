# batch-video-remake-rea-plus（豆包生态版）

在 `batch-video-remake（常识锁定+四维复刻版）` 上做加法：保留原有写死参数、九道核验门、幂等与去重一条不动；补上 REA 的逐镜来源判定与证据链，并把所有跑不通的地方换成豆包能跑的命令。

## 依赖（开工自检，缺一项整批停）

| 依赖 | 用途 | 检查 |
|---|---|---|
| `mediakit-cli` | 听写 / OCR / 逐镜理解 / 探测 / 图片 OCR | `mediakit-cli --version` |
| `lark-cli` | 多维表格读写、附件下载 | `lark-cli --version` |
| `ffmpeg` + `ffprobe` | 切分、抽帧、拼接、混轨、烧字幕 | `ffmpeg -version` |
| `python` ≥3.10 | 分镜表、字幕和成片核验脚本 | `python -V` |
| 豆包工具 | `video_generation`、`image_gen`/`image_edit`、`text_to_audio_plus`、`FileBatchUpload` | 用时 `tool_search` 取 schema |

## 安装

克隆豆包工作版分支，再把技能目录复制到豆包用户技能目录。安装后新开一个会话，让豆包索引技能。

```powershell
git clone --branch codex/doubao-work https://github.com/873909788/batch-video-remake.git batch-video-remake-rea-plus
$skillDir = "$env:LOCALAPPDATA\Doubao\User Data\Default\.doubao\agent_mode\workspace\.user_skills\batch-video-remake-rea-plus"
New-Item -ItemType Directory -Force -Path $skillDir | Out-Null
Copy-Item -Recurse -Force -Path ".\batch-video-remake-rea-plus\SKILL.md", ".\batch-video-remake-rea-plus\references", ".\batch-video-remake-rea-plus\scripts" -Destination $skillDir
```

目录名即技能名（`batch-video-remake-rea-plus`），不要再改。

## 首次跑之前

```powershell
mediakit-cli --version; lark-cli --version; ffmpeg -version; python -V
```

四项都在，再按 `references/豆包工具矩阵.md` 的流程走。

## 文件导览

| 文件 | 什么时候看 |
|---|---|
| `SKILL.md` | 主流程与全部硬约束；末尾三节是豆包执行层、REA 增强层、路线判定 |
| `references/豆包工具矩阵.md` | 开工看：唯一允许的工具面、两个工具缺口的兜底、批级确认与交付规则 |
| `references/rea-拆解增强.md` | 写对照表前看：11 类来源、AI 加工、叠层、音效、置信度、熔断、路线映射 |
| `references/镜头对照表-模板.md` | 落表用：原八列 + 七列增强 |
| `references/拆片包结构.md` | 落盘用：每行一个目录，分层按需读 |
| `references/pipeline-commands.md` | 每步实际命令（豆包版）与踩坑 |
| `references/音频链路.md` | 听写→改写→配音→换轨→字幕，替代原包外包的 skill |
| `references/画面链路.md` | 参照图→图生视频→拼接，替代原包外包的 skill |
| `references/verification-gate.md` | 九道门的判定口径（未改动） |
| `references/现实常识与物品锁定.md` | 写提示词前必读（未改动） |
| `references/bug-日志.md` | 每遇新 bug 当天补录（未改动） |
| `scripts/build_shot_table.py` | router 结果 → 对照表骨架；`--validate` 卡缺列/未判定/conf=low |
| `scripts/verify_video.py` | 九道门主脚本；切片与抽帧已改本地 ffmpeg |
| `scripts/verify_claims.py` | V7 功能归属单独跑 |
| `scripts/build_subs.py` | 定稿稿 ↔ ASR 时间轴对齐，双向相似度卡门 |
| `scripts/subs_to_srt.py` | 字幕 JSON → SRT，供 ffmpeg 烧制 |
| `CHANGELOG-相对原包.md` | 逐条对照改了什么、为什么、什么没改 |

## 三个最容易踩的坑（都已处理）

1. **切片用 `-c copy`**：长 GOP 素材切不开，4 秒裸露硬扫会退化成整片判定。脚本已改重编码 + 强制关键帧。
2. **字幕路径带盘符**：ffmpeg 的 `subtitles=` 不能有 Windows 冒号，必须 `Push-Location` 后用相对路径。
3. **关键帧拿原片帧当参考**：会把竞品瓶型带进来。只能用白底图派生。

常识锁定版见 [`main` 分支](https://github.com/873909788/batch-video-remake/tree/main)。本分支许可证为 [MIT](LICENSE)。
