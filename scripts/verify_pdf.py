#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""知网 PDF 核验工具（纯标准库，无需第三方依赖）

用途：判断下载到的 PDF 是否为预期论文，避免把错篇当成功。

三种核验手段，按 PDF 字体类型自动选用：
  A. 文本流指纹  —— 知网 TTKN 生成 PDF 通用。同一篇文章即便不同年份重新生成，
                    解压后各文本流长度逐一相同。
  B. CMap 解码   —— PDF 内嵌 ToUnicode 表时可直接解出中文正文。
  C. 页数/元数据 —— 辅助判据（Producer=TTKN、CreationDate、页数）。

用法：
    python verify_pdf.py <pdf路径>
    python verify_pdf.py <pdf路径> --text            # 尝试解码正文前若干字
    python verify_pdf.py <pdf路径> --ref <参照pdf>   # 与已知副本比对指纹

输出：JSON（UTF-8）。
"""

import argparse
import hashlib
import json
import re
import sys
import zlib


def _streams(raw):
    """产出所有可解压的 stream 内容。"""
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.S):
        try:
            yield zlib.decompress(m.group(1))
        except Exception:
            continue


def _text_streams(raw):
    """只保留含文本绘制操作符的流。"""
    out = []
    for s in _streams(raw):
        if b"BT" in s and (b"Tj" in s or b"TJ" in s):
            out.append(s)
    return out


def build_cmap(raw):
    """从 ToUnicode CMap 建 CID -> Unicode 映射表。"""
    table = {}
    for s in _streams(raw):
        if b"beginbfchar" not in s and b"beginbfrange" not in s:
            continue
        for a, b in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", s):
            try:
                src = int(a, 16)
                dst = bytes.fromhex(b.decode()).decode("utf-16-be", errors="ignore")
                table[src] = dst
            except Exception:
                continue
    return table


def _literal_strings(stream):
    """提取 PDF 字面串 (...)，处理转义与嵌套括号。英文版式多用此形式。"""
    out = []
    i = 0
    esc = {b"n": 10, b"r": 13, b"t": 9, b"(": 40, b")": 41, b"\\": 92}
    while True:
        j = stream.find(b"(", i)
        if j < 0:
            break
        k = j + 1
        buf = bytearray()
        depth = 1
        while k < len(stream) and depth:
            c = stream[k]
            if c == 0x5C:  # backslash
                nxt = stream[k + 1:k + 2]
                if nxt in esc:
                    buf.append(esc[nxt]); k += 2; continue
                m = re.match(rb"[0-7]{1,3}", stream[k + 1:k + 4])
                if m:
                    buf.append(int(m.group(0), 8) & 0xFF); k += 1 + len(m.group(0)); continue
                k += 2; continue
            if c == 0x28:
                depth += 1; buf.append(c); k += 1; continue
            if c == 0x29:
                depth -= 1
                if depth == 0:
                    k += 1; break
                buf.append(c); k += 1; continue
            buf.append(c); k += 1
        out.append(bytes(buf))
        i = k
    return out


def decode_text(raw, cmap, limit=800):
    """解码正文。优先 CMap(hex)；无 CMap 时退回字面串（英文版式）。"""
    out = []
    for s in _text_streams(raw)[:12]:
        if cmap:
            for hx in re.findall(rb"<([0-9A-Fa-f]{4,})>", s):
                for i in range(0, len(hx) - 3, 4):
                    ch = cmap.get(int(hx[i:i + 4], 16))
                    if ch:
                        out.append(ch)
        for lit in _literal_strings(s):
            if len(lit) < 2:
                continue
            # 知网老 PDF 常用 GBK 字面串；逐个编码试，取可读性最高的
            best, best_r = "", -1.0
            for enc in ("utf-8", "gbk", "latin-1"):
                try:
                    cand = lit.decode(enc)
                except Exception:
                    continue
                cand = "".join(c for c in cand if c.isprintable())
                r = readable_ratio(cand)
                if r > best_r:
                    best, best_r = cand, r
            if best.strip():
                out.append(best)
        if len("".join(out)) > limit:
            break
    return "".join(out)[:limit]


def fingerprint(raw):
    """文本流指纹：(长度, Td 数, Tm 数) 序列。"""
    fp = []
    for s in _text_streams(raw)[:16]:
        td = len(re.findall(rb"[\-\d\.]{1,9}\s+[\-\d\.]{1,9}\s+Td", s))
        tm = len(re.findall(rb"[\-\d\.]{1,9}\s+[\-\d\.]{1,9}\s+Tm", s))
        fp.append([len(s), td, tm])
    return fp


def readable_ratio(text):
    """可读字符占比。子集重编码会解出乱码，用此值区分真解码与乱码。"""
    if not text:
        return 0.0
    cjk = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    alpha = sum(len(w) for w in re.findall(r"[A-Za-z]{3,}", text))
    return round((cjk + alpha) / len(text), 3)


def inspect(path):
    raw = open(path, "rb").read()
    cmap = build_cmap(raw)
    producer = re.search(rb"/Producer\s*\(([^)]*)\)", raw)
    created = re.search(rb"/CreationDate\s*\(([^)]*)\)", raw)
    return {
        "path": path,
        "size": len(raw),
        "md5": hashlib.md5(raw).hexdigest(),
        "header_ok": raw[:5] == b"%PDF-",
        "version": raw[5:8].decode("ascii", errors="ignore"),
        "pages": len(re.findall(rb"/Type\s*/Page[^s]", raw)),
        "producer": producer.group(1).decode("latin-1", errors="ignore") if producer else None,
        "created": created.group(1).decode("latin-1", errors="ignore") if created else None,
        "has_unicode_cmap": bool(cmap),
        "text_streams": fingerprint(raw),
        "_raw": raw,
        "_cmap": cmap,
    }


def main():
    ap = argparse.ArgumentParser(description="CNKI PDF verifier")
    ap.add_argument("pdf")
    ap.add_argument("--ref", help="known-good copy to compare against")
    ap.add_argument("--text", action="store_true", help="try decoding body text")
    a = ap.parse_args()

    info = inspect(a.pdf)
    raw, cmap = info.pop("_raw"), info.pop("_cmap")

    if a.text:
        head = decode_text(raw, cmap)
        ratio = readable_ratio(head)
        info["text_head"] = head
        info["text_quality"] = ratio
        info["text_ok"] = bool(len(head) > 20 and ratio >= 0.5)
        if not info["text_ok"]:
            reason = ("解出内容为乱码（字体子集重编码）" if head
                      else "无可解码文本层")
            info["hint"] = (
                f"{reason}，这不代表文件损坏。请改用 --ref 指纹比对，"
                "或依据 pages / producer / created 判定。")

    if a.ref:
        ref = inspect(a.ref)
        ref.pop("_raw", None)
        ref.pop("_cmap", None)
        cur, known = info["text_streams"], ref["text_streams"]
        same_len = bool(known) and [x[0] for x in cur] == [x[0] for x in known]
        info["ref"] = {
            "path": a.ref,
            "pages": ref["pages"],
            "stream_count": len(known),
            "lengths_identical": same_len,
            "pages_identical": ref["pages"] == info["pages"],
            "identical_file": ref["md5"] == info["md5"],
            "verdict": "IDENTICAL_FILE" if ref["md5"] == info["md5"]
                       else "SAME_DOCUMENT" if (same_len and ref["pages"] == info["pages"])
                       else "DIFFERENT",
        }

    out = json.dumps(info, ensure_ascii=False, indent=2)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    print(out)


if __name__ == "__main__":
    main()
