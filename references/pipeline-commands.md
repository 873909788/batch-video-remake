# 命令与参数（含已踩过的坑）

环境：Windows + PowerShell 7。下文 `$DIR` 为该行素材目录，`$BASE`/`$TBL` 为多维表格坐标。

## 0 幂等检查（每行第一步）

```
lark-cli base +record-list --base-token "$BASE" --table-id "$TBL" \
  --field-id <生成后的视频字段ID> --format json --limit 200 --as user \
  --jq '.data.data'
```

`record_id_list` 与 `data` 同序，对应位置非 null 即已有成片 → 跳过该行，不生成、不写入。只处理返回 null 的行。

同一批里再做一次去重：把每行的 `产品白底图` file_token、原视频 file_token、`产品链接`、产品名取出来，任一相同即判重复，只留 record_id 最靠前的那行，其余记「重复项（同 <record_id> 行）」。

判定顺序固定：已有成片 → 重复项 → 缺料 → 生成。

## 1 素材落地

```
lark-cli drive +preview --file-token <file_token> --type source_file --output "$DIR\原片.mp4" --as user
```

坑：`lark-cli drive +download` 对表格附件常返回 HTTP 403，直接走 `+preview --type source_file`。

## 2 实测原片

```
mediakit-cli video probe-video-metadata --video-url "$DIR\原片.mp4"
mediakit-cli shared query-task --task-id <task_id> --poll-complete
```

看 `audio_stream_meta`：为 null 就停 ASR，该行转「需换素材」。

## 3 听写与拆解（三个任务可并发提交，再逐个轮询）

```
mediakit-cli video asr-subtitles --video-url <片> --language cmn-Hans-CN --enable-confidence=true
mediakit-cli video video-ocr --video-url <片> --mode Detailed
mediakit-cli video video-understand-router --video-urls <片> --scene editing --level Quality --prompt "<逐镜头分镜要求>"
```

坑：布尔参数必须写 `--enable-confidence=true`，写成空格分隔会报错。

## 4-5 卖点与文案

无专用命令。产物落盘 `产品卖点.md`、`口播重塑对照表.md`，口径遵循 `../voiceover-remake-skill/references/script-mapping.md`。

## 6 参照图

```
FileBatchUpload([白底图.jpg])            # 取 URL
image_edit(每段首帧 / 尾帧 / 空场景背景图, image_reference_url_list=[白底图URL], 保持 9:16)
```

每张图的提示词都要写：只出现这一款瓶型、不生成字幕角标水印、瓶身标签沿用参考版式不新增文字。

**硬约束**：首帧/尾帧/背景图只能用白底图派生（`image_reference_url_list=[白底图URL]`），**禁止把原片帧放进参考图**。原片帧一进参考，竞品瓶型与标签就跟着复制过来，成片会出现「标签是我们的、瓶型是竞品的」。瓶型基准写成 `本品形状基准.txt`（`shape=`/`pump=`/`color=`），回填前由 V8 逐段比对。

标签正面特写的尾帧不要用：模型会在标签上补「净含量:xxx ml」小字，数字随机。段尾改成泵头按压或瓶身侧转 45° 展示贝壳纹理。

## 7 分段生成

`video_generation`：

- `model_version` = `seedance_2.0_fast`（写死）
- `duration` = 整数秒，4–15
- `ratio` = 原片比例，如 `9:16`
- `image_reference_url_list` = 白底图 + 本段首帧 + 本段尾帧 + 本段空场景背景
- `input_video_urls` / `input_audio_urls` = `[]`

提示词按「秒-镜头」写时间轴，并附四句锁定：只出现这一款瓶型、无旧品牌旧标签旧字幕、手部自然不变形、本段不出人声。

## 8 后期

```
# 拼接（硬切，无转场）
mediakit-cli editing concat-video --video-urls "<段1URL>" --video-urls "<段2URL>"

# 配音（整片一条轨，duration 取成片秒数）
text_to_audio_plus(prompt="<声线+语速+纯人声干声> 必须在 N 秒内完整念完，不漏句：<定稿稿>", duration=<成片秒数>)

# TTS 回环（配音阶段就卡住，别等成片）
# 1) 对配音跑 asr-subtitles；2) python scripts/build_subs.py asr.json 定稿稿.txt out.json <片长>
# 相似度 = min(编辑距离, 余弦)，且要双向都对上；<0.85 或定稿行未念全 → 重出配音，禁止进入换轨

# 整轨换声
mediakit-cli editing mux-audio-video --video-url <拼接片> --audio-url <配音> \
  --is-audio-reserve=false --is-video-audio-sync=true --sync-mode=video --sync-method=trim

# 逐句字幕（只烧这一次，竖屏用 lower_third）
mediakit-cli editing add-subtitle-to-video --video-url <换声片> --subtitles "<JSON数组>" \
  --subtitle-pos-preset lower_third --subtitle-font-size 50
```

**禁止**：不要烧任何 AI 配音/生成声明条（如「本视频为实景拍摄AI配音非真人发声」）。成片只有逐句台词字幕，顶部与角落留空。

坑：

1. `--video-urls "a","b"` 会报「地址仅支持 HTTP/HTTPS」，必须重复写 `--video-urls`。
2. `--subtitles @file.json` 报 `subtitles 类型必须为 array`，改成内联 JSON 字符串（PowerShell 里用单引号包住，或用变量传 `ConvertTo-Json -Compress` 的结果）。
3. 字幕文本以定稿稿为准：先对换声后的成片跑一次 ASR 取时间轴，只借时间，不借文字。
4. 角标与逐句字幕不要分两次烧——也不许烧角标，见上条禁止项。

## 9 核验（脚本硬门，不许目检替代）

```bash
python scripts/verify_video.py \
  --video "$DIR\成片.mp4" --script "$DIR\定稿稿.txt" \
  --expect-duration <各段实测时长之和> --expect-ratio 9:16 --spec 1000ml \
  --blacklist "$DIR\黑名单.txt" --review "$DIR\人审签核.json" \
  --pack "$DIR\白底图.jpg" --product-text "$DIR\产品页.txt" --shape-ref "$DIR\本品形状基准.txt" \
  --out "$DIR\核验记录.md" --json "$DIR\核验结果.json" --frames-dir "$DIR\核验帧"
echo $LASTEXITCODE   # 0 才允许回填；2 有 FAIL；3 环境异常
```

脚本内部已封装 probe / asr / ocr / understand / 1fps 抽帧 / **4s 分段裸露硬扫** / V7 功能归属 / **V8 商品形状（与裸露共用同一次切片）**，不用手工再跑一遍。人审签核：看 `核验帧/` 里按秒命名的图，把 `人审签核模板.json` 的 `ok` 逐段改 `true`，并在 `signed_by` 填真人姓名，另存为 `人审签核.json` 再传 `--review`；签核人写成 Agent/助手/AI 一律 FAIL。

分段裸露硬扫单独跑：

```bash
mediakit-cli video segment-scenes --video-url "$DIR\成片.mp4" --min-duration 2 --max-duration 4 \
  --segment-threshold 30 --return-segment-videos=true
mediakit-cli shared query-task --task-id <task_id> --poll-complete     # 取 segments[].segment_video_url
# 每段跑一次 video-understand-router，问 exposed_chest/exposed_butt/exposed_genital/bare_torso
```

坑：

1. `extract-frames` 返回的是 `snapshots[].image_url`（不带扩展名），按后缀过滤会得到 0 张。
2. OCR Detailed 会把瓶身标签文字一并识别（如 `MINGNEST`、`氨基酸香水沐浴露`），判字幕错位时必须按 ASR 句找最佳匹配，否则标签文字会被误判成字幕漂移。
3. `video-understand-router` 的 prompt 里出现「是否变形」会被模型原样复述，关键词匹配会假阳性；要求它只输出 JSON 布尔值再解析。
4. 网络抖动常见 `dial tcp: no such host`、`TLS handshake timeout`、返回缺 `task_id`，脚本已内置重试；仍失败记退出码 3，不要当 PASS。
5. **不要用整片一次判定代替分段**：整片问「有没有裸露」，模型会回「人物裹白色浴巾」，而 12–16s 其实裸上身。必须切片逐段判。

### 9.1 V7 功能归属（也可单独跑）

```bash
mediakit-cli image image-ocr --image-url "$DIR\白底图.jpg"
python scripts/verify_claims.py --script "$DIR\定稿稿.txt" --pack "$DIR\白底图.jpg" \
  --product-text "$DIR\产品页.txt" --confirmed "$DIR\已核实卖点.txt" \
  --out "$DIR\功能归属.md" --json "$DIR\功能归属.json"
```

坑：

5. `image-ocr` 只有 `--image-url` 一个参数，本地路径可用；返回 `ocr_result[].content`，没有 Detailed/关键词模式。
6. **证据只能用白底图，不能拿成片帧或原片帧当证据**：帧上已经烧了字幕，OCR 会把竞品台词读成瓶身文字，等于自己给自己开证明。
7. 标签字小，OCR 会出「枪子花」「香水水浴」这类错字，所以比对必须模糊（编辑距+余弦取低，≥0.80），不能等值判断。
8. 每行必须把该行「产品卖点」列导出成 txt 传给 `--product-text`；只靠标签 OCR 会把「温和」「香氛」这类通用词大量误拦。

## 10 回填

```
# 文本列
lark-cli base +record-batch-update --base-token "$BASE" --table-id "$TBL" --as user --json "<JSON>"

# 成片附件
lark-cli base +record-upload-attachment --base-token "$BASE" --table-id "$TBL" \
  --record-id <rec> --field-id <附件字段ID> --file "$DIR\成片.mp4" --as user
```

坑：长文本用 `ConvertTo-Json -Depth 10 -Compress` 写临时文件再整体传入；不要手工拼 `\n`。字段名含全角括号与空格，必须与 `+field-list` 返回的 `name` 完全一致。
