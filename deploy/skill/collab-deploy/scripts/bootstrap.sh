#!/usr/bin/env bash
# 协作平台 · 全新服务器初始化（多云 / 多发行版）
#
# 目标：把一台空的 Linux 云主机，规范化为「平台可以直接 SSH 接入并发布」的状态：
#   依赖 → Node → 部署用户 → 目录 → 代码 → venv → MySQL → Nginx → systemd → 配置文件
#
# 用法（在服务器上以 root / sudo 执行）：
#   sudo bash bootstrap.sh --user collab --ssh-pubkey "ssh-ed25519 AAAA..." \
#        --repo https://github.com/org/repo.git --branch main \
#        --db-name collab --db-user collab --db-password '***'
#
# 只检查、不改机器：
#   bash bootstrap.sh --check
# 只打印将要做什么：
#   sudo bash bootstrap.sh --user collab --dry-run
#
# 幂等：重复执行只会补缺失项；已有配置默认不覆盖，需显式 --force。

set -u
set -o pipefail

DEPLOY_USER=""
SSH_PUBKEY=""
REPO_URL=""
BRANCH="main"
ROOT="/www/wwwroot"
SERVICE_NAME="collab-web"
DOMAIN=""
HTTPS=0
DB_NAME=""
DB_USER=""
DB_PASSWORD=""
DB_HOST="127.0.0.1"
DB_PORT="3306"
WITH_DEPS=1
WITH_MYSQL=0
FORCE=0
DRY_RUN=0
CHECK_ONLY=0
START_SERVICE=0
MIRROR_MODE="auto"      # auto | cn | global
APT_MIRROR=""           # "" | aliyun | tuna（仅 Debian/Ubuntu）
MIRROR_EFFECTIVE=""
PIP_INDEX_URL=""
NPM_REGISTRY=""
CONF_FILE="/etc/collab-deploy.conf"
ENV_DIR="/etc/collab"
ENV_FILE="$ENV_DIR/collab.env"
LOG_FILE="/var/log/collab-bootstrap.log"

APP_DIR="$ROOT/collab"
BACKEND_DIR="$APP_DIR/backend"
FRONTEND_DIR="$APP_DIR/frontend"
WEB_ROOT="$ROOT/collab-web"
DEPLOY_DIR="$ROOT/deploy"
BACKUP_ROOT="$ROOT/.deploy-backups"

OS_ID="unknown"
OS_NAME="unknown"
OS_LIKE=""
PM="none"
INIT_SYSTEM="none"
CLOUD="unknown"
SUDO_OK="no"
NODE_BIN=""
NPM_BIN=""
FAILED=0

# --------------------------------------------------------------------------- #
say() { printf '%s\n' "$*"; }
step() { printf '\n=== %s\n' "$*"; }
warn() { printf '[warn] %s\n' "$*"; }
fail() { printf '[error] %s\n' "$*"; FAILED=1; }
ok() { printf '[ok] %s\n' "$*"; }

usage() {
  cat <<'EOF'
用法:
  sudo bash bootstrap.sh --user <部署用户名> [选项]

必填:
  --user <名>            平台 SSH 登录用的用户（不存在会自动创建）

接入与代码:
  --ssh-pubkey "<公钥>"  把平台用的公钥写入该用户的 authorized_keys
  --repo <git 地址>      初始化时克隆仓库（私有仓库需先配置凭据）
  --branch <分支>        克隆分支，默认 main

目录与服务:
  --root <目录>          代码根目录，默认 /www/wwwroot
  --service <名>         systemd 服务名，默认 collab-web
  --domain <域名>        Nginx server_name；不填用 _
  --db-name/--db-user/--db-password  顺带创建数据库与账号
  --with-mysql           本机安装 MySQL 服务端（单机实验用）
  --mirror <auto|cn|global>  软件源：国内镜像 / 官方源 / 自动探测（默认 auto）
  --apt-mirror <aliyun|tuna> 仅 Debian/Ubuntu：备份后替换 apt 源
  --skip-deps            跳过 pip/npm 安装（只装系统依赖）
  --start                初始化后尝试启动服务（默认只 enable）
  --force                覆盖已有 Nginx/systemd/配置文件（先备份）
  --dry-run              只打印计划，不改机器
  --check                只检查现状，不需要 root
EOF
}

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
valid_name() {
  case "$1" in
    ""|*[!A-Za-z0-9_]*) return 1 ;;
  esac
  return 0
}

valid_service() {
  case "$1" in
    ""|*[!A-Za-z0-9_.@-]*) return 1 ;;
  esac
  return 0
}

detect_os() {
  if [ -f /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    OS_ID="${ID:-unknown}"
    OS_NAME="${PRETTY_NAME:-$OS_ID}"
    OS_LIKE="${ID_LIKE:-}"
  fi

  if command -v dnf >/dev/null 2>&1; then PM=dnf
  elif command -v yum >/dev/null 2>&1; then PM=yum
  elif command -v apt-get >/dev/null 2>&1; then PM=apt-get
  elif command -v apk >/dev/null 2>&1; then PM=apk
  elif command -v zypper >/dev/null 2>&1; then PM=zypper
  else PM=none; fi

  if command -v systemctl >/dev/null 2>&1; then INIT_SYSTEM=systemd
  elif command -v rc-service >/dev/null 2>&1; then INIT_SYSTEM=openrc
  elif command -v supervisorctl >/dev/null 2>&1; then INIT_SYSTEM=supervisor
  else INIT_SYSTEM=none; fi

  if [ "$(id -u)" = "0" ] || sudo -n true >/dev/null 2>&1; then SUDO_OK=yes; fi

  CLOUD="$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true)"
  [ -z "$CLOUD" ] && CLOUD="$(cat /sys/class/dmi/id/product_name 2>/dev/null || true)"
  [ -z "$CLOUD" ] && CLOUD="unknown"

  NODE_BIN="$(command -v node 2>/dev/null || true)"
  NPM_BIN="$(command -v npm 2>/dev/null || true)"
  if [ -z "$NODE_BIN" ] && [ -s "$HOME/.nvm/nvm.sh" ]; then
    # shellcheck disable=SC1090
    . "$HOME/.nvm/nvm.sh" >/dev/null 2>&1 || true
    NODE_BIN="$(command -v node 2>/dev/null || true)"
    NPM_BIN="$(command -v npm 2>/dev/null || true)"
  fi
}

run() {
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] $*"
  else
    "$@"
  fi
}

run_shell() {
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] $1"
  else
    bash -lc "$1"
  fi
}

as_user() {
  local cmd="$1"
  if [ "$DEPLOY_USER" = "root" ] || [ "$(id -un)" = "$DEPLOY_USER" ]; then
    run_shell "$cmd"
  elif command -v runuser >/dev/null 2>&1; then
    if [ "$DRY_RUN" = "1" ]; then say "[dry-run] runuser -u $DEPLOY_USER -- bash -lc $cmd"; else
      runuser -u "$DEPLOY_USER" -- bash -lc "$cmd"; fi
  else
    if [ "$DRY_RUN" = "1" ]; then say "[dry-run] su $DEPLOY_USER -c $cmd"; else
      su -s /bin/bash "$DEPLOY_USER" -c "$cmd"; fi
  fi
}

q() { printf '%q' "$1"; }

ensure_root() {
  if [ "$DRY_RUN" = "1" ] || [ "$CHECK_ONLY" = "1" ]; then
    return 0
  fi
  if [ "$(id -u)" != "0" ]; then
    say "请用 root 或 sudo 执行：sudo bash $0 --user <名>"
    exit 2
  fi
}

pm_install() {
  local packages="$1"
  [ -z "$packages" ] && return 0
  [ "$DRY_RUN" = "1" ] && { say "[dry-run] $PM install -y$packages"; return 0; }
  case "$PM" in
    apt-get)
      apt-get update -y >/dev/null 2>&1 || warn "apt-get update 失败，继续尝试安装"
      DEBIAN_FRONTEND=noninteractive apt-get install -y $packages ;;
    dnf|yum) "$PM" install -y $packages ;;
    apk) apk add --no-cache $packages ;;
    zypper) zypper --non-interactive install $packages ;;
    *) return 1 ;;
  esac
}

# --------------------------------------------------------------------------- #
# 1.5 软件源
# --------------------------------------------------------------------------- #
setup_apt_mirror() {
  [ -n "$APT_MIRROR" ] || return 0
  if [ "$PM" != "apt-get" ]; then
    warn "非 Debian/Ubuntu，--apt-mirror 不适用；请按发行版手工换源"
    return 0
  fi
  local host
  case "$APT_MIRROR" in
    aliyun) host="mirrors.aliyun.com" ;;
    tuna) host="mirrors.tuna.tsinghua.edu.cn" ;;
    *) warn "未知 --apt-mirror：$APT_MIRROR"; return 0 ;;
  esac
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 备份并替换 apt 源为 $host"
    return 0
  fi
  local file
  for file in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do
    [ -f "$file" ] || continue
    cp "$file" "$file.bak.$(date +%Y%m%d%H%M%S)" 2>/dev/null || true
    sed -i -E \
      -e "s#https?://(archive|security)\\.ubuntu\\.com/ubuntu#https://$host/ubuntu#g" \
      -e "s#https?://deb\\.debian\\.org/debian#https://$host/debian#g" \
      -e "s#https?://security\\.debian\\.org#https://$host/debian-security#g" \
      "$file" 2>/dev/null || true
  done
  apt-get update -y >/dev/null 2>&1 || warn "换源后 apt-get update 失败，请检查 sources"
  ok "apt 源已切换到 $host（原文件已备份）"
}

setup_mirrors() {
  step "1.5/9 软件源（pip / npm）"
  if [ -z "$MIRROR_EFFECTIVE" ]; then
    case "$MIRROR_MODE" in
      cn|global) MIRROR_EFFECTIVE="$MIRROR_MODE" ;;
      *)
        if curl -m 4 -fsS https://registry.npmjs.org/-/ping >/dev/null 2>&1; then
          MIRROR_EFFECTIVE=global
        else
          MIRROR_EFFECTIVE=cn
        fi
        ;;
    esac
  fi
  if [ "$MIRROR_EFFECTIVE" = "cn" ]; then
    PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"
    NPM_REGISTRY="https://registry.npmmirror.com"
    ok "国内镜像：pip → 清华，npm → npmmirror（可用 --mirror global 关闭）"
  else
    PIP_INDEX_URL=""
    NPM_REGISTRY=""
    say "使用官方源（pip / npm）"
  fi
  export PIP_INDEX_URL
  export NPM_CONFIG_REGISTRY="$NPM_REGISTRY"
  export YARN_REGISTRY="$NPM_REGISTRY"
}

install_node_cn() {
  local arch base sums file
  case "$(uname -m)" in
    x86_64|amd64) arch="x64" ;;
    aarch64|arm64) arch="arm64" ;;
    *) warn "未知架构 $(uname -m)，跳过镜像安装"; return 1 ;;
  esac
  base="https://registry.npmmirror.com/-/binary/node/latest-v20.x"
  say "[info] 从 npmmirror 安装 Node 20（$arch）"
  sums="$(curl -fsSL "$base/SHASUMS256.txt" 2>/dev/null)" || return 1
  file="$(printf '%s\n' "$sums" | awk '{print $2}' | grep -E "^node-v20\\.[0-9.]+-linux-${arch}\\.tar\\.xz$" | head -1)"
  [ -n "$file" ] || return 1
  curl -fsSL "$base/$file" -o /tmp/collab-node.tar.xz || return 1
  if ! tar -xJf /tmp/collab-node.tar.xz -C /usr/local --strip-components=1; then
    rm -f /tmp/collab-node.tar.xz
    return 1
  fi
  rm -f /tmp/collab-node.tar.xz
  ln -sf /usr/local/bin/node /usr/bin/node 2>/dev/null || true
  ln -sf /usr/local/bin/npm /usr/bin/npm 2>/dev/null || true
  ln -sf /usr/local/bin/npx /usr/bin/npx 2>/dev/null || true
  NODE_BIN="/usr/local/bin/node"
  NPM_BIN="/usr/local/bin/npm"
  ok "Node.js $("$NODE_BIN" -v) 已从镜像安装"
  return 0
}

# --------------------------------------------------------------------------- #
# 2.5 MySQL 服务端（可选）
# --------------------------------------------------------------------------- #
install_mysql_server() {
  [ "$WITH_MYSQL" = "1" ] || return 0
  step "2.5/9 MySQL 服务端"
  if command -v mysqld >/dev/null 2>&1; then
    ok "MySQL 服务端已安装，跳过"
  elif [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 安装 MySQL 服务端（$PM）"
    return 0
  else
    case "$PM" in
      apt-get) DEBIAN_FRONTEND=noninteractive apt-get install -y mysql-server ;;
      dnf|yum) "$PM" install -y mysql-server ;;
      apk) apk add --no-cache mariadb mariadb-client ;;
      zypper) zypper --non-interactive install mariadb ;;
      *) fail "无法自动安装 MySQL，请手工安装或改用云数据库"; return 1 ;;
    esac || { fail "MySQL 服务端安装失败"; return 1; }
  fi

  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 启动 MySQL 并等待 ping"
    return 0
  fi
  if [ "$INIT_SYSTEM" = "systemd" ]; then
    local svc
    for svc in mysql mysqld mariadb; do
      systemctl enable --now "$svc" >/dev/null 2>&1 && break
    done
  elif [ "$INIT_SYSTEM" = "openrc" ]; then
    [ -d /var/lib/mysql/mysql ] || mariadb-install-db --user=mysql --datadir=/var/lib/mysql >/dev/null 2>&1 || true
    rc-service mariadb start >/dev/null 2>&1 || true
    rc-update add mariadb default >/dev/null 2>&1 || true
  fi

  local i
  for i in $(seq 1 30); do
    if mysqladmin ping --silent >/dev/null 2>&1; then
      ok "MySQL 已就绪"
      return 0
    fi
    sleep 1
  done
  fail "MySQL 启动失败；请查看 mysqld/mariadb 日志"
  return 1
}

# --------------------------------------------------------------------------- #
# 1. 系统依赖
# --------------------------------------------------------------------------- #
install_base() {
  step "1/9 系统依赖（$PM）"
  if [ "$PM" = "none" ]; then
    fail "找不到包管理器；请用受支持的 Linux 发行版"
    return 1
  fi
  local core="git curl ca-certificates rsync sudo unzip"
  case "$PM" in
    apt-get)
      core="$core build-essential gnupg xz-utils python3 python3-venv python3-pip nginx"
      ;;
    dnf|yum)
      core="$core gcc gcc-c++ make xz python3 python3-pip nginx"
      ;;
    apk)
      core="$core bash build-base xz python3 py3-pip py3-virtualenv nginx"
      ;;
    zypper)
      core="$core gcc gcc-c++ make xz python3 python3-pip python3-virtualenv nginx"
      ;;
  esac
  pm_install "$core" || { fail "基础依赖安装失败"; return 1; }

  # MySQL 客户端尽力安装，失败不阻断（可能用云数据库）
  local mysql_pkg=""
  case "$PM" in
    apt-get) mysql_pkg="default-mysql-client" ;;
    dnf|yum) mysql_pkg="mysql" ;;
    apk) mysql_pkg="mariadb-client" ;;
    zypper) mysql_pkg="mariadb-client" ;;
  esac
  if [ -n "$mysql_pkg" ]; then
    pm_install "$mysql_pkg" >/dev/null 2>&1 || pm_install "mariadb-client" >/dev/null 2>&1 \
      || warn "MySQL 客户端没装上；迁移前请自行安装 mysqldump"
  fi
  ok "基础依赖完成"
}

# --------------------------------------------------------------------------- #
# 2. Node.js 20
# --------------------------------------------------------------------------- #
node_version_ok() {
  [ -n "$NODE_BIN" ] || return 1
  local major
  major="$("$NODE_BIN" -v 2>/dev/null | sed 's/^v//;s/\..*//')"
  [ -n "$major" ] && [ "$major" -ge 18 ] 2>/dev/null
}

install_node() {
  step "2/9 Node.js"
  if node_version_ok; then
    ok "已安装 $("$NODE_BIN" -v)，跳过"
    return 0
  fi
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 通过 $PM 安装 Node.js 20"
    return 0
  fi
  if [ "$MIRROR_EFFECTIVE" = "cn" ]; then
    install_node_cn && return 0
    warn "npmmirror 安装失败，回退 NodeSource"
  fi
  case "$PM" in
    apt-get)
      if curl -fsSL https://deb.nodesource.com/setup_20.x -o /tmp/nodesource_setup.sh 2>/dev/null; then
        bash /tmp/nodesource_setup.sh >/dev/null 2>&1 || true
        apt-get install -y nodejs || apt-get install -y nodejs npm
      else
        warn "NodeSource 不可达，改用发行版仓库（版本可能较旧）"
        apt-get install -y nodejs npm
      fi
      ;;
    dnf|yum)
      if curl -fsSL https://rpm.nodesource.com/setup_20.x -o /tmp/nodesource_setup.sh 2>/dev/null; then
        bash /tmp/nodesource_setup.sh >/dev/null 2>&1 || true
        "$PM" install -y nodejs || "$PM" install -y nodejs npm
      else
        warn "NodeSource 不可达，改用发行版仓库"
        "$PM" install -y nodejs npm
      fi
      ;;
    apk) apk add --no-cache nodejs npm ;;
    zypper) zypper --non-interactive install nodejs20 nodejs npm 2>/dev/null || zypper --non-interactive install nodejs npm ;;
    *) fail "无法自动安装 Node.js，请手工安装 20.x"; return 1 ;;
  esac
  NODE_BIN="$(command -v node 2>/dev/null || true)"
  NPM_BIN="$(command -v npm 2>/dev/null || true)"
  if [ -z "$NODE_BIN" ] && [ -x /usr/local/bin/node ]; then
    NODE_BIN="/usr/local/bin/node"
    NPM_BIN="/usr/local/bin/npm"
  fi
  if node_version_ok; then
    ok "Node.js $("$NODE_BIN" -v) 就绪"
  else
    fail "Node.js 安装后仍不可用或版本低于 18，请手工处理"
    return 1
  fi
}

# --------------------------------------------------------------------------- #
# 3. 部署用户
# --------------------------------------------------------------------------- #
setup_user() {
  step "3/9 部署用户"
  if [ -z "$DEPLOY_USER" ]; then
    fail "缺少 --user（平台 SSH 登录用户）"
    return 1
  fi
  if [ "$DEPLOY_USER" != "root" ] && ! id "$DEPLOY_USER" >/dev/null 2>&1; then
    if [ "$DRY_RUN" = "1" ]; then
      say "[dry-run] 创建用户 $DEPLOY_USER"
    elif command -v useradd >/dev/null 2>&1; then
      useradd -m -s /bin/bash "$DEPLOY_USER" || { fail "创建用户失败"; return 1; }
    else
      adduser -D -s /bin/bash "$DEPLOY_USER" || { fail "创建用户失败"; return 1; }
    fi
  fi

  local home=""
  if [ "$DEPLOY_USER" = "root" ]; then
    home="/root"
  else
    home="$(getent passwd "$DEPLOY_USER" 2>/dev/null | cut -d: -f6)"
    [ -z "$home" ] && home="/home/$DEPLOY_USER"
  fi

  if [ -n "$SSH_PUBKEY" ]; then
    if [ "$DRY_RUN" = "1" ]; then
      say "[dry-run] 写入 $home/.ssh/authorized_keys"
    else
      mkdir -p "$home/.ssh"
      touch "$home/.ssh/authorized_keys"
      if ! grep -qxF "$SSH_PUBKEY" "$home/.ssh/authorized_keys" 2>/dev/null; then
        printf '%s\n' "$SSH_PUBKEY" >> "$home/.ssh/authorized_keys"
      fi
      chmod 700 "$home/.ssh"
      chmod 600 "$home/.ssh/authorized_keys"
      chown -R "$DEPLOY_USER":"$DEPLOY_USER" "$home/.ssh" 2>/dev/null || true
      ok "公钥已写入"
    fi
  else
    warn "未提供 --ssh-pubkey；请自行把平台用的公钥加入 $home/.ssh/authorized_keys"
  fi

  if [ "$DEPLOY_USER" != "root" ]; then
    if [ "$DRY_RUN" = "1" ]; then
      say "[dry-run] 写入 /etc/sudoers.d/collab-deploy（NOPASSWD）"
    else
      if [ -d /etc/sudoers.d ]; then
        printf '%s ALL=(ALL) NOPASSWD:ALL\n' "$DEPLOY_USER" > /etc/sudoers.d/collab-deploy
        chmod 440 /etc/sudoers.d/collab-deploy
        if command -v visudo >/dev/null 2>&1 && ! visudo -cf /etc/sudoers.d/collab-deploy >/dev/null 2>&1; then
          rm -f /etc/sudoers.d/collab-deploy
          warn "sudoers 校验失败，已移除；部署时重启服务可能失败"
        fi
      else
        warn "没有 /etc/sudoers.d；请手工给 $DEPLOY_USER 配置免密 sudo"
      fi
    fi
  fi
}

# --------------------------------------------------------------------------- #
# 4. 目录
# --------------------------------------------------------------------------- #
setup_dirs() {
  step "4/9 目录结构"
  run mkdir -p "$BACKEND_DIR" "$FRONTEND_DIR" "$WEB_ROOT" "$DEPLOY_DIR" "$BACKUP_ROOT"
  if [ "$DRY_RUN" != "1" ] && [ "$DEPLOY_USER" != "root" ] && id "$DEPLOY_USER" >/dev/null 2>&1; then
    chown -R "$DEPLOY_USER":"$DEPLOY_USER" "$APP_DIR" "$WEB_ROOT" "$DEPLOY_DIR" "$BACKUP_ROOT"
  fi
  say "代码: $APP_DIR"
  say "前端产物: $WEB_ROOT"
  say "部署脚本: $DEPLOY_DIR"
  say "备份: $BACKUP_ROOT"
}

# --------------------------------------------------------------------------- #
# 5. 代码与依赖
# --------------------------------------------------------------------------- #
setup_repo() {
  step "5/9 代码与依赖"
  if [ -n "$REPO_URL" ]; then
    if [ -d "$APP_DIR/.git" ]; then
      as_user "git -C $(q "$APP_DIR") fetch --prune origin" \
        && ok "仓库已存在，已 fetch 最新引用" \
        || warn "git fetch 失败：请检查仓库凭据"
    else
      # setup_dirs 会预建空的 backend/frontend，clone 前先清掉，否则目标目录非空
      if [ -d "$APP_DIR" ] && [ -z "$(ls -A "$APP_DIR" 2>/dev/null | grep -vE '^(backend|frontend)$')" ]; then
        rmdir "$APP_DIR/backend" "$APP_DIR/frontend" 2>/dev/null || true
      fi
      if [ -n "$(ls -A "$APP_DIR" 2>/dev/null)" ]; then
        warn "$APP_DIR 非空且不是 git 仓库，跳过 clone"
      else
        as_user "git clone --branch $(q "$BRANCH") $(q "$REPO_URL") $(q "$APP_DIR")" \
          && ok "代码已克隆（$BRANCH）" \
          || { fail "git clone 失败：私有仓库请先配置 Deploy Key/Token"; }
      fi
    fi
  else
    warn "未提供 --repo；目录已建好，请自行放代码或再跑一次带 --repo"
  fi

  # 代码里自带 deploy/，顺手放到平台的默认脚本目录，平台连上后可直接调用
  if [ -d "$APP_DIR/deploy" ]; then
    if [ "$DRY_RUN" = "1" ]; then
      say "[dry-run] 复制 $APP_DIR/deploy → $DEPLOY_DIR"
    else
      mkdir -p "$DEPLOY_DIR"
      cp -a "$APP_DIR/deploy/." "$DEPLOY_DIR/"
      chmod +x "$DEPLOY_DIR"/skill/collab-deploy/scripts/*.sh 2>/dev/null || true
      chown -R "$DEPLOY_USER":"$DEPLOY_USER" "$DEPLOY_DIR" 2>/dev/null || true
      ok "部署脚本已同步到 $DEPLOY_DIR"
    fi
  fi

  if [ -f "$BACKEND_DIR/requirements.txt" ]; then
    local pip_args=""
    [ -n "$PIP_INDEX_URL" ] && pip_args="-i $(q "$PIP_INDEX_URL")"
    if [ ! -d "$BACKEND_DIR/.venv" ]; then
      as_user "cd $(q "$BACKEND_DIR") && python3 -m venv .venv && .venv/bin/pip install $pip_args -U pip" \
        && ok "venv 已创建" || fail "创建 venv 失败"
    fi
    if [ "$WITH_DEPS" = "1" ] && [ -x "$BACKEND_DIR/.venv/bin/pip" ]; then
      as_user "cd $(q "$BACKEND_DIR") && .venv/bin/pip install $pip_args -r requirements.txt" \
        && ok "后端依赖已安装" || fail "后端依赖安装失败"
    fi
  else
    say "[skip] 还没有 backend/requirements.txt"
  fi

  if [ "$WITH_DEPS" = "1" ] && [ -f "$FRONTEND_DIR/package.json" ]; then
    local registry_args=""
    [ -n "$NPM_REGISTRY" ] && registry_args="--registry $(q "$NPM_REGISTRY")"
    if [ -f "$FRONTEND_DIR/pnpm-lock.yaml" ] && command -v pnpm >/dev/null 2>&1; then
      as_user "cd $(q "$FRONTEND_DIR") && pnpm install --frozen-lockfile $registry_args" || warn "pnpm install 失败"
    elif [ -f "$FRONTEND_DIR/yarn.lock" ] && command -v yarn >/dev/null 2>&1; then
      as_user "cd $(q "$FRONTEND_DIR") && yarn install --frozen-lockfile" || warn "yarn install 失败"
    else
      as_user "cd $(q "$FRONTEND_DIR") && npm ci $registry_args" || as_user "cd $(q "$FRONTEND_DIR") && npm install $registry_args" \
        || warn "前端依赖安装失败"
    fi
    ok "前端依赖安装完成"
  fi
}

setup_git_safety() {
  step "5.5/9 git 信任目录"
  if ! command -v git >/dev/null 2>&1; then
    warn "未安装 git，跳过"
    return 0
  fi
  # 代码目录属于部署用户，平台却可能用别的账号 SSH 进来探测/发版；
  # 不加这一条，非属主账号执行 git 会因 dubious ownership 直接失败，
  # 用户看到的就是"代码检出：未检出"。
  if run git config --system --get-all safe.directory 2>/dev/null | grep -qxF "$APP_DIR"; then
    ok "git 信任目录已包含 $APP_DIR"
  else
    run git config --system --add safe.directory "$APP_DIR" \
      && ok "已把 $APP_DIR 加入系统级 git 信任目录" \
      || warn "写入系统级 safe.directory 失败：非属主账号探测会报 dubious ownership"
  fi
}

# --------------------------------------------------------------------------- #
# 6. 数据库
# --------------------------------------------------------------------------- #
setup_db() {
  step "6/9 数据库"
  if [ -z "$DB_NAME" ] || [ -z "$DB_USER" ]; then
    say "[skip] 未提供 --db-name/--db-user；请把连接信息写入 $ENV_FILE"
    return 0
  fi
  valid_name "$DB_NAME" || { fail "数据库名只允许字母数字下划线"; return 1; }
  valid_name "$DB_USER" || { fail "数据库用户名只允许字母数字下划线"; return 1; }

  if ! command -v mysql >/dev/null 2>&1; then
    warn "没有 mysql 客户端；请到云数据库控制台建库建号"
    return 0
  fi
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 创建数据库 $DB_NAME 与用户 $DB_USER"
    return 0
  fi

  local password_sql="${DB_PASSWORD//\'/\'\'}"
  local sql
  sql="CREATE DATABASE IF NOT EXISTS \`$DB_NAME\` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$DB_USER'@'%' IDENTIFIED BY '$password_sql';
ALTER USER '$DB_USER'@'%' IDENTIFIED BY '$password_sql';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'%';
FLUSH PRIVILEGES;"

  if [ -n "${MYSQL_ROOT_PASSWORD:-}" ]; then
    if MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -h"$DB_HOST" -P"$DB_PORT" -uroot -e "$sql" 2>/dev/null; then
      ok "数据库与账号已创建"
    else
      warn "无法用 MYSQL_ROOT_PASSWORD 连接 MySQL；请在控制台手工建库"
    fi
  else
    if mysql -uroot -e "$sql" 2>/dev/null; then
      ok "数据库与账号已创建"
    else
      warn "本机 root 无免密登录，未自动建库；请执行："
      say "  CREATE DATABASE $DB_NAME CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
      say "  CREATE USER '$DB_USER'@'%' IDENTIFIED BY '<你的口令>';"
      say "  GRANT ALL PRIVILEGES ON $DB_NAME.* TO '$DB_USER'@'%';"
    fi
  fi
}

# --------------------------------------------------------------------------- #
# 7. Nginx
# --------------------------------------------------------------------------- #
nginx_conf_path() {
  if [ -d /etc/nginx/sites-available ] && [ -d /etc/nginx/sites-enabled ]; then
    say_path="/etc/nginx/sites-available/collab.conf"
  else
    say_path="/etc/nginx/conf.d/collab.conf"
  fi
  printf '%s' "$say_path"
}

setup_nginx() {
  step "7/9 Nginx"
  if ! command -v nginx >/dev/null 2>&1; then
    warn "nginx 未安装，跳过站点配置"
    return 0
  fi
  local conf
  conf="$(nginx_conf_path)"
  local server_name="${DOMAIN:-_}"

  if [ -f "$conf" ] && [ "$FORCE" != "1" ]; then
    say "[skip] $conf 已存在（--force 可覆盖）"
  elif [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 写入 $conf（server_name=$server_name）"
  else
    [ -f "$conf" ] && cp "$conf" "$conf.bak.$(date +%Y%m%d%H%M%S)"
    mkdir -p "$(dirname "$conf")"
    cat > "$conf" <<NGINX
server {
    listen 80;
    server_name $server_name;

    root $WEB_ROOT;
    index index.html;
    client_max_body_size 20m;

    location / {
        try_files \$uri \$uri/ /index.html;
    }

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 180s;
    }

    location /static/ {
        alias $BACKEND_DIR/staticfiles/;
        expires 7d;
    }

    location /media/ {
        alias $BACKEND_DIR/media/;
        expires 7d;
    }
}
NGINX
    if [ -d /etc/nginx/sites-enabled ]; then
      ln -sf "$conf" /etc/nginx/sites-enabled/collab.conf
      if [ -e /etc/nginx/sites-enabled/default ]; then
        if [ "$FORCE" = "1" ]; then
          rm -f /etc/nginx/sites-enabled/default
          ok "已停用 Debian 默认站点"
        else
          warn "默认站点仍占用 80；建议加 --domain，或手工移除 sites-enabled/default"
        fi
      fi
    fi
    ok "站点配置已写入"
  fi

  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] nginx -t && 重载 Nginx"
    return 0
  fi
  if nginx -t >/dev/null 2>&1; then
    case "$INIT_SYSTEM" in
      systemd) systemctl enable nginx >/dev/null 2>&1 || true; systemctl reload nginx 2>/dev/null || systemctl restart nginx ;;
      openrc) rc-service nginx restart ;;
      *) nginx -s reload 2>/dev/null || true ;;
    esac
    ok "Nginx 已重载"
  else
    fail "nginx -t 失败，请检查 $conf"
  fi
}

# --------------------------------------------------------------------------- #
# 8. systemd / supervisor
# --------------------------------------------------------------------------- #
setup_service() {
  step "8/9 服务（$INIT_SYSTEM）"
  local python_bin="$BACKEND_DIR/.venv/bin/gunicorn"

  if [ "$INIT_SYSTEM" = "systemd" ]; then
    local unit="/etc/systemd/system/$SERVICE_NAME.service"
    local worker_unit="/etc/systemd/system/${SERVICE_NAME}-worker.service"
    local python_exe="$BACKEND_DIR/.venv/bin/python"
    if [ -f "$unit" ] && [ "$FORCE" != "1" ]; then
      say "[skip] $unit 已存在（--force 可覆盖）"
    elif [ "$DRY_RUN" = "1" ]; then
      say "[dry-run] 写入 $unit"
    else
      [ -f "$unit" ] && cp "$unit" "$unit.bak.$(date +%Y%m%d%H%M%S)"
      cat > "$unit" <<UNIT
[Unit]
Description=Collab Platform ($SERVICE_NAME)
After=network.target mysql.service

[Service]
Type=simple
User=$DEPLOY_USER
Group=$DEPLOY_USER
WorkingDirectory=$BACKEND_DIR
EnvironmentFile=-$ENV_FILE
Environment=PYTHONUNBUFFERED=1
Environment=HOME=$([ "$DEPLOY_USER" = "root" ] && echo /root || echo /home/$DEPLOY_USER)
ExecStart=$python_bin config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 120 --access-logfile - --error-logfile -
ExecReload=/bin/kill -HUP \$MAINPID
Restart=always
RestartSec=3
KillSignal=SIGTERM
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
UNIT
      systemctl daemon-reload
      systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || warn "enable 失败"
      ok "systemd 单元已写入并 enable"

      if [ -f "$worker_unit" ] && [ "$FORCE" != "1" ]; then
        say "[skip] $worker_unit 已存在"
      else
        [ -f "$worker_unit" ] && cp "$worker_unit" "$worker_unit.bak.$(date +%Y%m%d%H%M%S)"
        cat > "$worker_unit" <<WORKER
[Unit]
Description=Collab Deploy Worker ($SERVICE_NAME)
After=network.target mysql.service

[Service]
Type=simple
User=$DEPLOY_USER
Group=$DEPLOY_USER
WorkingDirectory=$BACKEND_DIR
EnvironmentFile=-$ENV_FILE
Environment=PYTHONUNBUFFERED=1
Environment=HOME=$([ "$DEPLOY_USER" = "root" ] && echo /root || echo /home/$DEPLOY_USER)
ExecStart=$python_exe manage.py run_deploy_worker --interval 2
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
WORKER
        systemctl daemon-reload
        systemctl enable "${SERVICE_NAME}-worker" >/dev/null 2>&1 || warn "worker enable 失败"
        ok "独立部署 worker 已配置（平台自部署必须）"
      fi

      if [ "$START_SERVICE" = "1" ]; then
        systemctl restart "$SERVICE_NAME" && ok "服务已启动" || fail "服务启动失败，查看 journalctl -u $SERVICE_NAME"
        systemctl restart "${SERVICE_NAME}-worker" && ok "worker 已启动" || warn "worker 启动失败，查看 journalctl -u ${SERVICE_NAME}-worker"
      else
        say "[next] 配好 $ENV_FILE 并完成首次迁移后："
        say "  systemctl start $SERVICE_NAME"
        say "  systemctl start ${SERVICE_NAME}-worker"
      fi
    fi
    return 0
  fi

  if [ "$INIT_SYSTEM" = "openrc" ]; then
    local initd="/etc/init.d/$SERVICE_NAME"
    if [ -f "$initd" ] && [ "$FORCE" != "1" ]; then
      say "[skip] $initd 已存在"
    elif [ "$DRY_RUN" = "1" ]; then
      say "[dry-run] 写入 OpenRC 脚本 $initd"
    else
      cat > "$initd" <<OPENRC
#!/sbin/openrc-run
name="$SERVICE_NAME"
command="$python_bin"
command_args="config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 120"
command_user="$DEPLOY_USER"
directory="$BACKEND_DIR"
pidfile="/run/\${RC_SVCNAME}.pid"
command_background=true
output_log="/var/log/$SERVICE_NAME.log"
error_log="/var/log/$SERVICE_NAME.err"

depend() { need net; }
OPENRC
      chmod 755 "$initd"
      rc-update add "$SERVICE_NAME" default >/dev/null 2>&1 || true
      ok "OpenRC 服务已写入"
    fi
    return 0
  fi

  if [ "$INIT_SYSTEM" = "supervisor" ]; then
    local conf="/etc/supervisord.d/$SERVICE_NAME.ini"
    if [ -f "$conf" ] && [ "$FORCE" != "1" ]; then
      say "[skip] $conf 已存在"
    elif [ "$DRY_RUN" = "1" ]; then
      say "[dry-run] 写入 $conf"
    else
      cat > "$conf" <<SUP
[program:$SERVICE_NAME]
command=$python_bin config.wsgi:application --bind 127.0.0.1:8000 --workers 3 --timeout 120
directory=$BACKEND_DIR
user=$DEPLOY_USER
autostart=true
autorestart=true
stdout_logfile=/var/log/$SERVICE_NAME.log
stderr_logfile=/var/log/$SERVICE_NAME.err
SUP
      supervisorctl reread >/dev/null 2>&1 || true
      supervisorctl update >/dev/null 2>&1 || true
      ok "supervisor 配置已写入"
    fi
    return 0
  fi

  warn "没有识别到 systemd/openrc/supervisor；请自行托管 gunicorn"
}

# --------------------------------------------------------------------------- #
# 9. 配置文件
# --------------------------------------------------------------------------- #
write_configs() {
  step "9/9 配置文件"
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 写入 $CONF_FILE 与 $ENV_FILE"
    return 0
  fi

  mkdir -p "$ENV_DIR"
  if [ -f "$CONF_FILE" ] && [ "$FORCE" != "1" ]; then
    say "[skip] $CONF_FILE 已存在"
  else
    [ -f "$CONF_FILE" ] && cp "$CONF_FILE" "$CONF_FILE.bak.$(date +%Y%m%d%H%M%S)"
    cat > "$CONF_FILE" <<CONF
COLLAB_ROOT=$ROOT/collab
BACKEND_DIR=$BACKEND_DIR
FRONTEND_DIR=$FRONTEND_DIR
WEB_ROOT=$WEB_ROOT
SERVICE_NAME=$SERVICE_NAME
STABLE_BRANCH=$BRANCH
BACKEND_HEALTH_URL=http://127.0.0.1:8000/api/v1/teams/
FRONTEND_HEALTH_URL=http://127.0.0.1/
DB_NAME=${DB_NAME:-collab}
DB_USER=${DB_USER:-root}
DB_PASSWORD=${DB_PASSWORD:-}
DB_HOST=$DB_HOST
DB_PORT=$DB_PORT
COLLAB_MIRROR=$MIRROR_EFFECTIVE
PIP_INDEX_URL=$PIP_INDEX_URL
NPM_REGISTRY=$NPM_REGISTRY
CONF
    chmod 600 "$CONF_FILE"
    ok "$CONF_FILE 已写入"
  fi

  if [ -f "$ENV_FILE" ] && [ "$FORCE" != "1" ]; then
    say "[skip] $ENV_FILE 已存在"
  else
    [ -f "$ENV_FILE" ] && cp "$ENV_FILE" "$ENV_FILE.bak.$(date +%Y%m%d%H%M%S)"
    local secret worker_mode
    worker_mode="thread"
    [ "$INIT_SYSTEM" = "systemd" ] && worker_mode="queue"
    if command -v openssl >/dev/null 2>&1; then
      secret="$(openssl rand -hex 32)"
    else
      secret="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
    fi
    cat > "$ENV_FILE" <<ENV
# 由 collab-bootstrap 生成，请按实际修改后重启服务
DJANGO_SECRET_KEY=$secret
DJANGO_DEBUG=false
ALLOWED_HOSTS=${DOMAIN:-127.0.0.1,localhost}
DB_ENGINE=mysql
DB_NAME=${DB_NAME:-collab}
DB_USER=${DB_USER:-collab}
DB_PASSWORD=${DB_PASSWORD:-CHANGE_ME}
DB_HOST=$DB_HOST
DB_PORT=$DB_PORT
DELIVERY_EXECUTOR=shell
DELIVERY_WORKER=$worker_mode
ENV
    chmod 600 "$ENV_FILE"
    ok "$ENV_FILE 已写入（含随机 SECRET_KEY）"
  fi
}

# --------------------------------------------------------------------------- #
# 检查模式
# --------------------------------------------------------------------------- #
check_mode() {
  detect_os
  step "服务器现状"
  say "系统     : $OS_NAME / $PM / $INIT_SYSTEM"
  say "云厂商   : $CLOUD"
  say "登录用户 : $(id -un) / sudo=$SUDO_OK"
  say "git      : $(git --version 2>/dev/null || echo missing)"
  say "python3  : $(python3 -V 2>&1 || echo missing)"
  say "node     : $([ -n "$NODE_BIN" ] && "$NODE_BIN" -v || echo missing)"
  say "npm      : $([ -n "$NPM_BIN" ] && "$NPM_BIN" -v || echo missing)"
  if command -v nginx >/dev/null 2>&1; then
    say "nginx    : $(nginx -v 2>&1)"
  else
    say "nginx    : missing"
  fi
  say "mysql    : $(mysql --version 2>/dev/null || echo missing)"
  say "mysqldump: $(command -v mysqldump || echo missing)"
  say "目录     : $APP_DIR"
  [ -d "$APP_DIR" ] && say "          已存在"
  [ -f "$CONF_FILE" ] && say "配置     : $CONF_FILE"
  [ -f "$ENV_FILE" ] && say "环境变量 : $ENV_FILE"
  if [ "$INIT_SYSTEM" = "systemd" ]; then
    say "服务     : $(systemctl is-active "$SERVICE_NAME" 2>/dev/null || echo unknown)"
  fi
  say ""
  say "用 --dry-run 预览初始化动作；确认后去掉 --dry-run 正式执行。"
}

# --------------------------------------------------------------------------- #
# 参数
# --------------------------------------------------------------------------- #
[ $# -eq 0 ] && { usage; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --user) DEPLOY_USER="${2:-}"; shift 2 ;;
    --ssh-pubkey) SSH_PUBKEY="${2:-}"; shift 2 ;;
    --repo) REPO_URL="${2:-}"; shift 2 ;;
    --branch) BRANCH="${2:-main}"; shift 2 ;;
    --root) ROOT="${2:-/www/wwwroot}"; shift 2 ;;
    --service) SERVICE_NAME="${2:-collab-web}"; shift 2 ;;
    --domain) DOMAIN="${2:-}"; shift 2 ;;
    --db-name) DB_NAME="${2:-}"; shift 2 ;;
    --db-user) DB_USER="${2:-}"; shift 2 ;;
    --db-password) DB_PASSWORD="${2:-}"; shift 2 ;;
    --db-host) DB_HOST="${2:-127.0.0.1}"; shift 2 ;;
    --db-port) DB_PORT="${2:-3306}"; shift 2 ;;
    --mirror) MIRROR_MODE="${2:-auto}"; shift 2 ;;
    --apt-mirror) APT_MIRROR="${2:-}"; shift 2 ;;
    --skip-deps) WITH_DEPS=0; shift ;;
    --with-mysql) WITH_MYSQL=1; shift ;;
    --force) FORCE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --check) CHECK_ONLY=1; shift ;;
    --start) START_SERVICE=1; shift ;;
    -h|--help|help) usage; exit 0 ;;
    *) say "未知参数：$1"; usage; exit 2 ;;
  esac
done

APP_DIR="$ROOT/collab"
BACKEND_DIR="$APP_DIR/backend"
FRONTEND_DIR="$APP_DIR/frontend"
WEB_ROOT="$ROOT/collab-web"
DEPLOY_DIR="$ROOT/deploy"
BACKUP_ROOT="$ROOT/.deploy-backups"

if [ "$CHECK_ONLY" = "1" ]; then
  check_mode
  exit 0
fi

if [ -z "$DEPLOY_USER" ]; then
  usage
  exit 2
fi

if ! valid_service "$SERVICE_NAME"; then
  say "服务名只允许字母、数字、. _ - @：$SERVICE_NAME"
  exit 2
fi

detect_os
ensure_root

if [ "$DRY_RUN" != "1" ]; then
  exec > >(tee -a "$LOG_FILE") 2>&1
fi

say "协作平台服务器初始化"
say "系统     : $OS_NAME / $PM / $INIT_SYSTEM / $CLOUD"
say "部署用户 : $DEPLOY_USER"
say "代码目录 : $APP_DIR"
say "Web 目录 : $WEB_ROOT"
say "服务名   : $SERVICE_NAME"
[ "$DRY_RUN" = "1" ] && say "模式     : dry-run（不会修改机器）"

[ -n "$APT_MIRROR" ] && setup_apt_mirror
install_base
setup_mirrors
install_node
install_mysql_server
setup_user
setup_dirs
setup_repo
setup_git_safety
setup_db
setup_nginx
setup_service
write_configs

step "完成"
if [ "$FAILED" = "1" ]; then
  warn "有步骤失败，请按上面的提示处理；日志：$LOG_FILE"
else
  ok "服务器基础环境已就绪"
fi
say ""
say "接入平台需要的信息："
say "  地址        : <这台服务器的公网 IP>"
say "  SSH 端口    : 22"
say "  登录用户    : $DEPLOY_USER"
say "  凭据        : 你提供给 --ssh-pubkey 的那把私钥（密码登录则用系统密码）"
say "  提醒        : 平台里的「登录用户」请填 $DEPLOY_USER（其他账号没有代码目录写权限）"
say "  工作目录    : $BACKEND_DIR"
say "  前端产物    : $WEB_ROOT"
say "  服务名      : $SERVICE_NAME"
say "  部署脚本    : $DEPLOY_DIR/skill/collab-deploy/scripts/deploy.sh"
say "  环境变量    : $ENV_FILE"
say ""
say "下一步："
say "  1) 在平台「服务器配置」添加这台服务器（地址/用户/私钥）"
say "  2) 点「测试连接」，应显示在线；再点「初始化检查」"
say "  3) 在流水线里绑定这台服务器，阶段写：bash {script} backend --branch {branch}"
if [ -f "$ENV_FILE" ]; then
  say "  4) 按实际修改 $ENV_FILE（数据库/域名/SECRET_KEY），再启动服务："
  say "     systemctl start $SERVICE_NAME"
  say "     systemctl start $SERVICE_NAME-worker   # 平台自部署必须"
fi
exit "$FAILED"
