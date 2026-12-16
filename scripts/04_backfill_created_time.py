import csv
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
import uiautomator2 as u2

PC_BASE_DIR = r"E:\aiworkspace\tomars-university-os\file-trans\oppo_notes"
BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
DURATION_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")
NUM_PREFIX_RE = re.compile(r"^\d+\.\s*")

d = u2.connect()
W, H = d.window_size()


def normalize_dt(dt_str: str) -> str:
    m = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})$", (dt_str or "").strip())
    if not m:
        return (dt_str or "").strip()
    y, mo, da, hh, mm = (int(g) for g in m.groups())
    return f"{y:04d}/{mo:02d}/{da:02d} {hh:02d}:{mm:02d}"


def dt_sort_key(dt_str: str):
    m = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})$", (dt_str or "").strip())
    if not m:
        return (9999, 12, 31, 23, 59)  # 无时间的排到最后
    return tuple(int(g) for g in m.groups())


def parse_card_time_text(txt: str):
    if txt.startswith("Created on "):
        return "created", normalize_dt(txt[len("Created on "):].strip())
    if txt.startswith("Updated on "):
        return "updated", normalize_dt(txt[len("Updated on "):].strip())
    return None, ""


def norm_title(s: str) -> str:
    s = NUM_PREFIX_RE.sub("", (s or "").strip())
    s = re.sub(r"(\.\.\.|…)+$", "", s)
    return re.sub(r"[\s\.…_：:，,、！？?!（）()【】\[\]「」\"'—\-]+", "", s).lower()


def parse_bounds(b_str: str):
    m = BOUNDS_RE.match(b_str or "")
    if not m:
        return None
    return tuple(int(g) for g in m.groups())


def dump_xml_root():
    return ET.fromstring(d.dump_hierarchy(compressed=False))


def get_screen_elements(root=None):
    if root is None:
        root = dump_xml_root()
    res = []
    top_bar_y = int(H * 0.055)
    for node in root.iter():
        txt = (node.attrib.get("text") or "").strip()
        if not txt:
            continue
        b = parse_bounds(node.attrib.get("bounds"))
        if not b:
            continue
        cx = (b[0] + b[2]) // 2
        cy = (b[1] + b[3]) // 2
        if 0 <= cx <= W and top_bar_y <= cy <= H:
            res.append((b, txt))
    res.sort(key=lambda item: (item[0][1], item[0][0]))
    return res


def is_list_screen(texts) -> bool:
    has_cards = any(t.startswith("Created on ") or t.startswith("Updated on ") for t in texts)
    has_notes_cnt = any(re.match(r"^Notes:\s*\d+$", t) for t in texts)
    if "Libraries" in texts and not has_cards and not has_notes_cnt:
        return False
    return has_cards or has_notes_cnt


def is_detail_screen(texts) -> bool:
    return "Edit" in texts and not is_list_screen(texts) and "Libraries" not in texts


def is_libraries_screen(texts) -> bool:
    return "Libraries" in texts and not is_list_screen(texts)


def wait_until(pred, timeout=3.0, interval=0.2):
    deadline = time.time() + timeout
    while time.time() < deadline:
        txts = [t for _, t in get_screen_elements()]
        if pred(txts):
            return True
        time.sleep(interval)
    return False


def get_folder_meta(elements):
    folder_name = ""
    expected_total = None
    header_limit_y = int(H * 0.18)
    for bounds, t in elements:
        m = re.match(r"^Notes:\s*(\d+)$", t)
        if m:
            expected_total = int(m.group(1))
        elif bounds[1] < header_limit_y and not t.startswith("Notes") and t not in ("Libraries", "Edit"):
            folder_name = re.sub(r'[\\/:*?"<>|]', "_", t)
    return folder_name, expected_total


def count_time_nodes(node) -> int:
    cnt = 0
    for sub in node.iter():
        t = (sub.attrib.get("text") or "").strip()
        if t.startswith("Created on ") or t.startswith("Updated on "):
            cnt += 1
    return cnt


def find_visible_cards(root, folder_name: str):
    """纯列表页只读解析每张卡片的标题、创建时间/更新时间与录音时长（无需点进笔记）"""
    parent_of = {}
    for parent in root.iter():
        for child in parent:
            parent_of[child] = parent

    safe_top = int(H * 0.14)
    max_card_h = int(H * 0.34)

    cards = []
    seen_containers = set()

    for node in root.iter():
        txt_time = (node.attrib.get("text") or "").strip()
        t_kind, t_val = parse_card_time_text(txt_time)
        if not t_kind:
            continue

        container = node
        cur = node
        while cur in parent_of:
            p = parent_of[cur]
            p_cls = (p.attrib.get("class") or "").lower()
            p_scroll = (p.attrib.get("scrollable") or "").lower() == "true"
            if "recyclerview" in p_cls or "listview" in p_cls or p_scroll:
                container = cur
                break
            pb = parse_bounds(p.attrib.get("bounds"))
            if not pb or (pb[3] - pb[1]) > max_card_h or count_time_nodes(p) > 1:
                break
            container = p
            cur = p

        cid = id(container)
        if cid in seen_containers:
            continue
        seen_containers.add(cid)

        cb = parse_bounds(container.attrib.get("bounds"))
        if not cb or cb[1] < safe_top:
            continue

        duration = ""
        text_candidates = []
        for sub in container.iter():
            t = (sub.attrib.get("text") or "").strip()
            if not t or t.startswith("Created on ") or t.startswith("Updated on ") or t.startswith("Notes:"):
                continue
            if DURATION_RE.match(t):
                duration = t
                continue
            if t == folder_name:
                continue
            sb = parse_bounds(sub.attrib.get("bounds"))
            if not sb:
                continue
            rid = (sub.attrib.get("resource-id") or "").lower()
            text_candidates.append((sb, t, rid))

        if not text_candidates:
            continue

        title_items = [c for c in text_candidates if "title" in c[2]]
        if title_items:
            title_items.sort(key=lambda x: x[0][1])
            tb, title_text, _ = title_items[0]
        else:
            text_candidates.sort(key=lambda x: x[0][1])
            tb, title_text, _ = text_candidates[0]

        if tb[1] >= safe_top:
            cards.append({
                "title": title_text,
                "kind": t_kind,
                "time": t_val,
                "duration": duration,
                "y": tb[1],
            })

    cards.sort(key=lambda c: c["y"])
    return cards


def load_folder_md_index(folder_name: str):
    target_dir = os.path.join(PC_BASE_DIR, folder_name)
    items = []
    if not os.path.isdir(target_dir):
        return items

    for fname in sorted(os.listdir(target_dir)):
        if not fname.lower().endswith(".md") or fname.startswith("_"):
            continue
        fpath = os.path.join(target_dir, fname)
        with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()

        clean_fname = NUM_PREFIX_RE.sub("", fname)
        clean_stem = os.path.splitext(clean_fname)[0]

        meta = {
            "title": clean_stem,
            "folder": folder_name,
            "created_time": "",
            "updated_time": "",
            "duration": "",
            "char_count": "",
        }
        body = content
        if content.startswith("---\n"):
            end = content.find("\n---\n", 4)
            if end != -1:
                block = content[4:end]
                body = content[end + 5:]
                for k in meta:
                    m = re.search(rf'^{k}:\s*"(.*)"\s*$', block, re.M)
                    if m:
                        meta[k] = m.group(1).strip()

        for line in body.splitlines()[:6]:
            if line.startswith("# "):
                h1 = line[2:].strip()
                if h1:
                    meta["title"] = h1
                break

        meta["created_time"] = normalize_dt(meta["created_time"])
        meta["updated_time"] = normalize_dt(meta["updated_time"])

        items.append({
            "fname": fname,
            "clean_fname": clean_fname,
            "fpath": fpath,
            "meta": meta,
            "body": body,
            "norm_title": norm_title(meta["title"]),
            "norm_stem": norm_title(re.sub(r"(?:_\d+|\s*\(\d+\))$", "", clean_stem)),
            "list_order": 99999,
            "matched_card": False,
        })
    return items


def write_md_yaml(item: dict):
    m = item["meta"]
    header = "\n".join([
        "---",
        f'title: "{m["title"].replace(chr(34), "")}"',
        f'folder: "{m["folder"]}"',
        f'created_time: "{m["created_time"]}"',
        f'updated_time: "{m["updated_time"]}"',
        f'duration: "{m["duration"]}"',
        f'char_count: "{m["char_count"]}"',
        "---",
        "",
    ])
    with open(item["fpath"], "w", encoding="utf-8") as f:
        f.write(header + item["body"].lstrip("\r\n"))


def match_one_pc_item(card_title: str, items: list):
    """优先匹配尚未绑定过卡片的本地笔记（处理同名笔记 1 对 1 对齐）"""
    n_card = norm_title(card_title)
    if not n_card:
        return None

    def is_match(it):
        nt = it["norm_title"]
        ns = it["norm_stem"]
        return (
            n_card == nt
            or n_card == ns
            or (len(n_card) >= 4 and (nt.startswith(n_card) or ns.startswith(n_card)))
            or (len(nt) >= 4 and n_card.startswith(nt[:10]))
        )

    for it in items:
        if not it["matched_card"] and is_match(it):
            return it
    for it in items:
        if is_match(it):
            return it
    return None


def rename_and_rebuild_folder(folder_name: str, items: list):
    """按创建时间正序（最早期为 1）重命名为 1.XXXX.md，写入 YAML 并生成清单"""
    if not folder_name or not folder_name.strip():
        return
    target_dir = os.path.join(PC_BASE_DIR, folder_name)

    # 先按 创建时间正序 -> 列表页原始顺序 -> 标题 排序（最开始的放上面）
    items.sort(
        key=lambda it: (
            dt_sort_key(it["meta"]["created_time"] or it["meta"]["updated_time"]),
            it["list_order"],
            it["meta"]["title"],
        )
    )

    # 先写回更新后的 YAML 内容
    for it in items:
        write_md_yaml(it)

    # 两阶段安全重命名，防止 1.xxx <-> 2.xxx 互换时 Windows 报文件已存在
    desired = []
    for idx, it in enumerate(items, 1):
        new_fname = f"{idx}.{it['clean_fname']}"
        new_fpath = os.path.join(target_dir, new_fname)
        desired.append((idx, it, new_fname, new_fpath))

    tmp_moves = []
    for idx, it, new_fname, new_fpath in desired:
        if os.path.normcase(it["fpath"]) != os.path.normcase(new_fpath):
            tmp_path = os.path.join(target_dir, f"__ren_tmp_{idx}_{int(time.time() * 1000)}.md")
            os.rename(it["fpath"], tmp_path)
            tmp_moves.append((it, tmp_path, new_fname, new_fpath))

    for it, tmp_path, new_fname, new_fpath in tmp_moves:
        os.rename(tmp_path, new_fpath)
        it["fname"] = new_fname
        it["fpath"] = new_fpath

    rows = []
    for idx, it in enumerate(items, 1):
        m = it["meta"]
        rows.append({
            "序号": idx,
            "文件夹": folder_name,
            "笔记标题": m["title"],
            "创建时间": m["created_time"],
            "更新时间": m["updated_time"],
            "录音时长": m["duration"],
            "字数": m["char_count"],
            "本地文件名": it["fname"],
        })

    fieldnames = ["序号", "文件夹", "笔记标题", "创建时间", "更新时间", "录音时长", "字数", "本地文件名"]
    csv_path = os.path.join(target_dir, "_笔记时间清单.csv")
    md_path = os.path.join(target_dir, "_笔记时间清单.md")

    for attempt in range(3):
        try:
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fieldnames)
                w.writeheader()
                w.writerows(rows)
            break
        except PermissionError:
            if attempt == 2:
                print(f"[警告] {csv_path} 正被占用，跳过本次 CSV 写入。", flush=True)
            else:
                time.sleep(0.5)

    md_lines = [
        f"# {folder_name} — 笔记时间清单（共 {len(rows)} 篇，按创建时间正序：最早在前）",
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

    fieldnames = ["序号", "文件夹", "笔记标题", "创建时间", "更新时间", "录音时长", "字数", "本地文件名"]
    master_csv = os.path.join(PC_BASE_DIR, "全部笔记总表.csv")
    master_md = os.path.join(PC_BASE_DIR, "全部笔记总表.md")

    for attempt in range(3):
        try:
            with open(master_csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fieldnames)
                w.writeheader()
                for idx, r in enumerate(all_rows, 1):
                    rc = dict(r)
                    rc["序号"] = idx
                    w.writerow(rc)
            break
        except PermissionError:
            if attempt == 2:
                print(f"[警告] {master_csv} 正被占用，跳过总表 CSV 写入。", flush=True)
            else:
                time.sleep(0.5)

    md_lines = [
        f"# OPPOnote 全部导出笔记总表（共 {len(all_rows)} 篇，按文件夹/创建时间正序）",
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


def scan_current_folder_list_only(expected_folder: str | None = None):
    """纯总览列表页滚动采集每张卡片的 Created on 时间（绝不点进单篇笔记）"""
    root = dump_xml_root()
    els = get_screen_elements(root)
    if not is_list_screen([t for _, t in els]):
        print("[提示] 当前不在文件夹列表页。", flush=True)
        return None

    detected_name, expected_total = get_folder_meta(els)
    folder_name = expected_folder or detected_name
    if not folder_name or not folder_name.strip():
        print("[跳过] 未识别到当前文件夹名称。", flush=True)
        return None

    items = load_folder_md_index(folder_name)
    if not items:
        print(f"[跳过] 电脑目录中未找到文件夹【{folder_name}】。", flush=True)
        return folder_name

    print(
        f"\n=== 列表页采集创建时间: 【{folder_name}】 (手机: {expected_total or '?'} 篇 | 电脑: {len(items)} 篇) ===",
        flush=True,
    )

    # 先快速回滑到最顶部（确保从第 1 篇开始）
    prev_top = None
    for _ in range(6):
        cur_top = tuple(t for _, t in get_screen_elements()[:6])
        if cur_top == prev_top:
            break
        prev_top = cur_top
        d.swipe(int(W * 0.5), int(H * 0.28), int(W * 0.5), int(H * 0.85), duration=0.2)
        time.sleep(0.35)

    seen_card_keys = set()
    scraped_cards = []
    stuck_bottom = 0
    last_sig = None

    while stuck_bottom < 3:
        root = dump_xml_root()
        cards = find_visible_cards(root, folder_name)
        sig = tuple((norm_title(c["title"]), c["time"]) for c in cards)

        added_in_screen = 0
        for c in cards:
            ckey = (norm_title(c["title"]), c["time"])
            if ckey in seen_card_keys:
                continue
            seen_card_keys.add(ckey)
            scraped_cards.append(c)
            added_in_screen += 1
            tag = "创建" if c["kind"] == "created" else "更新"
            print(f"  [{len(scraped_cards)}] {c['title']} ({tag}: {c['time']})", flush=True)

        if expected_total is not None and len(scraped_cards) >= expected_total:
            break

        if added_in_screen == 0 and sig and sig == last_sig:
            stuck_bottom += 1
        else:
            stuck_bottom = 0
            last_sig = sig

        # 纯浏览小步向下滑动，把底部所有卡片完整滚出来
        d.swipe(int(W * 0.5), int(H * 0.78), int(W * 0.5), int(H * 0.30), duration=0.32)
        time.sleep(0.55)

    # 将采集到的时间写入电脑端对应 .md
    matched_cnt = 0
    for order_idx, c in enumerate(scraped_cards, 1):
        it = match_one_pc_item(c["title"], items)
        if not it:
            continue
        it["matched_card"] = True
        it["list_order"] = order_idx
        if c["kind"] == "created":
            it["meta"]["created_time"] = c["time"]
        elif c["kind"] == "updated" and not it["meta"]["updated_time"]:
            it["meta"]["updated_time"] = c["time"]
        if c["duration"]:
            it["meta"]["duration"] = c["duration"]
        matched_cnt += 1

    rename_and_rebuild_folder(folder_name, items)
    print(
        f"=== 【{folder_name}】完成！采集 {len(scraped_cards)} 张卡片，匹配更新 {matched_cnt}/{len(items)} 篇，已按创建时间正序编号 1..{len(items)} ===",
        flush=True,
    )
    return folder_name


def wait_for_folder_opened(target_folder: str, timeout: float = 3.5) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        els = get_screen_elements()
        txts = [t for _, t in els]
        if is_list_screen(txts):
            has_header = any(t == target_folder and b[1] < int(H * 0.22) for b, t in els)
            if has_header or any(re.match(r"^Notes:\s*\d+$", t) for t in txts):
                time.sleep(0.3)
                return True
        time.sleep(0.2)
    return False


def back_to_libraries():
    for _ in range(3):
        txts = [t for _, t in get_screen_elements()]
        if is_libraries_screen(txts):
            return True
        d.click(int(W * 0.11), int(H * 0.085))
        time.sleep(0.75)
        txts = [t for _, t in get_screen_elements()]
        if is_libraries_screen(txts):
            return True
    return False


def find_and_open_folder_on_libraries(target_folder: str) -> bool:
    """在 Libraries 文件夹目录页查找并点进目标文件夹"""
    for _ in range(2):
        els = get_screen_elements()
        for b, t in els:
            if t == target_folder and b[1] >= int(H * 0.12):
                d.click((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
                return wait_for_folder_opened(target_folder, timeout=3.5)
        d.swipe(int(W * 0.5), int(H * 0.35), int(W * 0.5), int(H * 0.78), duration=0.25)
        time.sleep(0.4)

    for _ in range(4):
        els = get_screen_elements()
        for b, t in els:
            if t == target_folder and int(H * 0.12) <= b[1] <= int(H * 0.88):
                d.click((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
                return wait_for_folder_opened(target_folder, timeout=3.5)
        d.swipe(int(W * 0.5), int(H * 0.75), int(W * 0.5), int(H * 0.35), duration=0.3)
        time.sleep(0.5)

    return False


def cleanup_root_stray_lists():
    for fname in ("_笔记时间清单.csv", "_笔记时间清单.md"):
        fpath = os.path.join(PC_BASE_DIR, fname)
        if os.path.isfile(fpath):
            try:
                os.remove(fpath)
            except PermissionError:
                pass


def main():
    cleanup_root_stray_lists()
    all_pc_folders = [
        entry
        for entry in sorted(os.listdir(PC_BASE_DIR))
        if os.path.isdir(os.path.join(PC_BASE_DIR, entry))
    ]
    if not all_pc_folders:
        print(f"[错误] 目录 {PC_BASE_DIR} 下没有找到任何已导出的笔记文件夹。", flush=True)
        sys.exit(1)

    print(f"=== 全文件夹列表页创建时间采集 + 1.XXXX.md 正序重命名（共 {len(all_pc_folders)} 个文件夹）===", flush=True)

    done_folders = set()

    # 若当前停在详情页，先退回列表页
    txts = [t for _, t in get_screen_elements()]
    if is_detail_screen(txts):
        d.click(int(W * 0.11), int(H * 0.085))
        wait_until(is_list_screen, timeout=2.5)
        txts = [t for _, t in get_screen_elements()]

    # 若当前正好停在某个文件夹列表页，优先采集它，再退回 Libraries
    if is_list_screen(txts):
        cur_done = scan_current_folder_list_only()
        if cur_done:
            done_folders.add(cur_done)
        back_to_libraries()

    # 在 Libraries 总览页依次进入其余文件夹采集
    for folder in all_pc_folders:
        if folder in done_folders:
            continue

        print(f"\n>>> 打开文件夹: 【{folder}】...", flush=True)
        if find_and_open_folder_on_libraries(folder):
            scan_current_folder_list_only(expected_folder=folder)
            done_folders.add(folder)
            back_to_libraries()
        else:
            print(f"[提示] 未在 Libraries 页面找到【{folder}】，仅按本地已有时间重排编号。", flush=True)
            items = load_folder_md_index(folder)
            if items:
                rename_and_rebuild_folder(folder, items)

    rebuild_master_index()
    print(f"\n=== 全部完成！所有文件夹已按「创建时间正序（最早为 1）」重命名并更新总表 ===", flush=True)
    print(f"[总表] {os.path.join(PC_BASE_DIR, '全部笔记总表.md')} 及 .csv", flush=True)


if __name__ == "__main__":
    main()
