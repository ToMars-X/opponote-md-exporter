import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
import uiautomator2 as u2

PC_BASE_DIR = r"E:\aiworkspace\tomars-university-os\file-trans\oppo_notes"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(SCRIPT_DIR, ".last_folder.txt")
META_FILE = os.path.join(SCRIPT_DIR, ".export_meta.json")

OVERLAY_MARKERS = (
    "save to",
    "already contains a file",
    "keep both",
    "replace this file",
    "skip and continue",
    "do this for all conflicts",
    "share & export",
    "share 1 file",
    "export as markdown",
    "add a sub-library",
    "all files",
    "已存在",
    "保留两者",
)

BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
DURATION_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")

d = u2.connect()
W, H = d.window_size()


def norm_key_title(s: str) -> str:
    return re.sub(r"[\s\.…_]+", "", s).lower()[:12]


def make_dedup_key(title: str, updated_time: str) -> str:
    return f"{norm_key_title(title)}|{updated_time.strip()}"


def save_meta(folder_name: str, start_ts: int, records: list):
    with open(META_FILE, "w", encoding="utf-8") as f:
        json.dump(
            {"folder": folder_name, "start_ts": start_ts, "records": records},
            f,
            ensure_ascii=False,
            indent=2,
        )


def parse_bounds(b_str: str):
    m = BOUNDS_RE.match(b_str or "")
    if not m:
        return None
    return tuple(int(g) for g in m.groups())


def dump_xml_root():
    xml_str = d.dump_hierarchy(compressed=False)
    return ET.fromstring(xml_str)


def extract_elements_from_root(root):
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
            res.append((b, txt, node.attrib.get("resource-id") or ""))
    res.sort(key=lambda item: (item[0][1], item[0][0]))
    return res


def get_screen_elements():
    root = dump_xml_root()
    return [(b, t) for b, t, _ in extract_elements_from_root(root)]


def get_visible_texts():
    return [t for _, t in get_screen_elements()]


def has_overlay(texts) -> bool:
    for t in texts:
        tl = t.lower()
        if any(m in tl for m in OVERLAY_MARKERS):
            return True
    return False


def is_list_screen(texts) -> bool:
    if has_overlay(texts):
        return False
    return "Add notes" in texts or any(t.startswith("Updated on ") for t in texts)


def is_detail_screen(texts) -> bool:
    if has_overlay(texts):
        return False
    return "Edit" in texts and "Add notes" not in texts


def wait_for_text(target_substrings, timeout=4.0, interval=0.25):
    deadline = time.time() + timeout
    last_elements = []
    while time.time() < deadline:
        last_elements = get_screen_elements()
        for bounds, txt in last_elements:
            for sub in target_substrings:
                if sub.lower() in txt.lower():
                    cx = (bounds[0] + bounds[2]) // 2
                    cy = (bounds[1] + bounds[3]) // 2
                    return (cx, cy), txt, last_elements
        time.sleep(interval)
    return None, None, last_elements


def wait_until_condition(pred, timeout=4.0, interval=0.25):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred(get_visible_texts()):
            return True
        time.sleep(interval)
    return False


def get_folder_meta(elements):
    folder_name = "未命名文件夹"
    expected_total = None
    header_limit_y = int(H * 0.14)
    for bounds, t in elements:
        m = re.match(r"^Notes:\s*(\d+)$", t)
        if m:
            expected_total = int(m.group(1))
        elif bounds[1] < header_limit_y and not t.startswith("Notes"):
            folder_name = re.sub(r'[\\/:*?"<>|]', "_", t)
    return folder_name, expected_total


def load_existing_pc_keys(folder_name: str) -> set:
    """读取电脑目标文件夹已有 .md 的 YAML 元数据，用于断点续传跳过已导出笔记"""
    existing = set()
    target_dir = os.path.join(PC_BASE_DIR, folder_name)
    if not os.path.isdir(target_dir):
        return existing

    for fname in os.listdir(target_dir):
        if not fname.lower().endswith(".md") or fname.startswith("_"):
            continue
        fpath = os.path.join(target_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                head = "".join(f.readline() for _ in range(12))
            if not head.startswith("---"):
                continue
            m_title = re.search(r'^title:\s*"(.*)"\s*$', head, re.M)
            m_upd = re.search(r'^updated_time:\s*"(.*)"\s*$', head, re.M)
            if m_title and m_upd and m_upd.group(1).strip():
                existing.add(make_dedup_key(m_title.group(1), m_upd.group(1)))
        except Exception:
            pass
    return existing


def count_updated_nodes(node) -> int:
    cnt = 0
    for sub in node.iter():
        t = (sub.attrib.get("text") or "").strip()
        if t.startswith("Updated on "):
            cnt += 1
    return cnt


def find_visible_cards(root, folder_name: str):
    """基于 XML 卡片容器树解析完整未裁切卡片，彻底杜绝把摘要或顶栏/弹窗文字误当标题"""
    parent_of = {}
    for parent in root.iter():
        for child in parent:
            parent_of[child] = parent

    safe_top = int(H * 0.145)
    safe_bottom = int(H * 0.80)
    max_card_h = int(H * 0.32)

    cards = []
    seen_containers = set()

    for node in root.iter():
        txt_upd = (node.attrib.get("text") or "").strip()
        if not txt_upd.startswith("Updated on "):
            continue
        updated_time = txt_upd.replace("Updated on ", "").strip()

        # 沿父节点向上寻找当前单张卡片容器（刚好位于 RecyclerView/可滚动列表下的一层）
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
            if not pb or (pb[3] - pb[1]) > max_card_h or count_updated_nodes(p) > 1:
                break
            container = p
            cur = p

        cid = id(container)
        if cid in seen_containers:
            continue
        seen_containers.add(cid)

        cb = parse_bounds(container.attrib.get("bounds"))
        if not cb:
            continue
        # 严格要求整张卡片顶部完整露在顶部导航栏下方（杜绝顶栏半遮挡卡片把正文摘要当标题）
        if cb[1] < safe_top:
            continue

        duration = ""
        text_candidates = []
        for sub in container.iter():
            t = (sub.attrib.get("text") or "").strip()
            if not t or t.startswith("Updated on ") or t.startswith("Notes:"):
                continue
            if DURATION_RE.match(t):
                duration = t
                continue
            if t == folder_name or t == "Download":
                continue
            sb = parse_bounds(sub.attrib.get("bounds"))
            if not sb:
                continue
            rid = (sub.attrib.get("resource-id") or "").lower()
            text_candidates.append((sb, t, rid))

        if not text_candidates:
            continue

        # 优先匹配带 title 的 resource-id，否则取未裁切卡片内最靠上的文本行（必为标题）
        title_items = [c for c in text_candidates if "title" in c[2]]
        if title_items:
            title_items.sort(key=lambda x: x[0][1])
            tb, title_text, _ = title_items[0]
        else:
            text_candidates.sort(key=lambda x: x[0][1])
            tb, title_text, _ = text_candidates[0]

        cx = (tb[0] + tb[2]) // 2
        cy = (tb[1] + tb[3]) // 2
        if tb[1] >= safe_top and safe_top <= cy <= safe_bottom:
            cards.append((title_text, (cx, cy), updated_time, duration))

    cards.sort(key=lambda item: item[1][1])
    return cards


def normalize_dt(dt_str: str) -> str:
    m = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})$", (dt_str or "").strip())
    if not m:
        return (dt_str or "").strip()
    y, mo, da, hh, mm = (int(g) for g in m.groups())
    return f"{y:04d}/{mo:02d}/{da:02d} {hh:02d}:{mm:02d}"


def extract_detail_header():
    created_time = ""
    char_count = ""
    title_parts = []
    els = get_screen_elements()

    time_idx = -1
    time_y = 0
    for idx, (b, t) in enumerate(els):
        m = re.match(r"^(\d{4}/\d{1,2}/\d{1,2}\s+\d{1,2}:\d{2})(?:\s+(\d+))?$", t)
        if m and b[1] < int(H * 0.45):
            created_time = normalize_dt(m.group(1))
            char_count = m.group(2) or ""
            time_idx = idx
            time_y = b[1]
            # 若字数在同行右侧独立节点中，顺手抓取
            if not char_count:
                for b2, t2 in els:
                    if abs(b2[1] - time_y) <= int(H * 0.025) and b2[0] > b[0] and re.match(r"^\d+$", t2):
                        char_count = t2
                        break
            break

    if time_idx != -1:
        for k in range(time_idx + 1, min(time_idx + 6, len(els))):
            b_next, t_next = els[k]
            if b_next[1] <= time_y + 5:
                continue
            if t_next in ("+", "Add tag") or re.match(r"^\d{2}:\d{2}:\d{2}$", t_next):
                break
            if b_next[1] - time_y > int(H * 0.14):
                break
            title_parts.append(t_next)

    full_title = "".join(title_parts).strip()
    return full_title, created_time, char_count


def handle_save_and_duplicate_dialog():
    """等待 Save 完成；若弹出重名弹窗，始终优先点击 Keep both，直到所有文件管理/弹窗层彻底退出"""
    deadline = time.time() + 5.0
    clicked_keep_both = False
    while time.time() < deadline:
        els = get_screen_elements()
        txts = [t for _, t in els]

        # 1. 先检查是否有重名弹窗按钮（绝不被底层露出的 Edit 干扰提前返回）
        hit_btn = False
        for label in ("keep both", "保留两者", "replace this file", "替换"):
            for bounds, t in els:
                if t.lower() == label:
                    d.click((bounds[0] + bounds[2]) // 2, (bounds[1] + bounds[3]) // 2)
                    clicked_keep_both = True
                    hit_btn = True
                    time.sleep(0.75)
                    break
            if hit_btn:
                break
        if hit_btn:
            continue

        # 原生多窗口选择器兜底
        btn = d(textMatches="(?i)^(keep both|保留两者|replace this file|替换)$")
        if btn.exists:
            btn.click()
            clicked_keep_both = True
            time.sleep(0.75)
            continue

        # 2. 若文字包含冲突提示但未匹配按钮，直接点击实测 Keep both 中心 (0.50W, 0.550H)
        if any("already contains a file" in t.lower() or "conflicts" in t.lower() or "已存在" in t for t in txts):
            d.click(int(W * 0.50), int(H * 0.550))
            clicked_keep_both = True
            time.sleep(0.75)
            continue

        # 3. 只有当所有 Save to / 弹窗覆盖层彻底消失，且回到纯详情页或纯列表页时，才算保存完成
        if not has_overlay(txts) and (is_detail_screen(txts) or is_list_screen(txts)):
            return True

        time.sleep(0.25)

    # 超时仍停留在 Save to 面板（跨窗口弹窗完全隐藏于底层 dump），做一次精确坐标兜底点击
    if not clicked_keep_both:
        els = get_screen_elements()
        txts = [t for _, t in els]
        if has_overlay(txts):
            d.click(int(W * 0.50), int(H * 0.550))
            time.sleep(0.8)
    return not has_overlay(get_visible_texts())


def export_single_note(cx, cy):
    d.click(cx, cy)
    if not wait_until_condition(is_detail_screen, timeout=2.5):
        d.click(cx, cy)
        if not wait_until_condition(is_detail_screen, timeout=2.5):
            print("\n[安全停止] 未能进入笔记详情页，脚本已停止。")
            sys.exit(0)

    time.sleep(0.35)
    full_title, created_time, char_count = extract_detail_header()

    # 1. 点击右上角分享按钮
    d.click(int(W * 0.72), int(H * 0.085))
    time.sleep(0.65)

    # 2. 实时定位 Export as Markdown
    pos_md, _, last_els = wait_for_text(["Export as Markdown"], timeout=3.0)
    if pos_md is None:
        print(f"\n[安全停止] 未弹出分享菜单，当前屏幕文字: {[t for _, t in last_els]}")
        sys.exit(0)
    d.click(*pos_md)
    time.sleep(0.85)

    # 3. 实时定位 My Files（避开 LocalSend 错位）
    pos_mf, _, last_els = wait_for_text(["My Files", "Save to My Fil"], timeout=5.0)
    if pos_mf is None:
        print(f"\n[安全停止] 等待 My Files 超时，当前屏幕文字: {[t for _, t in last_els]}")
        sys.exit(0)
    time.sleep(0.25)
    pos_mf2, _, _ = wait_for_text(["My Files", "Save to My Fil"], timeout=1.0)
    d.click(*(pos_mf2 if pos_mf2 else pos_mf))
    time.sleep(0.85)

    # 4. 点击 Save 按钮
    save_btn = d(textMatches="(?i)^(save|保存|存储|确定)$")
    if save_btn.wait(timeout=2.5):
        save_btn.click()
    else:
        pos_save, _, last_els = wait_for_text(["Save", "保存"], timeout=2.0)
        if pos_save:
            d.click(*pos_save)
        else:
            if any("localsend" in t.lower() for _, t in last_els):
                d.press("back")
            print(f"\n[安全停止] 未进入 My Files 保存界面，当前屏幕文字: {[t for _, t in last_els]}")
            sys.exit(0)

    # 5. 处理重名弹窗并确认文件管理覆盖层彻底关闭
    handle_save_and_duplicate_dialog()
    time.sleep(0.45)

    # 6. 若未自动回到列表页，则点击返回（必要时用系统 back 兜底）
    txts = get_visible_texts()
    if not is_list_screen(txts):
        if is_detail_screen(txts):
            d.click(int(W * 0.11), int(H * 0.085))
        if not wait_until_condition(is_list_screen, timeout=2.5):
            d.press("back")
            if not wait_until_condition(is_list_screen, timeout=2.5):
                print(f"\n[安全停止] 未能自动返回列表页，当前屏幕文字: {get_visible_texts()}")
                sys.exit(0)

    time.sleep(0.4)
    return full_title, created_time, char_count


def main():
    root = dump_xml_root()
    elements = [(b, t) for b, t, _ in extract_elements_from_root(root)]
    if not is_list_screen([t for _, t in elements]):
        print("[提示] 请先在手机上进入目标笔记文件夹列表页，再运行脚本。")
        return

    folder_name, expected_total = get_folder_meta(elements)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        f.write(folder_name)

    existing_pc_keys = load_existing_pc_keys(folder_name)
    start_ts = int(time.time())
    records = []
    save_meta(folder_name, start_ts, records)

    total_str = str(expected_total) if expected_total is not None else "未知"
    print(f"=== 开始导出: 【{folder_name}】 (预期: {total_str} 篇，电脑已有: {len(existing_pc_keys)} 篇将自动跳过) ===")

    t0 = time.time()
    handled_keys = set(existing_pc_keys)
    skipped_seen = set()
    stuck_bottom_count = 0
    last_visible_sig = None

    while stuck_bottom_count < 3:
        if expected_total is not None and (len(records) + len(skipped_seen)) >= expected_total:
            break

        root = dump_xml_root()
        elements = [(b, t) for b, t, _ in extract_elements_from_root(root)]
        if not is_list_screen([t for _, t in elements]):
            print(f"\n[安全停止] 当前不在文件夹列表页，屏幕文字: {[t for _, t in elements]}")
            sys.exit(0)

        cards = find_visible_cards(root, folder_name)
        visible_sig = tuple(make_dedup_key(t, ct) for t, _, _, ct, _ in cards)

        found_new = False
        for title, (cx, cy), time_kind, card_time, duration in cards:
            dedup_key = make_dedup_key(title, card_time)
            tag_label = "创建" if time_kind == "created" else "更新"
            if dedup_key in handled_keys:
                if dedup_key in existing_pc_keys and dedup_key not in skipped_seen:
                    skipped_seen.add(dedup_key)
                    print(f"  [跳过-电脑已有] {title} ({tag_label}: {card_time})")
                continue

            handled_keys.add(dedup_key)
            found_new = True
            done_total = len(skipped_seen) + len(records) + 1
            print(f"[{done_total}/{total_str}] {title} ({tag_label}: {card_time})")

            full_title, detail_created, char_count = export_single_note(cx, cy)
            final_created = card_time if time_kind == "created" else detail_created
            final_updated = card_time if time_kind == "updated" else ""
            records.append({
                "index": done_total,
                "folder": folder_name,
                "card_title": title,
                "full_title": full_title or title,
                "created_time": final_created,
                "updated_time": final_updated,
                "duration": duration,
                "char_count": char_count,
            })
            save_meta(folder_name, start_ts, records)
            last_visible_sig = None
            break

        if not found_new:
            if visible_sig and visible_sig == last_visible_sig:
                stuck_bottom_count += 1
            else:
                stuck_bottom_count = 0
                last_visible_sig = visible_sig

            # 小步慢滑，逐张把下方卡片顶入安全点击区
            d.swipe(int(W * 0.5), int(H * 0.72), int(W * 0.5), int(H * 0.38), duration=0.35)
            time.sleep(0.7)
        else:
            stuck_bottom_count = 0

    elapsed = time.time() - t0
    print(f"\n=== 【{folder_name}】完成！本次新导出 {len(records)} 篇，跳过已有 {len(skipped_seen)} 篇，耗时 {elapsed:.1f}s ===")
    print("下一步运行: python 03_pull_to_pc.py")


if __name__ == "__main__":
    main()
