#!/usr/bin/env bash
# 一键部署 EasyStock 到远程服务器（通过 DEPLOY_HOST 指定 ~/.ssh/config 主机别名）。
#
# 形态：本地构建 frontend/dist → tar 管道上传 → 服务器 git pull --ff-only
# 拉后端代码 → dist 原子切换 → 复用 deploy/restart.sh 重启（含端口/健康/content-type
# 自检，防假绿）。服务器全程零构建，构建永远在本机做，ssh 只做秒级的 pull/mv/restart。
#
# 用法：
#   DEPLOY_HOST=myserver DEPLOY_DIR=easystock bash deploy/deploy.sh
#   SKIP_LOCAL_BUILD=1 bash deploy/deploy.sh  # 刚构建过，跳过本地 build（带陈旧检测）
#   DRY_RUN=1 bash deploy/deploy.sh           # 预演：跑全部本地检查，只打印远端动作
#
# 回滚（restart 自检失败时人工执行）：
#   ssh <your-server> 'cd ~/easystock/frontend && rm -rf dist && mv dist.prev dist'
#   ssh <your-server> 'cd ~/easystock && git reset --hard <上一个 commit> && bash deploy/restart.sh'
set -euo pipefail
cd "$(dirname "$0")/.."

HOST="${DEPLOY_HOST:-your-server}"  # ~/.ssh/config 里的主机别名
DIR="${DEPLOY_DIR:-easystock}"       # 服务器上应用目录（家目录下）
DRY_RUN="${DRY_RUN:-0}"

step() { printf "\n\033[1;35m==> %s\033[0m\n" "$*"; }
remote() {
  if [[ "$DRY_RUN" == "1" ]]; then
    printf '\033[2m[DRY_RUN] ssh %s <<EOF\n%s\nEOF\033[0m\n' "$HOST" "$1"
  else
    ssh "$HOST" "$1"
  fi
}

step "1/5 预检：服务器连通 + 代码已提交推送"
ssh -o BatchMode=yes -o ConnectTimeout=8 "$HOST" 'echo ok' >/dev/null \
  || { echo "连不上 ${HOST}，先解决 SSH 再部署" >&2; exit 1; }

# 服务器靠 git pull 拿后端代码：tracked 文件必须干净（untracked 的日报 HTML 不挡路），
# 且本地 HEAD 必须已推到 origin/main，否则服务器 pull 到的是旧代码、dist 却是新的。
if ! git diff --quiet HEAD --; then
  echo "有未提交的代码改动（git tracked 文件）。先 commit，服务器才能 pull 到同一份代码。" >&2
  git status --short --untracked-files=no | head >&2
  exit 1
fi
LOCAL_HEAD=$(git rev-parse HEAD)
REMOTE_HEAD=$(git ls-remote origin -h refs/heads/main | cut -f1)
if [[ -z "$REMOTE_HEAD" ]]; then
  echo "origin/main 不存在：先 git push -u origin main" >&2
  exit 1
fi
if [[ "$LOCAL_HEAD" != "$REMOTE_HEAD" ]]; then
  echo "本地 HEAD 未推送到 origin/main（本地 ${LOCAL_HEAD} / 远端 ${REMOTE_HEAD}）。先 git push。" >&2
  exit 1
fi
echo "代码就绪：$LOCAL_HEAD 已在 origin/main"

if [[ "${SKIP_LOCAL_BUILD:-0}" != "1" ]]; then
  step "2/5 本地构建 frontend/dist（把编译错误挡在本机）"
  ( cd frontend && npm run build )
else
  step "2/5 跳过本地构建（SKIP_LOCAL_BUILD=1）"
  # 防陈旧产物上线：源码比产物新就拒绝继续
  if [[ -n "$(find frontend/src frontend/index.html frontend/vite.config.ts frontend/package.json \
                -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]]; then
    echo "frontend 源码比 dist/index.html 新：产物是旧的，去掉 SKIP_LOCAL_BUILD 重新构建" >&2
    exit 1
  fi
fi
[[ -f frontend/dist/index.html ]] || {
  echo "frontend/dist/index.html 不存在：本地构建没跑过？" >&2
  exit 1
}

step "3/5 上传构建产物 → $HOST:~/$DIR/frontend/dist.new"
# COPYFILE_DISABLE：macOS tar 默认打 ._* AppleDouble 垃圾文件，从源头掐掉；
# --no-xattrs：com.apple.provenance 扩展头 GNU tar 不认识，会刷一屏警告。
if [[ "$DRY_RUN" == "1" ]]; then
  echo "[DRY_RUN] tar -czf frontend/dist | ssh $HOST 'tar -xzf - -C ~/$DIR/frontend/dist.new'"
else
  remote "cd ~/$DIR/frontend && rm -rf dist.new && mkdir dist.new"
  COPYFILE_DISABLE=1 tar --no-xattrs -czf - --exclude .DS_Store --exclude '._*' \
    -C frontend/dist . \
    | ssh "$HOST" "set -e; cd ~/$DIR/frontend/dist.new && tar -xzf - && test -f index.html && echo '产物已就位'"
fi

step "4/5 服务器：git pull → dist 原子切换 → 重启"
# restart.sh 是唯一重启实现：按端口找真实进程、核对新 PID 绑定 8082、
# 并检查 /api/limitup/ladder 的 content-type，防止 SPA 兜底造成部署假绿。
# dist.prev 保留一份供回滚，历史 dist.bak* 陈旧备份顺手清掉。
remote "
set -e
cd ~/$DIR
git pull --ff-only origin main
test \"\$(git rev-parse HEAD)\" = '$LOCAL_HEAD' || {
  echo '服务器 HEAD 与本地不一致，中止' >&2; exit 1; }
cd frontend
rm -rf dist.prev dist.bak dist.bak.* && mv dist dist.prev && mv dist.new dist
cd ~/$DIR
# 部署互斥锁：watchdog.sh 检测到该锁被持有就让路，避免和每分钟看门狗的双 restart 竞争
flock logs/.deploy.lock bash deploy/restart.sh
"

step "5/5 部署完成"
if [[ "$DRY_RUN" == "1" ]]; then
  echo "[DRY_RUN] 以上为将执行的动作，未做任何变更。"
else
  echo "上线版本：$LOCAL_HEAD"
  echo "上一版前端保留在 $HOST:~/$DIR/frontend/dist.prev（下次部署自动覆盖）。"
  echo "若需回滚见本脚本头部注释。"
fi
