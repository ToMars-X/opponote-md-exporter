# OPPOnote Markdown 批量导出工具 (`opponote-md-exporter`)

基于 `uiautomator2` 与 `adbutils` 的 OPPOnote（ColorOS 便签/笔记）全自动批量导出工具。将手机端按文件夹分类的笔记无损导出为本地 Markdown 文件，自动写入 YAML 元数据头、按创建时间正序编号，并生成汇总清单。

## 核心特性

* **零删除安全机制**：对手机端文件纯只读拉取（按导出时间戳精准过滤 `/sdcard/Download/*.md`），绝不删除手机上的任何文件或原始笔记。
* **断点续传**：自动扫描电脑端目标文件夹，已导出的笔记自动跳过，中途中断可直接重跑。
* **ColorOS 弹窗自处理**：自动应对分享面板图标动态错位、同名文件冲突弹窗（自动点击 `Keep both`）及误触第三方应用后的界面自恢复。
* **完整元数据与编号**：
  * 自动提取**创建时间、更新时间、录音时长、字数**，写入每篇 `.md` 顶部的 YAML Front-Matter。
  * 按创建时间从早到晚自动重命名为 `1.标题.md`、`2.标题.md`...
  * 自动生成文件夹级 `_笔记时间清单.md / .csv` 以及根目录 `全部笔记总表.md / .csv`。

---

## 环境准备

### 1. 电脑端
* **Python 3.9+**
* **ADB（Android Platform Tools）**，并确保 `adb` 已加入系统环境变量。
* 安装依赖：
  ```bash
  git clone [https://github.com/](https://github.com/)<你的用户名>/opponote-md-exporter.git
  cd opponote-md-exporter
  pip install -r requirements.txt
