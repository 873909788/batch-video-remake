#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
镜头对照表生成与校验（豆包版 · REA 增强列）

两个用途：

1) 生成骨架：把 video-understand-router 的结构化结果转成《镜头对照表.md》，
   八列照原模板，右侧追加 src_class / ai_edit / conf / evidence / narrative / layers / sfx。
   拿不到值的列留空并标 `low`，不做猜测。

2) 卡硬门：`--validate` 检查已填好的对照表，任何一镜缺四维或增强列、或取值非法，
   退出码 2，禁止进入生成。这一步替代「我看着填全了」的目检。

用法：
  python build_shot_table.py --router router.json --out 镜头对照表.md \
      --duration 32.5 --ratio 9:16 --fps 30 --audio yes

  python build_shot_table.py --validate 镜头对照表.md

退出码：0 通过（或已生成）；2 校验不通过；3 输入不可解析
"""

import argparse
import json
import os
import re
import sys

SRC_CLASS = {
    "live", "stock", "aigen", "digital_human", "render3d", "anim2d",
    "stopmotion", "code_render", "screen_capture", "still_push", "still",
}
AI_EDIT = {"none", "face_swap", "lip_sync", "style", "wardrobe", "bg_replace"}
CONF = {"high", "med", "low"}

# 四维 + 增强列的必填项（表头名 → 允许为空？）
REQUIRED = ["镜号", "起止秒", "景别", "机位/运镜", "画面（场景·陈设·道具·光线·产品位置）",
            "动作（手部序列）", "钩子", "该镜台词",
            "src_class", "ai_edit", "conf", "evidence", "narrative", "layers", "sfx"]

ALIASES = {
    "镜号": ("shot", "shot_id", "index", "id", "镜号"),
    "start": ("start", "start_time", "start_sec", "起始", "开始"),
    "end": ("end", "end_time", "end_sec", "结束"),
    "景别": ("shot_size", "framing", "size", "景别", "景"),
    "机位/运镜": ("camera", "camera_move", "movement", "机位", "运镜"),
    "画面（场景·陈设·道具·光线·产品位置）": ("scene", "visual", "frame", "画面", "description"),
    "动作（手部序列）": ("action", "actions", "动作", "motion"),
    "钩子": ("hook", "钩子", "catch"),
    "该镜台词": ("dialogue", "line", "台词", "voiceover", "speech"),
    "src_class": ("src_class", "source_class", "来源类别"),
    "ai_edit": ("ai_edit", "ai_edits", "ai加工"),
    "conf": ("conf", "confidence", "置信度"),
    "evidence": ("evidence", "证据"),
    "narrative": ("narrative", "叙事"),
    "layers": ("layers", "overlay", "叠层"),
    "sfx": ("sfx", "sound", "音效"),
}


def norm_key(s):
    return re.sub(r"\s+", "", str(s)).lower()


def pick(d, field):
    """按别名取值，返回字符串（空串表示没有）。"""
    keys = {norm_key(k): v for k, v in d.items()}
    for a in ALIASES.get(field, (field,)):
        k = norm_key(a)
        if k in keys and keys[k] not in (None, "", [], {}):
            v = keys[k]
            if isinstance(v, (list, tuple)):
                v = " / ".join(str(x).strip() for x in v if str(x).strip())
            elif isinstance(v, dict):
                v = " ".join(f"{k2}={v2}" for k2, v2 in v.items())
            return str(v).strip()
    return ""


def load_shots(path):
    """router 结果可能是：{shots:[...]}、[...]、mediakit 的 {contents:[文本]}。"""
    raw = open(path, encoding="utf-8", errors="replace").read()
    try:
        data = json.loads(raw)
    except Exception:
        data = None

    if data is not None:
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            for key in ("shots", "segments", "beats", "分镜"):
                if isinstance(data.get(key), list):
                    return data[key]
            if isinstance(data.get("contents"), list):
                return load_from_text("\n".join(str(x) for x in data["contents"]))
    return load_from_text(raw)


def load_from_text(text):
    """从模型自由文本里抠出第一个含 shots 的 JSON。"""
    for m in re.finditer(r"\{[\s\S]*\}", text):
        try:
            obj = json.loads(m.group(0))
        except Exception:
            continue
        if isinstance(obj, dict):
            for key in ("shots", "segments", "分镜"):
                if isinstance(obj.get(key), list):
                    return obj[key]
    raise ValueError("输入里找不到可解析的 shots 数组（需要 JSON，不是自然语言段落）")


def secs(v, default=""):
    """把 '0.000' / '00:01.200' / 1.2 统一成保留三位小数的秒。"""
    if v == "":
        return default
    s = str(v).strip()
    if ":" in s:
        mm, ss = s.split(":")[-2:]
        return f"{int(mm)*60 + float(ss):.3f}"
    try:
        return f"{float(s):.3f}"
    except ValueError:
        return s


def build(shots, meta):
    rows = []
    for i, sh in enumerate(shots, 1):
        idx = pick(sh, "镜号") or str(i)
        s = secs(pick(sh, "start"))
        e = secs(pick(sh, "end"))
        span = f"{s}–{e}" if (s or e) else ""
        src = pick(sh, "src_class") or "unknown"
        ai = pick(sh, "ai_edit") or "none"
        conf = pick(sh, "conf") or "low"
        rows.append([
            idx, span, pick(sh, "景别"), pick(sh, "机位/运镜"),
            pick(sh, "画面（场景·陈设·道具·光线·产品位置）"),
            pick(sh, "动作（手部序列）"), pick(sh, "钩子"), pick(sh, "该镜台词"),
            src, ai, conf, pick(sh, "evidence"),
            pick(sh, "narrative"), pick(sh, "layers"), pick(sh, "sfx"), "",
        ])
    return rows


TEMPLATE_HEAD = """# 镜头对照表（生成骨架 · 待人工补齐）

成片：__________　实测时长：{dur}s　画幅：{ratio}　fps：{fps}　原片音轨：{audio}

> 本文件由 `scripts/build_shot_table.py` 从 router 结构化结果生成。空列即未填：
> `src_class=unknown` 或 `conf=low` 的镜头**禁止进生成**，先按 `rea-拆解增强.md` 第 7 节熔断复核。
"""


def write_table(rows, out, meta):
    head = TEMPLATE_HEAD.format(**meta)
    cols = REQUIRED + ["新片关键帧"]
    lines = ["## 逐镜四维表（八列照旧 + 七列增强）", "",
             "| " + " | ".join(cols) + " |",
             "|" + "---|" * len(cols)]
    for r in rows:
        lines.append("| " + " | ".join(str(c) for c in r) + " |")
    open(out, "w", encoding="utf-8").write(head + "\n" + "\n".join(lines) + "\n")
    return out


def parse_md(path):
    """取 markdown 表格数据行（跳表头分隔线与表头）。"""
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            ln = ln.rstrip("\n")
            if not ln.strip().startswith("|"):
                continue
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if not cells or set("".join(cells)) <= set("-: "):
                continue
            if cells[0] == "镜号" or cells[0].startswith("镜号"):
                header = cells
                continue
            out.append(cells)
    return out


def validate(path, header_hint=None):
    """返回 (问题列表, 数据行数)。任何问题即不合格。"""
    probs = []
    rows = parse_md(path)
    if not rows:
        return ["对照表里没有可校验的镜头行"], 0
    for n, cells in enumerate(rows, 1):
        # 列位置按模板固定顺序；列数不足按缺列处理
        if len(cells) < len(REQUIRED):
            probs.append(f"第 {n} 行只有 {len(cells)} 列，模板要求 {len(REQUIRED)} 列")
            continue
        for i, col in enumerate(REQUIRED):
            if not cells[i]:
                probs.append(f"第 {n} 行（镜号 {cells[0]}）缺列：{col}")
        src, ai, conf = cells[8], cells[9], cells[10]
        if src and src not in SRC_CLASS and src != "unknown":
            probs.append(f"第 {n} 行 src_class 非法：{src}")
        if src == "unknown":
            probs.append(f"第 {n} 行 src_class 未判定")
        if ai and ai not in AI_EDIT:
            probs.append(f"第 {n} 行 ai_edit 非法：{ai}")
        if conf not in CONF:
            probs.append(f"第 {n} 行 conf 非法：{conf or '空'}")
        if conf == "low":
            probs.append(f"第 {n} 行 conf=low，未过熔断，禁止进生成")
    return probs, len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", help="router 结构化结果（JSON 或含 JSON 的文本）")
    ap.add_argument("--out", default="镜头对照表.md")
    ap.add_argument("--duration", default="____")
    ap.add_argument("--ratio", default="____")
    ap.add_argument("--fps", default="____")
    ap.add_argument("--audio", default="有/无")
    ap.add_argument("--validate", help="校验已填好的对照表，退出码 2 表示不合格")
    a = ap.parse_args()

    if a.validate:
        probs, n = validate(a.validate)
        if probs:
            print(f"[FAIL] {n} 行，{len(probs)} 处问题：")
            for p in probs:
                print("  - " + p)
            return 2
        print(f"[PASS] {n} 行，四维与增强列齐全，取值合法。")
        return 0

    if not a.router:
        print("缺少 --router（或改用 --validate 校验已有表）", file=sys.stderr)
        return 3
    try:
        shots = load_shots(a.router)
    except Exception as e:
        print(f"[ERR] {e}", file=sys.stderr)
        return 3
    if not shots:
        print("[ERR] shots 为空", file=sys.stderr)
        return 3

    meta = {"dur": a.duration, "ratio": a.ratio, "fps": a.fps, "audio": a.audio}
    rows = build(shots, meta)
    write_table(rows, a.out, meta)
    low = sum(1 for r in rows if r[10] == "low")
    unknown = sum(1 for r in rows if r[8] == "unknown")
    print(f"[OK] {len(rows)} 镜 → {os.path.abspath(a.out)}")
    print(f"     其中 conf=low: {low} 镜，src_class=unknown: {unknown} 镜（均需先熔断复核，不得进生成）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
