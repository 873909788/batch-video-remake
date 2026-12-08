#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 build_subs.py 产出的字幕 JSON 转成 SRT，供本地 ffmpeg 烧字幕。

为什么需要：豆包 MediaKit 白名单里没有 `editing add-subtitle-to-video`，
字幕改由 ffmpeg 烧，所以要先把 JSON 换成 SRT。

用法：
  python subs_to_srt.py <subs.json> <out.srt>

兼容两种输入：build_subs.py 输出的数组（[{subtitle_text,start_time,end_time}]），
或 mediakit 任务结果（{subtitles:[...]}，字段名 subtitle_text 相同）。
退出码：0 成功；2 输入无可用字幕。
"""

import json
import os
import sys


def hhmmss(t):
    t = max(0.0, float(t))
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def load(path):
    d = json.load(open(path, encoding="utf-8"))
    if isinstance(d, dict):
        d = d.get("subtitles") or d.get("subs") or []
    return [s for s in d if (s.get("subtitle_text") or "").strip()]


def main():
    if len(sys.argv) < 3:
        print("用法: subs_to_srt.py <subs.json> <out.srt>")
        return 1
    src, out = sys.argv[1], sys.argv[2]
    subs = load(src)
    if not subs:
        print("输入里没有可用字幕", file=sys.stderr)
        return 2

    subs.sort(key=lambda x: float(x["start_time"]))
    lines = []
    for i, s in enumerate(subs, 1):
        start = float(s["start_time"])
        end = max(float(s["end_time"]), start + 0.20)   # 过短会闪，兜到 0.2s
        lines.append(f"{i}\n{hhmmss(start)} --> {hhmmss(end)}\n{s['subtitle_text'].strip()}\n")
    open(out, "w", encoding="utf-8").write("\n".join(lines))
    print(f"[OK] {len(subs)} 条字幕 → {os.path.abspath(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
