#!/usr/bin/env bash
# 协作平台部署引擎（多云 / 多发行版自适应）
#
#   deploy.sh doctor [--install]     只检查：系统、包管理器、依赖、服务、磁盘
#   deploy.sh status                 查看代码/产物/服务现状
#   deploy.sh frontend --branch main
#   deploy.sh backend  --branch feature/xxx
#   deploy.sh all      --branch main
#
# 适配范围：Ubuntu/Debian、CentOS/RHEL/Rocky/Alma/openEuler、Alpine、Amazon Linux
# 云厂商：腾讯云 / 阿里云 / 华为云 / AWS / Azure / GCP / 自建 —— 只依赖 SSH 与 shell，
# 不依赖任何厂商 Agent。服务管理优先 systemd，其次 rc-service / supervisorctl。
#
# 输出全部走 stdout，平台会原样写进部署日志。

set -u
set -o pipefail

APP_NAME="collab"
CONF_FILE="${COLLAB_DEPLOY_CONF:-/etc/collab-deploy.conf}"
DEPLOY_TARGET="${DEPLOY_TARGET:-}"

# 预扫描 --target / --config / --target-conf：必须在加载默认拓扑之前先读目标配置，
# 否则多站点服务器的目标目录、服务名、Python 解释器会被默认值或旧全局配置盖住。
PRE_TARGET=""
PRE_CONFIG=""
PRE_TARGET_CONF=""
_expect=""
for _arg in "$@"; do
  if [ -n "$_expect" ]; then
    case "$_expect" in
      target) PRE_TARGET="$_arg" ;;
      config) PRE_CONFIG="$_arg" ;;
      target-conf) PRE_TARGET_CONF="$_arg" ;;
    esac
    _expect=""
    continue
  fi
  case "$_arg" in
    --target) _expect=target ;;
    --config) _expect=config ;;
    --target-conf) _expect=target-conf ;;
    --target=*) PRE_TARGET="${_arg#*=}" ;;
    --config=*) PRE_CONFIG="${_arg#*=}" ;;
    --target-conf=*) PRE_TARGET_CONF="${_arg#*=}" ;;
  esac
done

if [ -f "$CONF_FILE" ]; then
  # shellcheck disable=SC1090
  . "$CONF_FILE"
fi
if [ -n "$PRE_CONFIG" ]; then
  if [ ! -f "$PRE_CONFIG" ]; then
    printf '[error] 指定配置文件不存在：%s\n' "$PRE_CONFIG" >&2
    exit 2
  fi
  # shellcheck disable=SC1090
  . "$PRE_CONFIG"
fi

# ---- 默认拓扑：可在 /etc/collab-deploy.conf / --config / 目标配置中覆盖 ----
COLLAB_ROOT="${COLLAB_ROOT:-/www/wwwroot/collab}"
BACKEND_DIR="${BACKEND_DIR:-$COLLAB_ROOT/backend}"
FRONTEND_DIR="${FRONTEND_DIR:-$COLLAB_ROOT/frontend}"
WEB_ROOT="${WEB_ROOT:-/www/wwwroot/collab-web}"
FRONTEND_BASE="${FRONTEND_BASE:-/}"
SERVICE_NAME="${SERVICE_NAME:-collab-web}"
BACKEND_HEALTH_URL="${BACKEND_HEALTH_URL:-http://127.0.0.1:8000/api/v1/teams/}"
FRONTEND_HEALTH_URL="${FRONTEND_HEALTH_URL:-http://127.0.0.1/}"
STABLE_BRANCH="${STABLE_BRANCH:-main}"
DB_NAME="${DB_NAME:-collab}"
DB_USER="${DB_USER:-root}"
DB_PASSWORD="${DB_PASSWORD:-}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
BACKUP_ROOT="${BACKUP_ROOT:-/www/wwwroot/.deploy-backups}"
HEALTH_ATTEMPTS="${HEALTH_ATTEMPTS:-10}"
HEALTH_INTERVAL="${HEALTH_INTERVAL:-3}"
# 拉取代码的网络上限：直连 GitHub 可能几分钟无响应，卡住会把流水线一起挂死
GIT_FETCH_TIMEOUT="${GIT_FETCH_TIMEOUT:-120}"
GIT_FETCH_ATTEMPTS="${GIT_FETCH_ATTEMPTS:-3}"

# 目标级配置：targets/<target>.conf（由平台下发或管理员维护）
TARGETS_DIR="${TARGETS_DIR:-${DEPLOY_TARGETS_DIR:-$(dirname "$0")/targets}}"
TARGET_CONF_FILE="$PRE_TARGET_CONF"
if [ -z "$TARGET_CONF_FILE" ] && [ -n "$PRE_TARGET" ]; then
  case "$PRE_TARGET" in
    *[!A-Za-z0-9_-]*)
      printf '[error] 非法目标名：%s\n' "$PRE_TARGET" >&2
      exit 2
      ;;
  esac
  TARGET_CONF_FILE="$TARGETS_DIR/$PRE_TARGET.conf"
fi
if [ -n "$TARGET_CONF_FILE" ]; then
  if [ ! -f "$TARGET_CONF_FILE" ]; then
    printf '[error] 目标配置不存在：%s\n' "$TARGET_CONF_FILE" >&2
    exit 2
  fi
  # shellcheck disable=SC1090
  . "$TARGET_CONF_FILE"
fi
if [ -n "$PRE_TARGET" ]; then
  DEPLOY_TARGET="$PRE_TARGET"
fi

# --------------------------------------------------------------------------- #
# 以代码目录属主身份执行（在配置与 --target 生效之后再判断目录属主）
# --------------------------------------------------------------------------- #
ensure_work_owner() {
  local owner run_user
  [ "${COLLAB_OWNER_SWITCHED:-0}" = "1" ] && return 0
  [ -d "$COLLAB_ROOT" ] || return 0
  owner="$(stat -c %U "$COLLAB_ROOT" 2>/dev/null || true)"
  [ -n "$owner" ] || return 0
  run_user="$(id -un)"
  [ "$owner" = "$run_user" ] && return 0
  if [ "$(id -u)" = "0" ] || sudo -n -u "$owner" true >/dev/null 2>&1; then
    printf '[info] 代码目录 %s 属于 %s，当前用户 %s；切换为 %s 执行\n' \
      "$COLLAB_ROOT" "$owner" "$run_user" "$owner"
    COLLAB_OWNER_SWITCHED=1 exec sudo -n -u "$owner" -H -- "${BASH:-/bin/bash}" "$0" "$@"
  fi
  printf '[error] 代码目录 %s 属于 %s，当前用户 %s 没有写权限，也无法免密切换到 %s\n' \
    "$COLLAB_ROOT" "$owner" "$run_user" "$owner"
  printf '        请用 %s 登录平台，或给 %s 配置免密 sudo 后重试\n' "$owner" "$run_user"
  exit 1
}

ensure_work_owner "$@"

# 软件源：默认国内镜像，可用 COLLAB_MIRROR=global 关闭
COLLAB_MIRROR="${COLLAB_MIRROR:-cn}"
PIP_INDEX_URL="${PIP_INDEX_URL:-}"
NPM_REGISTRY="${NPM_REGISTRY:-}"
if [ "$COLLAB_MIRROR" = "cn" ]; then
  [ -z "$PIP_INDEX_URL" ] && PIP_INDEX_URL="https://pypi.tuna.tsinghua.edu.cn/simple"
  [ -z "$NPM_REGISTRY" ] && NPM_REGISTRY="https://registry.npmmirror.com"
fi
export PIP_INDEX_URL
export NPM_CONFIG_REGISTRY="$NPM_REGISTRY"
export YARN_REGISTRY="$NPM_REGISTRY"

COMPONENT=""
BRANCH=""
NO_MIGRATE="${NO_MIGRATE:-${SKIP_MIGRATE:-0}}"
DRY_RUN=0
SKIP_HEALTH=0
SKIP_INSTALL=0
INSTALL_DEPS=0
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="$BACKUP_ROOT/$STAMP"
if [ -n "$DEPLOY_TARGET" ]; then
  BACKUP_DIR="${BACKUP_DIR}-$DEPLOY_TARGET"
fi
FAILED=0

# 探测结果（detect_env 填充）
OS_ID="unknown"
OS_NAME="unknown"
OS_LIKE=""
PM="none"
INIT_SYSTEM="none"
CLOUD="unknown"
SUDO_OK="no"
NODE_BIN=""
NPM_BIN=""
PKG_RUNNER="${PKG_RUNNER:-}"
PYTHON_BIN="${PYTHON_BIN:-}"
PIP_BIN="${PIP_BIN:-}"

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
say() { printf '%s\n' "$*"; }
step() { printf '\n=== %s\n' "$*"; }
warn() { printf '[warn] %s\n' "$*"; }
fail() { printf '[error] %s\n' "$*"; FAILED=1; }

usage() {
  cat <<'EOF'
用法:
  deploy.sh doctor [--install]
  deploy.sh status
  deploy.sh <frontend|backend|all> [--target <目标>] --branch <分支> [选项]
  deploy.sh capabilities [--target <目标>]

选项:
  --target <名>      部署目标名（读取 targets/<名>.conf，支持多站点/变体）
  --target-conf <路径> 直接指定目标配置文件
  --config <路径>    额外配置文件（在 /etc/collab-deploy.conf 之后加载）
  --branch <名>      要发布的分支（默认 main）
  --stable <名>      稳定分支（默认 main，失败时回退目标）
  --no-migrate       跳过数据库迁移
  --skip-install     跳过依赖安装
  --skip-health      跳过健康检查
  --dry-run          只打印将执行的命令，不碰文件
EOF
}

valid_branch() {
  case "$1" in
    ""|*[!A-Za-z0-9._/-]*) return 1 ;;
  esac
  case "$1" in
    *..*|*//*|/*|*/|.*|-) return 1 ;;
  esac
  return 0
}

run_cmd() {
  local dir="$1"
  shift
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] (cd $dir && $*)"
    return 0
  fi
  ( cd "$dir" && "$@" )
}

run_shell() {
  local dir="$1" cmd="$2"
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] (cd $dir && $cmd)"
    return 0
  fi
  ( cd "$dir" && bash -c "$cmd" )
}

as_root() {
  if [ "$(id -u)" = "0" ]; then
    "$@"
  elif [ "$SUDO_OK" = "yes" ]; then
    sudo -n "$@"
  else
    fail "需要 root 或免密 sudo：$*"
    return 1
  fi
}

git_at() { git -C "$1" "${@:2}"; }
git_head() { git_at "$1" rev-parse --short=8 HEAD 2>/dev/null || true; }
git_branch() { git_at "$1" rev-parse --abbrev-ref HEAD 2>/dev/null || true; }

# 目录是否在 git 仓库里：不要求目录自己带 .git，子目录直接向上找仓库根即可
in_git_repo() { [ -n "$(git -C "$1" rev-parse --show-toplevel 2>/dev/null || true)" ]; }

# 早期有人在 backend/、frontend/ 里手工放 .git 符号链接，只为骗过本脚本原来的
# "$dir/.git" 判断。git 会把这个子目录当成独立仓库根：status 里整棵树显示为已删除，
# reset --hard 会把所有文件还原进子目录——重复目录就是这么长出来的。这里顺手修掉。
repair_repo_link() {
  local dir="$1" target
  [ -L "$dir/.git" ] || return 0
  target="$(readlink "$dir/.git" 2>/dev/null || true)"
  if [ "$DRY_RUN" = "1" ]; then
    warn "[dry-run] 将移除 $dir/.git（指向 $target 的符号链接，会被误判为独立仓库）"
    return 0
  fi
  rm -f "$dir/.git" 2>/dev/null || return 0
  warn "$dir/.git 是指向 $target 的符号链接（会被误判为独立仓库），已移除；改用上级仓库 $COLLAB_ROOT"
}

# --------------------------------------------------------------------------- #
# 仓库属主自愈
#
# 只要有人用 root（管理员手工操作、旧脚本、第三方工具）在这个仓库里跑过一次
# git，.git/objects、.git/refs 下就会留下 root 属主的目录；之后部署用户执行
# git fetch 必然报 "insufficient permission for adding an object"，日志看起来
# 却像网络或 GitHub 侧的问题。部署用户由 bootstrap 配了免密 sudo，这里直接
# 修好再继续，正常用户不该看到这类失败。
# --------------------------------------------------------------------------- #
repo_bad_owner() {
  find "$1" -maxdepth 2 \( ! -user "$(id -un)" -o ! -writable \) -print -quit 2>/dev/null || true
}

repair_repo_owner() {
  local dir="$1" repo_root git_dir bad
  local -a as_root=()
  git_dir="$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null || true)"
  repo_root="$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null || true)"
  [ -n "$git_dir" ] || return 0
  bad="$(repo_bad_owner "$git_dir")"
  [ -n "$bad" ] || return 0
  say "[fix] 仓库存在其他属主/不可写条目：$bad"
  if [ "$DRY_RUN" = "1" ]; then
    warn "[dry-run] 将把 git 数据与已跟踪文件改属 $(id -un)"
    return 0
  fi
  if [ "$(id -u)" != "0" ]; then
    if sudo -n true >/dev/null 2>&1; then
      as_root=(sudo -n)
    else
      warn "当前用户 $(id -un) 没有免密 sudo，无法自动修复仓库属主"
      return 1
    fi
  fi
  "${as_root[@]}" chown -R "$(id -un):$(id -gn)" "$git_dir" || return 1
  # 工作区只修 git 跟踪的文件，不动 uploads、logs 等运行时数据
  ( cd "$repo_root" && git ls-files -z | xargs -0 -r "${as_root[@]}" chown "$(id -un):$(id -gn)" ) || true
  bad="$(repo_bad_owner "$git_dir")"
  if [ -n "$bad" ]; then
    warn "属主修复后仍不可写：$bad"
    return 1
  fi
  say "[fix] 仓库属主已修复为 $(id -un)"
  return 0
}

# --------------------------------------------------------------------------- #
# 环境识别
# --------------------------------------------------------------------------- #
detect_env() {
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

  if [ "$(id -u)" = "0" ]; then
    SUDO_OK=yes
  elif sudo -n true >/dev/null 2>&1; then
    SUDO_OK=yes
  fi

  CLOUD="$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true)"
  [ -z "$CLOUD" ] && CLOUD="$(cat /sys/class/dmi/id/product_name 2>/dev/null || true)"
  [ -z "$CLOUD" ] && CLOUD="unknown"

  # Node：非登录 shell 往往没有 nvm 的 PATH，这里做一次兜底解析
  NODE_BIN="$(command -v node 2>/dev/null || true)"
  NPM_BIN="$(command -v npm 2>/dev/null || true)"
  if [ -z "$NODE_BIN" ]; then
    for candidate in /usr/local/bin/node /usr/bin/node /opt/homebrew/bin/node; do
      if [ -x "$candidate" ]; then NODE_BIN="$candidate"; break; fi
    done
  fi
  if [ -z "$NODE_BIN" ] && [ -s "$HOME/.nvm/nvm.sh" ]; then
    # shellcheck disable=SC1090
    . "$HOME/.nvm/nvm.sh" >/dev/null 2>&1 || true
    NODE_BIN="$(command -v node 2>/dev/null || true)"
    NPM_BIN="$(command -v npm 2>/dev/null || true)"
  fi

  if [ -z "$PKG_RUNNER" ]; then
    if [ -n "$NPM_BIN" ] && [ -f "$FRONTEND_DIR/pnpm-lock.yaml" ] && command -v pnpm >/dev/null 2>&1; then
      PKG_RUNNER="pnpm"
    elif [ -f "$FRONTEND_DIR/yarn.lock" ] && command -v yarn >/dev/null 2>&1; then
      PKG_RUNNER="yarn"
    elif [ -f "$FRONTEND_DIR/package-lock.json" ] && [ -n "$NPM_BIN" ]; then
      PKG_RUNNER="npm-ci"
    else
      PKG_RUNNER="npm"
    fi
  fi

  if [ -z "$PYTHON_BIN" ]; then
    if [ -x "$BACKEND_DIR/.venv/bin/python" ]; then
      PYTHON_BIN="$BACKEND_DIR/.venv/bin/python"
      PIP_BIN="$BACKEND_DIR/.venv/bin/pip"
    else
      PYTHON_BIN="$(command -v python3 2>/dev/null || true)"
      PIP_BIN=""
    fi
  fi
}

install_packages() {
  local packages="$1" runner=""
  [ -z "$packages" ] && return 0
  if [ "$(id -u)" = "0" ]; then
    runner=""
  elif [ "$SUDO_OK" = "yes" ]; then
    runner="sudo -n"
  else
    fail "需要 root 或免密 sudo 才能安装：$packages"
    return 1
  fi
  case "$PM" in
    apt-get)
      $runner apt-get update -y >/dev/null 2>&1 || true
      $runner apt-get install -y $packages ;;
    dnf|yum)
      $runner "$PM" install -y $packages ;;
    apk)
      $runner apk add $packages ;;
    zypper)
      $runner zypper --non-interactive install $packages ;;
    *) return 1 ;;
  esac
}

# --------------------------------------------------------------------------- #
# doctor / status
# --------------------------------------------------------------------------- #
doctor() {
  detect_env
  step "系统与云厂商"
  say "OS       : $OS_NAME ($OS_ID ${OS_LIKE})"
  say "内核     : $(uname -sr) / $(uname -m)"
  say "云厂商   : $CLOUD"
  say "包管理器 : $PM"
  say "服务管理 : $INIT_SYSTEM"
  say "sudo     : $SUDO_OK"

  step "依赖"
  say "git      : $(git --version 2>/dev/null || echo missing)"
  say "目标     : ${DEPLOY_TARGET:-default}"
  say "后端目录 : $BACKEND_DIR"
  say "前端目录 : $FRONTEND_DIR"
  say "Web 根目录: $WEB_ROOT"
  say "python   : $([ -n "$PYTHON_BIN" ] && "$PYTHON_BIN" -V 2>&1 || echo missing) ($PYTHON_BIN)"
  say "venv     : $([ -x "$BACKEND_DIR/.venv/bin/python" ] && echo "$BACKEND_DIR/.venv" || echo missing)"
  say "node     : $([ -n "$NODE_BIN" ] && "$NODE_BIN" -v || echo missing)"
  say "npm      : $([ -n "$NPM_BIN" ] && "$NPM_BIN" -v || echo missing)"
  say "前端包管理器: $PKG_RUNNER"
  if command -v nginx >/dev/null 2>&1; then
    say "nginx    : $(nginx -v 2>&1)"
  else
    say "nginx    : missing"
  fi
  say "mysqldump: $(command -v mysqldump || echo missing)"
  say "curl/wget: $(command -v curl || command -v wget || echo missing)"
  say "软件源   : $COLLAB_MIRROR（pip=${PIP_INDEX_URL:-官方}，npm=${NPM_REGISTRY:-官方}）"

  step "服务与磁盘"
  say "服务名   : $SERVICE_NAME ($INIT_SYSTEM)"
  if [ "$INIT_SYSTEM" = "systemd" ]; then
    say "状态     : $(systemctl is-active "$SERVICE_NAME" 2>/dev/null || echo unknown)"
  elif [ "$INIT_SYSTEM" = "openrc" ]; then
    say "状态     : $(rc-service "$SERVICE_NAME" status 2>&1 | head -1 || echo unknown)"
  fi
  say "根分区   : $(df -h / 2>/dev/null | tail -1)"
  say "内存     : $(free -m 2>/dev/null | awk '/Mem:/{print $2" MB"}' || echo unknown)"

  if [ "$INSTALL_DEPS" = "1" ]; then
    step "安装缺失依赖"
    local missing=""
    command -v git >/dev/null 2>&1 || missing="$missing git"
    command -v python3 >/dev/null 2>&1 || missing="$missing python3"
    command -v nginx >/dev/null 2>&1 || missing="$missing nginx"
    if [ -z "$missing" ]; then
      say "[skip] 基础依赖齐全"
    else
      say "将安装：$missing（包管理器 $PM）"
      if [ "$DRY_RUN" = "1" ]; then
        say "[dry-run] $PM install$missing"
      else
        install_packages "$missing" || fail "安装失败，请手工执行"
      fi
    fi
    if [ -z "$NODE_BIN" ]; then
      warn "Node.js 未安装，请按发行版官方源安装 20.x（不自动装，避免覆盖系统包）"
      case "$PM" in
        apt-get) say "  curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash - && sudo apt-get install -y nodejs" ;;
        dnf|yum) say "  sudo $PM module install -y nodejs:20" ;;
        apk) say "  sudo apk add nodejs npm" ;;
      esac
    fi
  fi
}

show_status() {
  detect_env
  step "协作平台部署状态"
  say "系统     : $OS_NAME / $PM / $INIT_SYSTEM"
  if ! in_git_repo "$COLLAB_ROOT"; then
    say "代码仓库 : 未检出（用初始化脚本 --repo 克隆，或检查 $COLLAB_ROOT 的属主）"
    say ""
  else
    # 仓库状态统一按工作区根目录统计：把子目录当仓库根会算出一堆假的"已删除"文件
    say "仓库     : $COLLAB_ROOT"
    say "分支     : $(git_branch "$COLLAB_ROOT")"
    say "提交     : $(git_head "$COLLAB_ROOT") $(git_at "$COLLAB_ROOT" log -1 --pretty=%s 2>/dev/null || true)"
    say "远端     : $(git_at "$COLLAB_ROOT" remote get-url origin 2>/dev/null || echo '-')"
    say "改动     : $(git_at "$COLLAB_ROOT" status --porcelain | wc -l) 个文件"
    say ""
  fi
  for dir in "$FRONTEND_DIR" "$BACKEND_DIR"; do
    [ -d "$dir" ] || continue
    if [ -L "$dir/.git" ]; then
      warn "$dir/.git 是指向 $(readlink "$dir/.git" 2>/dev/null) 的符号链接，会被误判为独立仓库；下次发版会自动移除"
    fi
  done
  say "前端产物 : $WEB_ROOT ($(du -sh "$WEB_ROOT" 2>/dev/null | cut -f1 || echo '-'))"
  if [ "$INIT_SYSTEM" = "systemd" ]; then
    say "后端服务 : $(systemctl is-active "$SERVICE_NAME" 2>/dev/null || echo unknown)"
  fi
  say "备份目录 : $BACKUP_ROOT"
}

# --------------------------------------------------------------------------- #
# 发布步骤
# --------------------------------------------------------------------------- #
snapshot_code() {
  local dir="$1" tag="$2"
  [ "$DRY_RUN" = "1" ] && return 0
  in_git_repo "$dir" || return 0
  mkdir -p "$BACKUP_DIR/$tag"
  git_branch "$dir" > "$BACKUP_DIR/$tag/branch.txt" || true
  git_at "$dir" rev-parse HEAD > "$BACKUP_DIR/$tag/commit.txt" 2>/dev/null || true
  git_at "$dir" diff > "$BACKUP_DIR/$tag/local.patch" 2>/dev/null || true
  say "[backup] 代码快照 $tag → $BACKUP_DIR/$tag"
}

# 每次 fetch 限时 + 重试：网络半死不活时 git 会一直等，平台只能看着流水线不动
git_fetch() {
  local dir="$1" attempt=1 guard=""
  command -v timeout >/dev/null 2>&1 && guard="timeout $GIT_FETCH_TIMEOUT"
  while [ "$attempt" -le "$GIT_FETCH_ATTEMPTS" ]; do
    # shellcheck disable=SC2086 - guard 需要按空格拆成命令前缀
    if run_cmd "$dir" $guard git fetch --prune origin; then
      return 0
    fi
    [ "$DRY_RUN" = "1" ] && return 0
    if [ "$attempt" -lt "$GIT_FETCH_ATTEMPTS" ]; then
      warn "git fetch 第 $attempt/$GIT_FETCH_ATTEMPTS 次失败，$((attempt * 3)) 秒后重试"
      sleep $((attempt * 3))
    fi
    attempt=$((attempt + 1))
  done
  return 1
}

git_pull() {
  local dir="$1" branch="$2"
  step "拉取代码：$dir @ $branch"
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] (cd $dir && git fetch --prune origin && git checkout -B $branch origin/$branch && git reset --hard origin/$branch)"
    return 0
  fi
  repair_repo_link "$dir"
  if ! in_git_repo "$dir"; then
    fail "$dir 不在 git 仓库内；请用初始化脚本（--repo）克隆，或检查代码目录属主"
    return 1
  fi
  if ! repair_repo_owner "$dir"; then
    fail "代码仓库属主异常且无法自动修复（$(id -un) 缺少免密 sudo）；请用平台管理员账号重跑或联系运维"
    return 1
  fi
  export GIT_TERMINAL_PROMPT=0
  export GIT_HTTP_LOW_SPEED_LIMIT="${GIT_HTTP_LOW_SPEED_LIMIT:-1000}"
  export GIT_HTTP_LOW_SPEED_TIME="${GIT_HTTP_LOW_SPEED_TIME:-30}"
  if ! git_fetch "$dir"; then
    # 属主被 root 改过的对象/引用同样报 "insufficient permission ... .git/objects"，
    # 跟网络不通区分开，否则排障会一直往 GitHub 侧找
    local repo_root git_dir bad
    repo_root=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null || true)
    git_dir=$(git -C "$dir" rev-parse --absolute-git-dir 2>/dev/null || true)
    bad=$(find "${git_dir:-$dir}" -maxdepth 2 \( ! -user "$(id -un)" -o ! -writable \) -print -quit 2>/dev/null || true)
    if [ -n "$bad" ]; then
      fail "git fetch 失败：$bad 属主不是 $(id -un) 或不可写；执行 sudo chown -R $(id -un): ${repo_root:-$dir} 后重试"
    else
      fail "git fetch 失败：服务器到 GitHub 不通；可改用 SSH 部署密钥或镜像代理"
    fi
    return 1
  fi
  if ! git_at "$dir" rev-parse --verify "origin/$branch" >/dev/null 2>&1; then
    fail "远端没有分支 $branch"
    return 1
  fi
  run_cmd "$dir" git checkout -B "$branch" "origin/$branch" || { fail "切分支失败"; return 1; }
  run_cmd "$dir" git reset --hard "origin/$branch" || { fail "对齐远端失败"; return 1; }
  say "当前提交：$(git_head "$dir")"
}

install_frontend() {
  local dir="$1"
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 前端依赖安装（${FRONTEND_INSTALL_CMD:-按锁文件选择 $PKG_RUNNER}）"
    return 0
  fi
  if [ -n "${FRONTEND_INSTALL_CMD:-}" ]; then
    step "安装前端依赖（自定义命令）"
    run_shell "$dir" "$FRONTEND_INSTALL_CMD" || { fail "前端依赖安装失败"; return 1; }
    return 0
  fi
  step "安装前端依赖（$PKG_RUNNER）"
  if [ -d "$dir/node_modules" ] && [ -z "$(git_at "$dir" diff --name-only HEAD~1 -- package-lock.json pnpm-lock.yaml yarn.lock 2>/dev/null)" ]; then
    say "[skip] 锁文件未变化，复用 node_modules"
    return 0
  fi
  local reg_args=""
  [ -n "$NPM_REGISTRY" ] && reg_args="--registry $NPM_REGISTRY"
  case "$PKG_RUNNER" in
    pnpm) run_cmd "$dir" pnpm install --frozen-lockfile $reg_args || run_cmd "$dir" pnpm install $reg_args ;;
    yarn) run_cmd "$dir" yarn install --frozen-lockfile || run_cmd "$dir" yarn install ;;
    npm-ci) run_cmd "$dir" npm ci $reg_args || run_cmd "$dir" npm install $reg_args ;;
    *) run_cmd "$dir" npm install $reg_args ;;
  esac
}

build_frontend() {
  local dir="$1" branch="$2"
  local dist_dir="${FRONTEND_DIST_DIR:-dist}"
  step "构建前端"
  if [ -n "${FRONTEND_BUILD_CMD:-}" ]; then
    run_shell "$dir" "$FRONTEND_BUILD_CMD" || { fail "自定义前端构建失败"; return 1; }
  else
    if [ "$DRY_RUN" != "1" ]; then
      [ -n "$NODE_BIN" ] || { fail "找不到 node，请先安装 Node.js 20+"; return 1; }
    fi
    case "$PKG_RUNNER" in
      pnpm) run_cmd "$dir" pnpm run build || { fail "pnpm build 失败"; return 1; } ;;
      yarn) run_cmd "$dir" yarn build || { fail "yarn build 失败"; return 1; } ;;
      *) run_cmd "$dir" npm run build || { fail "npm run build 失败"; return 1; } ;;
    esac
  fi
  if [ "$DRY_RUN" != "1" ] && [ ! -f "$dir/$dist_dir/index.html" ]; then
    fail "构建产物缺少 $dist_dir/index.html"
    return 1
  fi
  if [ "$DRY_RUN" != "1" ]; then
    {
      printf '%s\n' "$branch"
      printf '%s\n' "$(git_head "$dir")"
      date '+%Y-%m-%d %H:%M:%S'
    } > "$dir/dist/.deploy-version"
    step "发布前端产物 → $WEB_ROOT"
    mkdir -p "$WEB_ROOT"
    rsync -a --delete "$dir/dist/" "$WEB_ROOT/" || { fail "同步 dist 失败"; return 1; }
    if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce 2>/dev/null)" = "Enforcing" ]; then
      command -v restorecon >/dev/null 2>&1 && as_root restorecon -R "$WEB_ROOT" || true
    fi
  fi
}

install_backend() {
  local dir="$1"
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 后端依赖安装（${BACKEND_INSTALL_CMD:-${PYTHON_BIN:-python3} -m pip install -r requirements.txt}）"
    return 0
  fi
  if [ -n "${BACKEND_INSTALL_CMD:-}" ]; then
    step "安装后端依赖（自定义命令）"
    run_shell "$dir" "$BACKEND_INSTALL_CMD" || { fail "后端依赖安装失败"; return 1; }
    return 0
  fi
  step "安装后端依赖"
  if [ -z "$PYTHON_BIN" ]; then
    fail "找不到 python3，请先安装"
    return 1
  fi
  if [ -z "$PIP_BIN" ]; then
    if "$PYTHON_BIN" -m pip --version >/dev/null 2>&1; then
      if [ -n "$PIP_INDEX_URL" ]; then
        run_cmd "$dir" "$PYTHON_BIN" -m pip install -i "$PIP_INDEX_URL" -r requirements.txt || { fail "pip install 失败"; return 1; }
      else
        run_cmd "$dir" "$PYTHON_BIN" -m pip install -r requirements.txt || { fail "pip install 失败"; return 1; }
      fi
      return 0
    fi
    fail "找不到 pip，请创建 venv 或安装 python3-pip"
    return 1
  fi
  if [ -n "$PIP_INDEX_URL" ]; then
    run_cmd "$dir" "$PIP_BIN" install -i "$PIP_INDEX_URL" -r requirements.txt || { fail "pip install 失败"; return 1; }
  else
    run_cmd "$dir" "$PIP_BIN" install -r requirements.txt || { fail "pip install 失败"; return 1; }
  fi
}

backup_database() {
  step "备份数据库 $DB_NAME"
  command -v mysqldump >/dev/null 2>&1 || { warn "服务器没有 mysqldump，跳过备份（迁移前请自行确认）"; return 0; }
  mkdir -p "$BACKUP_DIR/db"
  local out="$BACKUP_DIR/db/$DB_NAME.sql"
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] mysqldump $DB_NAME > $out"
    return 0
  fi
  MYSQL_PWD="$DB_PASSWORD" mysqldump \
    -h"$DB_HOST" -P"$DB_PORT" -u"$DB_USER" \
    --single-transaction --routines --events "$DB_NAME" > "$out" \
    || { warn "数据库备份失败，继续部署但请人工确认"; return 0; }
  say "[backup] $out ($(du -sh "$out" | cut -f1))"
}

# 后端 management 命令需要服务的环境变量（数据库连接、密钥）。SSH 会话里默认没有，
# 之前 showmigrations 连不上库却静默失败，被误判成"没有待执行迁移"，迁移就这样被跳过了。
load_backend_env() {
  local f="${COLLAB_ENV_FILE:-/etc/collab/collab.env}"
  [ -r "$f" ] || { warn "找不到后端环境文件 $f，迁移可能因数据库连接失败"; return 0; }
  set -a
  # shellcheck disable=SC1090
  . "$f"
  set +a
}

migrate_backend() {
  local dir="$1" plan plan_out
  step "数据库迁移"
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 检查迁移计划并按需执行 migrate / collectstatic"
    return 0
  fi
  if [ -n "${MIGRATE_CMD:-}" ]; then
    run_shell "$dir" "$MIGRATE_CMD" || { fail "自定义迁移命令失败"; return 1; }
    if [ "${SKIP_COLLECTSTATIC:-0}" != "1" ]; then
      run_shell "$dir" "${COLLECTSTATIC_CMD:-$PYTHON_BIN manage.py collectstatic --noinput}" || { fail "collectstatic 失败"; return 1; }
    fi
    return 0
  fi
  [ -n "$PYTHON_BIN" ] || { fail "找不到 python3，无法执行迁移"; return 1; }
  load_backend_env
  if ! plan_out="$( cd "$dir" && "$PYTHON_BIN" manage.py showmigrations --plan 2>&1 )"; then
    fail "读取迁移计划失败（环境变量或数据库连接异常）：$(printf '%s' "$plan_out" | tail -2 | tr '\n' ' ')"
    return 1
  fi
  plan="$(printf '%s\n' "$plan_out" | grep '^\[ \]' || true)"
  if [ -z "$plan" ]; then
    say "[skip] 没有待执行迁移"
  else
    backup_database
    run_cmd "$dir" "$PYTHON_BIN" manage.py migrate --noinput || { fail "migrate 失败"; return 1; }
  fi
  # 静态文件每次都要收集：前端模板/后台静态可能变了但迁移没变
  run_cmd "$dir" "$PYTHON_BIN" manage.py collectstatic --noinput || { fail "collectstatic 失败"; return 1; }
}

restart_backend() {
  step "重启后端服务 $SERVICE_NAME（$INIT_SYSTEM）"
  if [ -n "${RESTART_CMD:-}" ]; then
    run_shell "$BACKEND_DIR" "$RESTART_CMD" || { fail "自定义重启命令失败"; return 1; }
    say "[info] 服务已重载"
    return 0
  fi
  if [ "$DRY_RUN" = "1" ]; then
    say "[dry-run] 重启 $SERVICE_NAME"
    return 0
  fi
  case "$INIT_SYSTEM" in
    systemd)
      as_root systemctl reload "$SERVICE_NAME" 2>/dev/null \
        || as_root systemctl restart "$SERVICE_NAME" \
        || { fail "systemd 重载失败"; return 1; } ;;
    openrc)
      as_root rc-service "$SERVICE_NAME" restart || { fail "rc-service 重启失败"; return 1; } ;;
    supervisor)
      as_root supervisorctl restart "$SERVICE_NAME" || { fail "supervisorctl 重启失败"; return 1; } ;;
    *)
      fail "没有可用的服务管理器；请手工重启后端，或安装 systemd/supervisor"
      return 1 ;;
  esac
  say "[info] 服务已重载"
}

health_check() {
  local label="$1" url="$2"
  [ "$SKIP_HEALTH" = "1" ] && { say "[skip] 健康检查已关闭"; return 0; }
  [ "$DRY_RUN" = "1" ] && { say "[dry-run] 跳过健康检查 $url"; return 0; }
  step "健康检查 $label：$url"
  local i code
  for i in $(seq 1 "$HEALTH_ATTEMPTS"); do
    if command -v curl >/dev/null 2>&1; then
      code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$url" || echo 000)"
    elif command -v wget >/dev/null 2>&1; then
      code="$(wget -q -S -O /dev/null --timeout=5 "$url" 2>&1 | awk '/HTTP\//{print $2; exit}' || echo 000)"
    else
      warn "没有 curl 或 wget，跳过健康检查"
      return 0
    fi
    if [ "$code" -ge 200 ] 2>/dev/null && [ "$code" -lt 500 ]; then
      say "[ok] 返回 $code"
      return 0
    fi
    say "[wait] 第 $i 次返回 $code，${HEALTH_INTERVAL}s 后重试"
    sleep "$HEALTH_INTERVAL"
  done
  fail "健康检查失败（最后一次 $code）"
  return 1
}

snapshot_dist() {
  [ "$DRY_RUN" = "1" ] && return 0
  [ -d "$WEB_ROOT" ] || return 0
  mkdir -p "$BACKUP_DIR"
  tar -czf "$BACKUP_DIR/dist.tar.gz" -C "$WEB_ROOT" . 2>/dev/null \
    && say "[backup] 前端产物快照 → $BACKUP_DIR/dist.tar.gz"
}

restore_snapshot() {
  local tag="$1" dir="$2"
  [ -f "$BACKUP_DIR/$tag/commit.txt" ] || return 0
  local commit
  commit="$(cat "$BACKUP_DIR/$tag/commit.txt")"
  step "回退代码：$dir → $commit"
  run_cmd "$dir" git reset --hard "$commit" || warn "代码回退失败"
}

deploy_frontend() {
  local branch="$1"
  step "发布前端分支 $branch"
  snapshot_code "$FRONTEND_DIR" frontend
  snapshot_dist
  git_pull "$FRONTEND_DIR" "$branch" || return 1
  [ "$SKIP_INSTALL" = "1" ] || install_frontend "$FRONTEND_DIR" || return 1
  build_frontend "$FRONTEND_DIR" "$branch" || return 1
  health_check "前端" "$FRONTEND_HEALTH_URL" || return 1
}

deploy_backend() {
  local branch="$1"
  step "发布后端分支 $branch"
  snapshot_code "$BACKEND_DIR" backend
  git_pull "$BACKEND_DIR" "$branch" || return 1
  [ "$SKIP_INSTALL" = "1" ] || install_backend "$BACKEND_DIR" || return 1
  if [ "$NO_MIGRATE" = "1" ]; then
    say "[skip] --no-migrate：跳过迁移与备份"
  else
    migrate_backend "$BACKEND_DIR" || return 1
  fi
  restart_backend || return 1
  health_check "后端" "$BACKEND_HEALTH_URL" || return 1
}

rollback() {
  local component="$1"
  step "开始回退"
  if [ "$component" = "frontend" ] || [ "$component" = "all" ]; then
    if [ -f "$BACKUP_DIR/dist.tar.gz" ]; then
      [ "$DRY_RUN" = "1" ] || tar -xzf "$BACKUP_DIR/dist.tar.gz" -C "$WEB_ROOT"
      say "[rollback] 前端产物已还原"
    else
      warn "没有前端产物快照，跳过"
    fi
    restore_snapshot frontend "$FRONTEND_DIR"
  fi
  if [ "$component" = "backend" ] || [ "$component" = "all" ]; then
    restore_snapshot backend "$BACKEND_DIR"
    restart_backend || warn "回退后重启服务失败"
  fi
  say "[rollback] 数据库不会自动回滚；备份在 $BACKUP_DIR/db/（如果有）"
}

# --------------------------------------------------------------------------- #
# 参数解析
# --------------------------------------------------------------------------- #
[ $# -eq 0 ] && { usage; exit 2; }

case "$1" in
  doctor) COMPONENT="doctor"; shift ;;
  status) detect_env; show_status; exit $? ;;
  capabilities|--capabilities) COMPONENT="capabilities"; shift ;;
  frontend|backend|all) COMPONENT="$1"; shift ;;
  -h|--help|help) usage; exit 0 ;;
  *) usage; exit 2 ;;
esac

while [ $# -gt 0 ]; do
  case "$1" in
    --target|--target-conf|--config)
      [ $# -ge 2 ] || { printf '[error] 参数 %s 缺少取值\n' "$1" >&2; exit 2; }
      shift 2 ;;
    --target=*|--target-conf=*|--config=*) shift ;;
    --branch)
      [ $# -ge 2 ] || { printf '[error] 参数 %s 缺少取值\n' "$1" >&2; exit 2; }
      BRANCH="${2:-}"; shift 2 ;;
    --stable)
      [ $# -ge 2 ] || { printf '[error] 参数 %s 缺少取值\n' "$1" >&2; exit 2; }
      STABLE_BRANCH="${2:-main}"; shift 2 ;;
    --no-migrate) NO_MIGRATE=1; shift ;;
    --skip-install) SKIP_INSTALL=1; shift ;;
    --skip-health) SKIP_HEALTH=1; shift ;;
    --install) INSTALL_DEPS=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) fail "未知参数：$1"; usage; exit 2 ;;
  esac
done

if [ "$COMPONENT" = "capabilities" ]; then
  say "{\"engine\":\"builtin\",\"target\":\"$DEPLOY_TARGET\",\"manages_git\":true,\"manages_rollback\":true,\"manages_health_check\":true,\"health_url_from\":\"config\"}"
  exit 0
fi

detect_env

if [ "$COMPONENT" = "doctor" ]; then
  doctor
  exit 0
fi

BRANCH="${BRANCH:-$STABLE_BRANCH}"
valid_branch "$BRANCH" || { fail "分支名不合法：$BRANCH"; exit 2; }
valid_branch "$STABLE_BRANCH" || { fail "稳定分支名不合法：$STABLE_BRANCH"; exit 2; }

say "部署组件 : $COMPONENT"
say "目标分支 : $BRANCH（失败回退 $STABLE_BRANCH）"
say "执行时间 : $(date '+%Y-%m-%d %H:%M:%S')"
say "系统环境 : $OS_NAME / $PM / $INIT_SYSTEM"
say "备份目录 : $BACKUP_DIR"

case "$COMPONENT" in
  frontend) deploy_frontend "$BRANCH" || FAILED=1 ;;
  backend)  deploy_backend  "$BRANCH" || FAILED=1 ;;
  all)
    deploy_backend "$BRANCH" || FAILED=1
    [ "$FAILED" = "1" ] || { deploy_frontend "$BRANCH" || FAILED=1; }
    ;;
esac

if [ "$FAILED" = "1" ]; then
  warn "发布失败，按快照回退"
  rollback "$COMPONENT"
  if [ "$BRANCH" != "$STABLE_BRANCH" ] && [ "$DRY_RUN" != "1" ]; then
    warn "联调分支失败：尝试重新发布稳定分支 $STABLE_BRANCH"
    case "$COMPONENT" in
      frontend) deploy_frontend "$STABLE_BRANCH" || warn "稳定分支重发布也失败" ;;
      backend)  deploy_backend  "$STABLE_BRANCH" || warn "稳定分支重发布也失败" ;;
      all)
        deploy_backend "$STABLE_BRANCH" || warn "稳定分支后端重发布失败"
        deploy_frontend "$STABLE_BRANCH" || warn "稳定分支前端重发布失败"
        ;;
    esac
  fi
  say ""
  say "部署结束：FAILED"
  exit 1
fi

say ""
say "部署结束：SUCCESS"
say "备份目录：$BACKUP_DIR"
exit 0
