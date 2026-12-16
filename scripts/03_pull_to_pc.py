import csv
import json
import os
import re
import sys
import adbutils

PC_BASE_DIR = r"E:\aiworkspace\tomars-university-os\file-trans\oppo_notes"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(SCRIPT_DIR, ".last_folder.txt")
META_FILE = os.path.join(SCRIPT_DIR, ".export_meta.json")


def norm_str(s: str) -> str:
    return re.sub(r"[\s\.…_]+", "", s).lower()


def match_record(fname_stem: str, idx_zero_based: int, records: list) -> dict | None:
    clean_stem = re.sub(r"(?:_\d+|\s*\(\d+\))$", "", fname_stem).strip()
    n_stem = norm_str(clean_stem.split("...")[0]) if "..." in clean_stem else norm_str(clean_stem)

    for rec in records:
        n_ft = norm_str(rec.get("full_title", ""))
        n_ct = norm_str(rec.get("card_title", ""))
        if n_stem and (n_stem == n_ft or n_stem == n_ct or n_ft.startswith(n_stem[:8]) or n_ct.startswith(n_stem[:8])):
            return rec

    if 0 <= idx_zero_based < len(records):
        return records[idx_zero_based]
    return None


def inject_yaml_header(filepath: str, rec: dict):
    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    if content.startswith("---\n"):
        return

    header_lines = [
        "---",
        f'title: "{rec.get("full_title", "").replace(chr(34), "")}"',
        f'folder: "{rec.get("folder", "")}"',
        f'created_time: "{rec.get("created_time", "")}"',
        f'updated_time: "{rec.get("updated_time", "")}"',
        f'duration: "{rec.get("duration", "")}"',
        f'char_count: "{rec.get("char_count", "")}"',
        "---",
        "",
    ]
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(header_lines) + content)


def parse_yaml_header(filepath: str, folder_name: str, fname: str) -> dict:
    stem = os.path.splitext(fname)[0]
    info = {
        "文件夹": folder_name,
        "笔记标题": stem,
        "创建时间": "",
        "更新时间": "",
        "录音时长": "",
        "字数": "",
        "本地文件名": fname,
    }
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            lines = [f.readline() for _ in range(12)]
        if lines and lines[0].strip() == "---":
            block = "".join(lines)
            for key, col in (
                ("title", "笔记标题"),
                ("created_time", "创建时间"),
                ("updated_time", "更新时间"),
                ("duration", "录音时长"),
                ("char_count", "字数"),
            ):
                m = re.search(rf'^{key}:\s*"(.*)"\s*$', block, re.M)
                if m and m.group(1).strip():
                    info[col] = m.group(1).strip()
    except Exception:
        pass
    return info


def write_folder_lists(target_dir: str, folder_name: str, rows: list):
    csv_path = os.path.join(target_dir, "_笔记时间清单.csv")
    md_path = os.path.join(target_dir, "_笔记时间清单.md")

    fieldnames = ["序号", "文件夹", "笔记标题", "创建时间", "更新时间", "录音时长", "字数", "本地文件名"]
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    md_lines = [
        f"# {folder_name} — 笔记导出时间清单（共 {len(rows)} 篇）",
        "",
        "| 序号 | 笔记标题 | 创建时间 | 更新时间 | 录音时长 | 字数 | 本地文件名 |",
        "| :---: | :--- | :---: | :---: | :---: | :---: | :--- |",
    ]
    for r in rows:
        md_lines.append(
            f"| {r['序号']} | {r['笔记标题']} | {r['创建时间'] or '-'} | {r['更新时间'] or '-'} | {r['录音时长'] or '-'} | {r['字数'] or '-'} | `{r['本地文件名']}` |"
        )

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines) + "\n")


def rebuild_master_index():
    all_rows = []
    for entry in sorted(os.listdir(PC_BASE_DIR)):
        sub_csv = os.path.join(PC_BASE_DIR, entry, "_笔记时间清单.csv")
        if os.path.isfile(sub_csv):
            with open(sub_csv, "r", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    all_rows.append(row)

    if not all_rows:
        return

    master_csv = os.path.join(PC_BASE_DIR, "全部笔记总表.csv")
    master_md = os.path.join(PC_BASE_DIR, "全部笔记总表.md")
    fieldnames = ["序号", "文件夹", "笔记标题", "创建时间", "更新时间", "录音时长", "字数", "本地文件名"]

    with open(master_csv, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for idx, r in enumerate(all_rows, 1):
            r_copy = dict(r)
            r_copy["序号"] = idx
            writer.writerow(r_copy)

    md_lines = [
        f"# OPPOnote 全部导出笔记总表（共 {len(all_rows)} 篇）",
        "",
        "| 总序号 | 文件夹 | 笔记标题 | 创建时间 | 更新时间 | 录音时长 | 字数 | 本地文件名 |",
        "| :---: | :---: | :--- | :---: | :---: | :---: | :---: | :--- |",
    ]
    for idx, r in enumerate(all_rows, 1):
        md_lines.append(
            f"| {idx} | {r['文件夹']} | {r['笔记标题']} | {r['创建时间'] or '-'} | {r['更新时间'] or '-'} | {r['录音时长'] or '-'} | {r['字数'] or '-'} | `{r['本地文件名']}` |"
        )

    with open(master_md, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines) + "\n")


def main():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8-sig") as f:
            folder_name = f.read().strip() or "default"
    else:
        folder_name = input("请输入电脑端保存的子文件夹名称: ").strip() or "default"

    records = []
    start_ts = None
    if os.path.exists(META_FILE):
        with open(META_FILE, "r", encoding="utf-8-sig") as f:
            meta_data = json.load(f)
            if isinstance(meta_data, dict) and meta_data.get("folder") == folder_name:
                records = meta_data.get("records", [])
                if meta_data.get("start_ts"):
                    start_ts = int(meta_data["start_ts"]) - 3

    target_dir = os.path.join(PC_BASE_DIR, folder_name)
    os.makedirs(target_dir, exist_ok=True)

    devices = adbutils.adb.device_list()
    if not devices:
        print("[失败] 未检测到手机连接")
        sys.exit(1)
    dev = devices[0]

    pulled_count = 0
    if start_ts is not None:
        raw_stat = dev.shell('stat -c "%Y|%n" /sdcard/Download/*.md 2>/dev/null').strip()
        matched_remote = []
        for line in raw_stat.splitlines():
            if "|" not in line:
                continue
            ts_str, rpath = line.split("|", 1)
            if ts_str.isdigit() and int(ts_str) >= start_ts:
                matched_remote.append((int(ts_str), rpath.strip()))

        matched_remote.sort(key=lambda x: x[0])

        if matched_remote:
            print(f"按时间戳筛选出 {len(matched_remote)} 个新导出文件，拉取至: {target_dir}\n")
            for idx, (_, rpath) in enumerate(matched_remote):
                fname = os.path.basename(rpath)
                lpath = os.path.join(target_dir, fname)
                dev.sync.pull(rpath, lpath)
                pulled_count += 1
                print(f"  [已拉取] {fname}")

                stem = os.path.splitext(fname)[0]
                rec = match_record(stem, idx, records)
                if rec:
                    inject_yaml_header(lpath, rec)
        else:
            print(f"[提示] 本次无新导出的 .md 文件，将直接汇总电脑目录内已有文件。")

    # 扫描目标目录下全部 .md 文件，按创建时间正序（最早为 1）重命名为 1.XXXX.md 并生成完整清单
    local_mds = sorted(
        f for f in os.listdir(target_dir)
        if f.lower().endswith(".md") and not f.startswith("_")
    )
    list_rows = []
    for fname in local_mds:
        lpath = os.path.join(target_dir, fname)
        row = parse_yaml_header(lpath, folder_name, fname)
        row["_fpath"] = lpath
        row["_clean_fname"] = re.sub(r"^\d+\.\s*", "", fname)
        list_rows.append(row)

    # 严格按「创建时间」正序排列（最开始的放上面）
    list_rows.sort(
        key=lambda r: (
            dt_sort_key(r["创建时间"] or r["更新时间"]) if (r["创建时间"] or r["更新时间"]) else (9999, 12, 31, 23, 59),
            r["笔记标题"],
        )
    )

    # 两阶段安全重命名为 1.XXXX.md
    tmp_moves = []
    for idx, r in enumerate(list_rows, 1):
        new_fname = f"{idx}.{r['_clean_fname']}"
        new_fpath = os.path.join(target_dir, new_fname)
        if os.path.normcase(r["_fpath"]) != os.path.normcase(new_fpath):
            tmp_path = os.path.join(target_dir, f"__ren_tmp_{idx}_{os.getpid()}.md")
            os.rename(r["_fpath"], tmp_path)
            tmp_moves.append((r, tmp_path, new_fname, new_fpath))
        else:
            r["本地文件名"] = new_fname
        r["序号"] = idx

    for r, tmp_path, new_fname, new_fpath in tmp_moves:
        os.rename(tmp_path, new_fpath)
        r["本地文件名"] = new_fname

    for r in list_rows:
        r.pop("_fpath", None)
        r.pop("_clean_fname", None)

    write_folder_lists(target_dir, folder_name, list_rows)
    rebuild_master_index()

    print(f"\n[完成] 本次新拉取 {pulled_count} 篇，【{folder_name}】目录累计 {len(list_rows)} 篇（未删除手机任何文件）。")
    print(f"[清单] {os.path.join(target_dir, '_笔记时间清单.md')} 及 .csv")
    print(f"[总表] {os.path.join(PC_BASE_DIR, '全部笔记总表.md')} 及 .csv")


if __name__ == "__main__":
    main()
