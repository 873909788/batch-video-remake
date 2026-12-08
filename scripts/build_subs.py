#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把定稿稿行按 ASR 句级真实时间轴对齐，输出可烧录的字幕 JSON。
硬约束：任何一句的匹配相似度低于阈值即退出码 2，不许静默通过。

用法（保持旧调用兼容）：
  python build_subs.py <asr.json> <lines.txt> <out.json> <成片尾时长> [--min-sim 0.85]
"""

import json
import re
import sys
from difflib import SequenceMatcher


def norm(s: str) -> str:
    s = s or ""
    s = s.replace("明朝", "名巢").replace("黏", "粘")
    s = re.sub(r"[0-9]", "", s)
    s = s.replace("千", "").replace("百", "").replace("十", "").replace("口", "")
    s = re.sub(r"[，。、,.!！?？；;：:\s（）()「」“”\"'’‘·…—~-]", "", s)
    return s


def _vec(s):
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


def sim(a, b):
    """双指标取低：编辑距离 + 余弦，任一不达标即不达标。"""
    return min(SequenceMatcher(None, norm(a), norm(b)).ratio(), cosine(a, b))


def main():
    argv = [a for a in sys.argv[1:]]
    min_sim = 0.85
    if "--min-sim" in argv:
        i = argv.index("--min-sim")
        min_sim = float(argv[i + 1])
        del argv[i:i + 2]
    if len(argv) < 4:
        print("用法: build_subs.py <asr.json> <lines.txt> <out.json> <tail_end> [--min-sim 0.85]")
        sys.exit(1)

    asr_path, lines_path, out_path, tail_end = argv[0], argv[1], argv[2], float(argv[3])
    d = json.load(open(asr_path, encoding="utf-8"))
    segs = [s for s in d.get("subtitles", []) if (s.get("subtitle_text") or "").strip()]
    lines = [l.strip() for l in open(lines_path, encoding="utf-8").read().split("\n") if l.strip()]
    if not segs:
        print("ASR 为空，无法对齐")
        sys.exit(2)

    seg_texts = [norm(s["subtitle_text"]) for s in segs]
    subs, rows = [], []
    j = 0
    for si, seg in enumerate(segs):
        st, en = float(seg["start_time"]), float(seg["end_time"])
        target = seg_texts[si]
        best = None
        for k in range(1, 4):
            if j + k > len(lines):
                break
            cand = "".join(norm(x) for x in lines[j:j + k])
            if not cand:
                continue
            r = sim("".join(lines[j:j + k]), seg["subtitle_text"]) - 0.02 * (k - 1)
            if best is None or r > best[0]:
                best = (r, k)
        if best is None:
            # 该 ASR 句匹配不到任何剩余定稿行
            rows.append((round(0.0, 3), st, seg["subtitle_text"], ""))
            continue
        r, k = best
        group = lines[j:j + k]
        total = sum(len(norm(x)) for x in group) or 1
        t = st
        for x in group:
            share = (en - st) * (len(norm(x)) / total)
            subs.append({"subtitle_text": x, "start_time": round(t, 2), "end_time": round(t + share, 2)})
            t += share
        rows.append((round(r, 3), st, seg["subtitle_text"], "".join(group)))
        j += k

    # 重排序并夹到片长内
    subs.sort(key=lambda x: x["start_time"])
    for s in subs:
        if s["end_time"] > tail_end:
            s["end_time"] = round(tail_end, 2)
        if s["start_time"] >= tail_end:
            s["start_time"] = round(max(tail_end - 0.3, 0), 2)

    print(f"定稿 {len(lines)} 句 / ASR {len(segs)} 句 / 已对齐 {j} 句 / 阈值 {min_sim}")
    bad = [r for r in rows if r[0] < min_sim]
    for r in bad:
        print(f"  低相似 {r[0]:.2f}  [{r[1]:.1f}s] ASR「{r[2]}」↔ 定稿「{r[3]}」")
    problems = []
    if bad:
        problems.append(f"{len(bad)} 句相似度低于 {min_sim}（编辑距+余弦取低）")
    if j < len(lines):
        problems.append(f"定稿有 {len(lines) - j} 句未被念到（语音漏句或被截）")

    # 反向：每个定稿行必须能在 ASR 里找回
    rev_low = []
    for line in lines:
        best_s = max((sim(line, s["subtitle_text"]) for s in segs), default=0.0)
        if best_s < min_sim:
            rev_low.append((round(best_s, 3), line))
    for s, line in rev_low:
        print(f"  反向找不回 {s:.2f} 定稿「{line}」")
    if rev_low:
        problems.append(f"{len(rev_low)} 句定稿在音轨里找不回")

    if problems:
        print("FAIL：" + "；".join(problems))
        sys.exit(2)

    json.dump(subs, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"PASS，写出 {len(subs)} 条字幕 → {out_path}")


if __name__ == "__main__":
    main()
