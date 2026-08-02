#!/usr/bin/env bash
#
# sync_to_nas.sh — 把 knowlight 项目增量同步到 NAS
#
# 特性：
#   - 基于 rsync 的增量同步：按 size+mtime 自动判断哪些文件被修改，
#     只传输有变化的文件；大文件传输中断后可断点续传。
#   - 排除 .git/（git 相关内容不推送）。
#   - 默认 --delete，使 NAS 端成为本地项目的镜像（本地删掉的文件在 NAS 也删）。
#
# 运行环境：必须在 MSYS2 终端（C:\msys64）中运行，依赖其自带的 rsync + ssh。
#   - Git Bash (Git for Windows) 没有 rsync，不能直接跑本脚本；
#     请用项目根目录的 sync_to_nas.cmd 包装器，它会自动调用 MSYS2。
#
# 用法（在 MSYS2 终端中，于项目根目录运行）：
#   ./sync_to_nas.sh               # 正常增量同步（首次为全量）
#   ./sync_to_nas.sh -n            # 预演（dry-run，只看不传）
#   ./sync_to_nas.sh --no-delete   # 不同步删除（保留 NAS 端多余文件）
#   ./sync_to_nas.sh -v            # 显示每个文件的传输进度
#   ./sync_to_nas.sh -h            # 查看帮助
#
# 注意：本脚本已加入 .gitignore，不会被提交到 GitHub。

set -euo pipefail

# ============== 配置区（按需修改） ==============
REMOTE_USER="jxchen"
REMOTE_HOST="100.79.47.97"
SSH_PORT="22"
REMOTE_PATH="/vol2/1000/Docker/knowlight"
# SSH 私钥：MSYS2 的 HOME 与系统 OpenSSH 不同，这里显式指向系统密钥。
# 如你的密钥在别处，改成对应路径（MSYS2 风格，如 /c/Users/xxx/.ssh/id_xxx）。
SSH_KEY="${SSH_KEY:-/c/Users/76600/.ssh/id_ed25519}"
# ===============================================

# ---------------- 环境自检：必须在 MSYS2 里跑 ----------------
if ! command -v rsync >/dev/null 2>&1; then
  echo "✗ 未找到 rsync。请在 MSYS2 终端中运行本脚本（而非 cmd / Git Bash）。" >&2
  echo "  MSYS2 安装：https://www.msys2.org/  →  pacman -S rsync openssh" >&2
  exit 1
fi
if [ ! -f "$SSH_KEY" ]; then
  echo "✗ SSH 私钥不存在：$SSH_KEY" >&2
  echo "  请用 SSH_KEY 环境变量指定，或修改脚本顶部的 SSH_KEY 配置。" >&2
  exit 1
fi

# ---------------- 参数解析 ----------------
DRY_RUN=0
NO_DELETE=0
VERBOSE=0
for arg in "$@"; do
  case "$arg" in
    -n|--dry-run)  DRY_RUN=1 ;;
    --no-delete)   NO_DELETE=1 ;;
    -v|--verbose)  VERBOSE=1 ;;
    -h|--help)
      sed -n '3,/^$/s/^# \{0,1\}//p' "$0"
      exit 0 ;;
    *) echo "未知参数: $arg（用 -h 查看帮助）" >&2; exit 1 ;;
  esac
done

# 切到脚本所在目录（即项目根），保证 ./ 路径解析正确
cd "$(dirname "$0")"
PROJECT_ROOT="$(pwd)"

# 横幅信息：面板模式打到 stderr（避免污染 rsync stdout 解析），否则打到 stdout
LOG_STREAM=1
[ "${KNOWLIGHT_PANEL:-0}" = "1" ] && LOG_STREAM=2

{
echo "▶ 本地项目 : $PROJECT_ROOT"
echo "▶ 远程目标 : ${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_PATH}"
if [ "$DRY_RUN" = 1 ]; then
  echo "▶ 模式     : 预演 (dry-run)，不会真正传输"
else
  if [ "$NO_DELETE" = 0 ]; then
    echo "▶ 模式     : 实际同步（含删除镜像）"
  else
    echo "▶ 模式     : 实际同步（保留 NAS 端多余文件）"
  fi
fi
echo "------------------------------------------------------------"
} >&$LOG_STREAM

# ---------------- 组装 rsync 参数 ----------------
# SSH 命令（公共）
SSH_CMD="ssh -i ${SSH_KEY} -p ${SSH_PORT} -o BatchMode=yes -o IdentitiesOnly=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3"

# 公共参数（递归、压缩、断点续传、排除 git）
COMMON_ARGS=(
  --archive --compress --human-readable
  --partial --partial-dir=.rsync-partial
  --exclude='.git/' --exclude='.rsync-partial/'
  -e "$SSH_CMD"
)
[ "$DRY_RUN" = 1 ] && COMMON_ARGS+=(--dry-run)
[ "$NO_DELETE" = 0 ] && COMMON_ARGS+=(--delete --delete-excluded)

if [ "${KNOWLIGHT_PANEL:-0}" = "1" ]; then
  # ── 被 Python 进度面板调用：单文件精确进度模式 ──
  # --progress       : 输出每个文件的进度（面板解析用）
  # --no-inc-recursive : 强制先建完整文件列表，总大小准确
  # --out-format=%f  : 文件名单独成行，便于面板解析"当前文件"
  RSYNC_ARGS=("${COMMON_ARGS[@]}" --progress --no-inc-recursive --stats --out-format=%f)
else
  # ── 直接命令行调用：人类可读的总进度条 ──
  RSYNC_ARGS=("${COMMON_ARGS[@]}" --verbose --info=progress2,stats2)
  [ "$VERBOSE" = 1 ] && RSYNC_ARGS+=(--progress)
fi

# ---------------- SSH 预检（快速失败，避免 rsync 卡住） ----------------
if ! ssh -i "$SSH_KEY" -p "${SSH_PORT}" -o ConnectTimeout=8 -o BatchMode=yes -o IdentitiesOnly=yes \
     "${REMOTE_USER}@${REMOTE_HOST}" 'true' 2>/dev/null; then
  echo "✗ SSH 连接失败：${REMOTE_USER}@${REMOTE_HOST}:${SSH_PORT}" >&2
  echo "  请检查网络、密钥路径（$SSH_KEY），以及 NAS 的 authorized_keys。" >&2
  exit 2
fi

# ---------------- 执行同步 ----------------
# 源用 ./  ：同步「目录内容」到目标，使本地 ./Dockerfile → 远程 knowlight/Dockerfile
START_TS=$(date +%s)

set +e
rsync "${RSYNC_ARGS[@]}" "./" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_PATH}/"
RSYNC_RC=$?
set -e

ELAPSED=$(( $(date +%s) - START_TS ))
echo "------------------------------------------------------------"

if [ "$RSYNC_RC" -ne 0 ]; then
  echo "✗ rsync 退出码 $RSYNC_RC（耗时 ${ELAPSED}s）。可能是网络抖动，重新运行即可断点续传。" >&2
  exit "$RSYNC_RC"
fi

if [ "$DRY_RUN" = 1 ]; then
  echo "✓ 预演完成（${ELAPSED}s）。去掉 -n 参数即可真正同步。"
else
  echo "✓ 同步完成（${ELAPSED}s）。"
fi
