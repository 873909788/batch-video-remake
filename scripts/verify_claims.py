# -*- coding: utf-8 -*-
"""V7 功能归属核验（硬门）

台词里出现的每一个成分/功效/香型/规格宣称，必须能在「我们的证据源」里找到：
  1) 产品白底图 OCR（瓶身标签实际印的字）
  2) 产品链接正文（商品页抓下来的文本）
  3) 已核实卖点.txt（人工从商品页/包装复制的，一行一条）

找不到证据 → FAIL（说明讲了竞品的功能，不是我们的）。医疗/绝对化宣称词无论有无证据直接 FAIL。

用法:
  python scripts/verify_claims.py --script 定稿稿.txt \
    --pack 白底图.png --product-text 产品页.txt --confirmed 已核实卖点.txt \
    --claims claims.txt --out 功能归属.md --json 功能归属.json

退出码: 0 PASS / 2 FAIL / 3 工具或证据源异常
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from difflib import SequenceMatcher

SIM_MIN = 0.80          # 宣称词与证据的相似度下限（编辑距与余弦取低）
MEDIAKIT = os.environ.get("MEDIAKIT_CLI", "mediakit-cli")

# 医疗/绝对化：没有「有没有证据」这一说，出现即 FAIL
BANNED = [
    "美白", "祛痘", "消炎", "杀菌", "抑菌", "除螨", "抗敏", "抗过敏", "治疗", "药用",
    "药用级", "医用", "修复屏障", "去角质", "去黑头", "生发", "防脱", "白转黑",
    "三天见效", "立即见效", "永久", "根治", "零刺激", "无刺激", "最温和", "第一",
]
# 需要证据的宣称：成分 / 功效 / 香型
CLAIMS = [
    "氨基酸", "烟酰胺", "果酸", "水杨酸", "神经酰胺", "玻尿酸", "透明质酸", "角蛋白",
    "白茶", "栀子花", "山茶花", "玫瑰", "樱花", "茉莉", "桂花", "雪松", "麝香", "柑橘",
    "甘油", "益生菌", "精油", "植物萃取", "表活", "水解蛋白", "牛奶", "蜂蜜", "燕麦",
    "保湿", "补水", "滋润", "控油", "蓬松", "顺滑", "柔顺", "去屑", "止痒", "留香",
    "深层清洁", "温和", "弱酸性", "无硅油", "敏感肌", "孕妇", "儿童", "宝宝",
    "香氛", "香水", "香调", "前调", "中调", "后调", "持久留香",
]
SPEC_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|毫升|l|升|g|克|kg|千克|斤|瓶|件|支)", re.I)

CIRCLED = {"黏": "粘", "潔": "洁", "淨": "净", "濃": "浓", "絲": "丝", "順": "顺",
           "梔": "栀", "槍": "栀", "楊": "栀", "扬": "栀", "朝": "巢", "明": "名"}


def norm(s):
    s = unicodedata.normalize("NFKC", s or "")
    s = s.lower()
    s = re.sub(r"[\s\u3000]+", "", s)
    s = re.sub(r"[，。、！？：；,.!?:;\"'“”‘’（）()【】\[\]—\-~·…]+", "", s)
    return "".join(CIRCLED.get(ch, ch) for ch in s)


def _vec(s):
    v = {}
    if len(s) == 1:
        return {s: 1.0}
    for i in range(len(s) - 1):
        g = s[i:i + 2]
        v[g] = v.get(g, 0.0) + 1.0
    return v


def cosine(a, b):
    va, vb = _vec(norm(a)), _vec(norm(b))
    if not va or not vb:
        return 0.0
    dot = sum(w * vb.get(g, 0.0) for g, w in va.items())
    na = sum(w * w for w in va.values()) ** 0.5
    nb = sum(w * w for w in vb.values()) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def sim(a, b):
    """双指标取低：编辑距离 + 余弦。"""
    return min(SequenceMatcher(None, norm(a), norm(b)).ratio(), cosine(a, b))


def grounded(claim, sources):
    """宣称词是否在证据里（容忍 OCR 错字：±2 字窗口，双指标 ≥ SIM_MIN）。"""
    c = norm(claim)
    for src in sources:
        s = norm(src)
        if not s:
            continue
        if c in s:
            return True, src
        lo, hi = max(1, len(c) - 2), len(c) + 2
        for n in range(lo, hi + 1):
            for i in range(0, max(1, len(s) - n + 1)):
                w = s[i:i + n]
                if abs(len(w) - len(c)) > 2:
                    continue
                if sim(c, w) >= SIM_MIN:
                    return True, src
    return False, None


def run(cmd, retries=3, wait=4):
    last = ""
    for k in range(retries):
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
            out = (p.stdout or "") + (p.stderr or "")
            if p.returncode == 0 and '"success": true' in out.replace("\n", "") or p.returncode == 0:
                try:
                    return json.loads(out[out.index("{"):])
                except Exception:
                    last = out[:400]
            else:
                last = out[:400]
        except Exception as e:
            last = str(e)
        time.sleep(wait * (k + 1))
    raise RuntimeError(f"命令失败（已重试）：{' '.join(cmd[:3])} -> {last}")


def ocr_image(path):
    d = run([MEDIAKIT, "image", "image-ocr", "--image-url", path])
    return [x.get("content", "") for x in d.get("ocr_result", [])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True, help="定稿稿.txt（一行一句）")
    ap.add_argument("--pack", action="append", default=[], help="产品白底图，可多次")
    ap.add_argument("--product-text", action="append", default=[], help="产品页正文 txt，可多次")
    ap.add_argument("--confirmed", default=None, help="已核实卖点.txt（人工从商品页复制，一行一条）")
    ap.add_argument("--claims", default=None, help="自定义宣称词表，一行一个，覆盖内置表")
    ap.add_argument("--out", default="功能归属.md")
    ap.add_argument("--json", default="功能归属.json")
    a = ap.parse_args()

    for p in [a.script] + a.pack + a.product_text + [x for x in [a.confirmed, a.claims] if x]:
        if not os.path.exists(p):
            print(f"证据源/输入不存在：{p}")
            sys.exit(3)

    lines = [x.strip() for x in open(a.script, encoding="utf-8") if x.strip()]
    if not lines:
        print("定稿稿为空")
        sys.exit(3)

    # 证据源
    sources, src_note = [], []
    if not a.pack and not a.product_text and not a.confirmed:
        print("没有任何证据源（白底图/产品页/已核实卖点），无法判定功能归属")
        sys.exit(3)
    for p in a.pack:
        try:
            txt = ocr_image(p)
        except Exception as e:
            print(f"白底图 OCR 失败：{e}")
            sys.exit(3)
        joined = "".join(txt)
        if not joined.strip():
            print(f"白底图 OCR 无文字，不能作为证据源：{p}")
            sys.exit(3)
        sources.append(joined)
        src_note.append(f"白底图OCR({os.path.basename(p)}) {len(joined)} 字：{joined}")
    for p in a.product_text:
        t = open(p, encoding="utf-8").read()
        if t.strip():
            sources.append(t)
            src_note.append(f"产品页({os.path.basename(p)}) {len(t)} 字")
    if a.confirmed:
        t = open(a.confirmed, encoding="utf-8").read()
        if t.strip():
            sources.append(t)
            src_note.append(f"已核实卖点({os.path.basename(a.confirmed)}) {len(t.splitlines())} 条")

    vocab = CLAIMS
    if a.claims:
        vocab = [x.strip() for x in open(a.claims, encoding="utf-8") if x.strip()] or CLAIMS

    body_n = norm("".join(lines))
    hits, banned_hits = [], []
    for w in vocab:
        for m in re.finditer(re.escape(norm(w)), body_n):
            ok, ev = grounded(w, sources)
            hits.append({"claim": w, "grounded": ok, "evidence": (ev or "")[:40]})
            break
    for w in BANNED:
        if norm(w) in body_n:
            banned_hits.append(w)
    specs = sorted({f"{m.group(1)}{m.group(2).lower()}" for m in SPEC_RE.finditer("".join(lines))})
    spec_rows = []
    for s in specs:
        ok, ev = grounded(s, sources)
        spec_rows.append({"spec": s, "grounded": ok})

    fails = []
    ungrounded = [h["claim"] for h in hits if not h["grounded"]]
    if ungrounded:
        fails.append("未获证宣称：" + "、".join(ungrounded))
    if banned_hits:
        fails.append("医疗/绝对化宣称：" + "、".join(banned_hits))
    bad_spec = [r["spec"] for r in spec_rows if not r["grounded"]]
    if bad_spec:
        fails.append("规格未获证：" + "、".join(bad_spec))

    md = ["# V7 功能归属核验（脚本实测）", "",
          f"- 定稿 {len(lines)} 句｜宣称命中 {len(hits)} 个｜规格 {len(specs)} 个",
          f"- 结论：**{'FAIL' if fails else 'PASS'}**", "",
          "| 项 | 实测 | 结果 |", "|---|---|---|"]
    md.append("| 台词宣称归属 | " + (
        "全部可追溯" if not ungrounded else
        "未获证：" + "、".join(ungrounded)) + " | " + ("PASS" if not ungrounded else "FAIL") + " |")
    md.append("| 医疗/绝对化词 | " + ("无" if not banned_hits else "、".join(banned_hits)) +
              " | " + ("PASS" if not banned_hits else "FAIL") + " |")
    md.append("| 规格数字归属 | " + ("无规格" if not specs else "、".join(
        f"{r['spec']}({'有据' if r['grounded'] else '无据'})" for r in spec_rows)) +
              " | " + ("PASS" if not bad_spec else "FAIL") + " |")
    md += ["", "## 证据源", ""] + [f"- {s}" for s in src_note]
    if hits:
        md += ["", "## 逐条宣称", "", "| 宣称 | 有据 | 证据片段 |", "|---|---|---|"]
        for h in hits:
            md.append(f"| {h['claim']} | {'是' if h['grounded'] else '否'} | {h['evidence'] or '—'} |")
    if fails:
        md += ["", "失败项：" + "；".join(fails)]
    open(a.out, "w", encoding="utf-8").write("\n".join(md) + "\n")
    json.dump({"verdict": "FAIL" if fails else "PASS", "fails": fails,
               "claims": hits, "banned": banned_hits, "specs": spec_rows,
               "sources": src_note, "script_lines": lines},
              open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    print(json.dumps({"verdict": "FAIL" if fails else "PASS", "fails": fails,
                      "ungrounded": ungrounded, "banned": banned_hits,
                      "bad_spec": bad_spec}, ensure_ascii=False))
    sys.exit(2 if fails else 0)


if __name__ == "__main__":
    main()
