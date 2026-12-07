#!/usr/bin/env bash
# 全新服务器「一键首次部署」：初始化 + 首次发布 + 建管理员 + 启动服务
#
#   sudo bash install.sh --repo https://github.com/org/repo.git \
#        --domain collab.example.com \
#        --ssh-pubkey "ssh-ed25519 AAAA..." \
#        --admin-user admin
#
# 它串起：
#   1. bootstrap.sh：依赖、Node、MySQL（可选）、用户、目录、代码、venv、Nginx、systemd
#   2. deploy.sh：迁移、collectstatic、构建前端、重启 collab-web
#   3. 启动 collab-web + collab-web-worker
#   4. 创建管理员与默认团队
#   5. 健康检查并打印访问信息

set -u
set -o pipefail

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
BOOTSTRAP="$SCRIPT_DIR/bootstrap.sh"
DEPLOY="$SCRIPT_DIR/deploy.sh"

REPO_URL=""
BRANCH="main"
DEPLOY_USER="collab"
SSH_PUBKEY=""
ROOT="/www/wwwroot"
SERVICE_NAME="collab-web"
DOMAIN=""
PUBLIC_IP=""
DB_NAME="collab"
DB_USER="collab"
DB_PASSWORD=""
DB_HOST="127.0.0.1"
DB_PORT="3306"
WITH_MYSQL="auto"
MIRROR="auto"
APT_MIRROR=""
ADMIN_USER="admin"
ADMIN_PASSWORD=""
ADMIN_EMAIL=""
TEAM_NAME="默认团队"
TEAM_SLUG="TEAM"
RESET_PASSWORD=0
DEMO=0
DRY_RUN=0
FORCE=0
SKIP_ADMIN=0
ASSUME_YES=0
SELF_PIPELINES=0
FAILED=0

say() { printf '%s\n' "$*"; }
step() { printf '\n=== %s\n' "$*"; }
warn() { printf '[warn] %s\n' "$*"; }
fail() { printf '[error] %s\n' "$*"; FAILED=1; }
ok() { printf '[ok] %s\n' "$*"; }
q() { printf '%q' "$1"; }

usage() {
  cat <<'EOF'
用法:
  sudo bash install.sh --repo <git 地址> [选项]

必填:
  --repo <url>            平台代码仓库（私有仓库需先配 Deploy Key）

连接:
  --domain <域名/IP>      Nginx server_name 与 ALLOWED_HOSTS；不填自动探测公网 IP
  --ssh-pubkey "<公钥>"   平台连接用的公钥（强烈建议）
  --user <名>             部署用户，默认 collab

数据库:
  --db-name/--db-user/--db-password   默认 collab；不填会自动生成口令
  --db-host/--db-port     默认 127.0.0.1:3306
  --no-mysql              不安装本机 MySQL（用云数据库时）
  --with-mysql            强制安装本机 MySQL

首次账号:
  --admin-user <名>       默认 admin
  --admin-password <口令> 不填自动生成并打印
  --admin-email <邮箱>
  --team-name/--team-slug 默认「默认团队」/ TEAM
  --reset-password        用户已存在时重置密码

其他:
  --mirror <auto|cn|global>  依赖源，默认 auto
  --apt-mirror <aliyun|tuna> 仅 Debian/Ubuntu
  --demo                  额外导入演示数据（仅实验环境）
  --skip-admin            不创建管理员/团队
  --yes                   全自动：推断仓库/公网 IP，建管理员与自部署流水线
  --self-pipelines        额外创建「平台自部署」后端/前端流水线
  --force                 覆盖已有 Nginx/systemd/配置（先备份）
  --dry-run               只打印计划
EOF
}

as_user() {
  local cmd="$1"
  if [ "$DEPLOY_USER" = "root" ] || [ "$(id -un)" = "$DEPLOY_USER" ]; then
    bash -lc "$cmd"
  elif command -v runuser >/dev/null 2>&1; then
    runuser -u "$DEPLOY_USER" -- bash -lc "$cmd"
  else
    su -s /bin/bash "$DEPLOY_USER" -c "$cmd"
  fi
}

detect_public_ip() {
  [ -n "$PUBLIC_IP" ] && return 0
  PUBLIC_IP="$(fetch_url http://metadata.tencentyun.com/latest/meta-data/public-ipv4)"
  [ -z "$PUBLIC_IP" ] && PUBLIC_IP="$(fetch_url https://ifconfig.me)"
}

fetch_url() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 5 "$1" 2>/dev/null || true
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- --timeout=5 "$1" 2>/dev/null || true
  elif command -v python3 >/dev/null 2>&1; then
    python3 - "$1" <<'PY' 2>/dev/null || true
import sys, urllib.request
try:
    print(urllib.request.urlopen(sys.argv[1], timeout=5).read().decode().strip())
except Exception:
    pass
PY
  fi
}

generate_secret() {
  local length="${1:-20}"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -base64 32 | tr -d '/+=\n' | cut -c1-"$length"
  else
    head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' | cut -c1-"$length"
  fi
}

# --------------------------------------------------------------------------- #
while [ $# -gt 0 ]; do
  case "$1" in
    --repo) REPO_URL="${2:-}"; shift 2 ;;
    --branch) BRANCH="${2:-main}"; shift 2 ;;
    --user) DEPLOY_USER="${2:-collab}"; shift 2 ;;
    --ssh-pubkey) SSH_PUBKEY="${2:-}"; shift 2 ;;
    --root) ROOT="${2:-/www/wwwroot}"; shift 2 ;;
    --service) SERVICE_NAME="${2:-collab-web}"; shift 2 ;;
    --domain) DOMAIN="${2:-}"; shift 2 ;;
    --public-ip) PUBLIC_IP="${2:-}"; shift 2 ;;
    --db-name) DB_NAME="${2:-collab}"; shift 2 ;;
    --db-user) DB_USER="${2:-collab}"; shift 2 ;;
    --db-password) DB_PASSWORD="${2:-}"; shift 2 ;;
    --db-host) DB_HOST="${2:-127.0.0.1}"; shift 2 ;;
    --db-port) DB_PORT="${2:-3306}"; shift 2 ;;
    --no-mysql) WITH_MYSQL=0; shift ;;
    --with-mysql) WITH_MYSQL=1; shift ;;
    --mirror) MIRROR="${2:-auto}"; shift 2 ;;
    --apt-mirror) APT_MIRROR="${2:-}"; shift 2 ;;
    --admin-user) ADMIN_USER="${2:-admin}"; shift 2 ;;
    --admin-password) ADMIN_PASSWORD="${2:-}"; shift 2 ;;
    --admin-email) ADMIN_EMAIL="${2:-}"; shift 2 ;;
    --team-name) TEAM_NAME="${2:-默认团队}"; shift 2 ;;
    --team-slug) TEAM_SLUG="${2:-TEAM}"; shift 2 ;;
    --reset-password) RESET_PASSWORD=1; shift ;;
    --demo) DEMO=1; shift ;;
    --skip-admin) SKIP_ADMIN=1; shift ;;
    --yes) ASSUME_YES=1; SELF_PIPELINES=1; shift ;;
    --self-pipelines) SELF_PIPELINES=1; shift ;;
    --force) FORCE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help|help) usage; exit 0 ;;
    *) say "未知参数：$1"; usage; exit 2 ;;
  esac
done

[ -n "$REPO_URL" ] || {
  # 在仓库里执行时自动取 origin，agent 不需要额外问
  REPO_ROOT="$( cd "$SCRIPT_DIR/../../../.." 2>/dev/null && pwd || true )"
  if [ -n "$REPO_ROOT" ] && git -C "$REPO_ROOT" rev-parse --git-dir >/dev/null 2>&1; then
    REPO_URL="$(git -C "$REPO_ROOT" remote get-url origin 2>/dev/null || true)"
  fi
}
if [ -z "$REPO_URL" ]; then
  say "无法从当前目录推断仓库地址，请加 --repo <git 地址>"
  exit 2
fi
[ "$(id -u)" = "0" ] || [ "$DRY_RUN" = "1" ] || { say "请用 sudo 执行"; exit 2; }
[ -f "$BOOTSTRAP" ] || { say "找不到 $BOOTSTRAP"; exit 2; }
[ -f "$DEPLOY" ] || { say "找不到 $DEPLOY"; exit 2; }

ENV_FILE="/etc/collab/collab.env"
CONF_FILE="/etc/collab-deploy.conf"

detect_public_ip
if [ -z "$DOMAIN" ]; then
  DOMAIN="${PUBLIC_IP:-}"
fi
[ -n "$DOMAIN" ] || { say "请提供 --domain 或 --public-ip（用于 ALLOWED_HOSTS 与 Nginx）"; exit 2; }

# 重复执行时沿用已有数据库口令，避免 env 与实际库不一致
if [ -f "$ENV_FILE" ]; then
  if [ -z "$DB_PASSWORD" ]; then
    DB_PASSWORD="$(sed -n 's/^DB_PASSWORD=//p' "$ENV_FILE" | head -1)"
  fi
  [ -n "$DB_NAME" ] || DB_NAME="$(sed -n 's/^DB_NAME=//p' "$ENV_FILE" | head -1)"
  [ -n "$DB_USER" ] || DB_USER="$(sed -n 's/^DB_USER=//p' "$ENV_FILE" | head -1)"
fi
[ -n "$DB_PASSWORD" ] || DB_PASSWORD="$(generate_secret 20)"
[ -n "$ADMIN_PASSWORD" ] || ADMIN_PASSWORD="$(generate_secret 16)"

if [ "$WITH_MYSQL" = "auto" ]; then
  case "$DB_HOST" in
    127.0.0.1|localhost) WITH_MYSQL=1 ;;
    *) WITH_MYSQL=0 ;;
  esac
fi

APP_DIR="$ROOT/collab"
BACKEND_DIR="$APP_DIR/backend"
DEPLOY_SCRIPT="$ROOT/deploy/skill/collab-deploy/scripts/deploy.sh"
URL="http://$DOMAIN/"

say "协作平台 · 一键首次部署"
say "仓库     : $REPO_URL ($BRANCH)"
say "部署用户 : $DEPLOY_USER"
say "访问地址 : $URL"
say "数据库   : $DB_USER@$DB_HOST:$DB_PORT/$DB_NAME（本机安装 MySQL：$WITH_MYSQL）"
say "管理员   : $ADMIN_USER"
[ -z "$SSH_PUBKEY" ] && warn "未提供 --ssh-pubkey；平台后续 SSH 连接需要手动把公钥加入 authorized_keys"
[ "$DRY_RUN" = "1" ] && say "模式     : dry-run"

# --------------------------------------------------------------------------- #
step "阶段 1/5 初始化服务器"
BOOTSTRAP_ARGS=(
  --user "$DEPLOY_USER"
  --repo "$REPO_URL"
  --branch "$BRANCH"
  --root "$ROOT"
  --service "$SERVICE_NAME"
  --domain "$DOMAIN"
  --db-name "$DB_NAME"
  --db-user "$DB_USER"
  --db-password "$DB_PASSWORD"
  --db-host "$DB_HOST"
  --db-port "$DB_PORT"
  --mirror "$MIRROR"
)
[ -n "$SSH_PUBKEY" ] && BOOTSTRAP_ARGS+=(--ssh-pubkey "$SSH_PUBKEY")
[ -n "$APT_MIRROR" ] && BOOTSTRAP_ARGS+=(--apt-mirror "$APT_MIRROR")
[ "$WITH_MYSQL" = "1" ] && BOOTSTRAP_ARGS+=(--with-mysql)
[ "$FORCE" = "1" ] && BOOTSTRAP_ARGS+=(--force)
[ "$DRY_RUN" = "1" ] && BOOTSTRAP_ARGS+=(--dry-run)

if [ "$DRY_RUN" = "1" ]; then
  bash "$BOOTSTRAP" "${BOOTSTRAP_ARGS[@]}" || true
else
  bash "$BOOTSTRAP" "${BOOTSTRAP_ARGS[@]}" || { fail "服务器初始化失败"; exit 1; }
fi

if [ "$DRY_RUN" = "1" ]; then
  say ""
  say "[dry-run] 后续将执行："
  say "  bash $DEPLOY_SCRIPT all --branch $BRANCH --skip-health"
  say "  systemctl start $SERVICE_NAME $SERVICE_NAME-worker"
  say "  python manage.py bootstrap_platform --username $ADMIN_USER ..."
  exit 0
fi

# 让公网 IP 也能访问（DOMAIN 是域名时）
if [ -n "$PUBLIC_IP" ] && [ "$PUBLIC_IP" != "$DOMAIN" ] && [ -f "$ENV_FILE" ]; then
  if ! grep -q "^ALLOWED_HOSTS=.*$PUBLIC_IP" "$ENV_FILE"; then
    sed -i "s#^ALLOWED_HOSTS=.*#&,$PUBLIC_IP#" "$ENV_FILE"
  fi
fi

# --------------------------------------------------------------------------- #
step "阶段 2/5 首次发布（迁移 / 静态文件 / 前端构建）"
if [ ! -x "$DEPLOY_SCRIPT" ] && [ ! -f "$DEPLOY_SCRIPT" ]; then
  fail "找不到部署脚本：$DEPLOY_SCRIPT（初始化是否成功？）"
  exit 1
fi
as_user "bash $(q "$DEPLOY_SCRIPT") all --branch $(q "$BRANCH") --skip-health" \
  || { fail "首次发布失败，请查看上面的日志"; exit 1; }
ok "首次发布完成"

# --------------------------------------------------------------------------- #
step "阶段 3/5 启动服务"
if command -v systemctl >/dev/null 2>&1; then
  systemctl start "$SERVICE_NAME" 2>/dev/null || true
  systemctl start "${SERVICE_NAME}-worker" 2>/dev/null || warn "worker 启动失败，检查 systemd 单元"
  sleep 2
  for unit in "$SERVICE_NAME" "${SERVICE_NAME}-worker"; do
    state="$(systemctl is-active "$unit" 2>/dev/null || true)"
    if [ "$state" = "active" ]; then
      ok "$unit: active"
    else
      warn "$unit: $state（journalctl -u $unit -n 100）"
    fi
  done
else
  warn "没有 systemd；请手工启动 gunicorn 与 run_deploy_worker"
fi

# --------------------------------------------------------------------------- #
step "阶段 4/5 创建管理员与默认团队"
ADMIN_OUTPUT=""
if [ "$SKIP_ADMIN" = "1" ]; then
  say "[skip] 已指定 --skip-admin"
else
  ADMIN_OUTPUT="$(as_user "cd $(q "$BACKEND_DIR") && .venv/bin/python manage.py bootstrap_platform --username $(q "$ADMIN_USER") --password $(q "$ADMIN_PASSWORD") --email $(q "$ADMIN_EMAIL") --team-name $(q "$TEAM_NAME") --team-slug $(q "$TEAM_SLUG") $([ "$RESET_PASSWORD" = "1" ] && echo --reset-password)" 2>&1)" || true
  printf '%s\n' "$ADMIN_OUTPUT"
  if printf '%s' "$ADMIN_OUTPUT" | grep -q "ADMIN_USER="; then
    ok "管理员与团队已就绪"
  else
    warn "管理员创建可能失败；可手工执行："
    say "  cd $BACKEND_DIR && .venv/bin/python manage.py bootstrap_platform --username $ADMIN_USER --team-slug $TEAM_SLUG"
  fi
fi

if [ "$DEMO" = "1" ]; then
  warn "导入演示数据（仅实验环境）"
  as_user "cd $(q "$BACKEND_DIR") && .venv/bin/python seed_demo.py" || warn "演示数据导入失败"
fi

if [ "$SELF_PIPELINES" = "1" ] && [ "$SKIP_ADMIN" != "1" ]; then
  step "创建平台自部署流水线"
  as_user "cd $(q "$BACKEND_DIR") && .venv/bin/python manage.py setup_self_pipelines \
    --team-slug $(q "$TEAM_SLUG") \
    --backend-dir $(q "$BACKEND_DIR") \
    --frontend-dir $(q "$APP_DIR/frontend") \
    --script $(q "$DEPLOY_SCRIPT") \
    --branch $(q "$BRANCH") \
    --repo-url $(q "$REPO_URL")" || warn "自部署流水线创建失败，可稍后在页面手工创建"
fi

# --------------------------------------------------------------------------- #
step "阶段 5/5 健康检查"
HEALTH_OK=1
for i in $(seq 1 10); do
  backend_code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8000/api/v1/teams/ || echo 000)"
  front_code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 -H "Host: $DOMAIN" http://127.0.0.1/ || echo 000)"
  if [ "$backend_code" -ge 200 ] 2>/dev/null && [ "$backend_code" -lt 500 ] \
     && [ "$front_code" -ge 200 ] 2>/dev/null && [ "$front_code" -lt 500 ]; then
    ok "后端 $backend_code · 前端 $front_code"
    HEALTH_OK=0
    break
  fi
  say "[wait] 后端 $backend_code / 前端 $front_code，3s 后重试"
  sleep 3
done
[ "$HEALTH_OK" = "0" ] || warn "健康检查未通过，查看 journalctl -u $SERVICE_NAME -n 100"

# --------------------------------------------------------------------------- #
ADMIN_SHOWN="$(printf '%s\n' "$ADMIN_OUTPUT" | sed -n 's/^ADMIN_PASSWORD=//p' | head -1)"
step "部署完成"
say "访问地址   : $URL"
say "管理员账号 : $ADMIN_USER"
if [ -n "$ADMIN_SHOWN" ]; then
  say "初始密码   : $ADMIN_SHOWN"
  say "（只显示一次，请立即登录并修改）"
else
  say "密码       : 沿用已有密码（未重置）"
fi
say "数据库口令 : 已写入 $ENV_FILE（600 权限，不在此重复输出）"
say "配置文件   : $ENV_FILE / $CONF_FILE"
say "服务       : $SERVICE_NAME / ${SERVICE_NAME}-worker"
if [ "$SELF_PIPELINES" = "1" ]; then
  say "自部署流水线: 已创建「平台后端 · 自部署」「平台前端 · 自部署」"
fi
say ""
say "下一步："
say "  1) 浏览器登录，改管理员密码"
say "  2) 「服务器配置」里可把本机加为服务器，或直接建本机流水线"
say "  3) 自部署流水线：执行服务器留空，工作目录 $BACKEND_DIR"
say "  4) 建议尽快配 HTTPS（certbot 或云厂商证书）"
say ""
say "常用排错："
say "  systemctl status $SERVICE_NAME ${SERVICE_NAME}-worker"
say "  journalctl -u $SERVICE_NAME -n 100"
say "  journalctl -u ${SERVICE_NAME}-worker -n 100"
say "  bash $DEPLOY_SCRIPT status"

if [ "$FAILED" = "1" ] || [ "$HEALTH_OK" != "0" ]; then
  exit 1
fi
exit 0
