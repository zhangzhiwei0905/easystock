#!/usr/bin/env bash
# 重启 EasyStock 后端（uvicorn prod_app:app on :8082）。
#
# 为什么不靠 pid 文件判活：
#   pid 文件只有本脚本会写。如果上一次用另一条命令启动，pid 文件会过期，旧脚本会
#   跳过 kill → 新进程撞 [Errno 98] → 旧进程继续应答 health → 部署假绿。
#   所以这里按「谁在监听 8082」找真实进程，pid 文件只记录新进程供人查看。
#
# 为什么不能 ssh 内联执行 pkill -f：
#   远端 shell 自己的命令行里也含匹配串，会把自己的 ssh 会话一起杀掉。
#   本脚本完全不使用 pkill；按端口找 pid，并在 kill 前校验它确实是本应用。
set -uo pipefail

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BASE_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
PORT=${EASYSTOCK_PORT:-${STOCKINFO_PORT:-8082}}
PIDFILE="$BASE_DIR/easystock.pid"
LOG="$BASE_DIR/logs/easystock.log"
EXPECTED_CMD="uvicorn prod_app:app"

cd "$BASE_DIR" || exit 1
mkdir -p "$(dirname "$LOG")"

listeners() {
  # cron 环境的 PATH 实测只有 /usr/bin:/bin，ss 在 /usr/sbin 下找不到——退化到
  # pgrep -f 会在 uvicorn 尚未绑端口时按命令行误判「已监听」，健康检查提前开跑
  # 必然 refused（2026-11-09 六次重启自检全假失败的根因）。所以 ss 要带绝对路径兜底。
  local ss_bin=""
  if command -v ss >/dev/null 2>&1; then
    ss_bin=ss
  elif [ -x /usr/sbin/ss ]; then
    ss_bin=/usr/sbin/ss
  fi
  if [ -n "$ss_bin" ]; then
    "$ss_bin" -ltnpH "sport = :$PORT" 2>/dev/null |
      grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u
  else
    pgrep -f "$EXPECTED_CMD" | sort -u
  fi
}

assert_ours() {
  local pid cmd
  for pid in "$@"; do
    [ -n "$pid" ] || continue
    cmd=$(ps -p "$pid" -o command= 2>/dev/null || true)
    case "$cmd" in
      *"$EXPECTED_CMD"*) ;;
      *)
        echo "错误：:$PORT 被非 EasyStock 进程占用，拒绝误杀 pid=$pid: $cmd" >&2
        exit 1
        ;;
    esac
  done
}

OLD_PIDS=$(listeners)
echo "重启前占用 :$PORT 的进程: ${OLD_PIDS:-(无)}"

if [ -n "$OLD_PIDS" ]; then
  # listeners 按行返回数字；这里有意做 word splitting 传给 kill。
  # shellcheck disable=SC2086
  assert_ours $OLD_PIDS
  # shellcheck disable=SC2086
  kill $OLD_PIDS 2>/dev/null
  for _ in $(seq 1 15); do
    sleep 1
    [ -z "$(listeners)" ] && break
  done
  if [ -n "$(listeners)" ]; then
    echo "优雅停止超时，强制杀掉: $(listeners)"
    # shellcheck disable=SC2086
    kill -9 $(listeners) 2>/dev/null
    sleep 2
  fi
fi

if [ -n "$(listeners)" ]; then
  echo "错误：:$PORT 仍被占用（$(listeners)），中止重启" >&2
  exit 1
fi
echo ":$PORT 已释放"

# deploy.sh 的 flock 使用 FD 3；不能让常驻 uvicorn 继承并永久持有部署锁。
nohup backend/.venv/bin/uvicorn prod_app:app \
  --app-dir backend --host 0.0.0.0 --port "$PORT" \
  --proxy-headers --forwarded-allow-ips=127.0.0.1 3>&- >>"$LOG" 2>&1 &
NEW_PID=$!
echo "$NEW_PID" >"$PIDFILE"
echo "已启动新进程 pid=${NEW_PID}（pid 文件已更新）"

BOUND=""
for _ in $(seq 1 20); do
  sleep 1
  if [ "$(listeners)" = "$NEW_PID" ]; then BOUND=yes; break; fi
done
if [ -z "$BOUND" ]; then
  echo "错误：新进程未能在 20s 内监听 :${PORT}。日志尾部：" >&2
  tail -20 "$LOG" >&2
  exit 1
fi

# 先确认端口归属新 pid，再打健康检查；旧进程无法替新进程制造假绿。
if ! curl -fsS --max-time 15 "http://127.0.0.1:${PORT}/api/health"; then
  echo "" >&2
  echo "错误：/api/health 未通过。日志尾部：" >&2
  tail -20 "$LOG" >&2
  exit 1
fi
echo ""

# SPA 兜底会把不存在的 API 也返回 200 + text/html，必须检查 content-type。
CT=$(curl -s --max-time 45 -o /dev/null -w '%{content_type}' \
  "http://127.0.0.1:${PORT}/api/limitup/ladder")
case "$CT" in
  application/json*) echo "API 自检通过：/api/limitup/ladder → $CT" ;;
  *)
    echo "错误：/api/limitup/ladder 返回 ${CT}（期望 application/json）。" >&2
    echo "      走到了 SPA 兜底，通常说明新代码没有真正启动。" >&2
    exit 1
    ;;
esac

echo "重启完成：pid $NEW_PID 正在监听 :$PORT"
