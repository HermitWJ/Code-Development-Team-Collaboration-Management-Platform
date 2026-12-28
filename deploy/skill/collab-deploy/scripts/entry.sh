#!/usr/bin/env bash
# managed-by: collab-platform
# 平台下发的薄分发器：统一对外契约，内部转发到平台内置引擎或项目自带引擎。
#
# 目录约定（默认与入口同目录）：
#   deploy.sh                     本分发器
#   deploy.conf                   全局模式配置（ENGINE / PLATFORM_ENGINE / CUSTOM_ENGINE ...）
#   targets/<name>.conf           单个部署目标的拓扑配置
#   .collab/engine/scripts/deploy.sh  平台托管的内置引擎（只读同步，不占用自定义路径）

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ENTRY_CONF="${DEPLOY_ENTRY_CONF:-$HERE/deploy.conf}"
if [ -f "$ENTRY_CONF" ]; then
  # shellcheck disable=SC1090
  . "$ENTRY_CONF"
fi

ENGINE="${ENGINE:-builtin}"
PLATFORM_ENGINE="${PLATFORM_ENGINE:-$HERE/.collab/engine/scripts/deploy.sh}"
CUSTOM_ENGINE="${CUSTOM_ENGINE:-}"
CUSTOM_RAW_ARGS="${CUSTOM_RAW_ARGS:-0}"
TARGETS_DIR="${TARGETS_DIR:-$HERE/targets}"
TARGET="${DEPLOY_TARGET:-}"

usage() {
  cat <<'EOF'
用法:
  deploy.sh capabilities [--target <名称>]
  deploy.sh doctor [--target <名称>]
  deploy.sh status [--target <名称>]
  deploy.sh <frontend|backend|all> [--target <名称>] --branch <分支> [其它选项]
EOF
}

if [ $# -eq 0 ]; then
  usage
  exit 2
fi

ACTION="$1"
shift

FORWARD_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --target)
      if [ $# -lt 2 ]; then
        printf '[error] 参数 --target 缺少取值\n' >&2
        exit 2
      fi
      TARGET="$2"
      shift 2
      ;;
    --target=*)
      TARGET="${1#*=}"
      shift
      ;;
    -h|--help|help)
      usage
      exit 0
      ;;
    *)
      FORWARD_ARGS+=("$1")
      shift
      ;;
  esac
done

if [ -n "$TARGET" ]; then
  case "$TARGET" in
    *[!A-Za-z0-9_-]*)
      printf '[error] 非法部署目标名：%s（只允许字母、数字、_、-）\n' "$TARGET" >&2
      exit 2
      ;;
  esac
  TARGET_FILE="$TARGETS_DIR/$TARGET.conf"
  if [ ! -f "$TARGET_FILE" ]; then
    printf '[error] 部署目标配置不存在：%s\n' "$TARGET_FILE" >&2
    exit 2
  fi
  # 目标配置里的路径/服务/SKIP_MIGRATE 等对子引擎与自定义引擎同时生效
  set -a
  # shellcheck disable=SC1090
  . "$TARGET_FILE"
  set +a
fi
export DEPLOY_TARGET="$TARGET"
export DEPLOY_TARGETS_DIR="$TARGETS_DIR"

# 能力标签：供平台判断拉取代码 / 自动回退 / 健康检查等阶段是否需要让位
if [ "$ACTION" = "capabilities" ] || [ "$ACTION" = "--capabilities" ]; then
  if [ -n "${CAPABILITIES_JSON:-}" ]; then
    printf '%s\n' "$CAPABILITIES_JSON"
    exit 0
  fi
  CAP_GIT="${CAP_MANAGES_GIT:-true}"
  CAP_ROLLBACK="${CAP_MANAGES_ROLLBACK:-true}"
  CAP_HEALTH="${CAP_MANAGES_HEALTH_CHECK:-true}"
  if [ "$ENGINE" = "custom" ] && [ -z "${CAPABILITIES_JSON:-}" ] && [ "${CAP_CUSTOM_DEFAULTS:-0}" != "1" ]; then
    # 自定义引擎默认只声明明确配置的能力，避免误关平台保护阶段
    CAP_GIT="${CAP_MANAGES_GIT:-false}"
    CAP_ROLLBACK="${CAP_MANAGES_ROLLBACK:-false}"
    CAP_HEALTH="${CAP_MANAGES_HEALTH_CHECK:-false}"
  fi
  printf '{"engine":"%s","target":"%s","manages_git":%s,"manages_rollback":%s,"manages_health_check":%s,"health_url_from":"%s"}\n' \
    "$ENGINE" "$TARGET" "$CAP_GIT" "$CAP_ROLLBACK" "$CAP_HEALTH" "${HEALTH_URL_FROM:-config}"
  exit 0
fi

if [ "$ENGINE" = "custom" ]; then
  if [ -z "$CUSTOM_ENGINE" ] || [ ! -f "$CUSTOM_ENGINE" ]; then
    printf '[error] 自定义部署引擎不存在：%s\n' "${CUSTOM_ENGINE:-未配置}" >&2
    exit 2
  fi
  if [ "$CUSTOM_RAW_ARGS" = "1" ]; then
    exec bash "$CUSTOM_ENGINE" "$ACTION" ${FORWARD_ARGS[@]+"${FORWARD_ARGS[@]}"}
  fi
  # 把标准契约里的 --target 翻译成目标配置里的自定义参数（如 NKY 的 new/old 位置参数）
  EXTRA_ARGS="${TARGET_ENGINE_ARGS:-}"
  case "$ACTION" in
    frontend|backend|all)
      if [ "${SKIP_MIGRATE:-0}" = "1" ]; then
        EXTRA_ARGS="${EXTRA_ARGS:+$EXTRA_ARGS }--no-migrate"
      fi
      ;;
  esac
  if [ -n "$EXTRA_ARGS" ]; then
    # shellcheck disable=SC2086
    exec bash "$CUSTOM_ENGINE" "$ACTION" $EXTRA_ARGS ${FORWARD_ARGS[@]+"${FORWARD_ARGS[@]}"}
  fi
  exec bash "$CUSTOM_ENGINE" "$ACTION" ${FORWARD_ARGS[@]+"${FORWARD_ARGS[@]}"}
fi

if [ ! -f "$PLATFORM_ENGINE" ]; then
  printf '[error] 平台部署引擎不存在：%s（请重新下发部署脚本）\n' "$PLATFORM_ENGINE" >&2
  exit 2
fi
TARGET_ARGS=()
if [ -n "$TARGET" ]; then
  TARGET_ARGS=(--target "$TARGET")
fi
exec bash "$PLATFORM_ENGINE" "$ACTION" \
  ${TARGET_ARGS[@]+"${TARGET_ARGS[@]}"} \
  ${FORWARD_ARGS[@]+"${FORWARD_ARGS[@]}"}
