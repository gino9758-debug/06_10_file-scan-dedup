#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scan_dedup.py — 扫描上传文件并对文件进行查重（增量识别 + 说明报告）

用途：
  1. 对目标目录做全量快照（相对路径 / 大小 / 修改时间 / 哈希）
  2. 与上次快照对比，识别「新增 / 修改 / 删除」的文件
  3. 对新增文件按哈希查重（与全库比较，找出重复组）
  4. 生成一份「文件扫描查重说明报告.md」，说明本次新增的内容与情况

纯 Python 标准库，跨平台（Windows / macOS / Linux），可放进 GitHub 仓库复用。

用法：
  python scan_dedup.py report <目标目录> [--snapshot-dir DIR] [--algo sha1|md5|sha256]
                     [--workers N] [--exclude 模式1,模式2] [--fast]
  python scan_dedup.py scan <目标目录> [-o manifest.csv] [同上报错]
  python scan_dedup.py diff <旧.csv> <新.csv> [-o 前缀]
  python scan_dedup.py dedup <manifest.csv> [-o 重复组.csv]

说明：
  report 是最常用的入口：自动 scan -> 对比上次快照 -> 新增文件查重 -> 写报告。
  快照默认保存在 <目标目录>/.scan-snapshots/，scan 时会自动排除该目录。
  删除操作请勿由脚本代做：脚本只输出候选清单，删除先入回收站并由人工确认。
"""

import argparse
import csv
import datetime
import fnmatch
import hashlib
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

EXCLUDE_DEFAULTS = {".scan-snapshots", ".git", "__pycache__", ".DS_Store"}


# ---------------------------------------------------------------- 工具函数
def human_size(num: float) -> str:
    """字节数转可读字符串。"""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} B"
        num /= 1024
    return f"{num:.1f} TB"


def iso_time(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def write_csv(path: str, rows: list, fieldnames: list) -> None:
    """写 CSV，带 BOM，Excel 打开不乱码。"""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)
    print(f"  -> {path} ({len(rows)} 行)")


def read_csv(path: str) -> list:
    """读 CSV（自动兼容 BOM 与无 BOM）。"""
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def file_hash(path: str, algo: str = "sha1", chunk: int = 1 << 20) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- scan
def scan_dir(root: str, algo: str, workers: int, excludes: set) -> list:
    """递归扫描目录，返回 manifest 行（不含目录，只含文件）。"""
    root = os.path.abspath(root)
    files = []

    def walk(base):
        try:
            entries = list(os.scandir(base))
        except OSError as e:
            print(f"  [warn] 无法读取目录 {base}: {e}", file=sys.stderr)
            return
        for ent in entries:
            try:
                if ent.is_dir(follow_symlinks=False):
                    if ent.name in excludes:
                        continue
                    walk(ent.path)
                elif ent.is_file(follow_symlinks=False):
                    files.append(ent.path)
            except OSError:
                continue

    walk(root)

    def hash_one(p):
        try:
            st = os.stat(p)
            if st.st_size <= 0:
                return {"relpath": os.path.relpath(p, root), "size": 0,
                        "mtime": iso_time(st.st_mtime), "sha1": ""}
            return {"relpath": os.path.relpath(p, root), "size": st.st_size,
                    "mtime": iso_time(st.st_mtime), "sha1": file_hash(p, algo)}
        except OSError as e:
            print(f"  [warn] 无法读取 {p}: {e}", file=sys.stderr)
            return None

    rows = []
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(hash_one, p): p for p in files}
            for fut in as_completed(futures):
                r = fut.result()
                if r is not None:
                    rows.append(r)
    else:
        for p in files:
            r = hash_one(p)
            if r is not None:
                rows.append(r)
    rows.sort(key=lambda r: (r["relpath"].lower(), r["relpath"]))
    return rows


def cmd_scan(args):
    excludes = EXCLUDE_DEFAULTS | set(args.exclude or [])
    print(f"扫描 {args.target} (algo={args.algo}, workers={args.workers}) ...")
    rows = scan_dir(args.target, args.algo, args.workers, excludes)
    out = args.output or os.path.join(
        args.snapshot_dir, f"manifest_{datetime.datetime.now():%Y%m%d_%H%M%S}.csv")
    write_csv(out, rows, ["relpath", "size", "mtime", "sha1"])
    total = sum(r["size"] for r in rows)
    print(f"共 {len(rows)} 个文件，合计 {human_size(total)}")


# ---------------------------------------------------------------- diff
def cmd_diff(args):
    old_rows = read_csv(args.old)
    new_rows = read_csv(args.new)
    old = {r["relpath"]: r for r in old_rows}
    new = {r["relpath"]: r for r in new_rows}

    added, modified, removed = [], [], []
    for path, r in new.items():
        if path not in old:
            added.append(r)
        else:
            o = old[path]
            same = (o["sha1"] == r["sha1"]) if (o["sha1"] and r["sha1"]) else (
                o["size"] == r["size"] and o["mtime"] == r["mtime"])
            if not same:
                modified.append({"relpath": path, "size": r["size"],
                                 "mtime": r["mtime"], "old_mtime": o["mtime"], "sha1": r["sha1"]})
    for path, r in old.items():
        if path not in new:
            removed.append({"relpath": path, "size": r["size"],
                            "mtime": r["mtime"], "sha1": r["sha1"]})

    pre = args.output_prefix or "diff"
    write_csv(f"{pre}_added.csv", added, ["relpath", "size", "mtime", "sha1"])
    write_csv(f"{pre}_modified.csv", modified,
              ["relpath", "size", "mtime", "old_mtime", "sha1"])
    write_csv(f"{pre}_removed.csv", removed, ["relpath", "size", "mtime", "sha1"])
    print(f"新增 {len(added)} / 修改 {len(modified)} / 删除 {len(removed)}")


# ---------------------------------------------------------------- dedup
def group_duplicates(rows: list):
    """按 sha1 分组，返回重复组列表；每组含所有副本。"""
    groups = {}
    for r in rows:
        h = (r.get("sha1") or "").strip()
        if not h or int(r.get("size") or 0) <= 0:
            continue
        groups.setdefault(h, []).append(r)
    dup = [g for g in groups.values() if len(g) > 1]
    dup.sort(key=lambda g: -sum(int(r["size"]) for r in g))
    return dup


def cmd_dedup(args):
    rows = read_csv(args.manifest)
    dup = group_duplicates(rows)
    out_rows = []
    for gi, g in enumerate(dup, 1):
        g_sorted = sorted(g, key=lambda r: r["relpath"].lower())
        sizes = [int(r["size"]) for r in g_sorted]
        for r in g_sorted:
            out_rows.append({
                "group": gi,
                "relpath": r["relpath"],
                "size": r["size"],
                "mtime": r["mtime"],
                "sha1": r["sha1"],
                "group_size": sum(sizes),
                "saveable": sum(sizes) - max(sizes),
            })
    write_csv(args.output or "dup_groups.csv", out_rows,
              ["group", "relpath", "size", "mtime", "sha1", "group_size", "saveable"])
    saveable = sum(int(g[0]["saveable"]) for g in dup) if dup else 0
    print(f"共 {len(dup)} 组重复，可释放约 {human_size(saveable)}")


# ---------------------------------------------------------------- report
def summarize(rows: list) -> dict:
    total = sum(int(r["size"]) for r in rows)
    ext = {}
    topdirs = {}
    sizes = {"<1MB": 0, "1-10MB": 0, "10-100MB": 0, ">100MB": 0}
    for r in rows:
        size = int(r["size"])
        ext[os.path.splitext(r["relpath"])[1].lower() or "(无扩展名)"] = \
            ext.get(os.path.splitext(r["relpath"])[1].lower() or "(无扩展名)", 0) + 1
        parts = r["relpath"].split(os.sep)
        topdirs[parts[0] if len(parts) > 1 else "(根目录)"] = \
            topdirs.get(parts[0] if len(parts) > 1 else "(根目录)", 0) + 1
        if size < 1 << 20:
            sizes["<1MB"] += 1
        elif size < 10 << 20:
            sizes["1-10MB"] += 1
        elif size < 100 << 20:
            sizes["10-100MB"] += 1
        else:
            sizes[">100MB"] += 1
    return {"total": total, "ext": ext, "topdirs": topdirs, "sizes": sizes}


def pick_keep(g: list) -> str:
    """保留建议：优先不含 _2/_3/副本/复制 字样，再选 mtime 最早的原始版本。"""
    bad = ("_2.", "_3.", "副本", "复制", "(1)", "(2)", "copy")
    cands = [r for r in g if not any(b in r["relpath"].lower() for b in bad)]
    pool = cands or g
    pool_sorted = sorted(pool, key=lambda r: r["mtime"])
    return pool_sorted[0]["relpath"]


def cmd_report(args):
    snapshot_dir = os.path.abspath(args.snapshot_dir or
                                   os.path.join(args.target, ".scan-snapshots"))
    os.makedirs(snapshot_dir, exist_ok=True)

    # 1) 扫描本次
    print(f"[1/4] 扫描目标目录 ...")
    excludes = EXCLUDE_DEFAULTS | set(args.exclude or [])
    rows = scan_dir(args.target, args.algo, args.workers, excludes)
    now_tag = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    new_manifest = os.path.join(snapshot_dir, f"manifest_{now_tag}.csv")
    write_csv(new_manifest, rows, ["relpath", "size", "mtime", "sha1"])
    total = sum(int(r["size"]) for r in rows)

    # 2) 对比上次快照
    print("[2/4] 对比上次快照，识别新增 ...")
    olds = sorted(f for f in os.listdir(snapshot_dir)
                  if f.startswith("manifest_") and f.endswith(".csv") and f != os.path.basename(new_manifest))
    added = []
    if olds:
        last = os.path.join(snapshot_dir, olds[-1])
        old_rows = read_csv(last)
        old = {r["relpath"]: r for r in old_rows}
        for r in rows:
            if r["relpath"] not in old:
                added.append(r)
            else:
                o = old[r["relpath"]]
                same = (o["sha1"] == r["sha1"]) if (o["sha1"] and r["sha1"]) else (
                    o["size"] == r["size"] and o["mtime"] == r["mtime"])
                if not same:
                    added.append(r)  # 内容变化也视为新增内容
        removed = [r for r in old_rows if r["relpath"] not in {x["relpath"] for x in rows}]
        print(f"  上次快照: {os.path.basename(last)}；新增/变化 {len(added)}，删除 {len(removed)}")
    else:
        print("  首次扫描，无历史快照：全部文件视为新增")

    # 3) 新增文件查重
    print("[3/4] 对新增文件按哈希查重 ...")
    dup = group_duplicates(rows)  # 全库查重（含历史文件），新增重复也在其中
    dup_of_added = [g for g in dup if any(r["relpath"] in {a["relpath"] for a in added} for r in g)]

    # 4) 生成报告
    print("[4/4] 生成说明报告 ...")
    s = summarize(rows)
    a = summarize(added) if added else None
    lines = []
    lines.append("# 文件扫描查重说明报告")
    lines.append("")
    lines.append(f"- 扫描目标：`{os.path.abspath(args.target)}`")
    lines.append(f"- 扫描时间：{datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
    lines.append(f"- 快照目录：`{snapshot_dir}`（本次 `{os.path.basename(new_manifest)}`）")
    if olds:
        lines.append(f"- 对比基准：`{os.path.basename(olds[-1])}`（上次快照）")
    lines.append("")
    lines.append("## 一、摘要")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("|---|---|")
    lines.append(f"| 本次扫描文件总数 | {len(rows):,} |")
    lines.append(f"| 本次扫描总大小 | {human_size(total)} |")
    if olds:
        lines.append(f"| 新增 / 变化文件 | {len(added):,}（合计 {human_size(a['total']) if a else 0}） |")
        lines.append(f"| 已删除（相对上次） | {len(removed):,} |")
    else:
        lines.append(f"| 新增 / 变化文件 | 全部 {len(rows):,}（首次扫描） |")
    lines.append(f"| 重复文件组 | {len(dup):,} 组 |")
    if dup_of_added:
        lines.append(f"| 涉及新增文件的重复组 | {len(dup_of_added):,} 组 |")
    lines.append("")
    lines.append("## 二、新增内容明细")
    lines.append("")
    if not added:
        lines.append("本次扫描无新增文件（与上次快照一致）。")
    else:
        shown = added[:200]
        lines.append("| # | 相对路径 | 大小 | 修改时间 | 类型 |")
        lines.append("|---|---|---|---|---|")
        for i, r in enumerate(shown, 1):
            ext = os.path.splitext(r["relpath"])[1].lower() or "-"
            lines.append(f"| {i} | `{r['relpath']}` | {human_size(int(r['size']))} | {r['mtime']} | {ext} |")
        if len(added) > 200:
            lines.append(f"")
            lines.append(f"> 明细共 {len(added):,} 条，仅展示前 200 条；完整清单见 `{new_manifest}`（全部文件）与快照目录内的 diff 清单。")
    lines.append("")
    if a:
        lines.append("## 三、新增内容情况分析")
        lines.append("")
        lines.append("### 类型（扩展名）分布")
        lines.append("")
        for ext, n in sorted(a["ext"].items(), key=lambda kv: -kv[1])[:12]:
            lines.append(f"- {ext}: {n}")
        lines.append("")
        lines.append("### 目录分布（Top）")
        lines.append("")
        for d, n in sorted(a["topdirs"].items(), key=lambda kv: -kv[1])[:8]:
            lines.append(f"- `{d}`: {n}")
        lines.append("")
        lines.append("### 大小分布")
        lines.append("")
        for k, v in a["sizes"].items():
            lines.append(f"- {k}: {v}")
        lines.append("")
    lines.append("## 四、查重结果")
    lines.append("")
    if not dup:
        lines.append("未发现重复文件。")
    else:
        lines.append("按 sha1 哈希分组的重复文件（含历史文件）。保留建议：默认保留无 `_2/_3/副本/复制` 字样、修改时间最早的文件，其余为候选删除。")
        lines.append("")
        for gi, g in enumerate(dup[:50], 1):
            g_sorted = sorted(g, key=lambda r: r["relpath"].lower())
            keep = pick_keep(g_sorted)
            sizes = [int(r["size"]) for r in g_sorted]
            lines.append(f"### 重复组 {gi}（共 {len(g_sorted)} 个副本，节省约 {human_size(sum(sizes) - max(sizes))}）")
            lines.append("")
            for r in g_sorted:
                mark = "**保留**" if r["relpath"] == keep else "候选删除"
                lines.append(f"- [{mark}] `{r['relpath']}`（{human_size(int(r['size']))}，{r['mtime']}）")
            lines.append("")
        if len(dup) > 50:
            lines.append(f"> 共 {len(dup):,} 组，仅展示前 50 组；完整清单见重复组 CSV。")
    lines.append("## 五、建议动作")
    lines.append("")
    if dup:
        lines.append("1. 核对重复组：确认每组保留对象，其余移入回收站（先不要永久删除）。")
        lines.append("2. 每组删除后保留一条配对清单（哪个删、哪个留），便于追溯。")
        lines.append("3. 检查「新增内容明细」是否符合预期；异常文件（超大、非常规扩展名）单独处理。")
    else:
        lines.append("1. 本次无需去重；若后续发现命名重复或相似文件，再做相似比对。")
        lines.append("2. 检查「新增内容明细」是否符合预期；异常文件（超大、非常规扩展名）单独处理。")
    lines.append("4. 删除 / 移动前确认快照已成功写入（本报告即已生成快照）。")
    lines.append("")
    lines.append("## 六、附录")
    lines.append("")
    lines.append("- 口径：哈希算法 `{}`；重复判定 = 同哈希且 size>0；变化判定 = 哈希或(大小+修改时间)不一致。".format(args.algo))
    lines.append("- 复现命令：`python scan_dedup.py report \"{}\"`".format(os.path.abspath(args.target)))
    lines.append("- 本脚本不执行任何删除；删除必须由人工确认后放入回收站。")
    lines.append("")

    out_md = os.path.join(snapshot_dir, f"report_{now_tag}.md")
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"  -> {out_md}")
    print("完成。报告已生成。")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="扫描上传文件并对文件进行查重（增量识别 + 说明报告）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--algo", choices=["sha1", "md5", "sha256"], default="sha1")
        p.add_argument("--workers", type=int, default=1, help="并行哈希线程数（默认 1）")
        p.add_argument("--exclude", default=None, help="额外排除的目录/文件，逗号分隔（glob）")

    p_scan = sub.add_parser("scan", help="扫描目录生成快照 manifest.csv")
    p_scan.add_argument("target")
    p_scan.add_argument("-o", "--output", default=None)
    p_scan.add_argument("--snapshot-dir", default=None, help="快照目录（默认 <target>/.scan-snapshots）")
    common(p_scan)
    p_scan.set_defaults(func=cmd_scan)

    p_diff = sub.add_parser("diff", help="对比两个快照，输出新增/修改/删除清单")
    p_diff.add_argument("old")
    p_diff.add_argument("new")
    p_diff.add_argument("--output-prefix", default=None)
    p_diff.set_defaults(func=cmd_diff)

    p_dedup = sub.add_parser("dedup", help="对快照按哈希查重，输出重复组 CSV")
    p_dedup.add_argument("manifest")
    p_dedup.add_argument("-o", "--output", default=None)
    p_dedup.set_defaults(func=cmd_dedup)

    p_report = sub.add_parser("report", help="一条命令完成：扫描 -> 识别新增 -> 查重 -> 说明报告")
    p_report.add_argument("target")
    p_report.add_argument("--snapshot-dir", default=None)
    common(p_report)
    p_report.set_defaults(func=cmd_report)

    args = ap.parse_args()
    # scan 的快照目录兜底
    if args.cmd == "scan" and args.snapshot_dir is None:
        args.snapshot_dir = os.path.join(args.target, ".scan-snapshots")
        os.makedirs(args.snapshot_dir, exist_ok=True)
    args.func(args)


if __name__ == "__main__":
    main()
