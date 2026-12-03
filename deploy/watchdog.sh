#!/usr/bin/env bash
# EasyStock 后端看门狗：cron 每分钟调用（`* * * * * bash .../deploy/watchdog.sh`）。
# 替代原 `@reboot sleep 90 && restart.sh` 一次性自启。
#   - 开机自启：crond 启动后 1 分钟内第一次 tick 就拉起服务，失败自动重试。
#   - 崩溃自愈：平时进程挂掉同样在 1 分钟内被拉起。
# 职责边界：本脚本只做「health 判断 + 触发 restart.sh + 失败升级」；找 pid / 杀旧 /
# 启动 / 自检全部复用 restart.sh，重启实现仍然只有那一份（见 README 防回归约束）。
#
# 持久故障下的自我约束（否则每分钟重试会拖垮小内存服务器）：
#   连败 FAST_MAX 次后转慢速——每 SLOW_INTERVAL_MIN 分钟才试一次（导入 CPU/内存
#   尖峰与日志膨胀降到 1/30），并通过 Bark 推送告警；服务起不来时它自己发不了
#   推送，只能由看门狗代发。修复后 health 恢复，自动清计数并推送恢复通知。
set -u

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BASE_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
PORT=${EASYSTOCK_PORT:-${STOCKINFO_PORT:-8082}}
LOCK="$BASE_DIR/logs/.watchdog.lock"
DEPLOY_LOCK="$BASE_DIR/logs/.deploy.lock"   # deploy.sh 重启窗口持有；期间看门狗让路
STATE="$BASE_DIR/logs/.watchdog.fails"      # 连续失败计数，文件 mtime = 上次尝试时刻
LOG="$BASE_DIR/logs/easystock.log"
FAST_MAX=3
SLOW_INTERVAL_MIN=30
LOG_MAX_BYTES=$((80 * 1024 * 1024))

ts() { date "+%F %T"; }

# 测试钩子：STOCKINFO_SKIP_ENV=1 不读 backend/.env、不外呼 Bark
# path 段必须 percent-encode（同 backend/services/bark.py），否则中文/特殊字符会被 Bark 拒 400
bark() {
  [ "${STOCKINFO_SKIP_ENV:-0}" = "1" ] && return 0
  local key
  key=$(grep -E "^BARK_KEY=." "$BASE_DIR/backend/.env" 2>/dev/null | head -1 \
    | cut -d= -f2- | tr -d '"' | tr -d "'")
  [ -n "$key" ] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  local enc_title enc_body
  { read -r enc_title; read -r enc_body; } < <(python3 - "$1" "$2" <<'PY'
import sys, urllib.parse
for a in sys.argv[1:]:
    print(urllib.parse.quote(a, safe=""))
PY
)
  curl -fsS --max-time 10 \
    "https://api.day.app/$key/$enc_title/$enc_body?group=easystock" >/dev/null 2>&1 || true
}

# 互斥锁：watchdog 自身防重叠 + 部署窗口让路。flock 是 util-linux 工具，
# macOS 本地开发没有——跳过锁仅影响本地手跑，生产 Linux（已确认有 /usr/bin/flock）不受影响
if command -v flock >/dev/null 2>&1; then
  exec 9>"$LOCK"
  flock -n 9 || exit 0   # 上一轮触发的重启还没结束（冷启动可超 1 分钟），跳过本轮

  exec 8>"$DEPLOY_LOCK"
  flock -n 8 || exit 0   # deploy.sh 正在 git pull/切 dist/重启，不抢
fi

# 日志防膨胀：uvicorn 访问日志混着公网扫描器噪音，超限轮转留一份。
# 进程 fd 是 O_APPEND，原地 truncate 后继续写，无需重启。
if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG" 2>/dev/null || echo 0)" -gt "$LOG_MAX_BYTES" ]; then
  cp "$LOG" "$LOG.1" && truncate -s 0 "$LOG"
  echo "[$(ts)] easystock.log 超限，已轮转为 easystock.log.1"
fi

fails=0
[ -f "$STATE" ] && fails=$(cat "$STATE" 2>/dev/null || echo 0)
case "$fails" in ''|*[!0-9]*) fails=0 ;; esac

if curl -fsS --max-time 8 "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
  if [ "$fails" -gt 0 ]; then
    rm -f "$STATE"
    echo "[$(ts)] health 已恢复（此前连续失败 $fails 次）"
    bark "EasyStock已恢复" "看门狗：连续失败${fails}次后已自动拉起"
  fi
  exit 0
fi

# 慢速窗口：连败超限后，距上次尝试不足间隔就跳过（mtime 即上次尝试时刻）
if [ "$fails" -ge "$FAST_MAX" ]; then
  last=$(stat -c %Y "$STATE" 2>/dev/null || stat -f %m "$STATE" 2>/dev/null || echo 0)
  [ $(( $(date +%s) - last )) -lt $((SLOW_INTERVAL_MIN * 60)) ] && exit 0
fi

echo "[$(ts)] health 不通（连续第 $((fails + 1)) 次）触发重启"
bash "$SCRIPT_DIR/restart.sh" || true

if curl -fsS --max-time 15 "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
  echo "[$(ts)] 重启成功"
  rm -f "$STATE"
else
  echo $((fails + 1)) > "$STATE"
  echo "[$(ts)] 重启后仍不健康（连续失败 $((fails + 1))）"
  if [ "$((fails + 1))" -eq "$((FAST_MAX + 1))" ]; then
    echo "[$(ts)] 连败超限，转每 ${SLOW_INTERVAL_MIN} 分钟慢速重试并 Bark 告警"
    bark "EasyStock服务异常" "连续$((fails+1))次重启失败，已转${SLOW_INTERVAL_MIN}分钟慢速重试，需人工查看logs"
  fi
fi
