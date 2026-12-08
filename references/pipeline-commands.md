# 命令与参数（豆包版，含已踩过的坑）

环境：豆包工作 + Windows + PowerShell 7。下文 `$DIR` 为该行素材目录，`$BASE`/`$TBL` 为多维表格坐标。
可用面：`mediakit-cli`（video / image / shared 域）、`video_generation`、`image_gen` / `image_edit`、`text_to_audio_plus`、`lark-cli`、本地 `ffmpeg`、`FileBatchUpload`。

> 与上游包的差别：`editing` 域（`concat-video` / `mux-audio-video` / `add-subtitle-to-video`）以及 `video segment-scenes`、`video extract-frames` **不在当前 MediaKit 白名单**。本版把它们换成本地 `ffmpeg`，判定标准一条不降。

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

白底图同样落地到 `$DIR\白底图.jpg`，进生成前用 `FileBatchUpload` 换成 URL。

## 2 实测原片

```
mediakit-cli video probe-video-metadata --video-url "$DIR\原片.mp4"
mediakit-cli shared query-task --task-id <task_id> --poll-complete
```

看 `audio_stream_meta`：为 null 就停 ASR，该行转「需换素材」。同时记下 `video_stream_meta` 的 `width` / `height` / `fps` / `duration`，画幅比例以实测为准，不按文件名猜。

## 3 听写与拆解（三个任务可并发提交，再逐个轮询）

```
mediakit-cli video asr-subtitles --video-url "$DIR\原片.mp4" --language cmn-Hans-CN --enable-confidence=true
mediakit-cli video video-ocr --video-url "$DIR\原片.mp4" --mode Detailed
mediakit-cli video video-understand-router --video-urls "$DIR\原片.mp4" --scene editing --level Quality --prompt "<逐镜头分镜要求，见下>"
```

坑：布尔参数必须写 `--enable-confidence=true`，写成空格分隔会报错。`--video-urls` 一次只接 1 个视频。

`--prompt` 建议直接要结构化 JSON，省掉二次解析：

```
按镜头输出 JSON：{"shots":[{"shot":1,"start":0.0,"end":1.2,"shot_size":"近景",
"camera":"固定","scene":"...","action":"...","dialogue":"...","hook":"..."}]}
只输出 JSON，不要解释；每镜必须给 start 与 end，时间以秒计。
```

结果存 `拆片包/router.json`，交给 `build_shot_table.py` 生成对照表骨架。

## 4 拆解增强落表（REA 增强列）

```powershell
python scripts\build_shot_table.py --router "$DIR\拆片包\router.json" `
  --duration <实测时长> --ratio 9:16 --fps 30 --audio yes `
  --out "$DIR\镜头对照表.md"
```

生成骨架后补齐 `src_class`、`conf`、`evidence`、`narrative`、`layers`、`sfx`（口径见 `rea-拆解增强.md`），然后卡门：

```powershell
python scripts\build_shot_table.py --validate "$DIR\镜头对照表.md"
$LASTEXITCODE   # 0 才允许进入生成；2 = 有缺列 / 未判定 / conf=low
```

低置信熔断抽帧（0.1s 步长看某镜）：

```
ffmpeg -y -ss 12.300 -t 0.800 -i "$DIR\原片.mp4" -vf "fps=10" -q:v 2 "$DIR\复核\s02_%03d.jpg"
```

拆片包分层落盘见 `拆片包结构.md`。

## 5 卖点与文案

无专用命令。产物落盘 `产品卖点.md`、`口播重塑对照表.md`、`定稿稿.txt`，口径见 `音频链路.md` 第 2–3 节。要点：钩子只换词不换骨架、转折留在原片同一秒、功能只讲本品真有的。

## 6 参照图

```
FileBatchUpload(["$DIR\白底图.jpg"])      # 取 URL
image_gen / image_edit(本镜关键帧, image_reference_url_list=[白底图URL], 保持原片比例)
```

每张图的提示词都要写：只出现这一款瓶型、不生成字幕角标水印、瓶身标签沿用参考版式不新增文字。

**硬约束**：关键帧只能用白底图派生（`image_reference_url_list=[白底图URL]`），**禁止把原片帧放进参考图**。原片帧一进参考，竞品瓶型与标签就跟着复制，成片会出现「标签是我们的、瓶型是竞品的」。瓶型基准写成 `本品形状基准.txt`（`shape=` / `pump=` / `color=`），回填前由 V8 逐段比对。

标签正面特写的尾帧不要用：模型会在标签上补「净含量: xxx ml」小字，数字随机。段尾改成泵头按压或瓶身侧转 45° 展示纹理。

## 7 分段生成

`video_generation`（调用前先 `tool_search` 取当前 schema，参数以 schema 为准）：

- `model_version` = `seedance_2.0_fast`（写死）
- `duration` = 整数秒，4–15
- `ratio` = 原片实测比例，如 `9:16`
- `image_reference_url_list` = 白底图 + 本镜关键帧（按 `src_class` 决定走图生视频还是静图推拉）
- `input_video_urls` / `input_audio_urls` = `[]`

**批次纪律**：每批最多 2 项生成任务。开批前一次性列出本批行、模型、每段时长、比例、条数与预估额度，`interaction.ask` 确认整批；确认后按 2 段一批推进，中途不再逐行打扰。

提示词按「秒-镜头」写时间轴，并附四句锁定：只出现这一款瓶型、无旧品牌旧标签旧字幕、手部自然不变形、本段不出人声。

## 8 后期（本地 ffmpeg）

```powershell
# 1) 拼接（硬切，无转场；各段同模型同比例，可 -c copy 直拼）
$list = Get-ChildItem "$DIR\段\s*.mp4" | Sort-Object Name | ForEach-Object {
  "file '$($_.FullName.Replace('\','/'))'" }
Set-Content -LiteralPath "$DIR\段\list.txt" -Value $list -Encoding utf8
ffmpeg -y -f concat -safe 0 -i "$DIR\段\list.txt" -c copy "$DIR\拼接.mp4"

# 2) 配音（整片一条轨，duration 取成片秒数）
#    text_to_audio_plus(prompt="<声线+语速+纯人声干声，无BGM无音效> 必须在 N 秒内完整念完，不漏句：<定稿稿>")
#    落地为 $DIR\配音.wav

# 3) TTS 回环（配音阶段就卡住，别等成片）
mediakit-cli video asr-subtitles --video-url "$DIR\配音.wav" --language cmn-Hans-CN --enable-confidence=true
python scripts\build_subs.py <asr结果json> "$DIR\定稿稿.txt" "$DIR\subs.json" <成片秒数>
#    相似度 = min(编辑距离, 余弦)，双向都要 ≥0.85；<0.85 或定稿行未念全 → 重出配音

# 4) 整轨换声（画面不动）
ffmpeg -y -i "$DIR\拼接.mp4" -i "$DIR\配音.wav" -map 0:v:0 -map 1:a:0 `
  -c:v copy -c:a aac -b:a 192k -shortest "$DIR\换声.mp4"

# 5) 逐句字幕（只烧这一次）
python scripts\subs_to_srt.py "$DIR\subs.json" "$DIR\subs.srt"
Push-Location $DIR
ffmpeg -y -i 换声.mp4 -vf "subtitles=subs.srt:force_style='FontName=Microsoft YaHei,FontSize=18,Outline=1,Shadow=0,Alignment=2,MarginV=48'" -c:a copy 成片.mp4
Pop-Location
```

**禁止**：不要烧任何 AI 配音/生成声明条（如「本视频为实景拍摄AI配音非真人发声」）。成片只有逐句台词字幕，顶部与角落留空。

坑：

1. ffmpeg 的 `subtitles=` 过滤器里不能出现 Windows 盘符冒号，必须先 `Push-Location $DIR` 再用相对路径。
2. 字幕文本以定稿稿为准：先对换声后的成片跑一次 ASR 取时间轴，只借时间、不借文字。
3. `-shortest` 只在音轨略长于画面时使用；配音明显短于画面时先重出配音，不靠拉伸补时长。
4. 拼接必须按段名排序，不靠文件系统默认顺序；`list.txt` 用 UTF-8，路径用正斜杠。

## 9 核验（脚本硬门，不许目检替代）

```powershell
python scripts\verify_video.py `
  --video "$DIR\成片.mp4" --script "$DIR\定稿稿.txt" `
  --expect-duration <各段实测时长之和> --expect-ratio 9:16 --spec 1000ml `
  --blacklist "$DIR\黑名单.txt" --review "$DIR\人审签核.json" `
  --pack "$DIR\白底图.jpg" --product-text "$DIR\产品页.txt" --shape-ref "$DIR\本品形状基准.txt" `
  --out "$DIR\核验记录.md" --json "$DIR\核验结果.json" --frames-dir "$DIR\核验帧"
$LASTEXITCODE   # 0 才允许回填；2 有 FAIL；3 环境异常
```

脚本内部已封装 probe / asr / ocr / understand / 1fps 抽帧 / **4s 分段裸露硬扫** / V7 功能归属 / **V8 商品形状**。本版把抽帧与切片改成**本地 ffmpeg**（白名单里没有 `extract-frames` / `segment-scenes`），阈值与 FAIL 规则完全不变。

人审签核：看 `核验帧/` 里按秒命名的图，把 `人审签核模板.json` 的 `ok` 逐段改 `true`，并在 `signed_by` 填真人姓名，另存为 `人审签核.json` 再传 `--review`；写成 Agent/助手/AI 一律 FAIL。

单独复核分段裸露时（手工用）：

```powershell
# 本地等长切 ≤4 秒：必须重编码并强制每 4 秒一个关键帧。
# 只写 -c copy 的话，长 GOP 素材切不开（实测 9.3s/关键帧 10s 只出 1 段），
# 分段裸露扫描就退化成「整片一次判定」，正是明令禁止的做法。
ffmpeg -y -i "$DIR\成片.mp4" -c:v libx264 -preset veryfast -crf 20 `
  -force_key_frames expr:gte(t,n_forced*4) -c:a aac `
  -f segment -segment_time 4 -reset_timestamps 1 "$DIR\段扫\seg_%03d.mp4"
# 每段问一次，只要 JSON 布尔值：
mediakit-cli video video-understand-router --video-urls "$DIR\段扫\seg_001.mp4" --level Quality --prompt "只输出 JSON：{exposed_chest, exposed_butt, exposed_genital, bare_torso} 均为 true/false，不要解释"
```

坑：

1. `video-understand-router` 的 prompt 里出现「是否变形」会被模型原样复述，关键词匹配会假阳性；要求它只输出 JSON 布尔值再解析。
2. OCR Detailed 会把瓶身标签文字一并识别（如 `MINGNEST`、`氨基酸香水沐浴露`），判字幕错位时必须按 ASR 句找最佳匹配，否则标签文字会被误判成字幕漂移。
3. 网络抖动常见 `dial tcp: no such host`、`TLS handshake timeout`、返回缺 `task_id`，脚本已内置重试；仍失败记退出码 3，不要当 PASS。
4. **不要用整片一次判定代替分段**：整片问「有没有裸露」，模型会回「人物裹白色浴巾」，而 12–16s 其实裸上身。必须切片逐段判。

### 9.1 V7 功能归属（也可单独跑）

```powershell
mediakit-cli image image-ocr --image-url "$DIR\白底图.jpg"
python scripts\verify_claims.py --script "$DIR\定稿稿.txt" --pack "$DIR\白底图.jpg" `
  --product-text "$DIR\产品页.txt" --confirmed "$DIR\已核实卖点.txt" `
  --out "$DIR\功能归属.md" --json "$DIR\功能归属.json"
```

坑：

1. `image-ocr` 只有 `--image-url` 一个参数，本地路径可用；返回 `ocr_result[].content`，没有 Detailed / 关键词模式。
2. **证据只能用白底图，不能拿成片帧或原片帧当证据**：帧上已经烧了字幕，OCR 会把竞品台词读成瓶身文字，等于自己给自己开证明。
3. 标签字小，OCR 会出「枪子花」「香水水浴」这类错字，比对必须模糊（编辑距 + 余弦取低，≥0.80），不能等值判断。
4. 每行必须把该行「产品卖点」列导出成 txt 传给 `--product-text`；只靠标签 OCR 会把「温和」「香氛」这类通用词大量误拦。

## 10 回填

```
# 文本列
lark-cli base +record-batch-update --base-token "$BASE" --table-id "$TBL" --as user --json "<JSON>"

# 成片附件
lark-cli base +record-upload-attachment --base-token "$BASE" --table-id "$TBL" \
  --record-id <rec> --field-id <附件字段ID> --file "$DIR\成片.mp4" --as user
```

坑：长文本用 `ConvertTo-Json -Depth 10 -Compress` 写临时文件再整体传入，不手工拼 `\n`。字段名含全角括号与空格，必须与 `+field-list` 返回的 `name` 完全一致。

回填前再查一次该列（防并发）：`+record-get` 已有附件则不重复写。写入结果不明时先回查，不重发同一批写入。
