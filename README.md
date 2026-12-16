# Batch Video Remake (`batch-video-remake`)

**A Lark (Feishu) Bitable-driven batch e-commerce video remaking pipeline—combining white-background product locking, REA 11-category shot breakdown, automated audio/subtitle reconstruction, and a scripted 9-point verification gate before human sign-off.**

> Licensed under [MIT](LICENSE) · [中文说明见下方](#中文说明)

---

## Implemented Features

### 1. Row-Driven Bitable Orchestration, Idempotency & Deduplication
- Reads each record's reference video, white-background product image, product URL, and selling points directly from Lark Bitable (`lark-cli`) following `references/table-schema.md`.
- **Idempotent Execution:** Automatically skips rows that already have a completed video attached.
- **Batch Deduplication:** Deduplicates repeated source assets or SKUs within the same batch and isolates each row into its own directory (`references/拆片包结构.md`).
- **Pre-Flight Dependency Check:** Verifies required local CLIs (`mediakit-cli`, `lark-cli`, `ffmpeg`/`ffprobe`, `python >= 3.10`) before starting; if any dependency is missing, the batch halts cleanly instead of half-failing.

### 2. 4-Dimension Original Lock & White-Background Product-Identity Lock
- Runs an upfront 4-dimension lock on the source reference video before any generation begins.
- Anchors product geometry, component layout, hand/contact interactions, and liquid/spray origin strictly to the **white-background product image** (`references/现实常识与物品锁定.md`, `references/产品形状基准-模板.txt`), preventing deformation, clipping, and competitor bottle/packaging bleed-through.

### 3. REA 11-Category Shot Breakdown, Circuit Breaker & Route Selection (`codex/doubao-work`)
- Extends the shot table from 8 core columns to 15 columns (`references/镜头对照表-模板.md`) with 11 shot source categories, AI-processing flags, overlays, SFX, and confidence scores (`references/rea-拆解增强.md`).
- **Low-Confidence Circuit Breaker:** `scripts/build_shot_table.py --validate` blocks missing columns, unclassified shots, or `conf=low` records instead of silently generating broken clips.
- **Per-Shot Route Selection:** Decides per shot whether to reuse, edit, or generate—eliminating blind "image-to-video for every shot" waste.

### 4. Audio, Subtitle & Visual Production Chains
- **Audio & Subtitle Chain (`references/音频链路.md`):** Extracts reference voiceover via `mediakit-cli`, rewrites copy for the target SKU, synthesizes TTS, swaps audio tracks, aligns finalized script text against ASR timestamps with bidirectional similarity checks (`scripts/build_subs.py`), converts JSON to SRT (`scripts/subs_to_srt.py`), and burns synchronized subtitles via FFmpeg.
- **Visual Chain (`references/画面链路.md`):** Derives clean keyframes solely from the white-background product reference, generates shots matching original aspect ratio, and stitches final clips via FFmpeg.

### 5. 9-Point Scripted Verification Gate + Human Sign-Off
Verification is enforced by Python scripts (`scripts/verify_video.py`, `scripts/verify_claims.py`), never by casual eyeballing alone (`references/verification-gate.md`):
1. Product identity accuracy
2. Zero legacy/competitor product elements
3. Script-to-subtitle alignment
4. Total duration compliance
5. Aspect ratio consistency
6. Audio track integrity
7. Product specification numbers & feature attribution (`verify_claims.py` V7 check)
8. Physical product geometry/shape
9. Visual evidence for claimed selling points

Finished videos write back to Lark Bitable **only after passing the 9-point gate and human review sign-off**.

---

## Two Maintained Branches

| Branch | Edition | What It Contains |
| --- | --- | --- |
| [`main`](https://github.com/873909788/batch-video-remake/tree/main) | **Common-Sense Locked Edition** | Core orchestration (`SKILL.md`), Bitable schema, physical common-sense & product constraints, and subtitle/claim/final-video verification scripts (pairs with sibling `voiceover-remake-skill` and `product-replace-video-remake`). |
| [`codex/doubao-work`](https://github.com/873909788/batch-video-remake/tree/codex/doubao-work) | **Doubao REA+ Edition** | Self-contained audio & visual pipelines (no external sub-skills required), 11-category REA per-shot source/confidence analysis, `build_shot_table.py --validate`, SRT builders, and local FFmpeg post-processing. |

---

## Core Script & Reference Map (`codex/doubao-work`)

| File | Function |
| --- | --- |
| `SKILL.md` | End-to-end serial workflow, hard constraints, Doubao execution layer, REA layer, route rules |
| `scripts/build_shot_table.py` | Converts shot analysis to table skeleton; `--validate` gates missing columns or `conf=low` |
| `scripts/verify_video.py` | Main 9-point QA script using local FFmpeg slicing and frame extraction |
| `scripts/verify_claims.py` | Standalone V7 selling-point / feature attribution checker |
| `scripts/build_subs.py` | Aligns finalized script with ASR timestamps using bidirectional similarity gating |
| `scripts/subs_to_srt.py` | Converts validated subtitle JSON into SRT for FFmpeg burn-in |
| `references/verification-gate.md` | Exact pass/fail thresholds for all 9 verification gates |
| `references/pipeline-commands.md` | Exact tested CLI commands and known pitfalls |

---

## Three Solved Production Pitfalls

1. **Long-GOP Clip Slicing (`-c copy`):** Stream-copy slicing failed on long-GOP source footage, causing 4-second bare-shot scans to collapse into whole-video checks. Fixed in `verify_video.py` via re-encoding with forced keyframes.
2. **Windows FFmpeg `subtitles=` Path Parsing:** FFmpeg's `subtitles=` filter breaks on Windows drive-letter colons (`C:\...`). Fixed by `Push-Location` into the clip directory and passing relative paths.
3. **Competitor Product Bleed-Through:** Using frames from the original reference video as generation keyframes carried legacy bottle/packaging shapes forward. Enforced deriving keyframes strictly from white-background product images.

---

## Quick Start (Doubao Edition, Windows PowerShell)

```powershell
# 1. Verify all 4 local CLI dependencies
mediakit-cli --version; lark-cli --version; ffmpeg -version; python -V

# 2. Clone the Doubao edition and install as a local Skill
git clone --branch codex/doubao-work https://github.com/873909788/batch-video-remake.git batch-video-remake-rea-plus
$skillDir = "$env:LOCALAPPDATA\Doubao\User Data\Default\.doubao\agent_mode\workspace\.user_skills\batch-video-remake-rea-plus"
New-Item -ItemType Directory -Force -Path $skillDir | Out-Null
Copy-Item -Recurse -Force -Path ".\batch-video-remake-rea-plus\SKILL.md", ".\batch-video-remake-rea-plus\references", ".\batch-video-remake-rea-plus\scripts" -Destination $skillDir
```

> **Note:** This repository delivers workflow skills, CLI playbooks, and verification scripts. Platform generation services and Lark Bitable access require your own authorized accounts.

---

## 中文说明

从飞书多维表格按行读取参考视频、商品白底图、链接与卖点，串行完成**原片四维锁、白底图商品锁定、REA 11 类逐镜来源拆解与低置信熔断、配音字幕对齐（双向相似度卡门）、FFmpeg 拼接烧字、脚本化 9 道核验门（含 V7 卖点归属）**，经人工签核后再回填成片。

- 已处理 3 个高频工程坑：长 GOP 切片改重编码加强制关键帧、Windows 下 FFmpeg `subtitles=` 盘符冒号改 `Push-Location` 相对路径、关键帧严格只从白底图派生以防竞品穿帮。
- 详细操作、依赖自检与脚本说明请见 `SKILL.md` 及 `references/` 目录。许可证为 [MIT](LICENSE)。
