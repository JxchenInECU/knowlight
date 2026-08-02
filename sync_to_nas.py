#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sync_to_nas.py — knowlight 项目同步到 NAS 的进度面板。

由 sync_to_nas.cmd 调用，负责：
  1. 预扫描本地目录，得到总大小 + 每文件大小索引
  2. 通过 MSYS2 启动 sync_to_nas.sh（KNOWLIGHT_PANEL=1 模式，单文件精确进度）
  3. 实时解析 rsync 输出，渲染双层进度面板（总进度 + 当前文件进度）
  4. 退出后显示汇总统计

用法：
  python sync_to_nas.py [--dry-run] [--no-delete]

设计要点：
  - 速度采用 5 秒滑动窗口的自算斜率（不采信 rsync 瞬时值，波动太大）
  - 总进度 = (已完成文件字节 + 当前文件已传字节) / 预扫描总字节
  - 解析失败时降级为"只显示当前文件名"，绝不崩溃

本文件已加入 .gitignore，不会被提交到 GitHub。
"""
from __future__ import annotations

import os
import re
import sys
import time
import subprocess
import threading
from collections import deque
from pathlib import Path

# Windows 控制台强制 UTF-8，避免中文/方块字符乱码
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ============================================================
# 配置区（从 sync_to_nas.sh 解析，保持单一数据源）
# ============================================================
SCRIPT_DIR = Path(__file__).resolve().parent
SH_PATH = SCRIPT_DIR / "sync_to_nas.sh"
MSYS_BASH = r"C:\msys64\usr\bin\bash.exe"


def load_config_from_sh() -> dict:
    """从 sync_to_nas.sh 顶部解析配置变量（REMOTE_USER/HOST/PORT/PATH/SSH_KEY）。"""
    cfg = {}
    text = SH_PATH.read_text(encoding="utf-8")
    for key in ("REMOTE_USER", "REMOTE_HOST", "SSH_PORT", "REMOTE_PATH", "SSH_KEY"):
        # 匹配 KEY="value" 或 KEY="${...:-default}"
        m = re.search(rf'^{key}="([^"]+)"', text, re.M)
        if m:
            val = m.group(1)
            # 展开 ${SSH_KEY:-/c/...} 形式
            val = re.sub(r"\$\{(\w+):-([^}]*)\}", lambda mm: mm.group(2), val)
            cfg[key] = val
    return cfg


CONFIG = load_config_from_sh()

# ============================================================
# 工具函数
# ============================================================
def fmt_bytes(n: float) -> str:
    """字节 → 人类可读（2.20 GB / 512 MB / 3.25 KB / 768 B）。"""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.2f} {unit}"
        n /= 1024
    return f"{n:.2f} TB"


def fmt_eta(seconds: float) -> str:
    """秒 → 友好时长（约 4 分钟 / 8 分 32 秒 / 1 小时 5 分）。"""
    if seconds < 0 or seconds == float("inf"):
        return "估算中..."
    s = int(seconds)
    if s < 60:
        return f"{s} 秒"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} 分 {s} 秒" if s else f"{m} 分钟"
    h, m = divmod(m, 60)
    return f"{h} 小时 {m} 分" if m else f"{h} 小时"


def trunc_name(name: str, max_len: int = 52) -> str:
    """文件名超长截断，保留首尾：abc...xyz。"""
    if len(name) <= max_len:
        return name
    keep = (max_len - 3) // 2
    return f"{name[:keep]}...{name[-keep:]}"


def bar(percent: float, width: int = 24) -> str:
    """百分比 → 进度条字符串。████████░░░░ 67%"""
    p = max(0, min(100, percent))
    filled = int(p / 100 * width)
    return "█" * filled + "░" * (width - filled) + f" {p:3.0f}%"


# ============================================================
# 预扫描：本地文件大小索引
# ============================================================
EXCLUDE_DIRS = {".git", ".rsync-partial", "__pycache__", ".pytest_cache"}


def prescan(root: Path) -> tuple[dict[str, int], int]:
    """扫描本地目录，返回 (相对路径→大小 字典, 总字节数)。

    用 rsync 同样的排除规则，确保索引与 rsync 实际传输的文件一致。
    显示进度提示，因为 7GB 扫描要 1-2 秒。
    """
    print("正在扫描本地目录...", flush=True)
    sizes: dict[str, int] = {}
    total = 0
    t0 = time.time()
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        # 原地修改 dirnames 跳过排除目录（os.walk 的标准做法）
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for fn in filenames:
            fp = Path(dirpath) / fn
            try:
                sz = fp.stat().st_size
            except OSError:
                continue
            rel = str(fp.relative_to(root)).replace("\\", "/")
            sizes[rel] = sz
            total += sz
            count += 1
            if count % 5000 == 0:
                print(f"  已扫描 {count} 个文件...", flush=True)
    elapsed = time.time() - t0
    print(f"扫描完成：{count} 个文件，共 {fmt_bytes(total)}（耗时 {elapsed:.1f}s）\n", flush=True)
    return sizes, total


# ============================================================
# rsync 输出解析
# ============================================================
# 进度行：      6,272,929 100%    3.56MB/s    0:00:01 (xfr#1, to-chk=0/1)
# 已传字节两种形式：带千分逗号纯数字(6,272,929) 或 带单位(55.08M)；百分比；速度；ETA
PROGRESS_RE = re.compile(
    r"^\s*([\d,]+(?:\.\d+)?)\s*"        # 已传字节（带逗号，纯数字形式）
    r"(\d+)%"                            # 百分比
    r"\s+([\d.]+[kKMG]?B/s)"            # 速度
    r"\s+(\d+:\d{2}:\d{2})"             # ETA
    r"(?:\s+\(xfr#(\d+),\s*to-chk=(\d+)/(\d+)\))?"  # 可选 xfr#/to-chk
)
UNIT_MAP = {"": 1, "k": 1024, "K": 1024, "M": 1024**2, "G": 1024**3}


def parse_speed(s: str) -> float:
    """'3.56MB/s' → 3.56*1024*1024 字节/秒。"""
    m = re.match(r"([\d.]+)([kKMG]?)B/s", s)
    if not m:
        return 0.0
    return float(m.group(1)) * UNIT_MAP.get(m.group(2), 1)


class SyncState:
    """rsync 传输状态的线程安全容器。"""

    def __init__(self, total_bytes: int):
        self.total_bytes = total_bytes
        self.completed_bytes = 0      # 已完成文件累计字节
        self.current_file = ""        # 当前文件相对路径
        self.current_size = 0         # 当前文件总大小（从预扫描索引取）
        self.current_transferred = 0  # 当前文件已传字节
        self.current_percent = 0      # 当前文件百分比
        # 速度滑动窗口：(timestamp, cumulative_transferred)，5 秒窗口
        self.speed_samples: deque = deque(maxlen=200)
        self.start_time = time.time()
        self.files_done = 0
        self.xfr_count = 0            # rsync 报告的已传文件序号
        self.total_files_rsync = 0    # rsync 报告的总文件数（to-chk 分母）
        self.last_lines: deque = deque(maxlen=15)  # 保留最近输出用于错误诊断
        self.finished = False
        self.lock = threading.Lock()

    def cumulative_transferred(self) -> int:
        """当前累计已传字节 = 已完成 + 当前文件已传。"""
        return self.completed_bytes + self.current_transferred


def reader_thread(proc: subprocess.Popen, state: SyncState, size_index: dict[str, int]):
    """读 rsync stdout，逐行更新 state。"""
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            continue
        with state.lock:
            state.last_lines.append(line)
        # 1) 进度行
        m = PROGRESS_RE.match(line)
        if m:
            with state.lock:
                # 已传字节：可能是 6,272,929（纯数字）或 55.08M（带单位）
                raw_trans = m.group(1).replace(",", "")
                transferred = float(raw_trans)
                state.current_transferred = int(transferred)
                state.current_percent = int(m.group(2))
                if m.group(5) and m.group(6):
                    # 出现 to-chk=M/N 说明这个文件传输完成（或这是最后一帧）
                    # 正则分组：1=已传 2=百分比 3=速度 4=ETA 5=xfr# 6=tochkM 7=tochkN
                    state.xfr_count = int(m.group(5))
                    state.total_files_rsync = int(m.group(7))
                    # 文件完成：把整文件大小计入 completed
                    if state.current_file in size_index:
                        state.completed_bytes += size_index[state.current_file]
                        state.files_done += 1
                    state.current_transferred = 0
                    state.current_percent = 100
                # 喂速度样本
                cum = state.cumulative_transferred()
                state.speed_samples.append((time.time(), cum))
            continue
        # 2) 文件名行（--out-format=%f 输出的纯文件相对路径）
        #    特征：非空、不以空白开头、不是数字（进度行）、不是 rsync 状态信息
        stripped = line.strip()
        if not stripped or line[0].isspace() or line[0].isdigit():
            continue
        # 排除 rsync 状态行（精确匹配前缀）
        if any(stripped == x or stripped.startswith(x) for x in (
            "building", "sending", "sent", "received", "total",
            "Number of", "created", "deleting", "literal", "matched",
            "File list", "speedup", "rsync:", "receiving", "Delta",
            "Total", "_rsync", "cannot", "rsync error",
        )):
            continue
        # 排除 rsync 的目录标记（. 或 ./ ）和文件计数行
        if stripped in (".", "./") or re.match(r"^\d+ files?", stripped):
            continue
        # 排除含 "----" 分隔线的行
        if set(stripped) <= {"-", "=", " "}:
            continue
        # 新文件开始
        with state.lock:
            # 若上一个文件没收到 to-chk 完成帧，这里补计 completed
            if state.current_file and state.current_file in size_index and state.current_percent < 100:
                state.completed_bytes += size_index[state.current_file]
                state.files_done += 1
            state.current_file = stripped
            state.current_size = size_index.get(stripped, 0)
            state.current_transferred = 0
            state.current_percent = 0
        continue


# ============================================================
# 面板渲染
# ============================================================
WIDTH = 56  # 面板内容宽度（不含边框）


def render_panel(state: SyncState) -> str:
    """生成整个面板字符串。"""
    with state.lock:
        # ── 速度（5 秒滑动窗口斜率）──
        speed = compute_speed(state)
        cum = state.cumulative_transferred()
        total = state.total_bytes
        remaining = max(0, total - cum)
        total_percent = (cum / total * 100) if total else 0
        eta = (remaining / speed) if speed > 0 else float("inf")
        elapsed = time.time() - state.start_time
        cur_file = state.current_file
        cur_size = state.current_size
        cur_trans = state.current_transferred
        cur_pct = state.current_percent

    lines = []
    lines.append("╔" + "═" * (WIDTH + 2) + "╗")
    title = " knowlight → NAS 同步 "
    lines.append("║" + title.center(WIDTH + 2) + "║")
    lines.append("╠" + "═" * (WIDTH + 2) + "╣")

    # 总进度
    lines.append("║" + " 总进度".ljust(WIDTH + 2) + "║")
    info1 = f"  {fmt_bytes(cum)} / {fmt_bytes(total)}  剩余 {fmt_bytes(remaining)}"
    lines.append("║" + info1.ljust(WIDTH + 2) + "║")
    bar1 = "  " + bar(total_percent, 30)
    lines.append("║" + bar1.ljust(WIDTH + 2) + "║")
    lines.append("║" + "".ljust(WIDTH + 2) + "║")

    # 当前文件
    if cur_file:
        fname = trunc_name(cur_file, WIDTH - 8)
        lines.append("║" + f" 当前文件 {fname}".ljust(WIDTH + 2) + "║")
        if cur_size > 0:
            info2 = f"  {fmt_bytes(cur_trans)} / {fmt_bytes(cur_size)}"
            lines.append("║" + info2.ljust(WIDTH + 2) + "║")
            bar2 = "  " + bar(cur_pct, 30)
            lines.append("║" + bar2.ljust(WIDTH + 2) + "║")
        else:
            lines.append("║" + "  (大小未知)".ljust(WIDTH + 2) + "║")
        lines.append("║" + "".ljust(WIDTH + 2) + "║")
    else:
        lines.append("║" + " 当前文件 (等待...)".ljust(WIDTH + 2) + "║")
        lines.append("║" + "".ljust(WIDTH + 2) + "║")
        lines.append("║" + "".ljust(WIDTH + 2) + "║")

    # 速度 & ETA
    spd_str = f"  整体速度 {fmt_bytes(speed)}/s（5秒均值）" if speed > 0 else "  整体速度 计算中..."
    lines.append("║" + spd_str.ljust(WIDTH + 2) + "║")
    eta_str = f"  预计剩余 {fmt_eta(eta)}"
    lines.append("║" + eta_str.ljust(WIDTH + 2) + "║")
    elp_str = f"  已用 {fmt_eta(elapsed)}"
    lines.append("║" + elp_str.ljust(WIDTH + 2) + "║")
    lines.append("╚" + "═" * (WIDTH + 2) + "╝")
    return "\n".join(lines)


def compute_speed(state: SyncState, window: float = 5.0) -> float:
    """基于 (timestamp, cumulative) 样本，取最近 window 秒算斜率（字节/秒）。"""
    if len(state.speed_samples) < 2:
        return 0.0
    now = time.time()
    # 丢弃窗口外的旧样本
    while state.speed_samples and now - state.speed_samples[0][0] > window:
        state.speed_samples.popleft()
    if len(state.speed_samples) < 2:
        return 0.0
    t0, b0 = state.speed_samples[0]
    t1, b1 = state.speed_samples[-1]
    dt = t1 - t0
    if dt <= 0:
        return 0.0
    return max(0, (b1 - b0) / dt)


# ============================================================
# 主流程
# ============================================================
def build_rsync_cmd(mode_args: list[str]) -> list[str]:
    """构造调用命令：MSYS2 bash 跑 sync_to_nas.sh，带 KNOWLIGHT_PANEL=1。"""
    # 通过 bash -lc，设环境变量 KNOWLIGHT_PANEL=1，透传模式参数
    sh_unix = "/e/code/knowlight/sync_to_nas.sh"
    sh_unix = sh_unix.replace("\\", "/")
    # 把 Windows 路径转 MSYS 风格
    win = str(SCRIPT_DIR)
    unix = "/" + win[0].lower() + win[2:].replace("\\", "/")
    args_str = " ".join(mode_args)
    return [
        MSYS_BASH, "-lc",
        f"cd '{unix}' && KNOWLIGHT_PANEL=1 ./sync_to_nas.sh {args_str}",
    ]


def main() -> int:
    # 解析参数
    mode_args = []
    for a in sys.argv[1:]:
        if a in ("--dry-run", "--no-delete"):
            mode_args.append(a)
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0

    if not SH_PATH.exists():
        print(f"[ERROR] 找不到 {SH_PATH}", file=sys.stderr)
        return 1
    if not Path(MSYS_BASH).exists():
        print(f"[ERROR] 找不到 MSYS2：{MSYS_BASH}", file=sys.stderr)
        print("  请安装 MSYS2 到 C:\\msys64 并 pacman -S rsync openssh", file=sys.stderr)
        return 1

    # 预扫描
    size_index, total = prescan(SCRIPT_DIR)
    if total == 0:
        print("[ERROR] 扫描到 0 字节，目录可能为空", file=sys.stderr)
        return 1

    state = SyncState(total_bytes=total)

    # 启动 rsync
    cmd = build_rsync_cmd(mode_args)
    print("启动 rsync...", flush=True)
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,   # sync_to_nas.sh 的横幅/错误直接打到当前 stderr，不混入解析流
            bufsize=1,
        )
    except FileNotFoundError as e:
        print(f"[ERROR] 启动失败：{e}", file=sys.stderr)
        return 1

    # 启动读线程
    rt = threading.Thread(target=reader_thread, args=(proc, state, size_index), daemon=True)
    rt.start()

    # 主线程渲染面板（每 0.3 秒刷新）
    panel_lines = 0
    try:
        while proc.poll() is None:
            panel = render_panel(state)
            # 光标上移 panel_lines 行再重绘
            if panel_lines > 0:
                sys.stdout.write(f"\033[{panel_lines}A")
            sys.stdout.write("\r")
            sys.stdout.write("\033[K\n".join(panel.split("\n")) + "\033[K\n")
            sys.stdout.flush()
            panel_lines = panel.count("\n") + 1
            time.sleep(0.3)
    except KeyboardInterrupt:
        print("\n\n[中断] 正在终止 rsync（已传部分可断点续传）...", flush=True)
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return 130

    # 等读线程收尾
    rt.join(timeout=2)

    # 清掉面板
    if panel_lines > 0:
        sys.stdout.write(f"\033[{panel_lines}A\033[J")
        sys.stdout.flush()

    rc = proc.returncode
    elapsed = time.time() - state.start_time

    if rc != 0:
        print(f"\n✗ rsync 退出码 {rc}（耗时 {fmt_eta(elapsed)}）")
        print("最近输出：")
        with state.lock:
            for ln in state.last_lines:
                print(f"  {ln}")
        print("\n可能是网络抖动，重新运行可断点续传。")
        return rc

    # 完成汇总
    cum = state.completed_bytes
    avg_speed = cum / elapsed if elapsed > 0 else 0
    print(f"\n✓ 同步完成")
    print(f"  耗时     : {fmt_eta(elapsed)}")
    print(f"  传输     : {fmt_bytes(cum)}（{state.files_done} 个文件）")
    print(f"  总大小   : {fmt_bytes(total)}")
    print(f"  平均速度 : {fmt_bytes(avg_speed)}/s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
