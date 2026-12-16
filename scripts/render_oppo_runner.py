import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import adbutils
import uiautomator2 as u2

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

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


def dump_texts(d):
    root = ET.fromstring(d.dump_hierarchy(compressed=False))
    res = []
    for node in root.iter():
        t = (node.attrib.get("text") or "").strip()
        if t:
            res.append((node.attrib.get("bounds") or "", t))
    return res


def has_overlay(txt_set) -> bool:
    for t in txt_set:
        tl = t.lower()
        if any(m in tl for m in OVERLAY_MARKERS):
            return True
    return False


def recover_to_list_if_needed(d, W, H):
    """If a leftover dialog or detail page is open, recover cleanly to the folder list and scroll to top."""
    for _ in range(8):
        pkg = d.info.get("currentPackageName", "")
        if pkg and "localsend" in pkg.lower():
            print("[恢复] 检测到误入了 LocalSend，自动返回 OPPOnote...", flush=True)
            d.press("back")
            time.sleep(0.7)
            continue

        texts = dump_texts(d)
        txt_set = {t for _, t in texts}

        # 1. Handle leftover duplicate-file dialog FIRST (before checking Edit/Add notes behind it)
        keep_btn = d(textMatches="(?i)^(keep both|保留两者|replace this file|替换)$")
        if keep_btn.exists or any(
            k in t.lower() for t in txt_set for k in ("already contains a file", "keep both", "conflicts")
        ):
            print("[恢复] 检测到残留重名弹窗，自动点击 Keep both...", flush=True)
            if keep_btn.exists:
                keep_btn.click()
            else:
                d.click(int(W * 0.50), int(H * 0.550))
            time.sleep(0.8)
            continue

        # 2. Handle leftover Save to My Files screen
        if any(k in t.lower() for t in txt_set for k in ("save to", "all files")) or ("Close" in txt_set and "Create" in txt_set):
            print("[恢复] 检测到残留保存界面，自动取消退出...", flush=True)
            d.press("back")
            time.sleep(0.7)
            continue

        # 3. Handle leftover Share sheet or Add a sub-library screen
        if any(k in txt_set for k in ("Share & export", "Share 1 file", "Add a sub-library")):
            print("[恢复] 检测到残留分享/新建子文件夹面板，自动关闭...", flush=True)
            d.press("back")
            time.sleep(0.7)
            continue

        # 4. Handle pure note detail screen (only when NO overlay is present)
        if not has_overlay(txt_set) and "Edit" in txt_set and "Add notes" not in txt_set:
            print("[恢复] 当前在笔记详情页，返回文件夹列表...", flush=True)
            d.click(int(W * 0.11), int(H * 0.085))
            time.sleep(0.8)
            continue

        # 5. Already on pure folder list
        if not has_overlay(txt_set) and (
            any(t.startswith("Created on ") or t.startswith("Updated on ") for t in txt_set)
            or any(t.startswith("Notes:") for t in txt_set)
        ):
            # Scroll back to top smoothly (up to 4 swipes, stop early once top doesn't change)
            prev_top = None
            for _ in range(4):
                cur_top = tuple(t for _, t in dump_texts(d)[:6])
                if cur_top == prev_top:
                    break
                prev_top = cur_top
                d.swipe(int(W * 0.5), int(H * 0.28), int(W * 0.5), int(H * 0.85), duration=0.2)
                time.sleep(0.35)
            time.sleep(0.4)
            return True

        time.sleep(0.5)
    return False


def main():
    print("=== [1/3] 检查 ADB 与手机屏幕状态 ===", flush=True)
    devices = adbutils.adb.device_list()
    if not devices:
        print("[错误] 未检测到 USB 连接的手机设备！", flush=True)
        sys.exit(1)
    print(f"[就绪] 设备序列号: {devices[0].serial}", flush=True)

    d = u2.connect()
    W, H = d.window_size()
    if not recover_to_list_if_needed(d, W, H):
        print("[错误] 未能进入文件夹列表页，请确认手机停留在目标笔记文件夹界面。", flush=True)
        sys.exit(1)

    print("\n=== [2/3] 执行当前文件夹批量导出 (02_export_folder.py) ===", flush=True)
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    p1 = subprocess.run(
        [sys.executable, "-u", os.path.join(SCRIPT_DIR, "02_export_folder.py")],
        cwd=SCRIPT_DIR,
        env=env,
    )
    if p1.returncode != 0:
        print(f"[异常] 02_export_folder.py 退出码: {p1.returncode}", flush=True)
        sys.exit(p1.returncode)

    print("\n=== [3/3] 按时间戳拉取至电脑并汇总完整清单 (03_pull_to_pc.py) ===", flush=True)
    p2 = subprocess.run(
        [sys.executable, "-u", os.path.join(SCRIPT_DIR, "03_pull_to_pc.py")],
        cwd=SCRIPT_DIR,
        env=env,
    )
    if p2.returncode != 0:
        print(f"[异常] 03_pull_to_pc.py 退出码: {p2.returncode}", flush=True)
        sys.exit(p2.returncode)

    print("\n=== 全流程执行完毕！ ===", flush=True)


if __name__ == "__main__":
    main()
