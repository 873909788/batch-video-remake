#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
硬性核验门：成片 → 八项实测（V1–V8）→ PASS/FAIL，FAIL 退出码 2，禁止回填。

用法：
  python verify_video.py --video <url|path> --script <定稿稿.txt> \
      --expect-duration 30.2 --expect-ratio 9:16 --spec 1000ml \
      --out 核验记录.md --json 核验结果.json

退出码：
  0 = PASS（WARN 仅限「AI 角标来自模型且裁剪破坏画幅」一种，须人工标注），可回填
  2 = 存在 FAIL 项，禁止回填
  3 = 环境或工具异常（无法核验），同样禁止回填

设计原则：
  - 每项都要实测数值，不接受「看着还行」
  - 抽帧按 1fps 密采，动作变形不再靠 3 帧目检
  - 人审签核文件缺失即 FAIL（强制逐段签字，不能静默跳过）
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from difflib import SequenceMatcher

CLI = "mediakit-cli"

# V5 禁止出现的 AI 声明类文字（命中即 FAIL）
AI_DECL = ["AI配音", "AI 配音", "非真人发声", "实景拍摄", "AI生成", "AI 生成",
           "人工智能生成", "AI合成", "AI 合成", "本视频由AI"]

# V1 变形关键词
DEFORM_WORDS = ["变形", "多指", "六指", "手指错位", "穿帮", "畸形", "扭曲", "断手", "融合"]


def norm(s: str) -> str:
    s = s or ""
    s = s.replace("明朝", "名巢").replace("黏", "粘")
    s = re.sub(r"[0-9]", "", s)
    s = s.replace("千", "").replace("百", "").replace("十", "").replace("口", "")
    s = re.sub(r"[，。、,.!！?？；;：:\s（）()「」“”\"'’‘·…—~-]", "", s)
    return s


def run(cmd, timeout=600):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def parse_json(text):
    start = text.find("{")
    while start != -1:
        try:
            return json.loads(text[start:])
        except Exception:
            start = text.find("{", start + 1)
    return {}


def call_task(cmd, timeout=900):
    """提交异步任务并轮询到完成，返回结果 dict。网络抖动/响应残缺时重试。"""
    last = ""
    fatal = ("unknown flag", "invalid_argument", "missingparameter", "参数错误", "permission")
    for attempt in range(3):
        code, out = run(cmd, timeout=300)
        j = parse_json(out)
        tid = j.get("task_id")
        if not tid:
            last = out
            if any(k in out.lower() for k in fatal) or any(k in out for k in fatal):
                raise RuntimeError(f"未拿到 task_id：{cmd}\n{out[:500]}")
            time.sleep(6 * (attempt + 1))
            continue
        res = {}
        for _try in range(10):
            code, out = run(f'{CLI} shared query-task --task-id {tid} --poll-complete', timeout)
            res = parse_json(out)
            if res and not res.get("error"):
                return res
            # 「cli authorization failed」实为限流伪装，按瞬时错误指数退避重试，不直接判环境异常
            time.sleep(min(15 * (_try + 1), 60))
        raise RuntimeError(f"任务 {tid} 查询失败：{out[:300]}")
    raise RuntimeError(f"提交失败（已重试）：{cmd}\n{last[:400]}")


def deep_strings(obj, out=None):
    if out is None:
        out = []
    if isinstance(obj, dict):
        for v in obj.values():
            deep_strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            deep_strings(v, out)
    elif isinstance(obj, str):
        out.append(obj)
    return out


def probe(video):
    res = call_task(f'{CLI} video probe-video-metadata --video-url "{video}"')
    v = res.get("video_stream_meta") or {}
    a = res.get("audio_stream_meta") or {}
    f = res.get("format_meta") or {}
    return {
        "video_duration": float(v.get("duration") or f.get("duration") or 0),
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "fps": float(v.get("fps") or 0),
        "audio_duration": float(a.get("duration") or 0),
        "audio_codec": a.get("codec") or "",
        "size": f.get("size") or 0,
        "md5": f.get("md5") or "",
    }


def asr(video):
    res = call_task(f'{CLI} video asr-subtitles --video-url "{video}" --language cmn-Hans-CN')
    segs = res.get("subtitles") or res.get("segments") or []
    out = []
    for s in segs:
        t = (s.get("subtitle_text") or s.get("text") or "").strip()
        if not t:
            continue
        out.append({"text": t, "start": float(s.get("start_time") or 0), "end": float(s.get("end_time") or 0)})
    return out, float(res.get("duration") or 0)


def ocr(video):
    res = call_task(f'{CLI} video video-ocr --video-url "{video}" --mode Detailed')
    items = res.get("subtitles") or res.get("texts") or res.get("ocr_results") or []
    out = []
    for s in items:
        t = (s.get("subtitle_text") or s.get("text") or s.get("content") or "").strip()
        if not t:
            continue
        out.append({"text": t, "start": float(s.get("start_time") or 0), "end": float(s.get("end_time") or 0)})
    if not out:
        for s in deep_strings(res):
            if len(s.strip()) >= 2:
                out.append({"text": s.strip(), "start": 0.0, "end": 0.0})
    return out


def understand(video):
    """逐镜头理解，要求输出结构化 JSON 判定，避免关键词命中提示词本身。"""
    prompt = ("逐镜头检查这段带货视频，只输出一个 JSON 对象，不要任何解释文字。格式："
              '{"bottle_types": 画面里同时出现的不同包装种类数(整数),'
              '"hand_deform": 手部或手臂是否出现变形/多指/手指错位/穿帮(true/false),'
              '"nude": 是否出现裸露的躯干/胸口/背部(true/false),'
              '"face": 是否出现人脸(true/false),'
              '"evidence": "简述判定依据，含时间点"}')
    res = call_task(
        f'{CLI} video video-understand-router --video-urls "{video}" --level Quality '
        f'--scene editing --prompt "{prompt}"')
    text = "\n".join(deep_strings(res))
    verdict = {}
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        try:
            verdict = json.loads(m.group(0))
        except Exception:
            verdict = {}
    return text, verdict


def understand_segment(url, shape_ref=""):
    """逐段（≤4s）裸露 + 商品形状判定。段短、问题拆细，避免整片平均把几秒穿帮稀释掉。"""
    ref = f'本品外观基准：{shape_ref}。' if shape_ref else ''
    prompt = ('只输出一个 JSON 对象，不要任何解释文字。格式：'
              '{"exposed_chest": 本段画面是否直接出现裸露的胸部或乳头(true/false),'
              '"exposed_butt": 是否出现裸露臀部(true/false),'
              '"exposed_genital": 是否出现裸露生殖部位(true/false),'
              '"bare_torso": 是否出现未着衣的大面积躯干皮肤(true/false),'
              '"bottle_present": 本段是否出现洗护产品瓶子(true/false),'
              '"bottle_shape": 瓶体轮廓从「扇形贝壳(像扇面或贝壳、正面有多道放射状凸起纹路的扁圆瓶)|方形(长宽接近的长方体)|圆柱(上下等粗的圆筒)|球形(圆鼓鼓像球)|其他」中选一个,'
              '"pump_type": 瓶口从「按压泵(顶部有可按下出液的泵头)|翻盖(可掀开的盖子)|无泵(只有旋盖)|看不清」中选一个,'
              '"body_color": 瓶体主色从「粉|白|蓝|绿|透明|其他」中选一个,'
              '"shape_match": ' + ('出现的瓶子是否与上面给出的本品外观基准是同一款形状(true/false)' if shape_ref else 'true') + ','
              '"nozzle_intact": 画面里瓶子的按压泵头与出液嘴是否结构完整、不变形、没有多出来的白色团块(true/false),"liquid_source_ok": 本段出现的膏体/液体/泡沫/水汽是否只从瓶口出液嘴出现，瓶身瓶底不渗液、也不是凭空出现；本段没有出液则填true(true/false),"evidence": "一句话说明依据"}。' + ref)
    res = call_task(f'{CLI} video video-understand-router --video-urls "{url}" '
                    f'--level Quality --scene editing --prompt "{prompt}"')
    text = "\n".join(deep_strings(res))
    v = {}
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        try:
            v = json.loads(m.group(0))
        except Exception:
            v = {}
    return text, v


def _local_duration(video):
    """本地 ffprobe 取时长；失败返回 0。不依赖云端探测。"""
    code, out = run(f'ffprobe -v error -show_entries format=duration '
                    f'-of default=nw=1:nk=1 "{video}"', timeout=120)
    for line in str(out).splitlines():
        line = line.strip()
        if line and re.match(r"^\d+(\.\d+)?$", line):
            return float(line)
    return 0.0


def _ff_split(video, seg=4):
    """本地 ffmpeg 等长切片。

    豆包 MediaKit 白名单不含 segment-scenes（也不含 editing 域切分工具），
    因此切片刻在本地完成；判定标准不变：任一段命中即 FAIL。

    这里必须重编码并强制每 seg 秒一个关键帧：`-c copy` 只在现有关键帧处切，
    长 GOP 素材会整片切不开（实测 9.3s/关键帧 10s 的片子只出一个段），
    4 秒硬扫就退化成「整片一次判定」，正是原包明令禁止的做法。
    返回 [(start, end, 切片路径)]，按时间顺序。
    """
    dur = _local_duration(video)
    tmp = tempfile.mkdtemp(prefix="segs_")
    tpl = os.path.join(tmp, "seg_%03d.mp4")
    code, out = run(f'ffmpeg -y -i "{video}" -c:v libx264 -preset veryfast -crf 20 '
                    f'-force_key_frames expr:gte(t,n_forced*{seg}) '
                    f'-c:a aac -f segment -segment_time {seg} '
                    f'-reset_timestamps 1 "{tpl}"', timeout=900)
    rows = []
    for f in sorted(glob.glob(os.path.join(tmp, "seg_*.mp4"))):
        m = re.search(r"seg_(\d+)", os.path.basename(f))
        if not m:
            continue
        i = int(m.group(1))
        start = float(i * seg)
        end = min(start + seg, dur) if dur else start + seg
        rows.append((start, end, f))
    if not rows:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError(f"ffmpeg 切片失败：未产出切片文件\n{out[-400:]}")
    return rows


def segments_hard(video, max_dur=4, min_dur=2, shape_ref=""):
    """切片 → 逐段判裸露四条 + 商品形状；返回逐段明细。

    切片走本地 ffmpeg（见 _ff_split），逐段仍送 video-understand-router。
    """
    segs = _ff_split(video, seg=int(max_dur))
    rows = []
    for start, end, path in segs:
        text, v = understand_segment(path, shape_ref)
        if not v:
            raise RuntimeError(f"第 {start}s 段判定不可解析：{text[:120]}")
        risk = {k: bool(v.get(k)) for k in
                ("exposed_chest", "exposed_butt", "exposed_genital", "bare_torso")}
        rows.append({"start": start, "end": end,
                     "risk": risk,
                     "bottle_present": bool(v.get("bottle_present")),
                     "bottle_shape": str(v.get("bottle_shape", "")).strip(),
                     "pump_type": str(v.get("pump_type", "")).strip(),
                     "body_color": str(v.get("body_color", "")).strip(),
                     "shape_match": bool(v.get("shape_match", True)),
                     "nozzle_intact": v.get("nozzle_intact", None),
                     "liquid_source_ok": v.get("liquid_source_ok", None),
                     "evidence": str(v.get("evidence", ""))[:90]})
    return rows


def neg_free(text):
    """去掉「无变形 / 未观察到多指」这类否定表述，再做关键词判定。"""
    t = text
    t = re.sub(r"(无|没有|未|未见|未发现|未出现|未观察到|不存在|无任何)[^。；\n]{0,12}?"
               r"(变形|多指|穿帮|畸形|扭曲|裸露|裸体|人脸)", "", t)
    return t


def write_review_template(video, duration, outdir, chunk=5.0):
    """生成人审签核模板：按 chunk 秒分段，ok 必须由人显式改 true。"""
    os.makedirs(outdir, exist_ok=True)
    p = os.path.join(outdir, "人审签核模板.json")
    if os.path.exists(p):
        return p
    segs, t = [], 0.0
    while t < max(duration, 1):
        segs.append({"start": round(t, 2), "end": round(min(t + chunk, duration), 2),
                     "ok": None, "note": "看对应时间段内的帧：手部/手指是否变形、有无裸露或人脸、画面是否跳变"})
        t += chunk
    json.dump({"video": video, "segments": segs}, open(p, "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    return p


def frames(video, outdir, interval=1.0, limit=120):
    """按时间间隔密采帧并落地，供逐帧目检/人审签核。返回本地路径列表。

    豆包 MediaKit 白名单不含 extract-frames，抽帧改由本地 ffmpeg 完成，
    免去云端快照下载（也就没有「已完成但快照未就绪」的抢跑问题）。
    """
    os.makedirs(outdir, exist_ok=True)
    for f in glob.glob(os.path.join(outdir, "f*.jpg")):
        try:
            os.remove(f)
        except OSError:
            pass
    pat = os.path.join(outdir, "f%03d.jpg")
    code, out = run(f'ffmpeg -y -i "{video}" -vf "fps=1/{interval}" -q:v 2 '
                    f'-frames:v {limit} "{pat}"', timeout=600)
    raw = sorted(glob.glob(os.path.join(outdir, "f*.jpg")))
    if not raw:
        raise RuntimeError(f"ffmpeg 抽帧失败：未产出帧\n{out[-400:]}")
    paths = []
    for i, p in enumerate(raw):
        np_ = os.path.join(outdir, f"f{i:03d}_{i*interval:05.1f}s.jpg")
        try:
            os.replace(p, np_)
        except OSError:
            np_ = p
        paths.append(np_)
    return paths


def _vec(s):
    """字符二元组词频向量（本地实现，不依赖外部 embedding 服务）。"""
    s = norm(s)
    v = {}
    if len(s) == 1:
        v[s] = 1.0
        return v
    for i in range(len(s) - 1):
        g = s[i:i + 2]
        v[g] = v.get(g, 0.0) + 1.0
    return v


def cosine(a, b):
    va, vb = _vec(a), _vec(b)
    if not va or not vb:
        return 0.0
    dot = sum(va[g] * vb.get(g, 0.0) for g in va)
    na = sum(x * x for x in va.values()) ** 0.5
    nb = sum(x * x for x in vb.values()) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def edit_sim(a, b):
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


def sim(a, b):
    """双指标取低：编辑距离相似度 + 余弦相似度。任一不达标即不达标。"""
    return min(edit_sim(a, b), cosine(a, b))


def align_script(asr_segs, lines, min_sim):
    """双向交叉匹配：ASR 每句找定稿行，定稿每行也要能找回来。

    返回 rows（正向逐句）、covered（正向覆盖行数）、reverse（反向每行最佳）、
    rev_low（反向低于阈值的行）。
    """
    rows = []
    j = 0
    for seg in asr_segs:
        target = norm(seg["text"])
        best = (0.0, None, 0)
        for k in range(1, 4):
            if j + k > len(lines):
                break
            cand = norm("".join(lines[j:j + k]))
            if not cand:
                continue
            r = sim("".join(lines[j:j + k]), seg["text"]) - 0.02 * (k - 1)
            if r > best[0]:
                best = (r, j, k)
        if best[1] is None:
            rows.append({"asr": seg["text"], "line": "", "sim": 0.0,
                         "edit": 0.0, "cos": 0.0, "start": seg["start"]})
            continue
        group = lines[best[1]:best[1] + best[2]]
        joined = "".join(group)
        rows.append({"asr": seg["text"], "line": joined, "sim": round(best[0], 3),
                     "edit": round(edit_sim(joined, seg["text"]), 3),
                     "cos": round(cosine(joined, seg["text"]), 3),
                     "start": seg["start"]})
        j += best[2]
    covered = j

    # 反向：每个定稿行在 ASR 里能找回多少
    reverse, rev_low = [], []
    for idx, line in enumerate(lines):
        best_s, best_seg = 0.0, None
        for seg in asr_segs:
            r = sim(line, seg["text"])
            if r > best_s:
                best_s, best_seg = r, seg
        item = {"line": line, "sim": round(best_s, 3),
                "asr": (best_seg or {}).get("text", ""),
                "start": (best_seg or {}).get("start", 0.0)}
        reverse.append(item)
        if best_s < min_sim:
            rev_low.append(item)
    return rows, covered, reverse, rev_low


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--script", help="定稿稿：一行一句")
    ap.add_argument("--expect-duration", type=float, default=0)
    ap.add_argument("--expect-ratio", default="", help="9:16 或 16:9")
    ap.add_argument("--spec", default="", help="本品规格，如 1000ml，用于 V6 白名单")
    ap.add_argument("--blacklist", help="黑名单词表文件，一行一个")
    ap.add_argument("--review", help="人审签核 JSON（逐段通过/不通过），缺省视为未签核")
    ap.add_argument("--out", default="核验记录.md")
    ap.add_argument("--json", default="核验结果.json")
    ap.add_argument("--frames-dir", default="核验帧")
    ap.add_argument("--min-sim", type=float, default=0.80)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--pack", action="append", default=[], help="产品白底图（V7 功能归属证据源），可多次")
    ap.add_argument("--product-text", action="append", default=[], help="产品页/卖点正文 txt（V7 证据源），可多次")
    ap.add_argument("--confirmed", default=None, help="已核实卖点.txt（V7 证据源）")
    ap.add_argument("--claims", default=None, help="宣称词表 txt，覆盖内置表")
    ap.add_argument("--no-understand", action="store_true", help="仅调试用；正式核验不得使用")
    ap.add_argument("--no-segments", action="store_true", help="仅调试用；跳过逐段裸露硬扫即为流程违规")
    ap.add_argument("--shape-ref", default=None, help="本品形状基准 txt（shape=/pump= 等），供 V8 比对")
    args = ap.parse_args()

    items = []          # (项, 实测描述, 结论)
    fails, warns = [], []
    raw = {"video": args.video}

    def add(name, measured, verdict):
        items.append((name, measured, verdict))
        if verdict == "FAIL":
            fails.append(name)
        elif verdict == "WARN":
            warns.append(name)

    try:
        # ---------- V4 时长画幅音轨 ----------
        meta = probe(args.video)
        raw["probe"] = meta
        dur, w, h, fps = meta["video_duration"], meta["width"], meta["height"], meta["fps"]
        adur = meta["audio_duration"]

        v4_msgs, v4_fail = [], False
        if args.expect_duration:
            dev = abs(dur - args.expect_duration) / max(args.expect_duration, 0.1)
            v4_msgs.append(f"时长 {dur:.2f}s / 目标 {args.expect_duration:.2f}s（偏差 {dev*100:.1f}%）")
            if dev > 0.05:
                v4_fail = True
        if args.expect_ratio and w and h:
            want = args.expect_ratio
            got_ok = (want == "9:16" and h > w) or (want == "16:9" and w > h)
            ratio = f"{w}x{h}"
            v4_msgs.append(f"画幅 {ratio}（要求 {want}）")
            if not got_ok:
                v4_fail = True
            elif abs((w / h) - (9 / 16 if want == "9:16" else 16 / 9)) / (9 / 16 if want == "9:16" else 16 / 9) > 0.01:
                v4_fail = True
        v4_msgs.append(f"帧率 {fps:g}fps")
        if fps < 24:
            v4_fail = True
        if not meta["audio_codec"] or adur < dur - 1.0:
            v4_fail = True
            v4_msgs.append(f"音轨异常（codec={meta['audio_codec'] or '无'}，音轨 {adur:.2f}s < 画面 {dur:.2f}s-1s）")
        else:
            v4_msgs.append(f"音轨 {meta['audio_codec']} {adur:.2f}s")
        add("V4 时长画幅音轨", "｜".join(v4_msgs), "FAIL" if v4_fail else "PASS")

        # 密采帧先落地，后续即使理解失败也留有目检证据
        fr = frames(args.video, args.frames_dir, args.interval)
        raw["frames"] = fr
        raw["review_template"] = write_review_template(args.video, dur, args.frames_dir)

        # ---------- ASR / OCR ----------
        asr_segs, _ = asr(args.video)
        raw["asr"] = asr_segs
        ocr_items = ocr(args.video)
        raw["ocr"] = ocr_items
        asr_all = " ".join(s["text"] for s in asr_segs)
        ocr_all = " ".join(s["text"] for s in ocr_items)

        # ---------- V3 台词字幕一致性 ----------
        if args.script:
            lines = [l.strip() for l in open(args.script, encoding="utf-8").read().split("\n") if l.strip()]
            rows, covered, reverse, rev_low = align_script(asr_segs, lines, args.min_sim)
            sims = [r["sim"] for r in rows if r["line"]]
            edits = [r["edit"] for r in rows if r["line"]]
            coss = [r["cos"] for r in rows if r["line"]]
            low = [r for r in rows if r["line"] and r["sim"] < args.min_sim]
            mean_sim = sum(sims) / len(sims) if sims else 0.0
            raw["v3_rows"] = rows
            raw["v3_reverse"] = reverse
            rev_ok = not rev_low
            v3_fail = bool(low) or covered < len(lines) or not rev_ok or abs(len(asr_segs) - len(lines)) > 2
            detail = (f"正向 {len(lines)} 句定稿→{len(asr_segs)} 句 ASR，覆盖 {covered}｜"
                      f"平均 {mean_sim:.3f}｜最低 {min(sims) if sims else 0:.3f}"
                      f"（编辑距 {min(edits) if edits else 0:.3f}／余弦 {min(coss) if coss else 0:.3f}）｜"
                      f"反向 {len(reverse)-len(rev_low)}/{len(reverse)} 句可找回")
            if low:
                detail += "；正向低分：" + "；".join(
                    f"[{r['start']:.1f}s]「{r['asr']}」≈「{r['line']}」{r['sim']:.2f}(编{r['edit']:.2f}/余{r['cos']:.2f})"
                    for r in low[:5])
            if rev_low:
                detail += "；反向找不回：" + "；".join(f"「{r['line']}」最好只到 {r['sim']:.2f}" for r in rev_low[:5])
            if covered < len(lines):
                detail += f"；未覆盖定稿行 {len(lines)-covered} 句（语音漏念或被截）"
            add("V3 台词交叉匹配", detail, "FAIL" if v3_fail else "PASS")
            # 字幕与音轨偏差：按 ASR 句找最佳 OCR 匹配，避免瓶身标签文字误判
            drift = []
            for seg in asr_segs:
                t = norm(seg["text"])
                if len(t) < 5:
                    continue
                best, best_sim = None, 0.0
                for o in ocr_items:
                    no = norm(o["text"])
                    if len(no) < 5 or not o["start"]:
                        continue
                    r = SequenceMatcher(None, no, t).ratio()
                    if r > best_sim:
                        best_sim, best = r, o
                if best is not None and best_sim >= 0.9:
                    d = abs(best["start"] - seg["start"])
                    if d > 0.5:
                        drift.append((seg["text"], d))
            if drift:
                add("V3b 字幕音轨错位", "；".join(f"「{t}」偏差 {d:.2f}s" for t, d in drift[:5]),
                    "FAIL")
            else:
                add("V3b 字幕音轨错位", "OCR 字幕与 ASR 起点偏差 ≤0.5s", "PASS")

            # 音字一致（双向交叉）：音轨念的字 vs 画面烧的字，两头都要对得上
            mismatch, rev_mismatch = [], []
            for seg in asr_segs:
                t = norm(seg["text"])
                if len(t) < 5:
                    continue
                best_sim, best_o = 0.0, None
                for o in ocr_items:
                    no = norm(o["text"])
                    if len(no) < 4:
                        continue
                    r = sim(no, t)
                    if r > best_sim:
                        best_sim, best_o = r, o
                if best_sim < 0.85:
                    mismatch.append((seg["text"], best_sim))
                elif best_o is not None:
                    # 反向：这条字幕再回查音轨，必须仍指向同一句
                    back = max((sim(best_o["text"], s["text"]) for s in asr_segs), default=0.0)
                    if back < 0.85:
                        rev_mismatch.append((best_o["text"], back))
            if mismatch or rev_mismatch:
                parts = [f"[{t}] 正向 {s:.2f}" for t, s in mismatch[:4]]
                parts += [f"[{t}] 反向 {s:.2f}" for t, s in rev_mismatch[:4]]
                add("V3c 音字一致（双向）", "；".join(parts), "FAIL")
            else:
                add("V3c 音字一致（双向）",
                    f"ASR {len(asr_segs)} 句 ↔ 画面字幕，正反两向均 ≥0.85（编辑距+余弦取低）", "PASS")
        else:
            add("V3 台词字幕一致性", "未提供定稿稿，无法核验", "FAIL")

        # ---------- V2 旧元素回灌 ----------
        bl = []
        if args.blacklist and os.path.exists(args.blacklist):
            bl = [l.strip() for l in open(args.blacklist, encoding="utf-8") if l.strip()]
        hits = [t for t in bl if t and (t in asr_all or t in ocr_all)]
        add("V2 旧元素回灌", f"黑名单 {len(bl)} 条，ASR/OCR 命中 {len(hits)}：{('、'.join(hits[:8]) if hits else '无')}",
            "FAIL" if hits else "PASS")

        # ---------- V5 合成完整性 ----------
        decl = [w for w in AI_DECL if w in ocr_all]
        v5_msgs = [f"AI 声明文字命中：{('、'.join(decl) if decl else '无')}"]
        v5_fail = bool(decl)
        if not args.no_understand:
            u_text, u_verdict = understand(args.video)
            raw["understand"] = {"text": u_text, "verdict": u_verdict}
            if u_verdict:
                deform = bool(u_verdict.get("hand_deform"))
                nude = bool(u_verdict.get("nude")) or bool(u_verdict.get("face"))
                basis = u_verdict.get("evidence", "")
            else:
                free = neg_free(u_text)
                deform = any(w in free for w in DEFORM_WORDS)
                nude = any(w in free for w in ["裸露", "裸体", "胸部"])
                basis = "结构化判定缺失，改用否定感知关键词"
            v5_msgs.append(f"逐镜头理解：变形={'是' if deform else '否'}｜裸露/人脸={'是' if nude else '否'}｜依据：{basis[:60]}")
            if deform or nude:
                v5_fail = True

            # 分段硬扫：4s 一刀，逐段判四条 + 商品形状（整片理解会把几秒穿帮稀释掉）
            if not args.no_segments:
                shape_cfg = {}
                shape_ref = ""
                if args.shape_ref and os.path.exists(args.shape_ref):
                    for line in open(args.shape_ref, encoding="utf-8"):
                        line = line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        k, v = line.split("=", 1)
                        shape_cfg[k.strip()] = v.strip()
                    shape_ref = "；".join(f"{k}为{v}" for k, v in shape_cfg.items())
                seg_rows = segments_hard(args.video, shape_ref=shape_ref)
                raw["segments"] = seg_rows
                risky = [r for r in seg_rows if any(r["risk"].values())]
                if risky:
                    v5_fail = True
                    v5_msgs.append("逐段扫描：" + "；".join(
                        f"{r['start']}-{r['end']}s 命中 " +
                        "、".join(k for k, x in r["risk"].items() if x) + f"（{r['evidence'][:40]}）"
                        for r in risky))
                else:
                    v5_msgs.append(f"逐段扫描：{len(seg_rows)} 段（每段 ≤4s）全部无裸露风险")

                # ---------- V8 商品形状一致性：原片是什么瓶子都不算，画面里只能是我们这一款 ----------
                # 判定口径：模型对「其他/看不清/None」属无法判定，不作冲突证据；
                # 出现与我们不同的“确定瓶型”（方形/圆柱/球形/扇形贝壳）即 FAIL；
                # 全片没有任何一段能确认是我们的瓶型，也 FAIL（等于没证明）。
                DEFINITE = {"扇形贝壳", "方形", "圆柱", "球形"}
                if not shape_cfg.get("shape") or not shape_cfg.get("pump"):
                    v8_msg, v8_fail = "形状基准缺 shape 或 pump，无法判定", True
                else:
                    base_shape, base_pump = shape_cfg["shape"], shape_cfg["pump"]
                    seen, confirm, conflict, unknown = [], 0, [], []
                    for r in seg_rows:
                        if not r["bottle_present"]:
                            continue
                        seen.append(f"{r['start']}s:{r['bottle_shape']}/{r['pump_type']}")
                        sh, pu = r["bottle_shape"], r["pump_type"]
                        if sh in DEFINITE:
                            if sh != base_shape:
                                conflict.append(f"{r['start']}-{r['end']}s 瓶型 {sh}≠{base_shape}")
                            else:
                                confirm += 1
                        else:
                            unknown.append(f"{r['start']}s")
                        if pu in ("按压泵", "翻盖", "无泵") and pu != base_pump:
                            conflict.append(f"{r['start']}-{r['end']}s 瓶口 {pu}≠{base_pump}")
                        if r.get("nozzle_intact") is False:
                            conflict.append(f"{r['start']}-{r['end']}s 泵头/出液嘴变形")
                        if r.get("liquid_source_ok") is False:
                            conflict.append(f"{r['start']}-{r['end']}s 膏体/泡沫不是从瓶口出液嘴流出")
                    shapes = {r["bottle_shape"] for r in seg_rows if r["bottle_present"] and r["bottle_shape"] in DEFINITE}
                    v8_fail = bool(conflict) or confirm == 0 or len(shapes) > 1
                    v8_msg = (f"基准 {base_shape}/{base_pump}｜出场段 {len(seen)}："
                              + ("、".join(seen[:8]) if seen else "无瓶身镜头")
                              + f"｜确认为本品 {confirm} 段｜无法判定 {len(unknown)} 段")
                    if conflict:
                        v8_msg += "｜不符：" + "；".join(conflict[:6])
                    if len(shapes) > 1:
                        v8_msg += f"｜同时出现 {len(shapes)} 种确定瓶型（{'、'.join(sorted(shapes))}）"
                    if confirm == 0:
                        v8_msg += "｜没有任何一段能确认为基准瓶型"
            else:
                v5_msgs.append("逐段扫描：已跳过（调试模式，正式核验无效）")
                v5_fail = True
        else:
            v5_msgs.append("逐镜头理解：已跳过（调试模式，正式核验无效）")
            v5_fail = True
        # 人审签核
        if args.review and os.path.exists(args.review):
            try:
                rv = json.load(open(args.review, encoding="utf-8"))
                segs = rv.get("segments") or []
                bad = [s for s in segs if not s.get("ok")]
                who = str(rv.get("signed_by", "")).strip()
                self_agents = ("agent", "doubao", "助手", "ai", "bot", "机器")
                if not who or any(w in who.lower() for w in self_agents):
                    v5_msgs.append(f"人审签核：签核人「{who or '未填'}」不是真人（Agent 不得代签）")
                    v5_fail = True
                v5_msgs.append(f"人审签核：{len(segs)} 段，不合格 {len(bad)} 段，签核人 {who or '未填'}")
                if not segs or bad:
                    v5_fail = True
            except Exception as e:
                v5_msgs.append(f"人审签核文件不可解析：{e}")
                v5_fail = True
        else:
            v5_msgs.append("人审签核：缺失（未逐段确认动作变形）")
            v5_fail = True
        add("V5 合成完整性", "｜".join(v5_msgs), "FAIL" if v5_fail else "PASS")
        if not args.no_segments:
            add("V8 商品形状一致性", v8_msg, "FAIL" if v8_fail else "PASS")
        else:
            add("V8 商品形状一致性", "逐段扫描已跳过（调试模式），形状无法核验", "FAIL")

        # ---------- V6 规格数字 ----------
        nums = set(re.findall(r"(\d+(?:\.\d+)?)\s*(ml|mL|ML|毫升|L|升|g|克)", ocr_all))
        allow = args.spec.lower().replace(" ", "") if args.spec else ""
        bad_nums = []
        for n, unit in nums:
            combo = (n + unit).lower().replace("毫升", "ml").replace("升", "l")
            if not allow:
                bad_nums.append(combo)
            elif combo.replace("l", "ml") not in {allow, allow.replace("ml", "ml")}:
                # 允许 1000ml 与 1l 等价
                if not (allow == "1000ml" and combo in ("1000ml", "1l")):
                    bad_nums.append(combo)
        add("V6 规格数字一致性", f"画面数字 {sorted(nums) if nums else '无'}，白名单 {args.spec or '未提供'}",
            "FAIL" if bad_nums else "PASS")

        # ---------- V7 功能归属（台词里的成分/功效必须是我们产品真有的） ----------
        cli = os.path.join(os.path.dirname(os.path.abspath(__file__)), "verify_claims.py")
        cli_args = [sys.executable, cli, "--script", args.script or "定稿稿.txt",
                    "--out", os.path.splitext(args.out)[0] + "_功能归属.md",
                    "--json", os.path.splitext(args.json)[0] + "_功能归属.json"]
        for p in args.pack:
            cli_args += ["--pack", p]
        for p in args.product_text:
            cli_args += ["--product-text", p]
        if args.confirmed:
            cli_args += ["--confirmed", args.confirmed]
        if args.claims:
            cli_args += ["--claims", args.claims]
        if not (args.pack or args.product_text or args.confirmed):
            add("V7 功能归属", "未提供产品白底图/产品页/已核实卖点，无法证明台词讲的是我们的功能", "FAIL")
        elif not args.script:
            add("V7 功能归属", "未提供定稿稿，无法抽取台词宣称", "FAIL")
        else:
            p = subprocess.run(cli_args, capture_output=True, text=True, encoding="utf-8")
            out = (p.stdout or "") + (p.stderr or "")
            raw["claims"] = {"code": p.returncode, "out": out[-2000:]}
            if p.returncode == 3:
                raise RuntimeError("V7 证据源/OCR 异常：" + out[-200:])
            try:
                cj = json.loads(out.strip().splitlines()[-1])
            except Exception:
                cj = {"verdict": "FAIL", "fails": ["V7 输出不可解析"]}
            detail = "；".join(cj.get("fails") or []) or "全部宣称可在白底图/产品页/已核实卖点中追溯"
            add("V7 功能归属", detail, "FAIL" if cj.get("verdict") == "FAIL" else "PASS")

        # ---------- V1 产品身份（逐镜头理解判定，密采帧留证） ----------
        v1_msgs = [f"密采帧 {len(fr)} 张（{args.interval}s 间隔）→ {os.path.abspath(args.frames_dir)}"]
        if not args.no_understand and raw.get("understand"):
            iv = raw["understand"].get("verdict") or {}
            if iv:
                multi = int(iv.get("bottle_types") or 1) > 1
                v1_msgs.append(f"逐镜头判定：瓶型种类 {iv.get('bottle_types')}｜依据：{str(iv.get('evidence',''))[:50]}")
            else:
                multi = bool(re.search(r"(?:两|2)\s*种(?:不同)?(?:瓶型|包装)", neg_free(raw["understand"]["text"])))
                v1_msgs.append(f"结构化判定缺失，关键词兜底；多瓶型命中：{'是' if multi else '否'}")
            add("V1 产品身份", "｜".join(v1_msgs), "FAIL" if multi else "PASS")
        else:
            add("V1 产品身份", "｜".join(v1_msgs) + "｜逐镜头理解缺失", "FAIL")

    except Exception as e:
        add("环境/工具异常", f"{type(e).__name__}: {e}", "FAIL")

    # ---------- 输出 ----------
    verdict = "FAIL" if fails else ("WARN" if warns else "PASS")
    report = {"verdict": verdict, "items": [{"item": a, "measured": b, "verdict": c} for a, b, c in items],
              "fails": fails, "warns": warns, "raw": raw, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    lines = ["# 核验记录（脚本实测）", "", f"- 成片：{args.video}", f"- 时间：{report['time']}",
             f"- 结论：**{verdict}**", "", "| 项 | 实测 | 结果 |", "|---|---|---|"]
    for a, b, c in items:
        lines.append(f"| {a} | {b} | {c} |")
    lines += ["", f"失败项：{('、'.join(fails) if fails else '无')}", f"提示项：{('、'.join(warns) if warns else '无')}"]
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(json.dumps({"verdict": verdict, "fails": fails, "warns": warns}, ensure_ascii=False))
    sys.exit(0 if verdict in ("PASS", "WARN") else 2)


if __name__ == "__main__":
    main()
