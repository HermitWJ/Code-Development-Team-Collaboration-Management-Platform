"""部署脚本下发与预检：只读探测、薄分发器、目标拓扑配置、冲突保护与回滚。

设计边界：
- 平台托管的内置引擎只写到 ``<deploy_dir>/.collab/engine/scripts/deploy.sh``；
- 对外入口是 ``<deploy_dir>/deploy.sh``（薄分发器），目标配置放 ``<deploy_dir>/targets/<name>.conf``；
- 绝不默认覆盖 ``<deploy_dir>/skill/collab-deploy/scripts/deploy.sh`` 等历史/自定义入口；
- 自定义入口冲突时按 keep / backup / overwrite 处理，所有写入前可备份并支持回滚上一版。
"""

from __future__ import annotations

import json
import re
import shlex
from django.utils import timezone

from apps.delivery.remote import (
    PROBE_SCRIPT,
    RemoteError,
    RemoteShell,
    _parse_probe,
    detect_family,
    local_skill_root,
)

MANAGED_MARKER = "# managed-by: collab-platform"
SEP = "\x1c"

BUILTIN_CAPABILITIES = {
    "manages_git": True,
    "manages_rollback": True,
    "manages_health_check": True,
    "health_url_from": "config",
}
CUSTOM_CAPABILITIES = {
    "manages_git": False,
    "manages_rollback": False,
    "manages_health_check": False,
    "health_url_from": "config",
}

TARGET_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
ARG_TOKEN_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


class DeployScriptError(RemoteError):
    """下发配置或执行错误。"""


class DeployScriptConflict(DeployScriptError):
    """目标路径存在未托管的自定义文件，且策略不允许覆盖。"""


def _q(value):
    return shlex.quote(str(value))


def _abs_path(value, label="路径", required=False):
    text = str(value or "").strip()
    if not text:
        if required:
            raise DeployScriptError(f"{label}不能为空")
        return ""
    if not text.startswith("/") or ".." in text.split("/"):
        raise DeployScriptError(f"{label}必须是绝对路径且不能包含 ..：{text}")
    if any(ch in text for ch in ("\n", "\r", "\x00")):
        raise DeployScriptError(f"{label}包含非法字符")
    return text.rstrip("/") or "/"


def managed_dir(server):
    return f"{server.deploy_dir.rstrip('/')}/.collab"


def managed_engine_path(server):
    return f"{managed_dir(server)}/engine/scripts/deploy.sh"


def entry_path(server):
    return f"{server.deploy_dir.rstrip('/')}/deploy.sh"


def entry_conf_path(server):
    return f"{server.deploy_dir.rstrip('/')}/deploy.conf"


def targets_dir(server):
    return f"{server.deploy_dir.rstrip('/')}/targets"


def legacy_script_path(server):
    return f"{server.deploy_dir.rstrip('/')}/skill/collab-deploy/scripts/deploy.sh"


def managed_engine_digest():
    import hashlib

    path = local_skill_root() / "scripts" / "deploy.sh"
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _conf_lines(mapping, extra_header=None):
    lines = [MANAGED_MARKER]
    if extra_header:
        lines.append(f"# {extra_header}")
    for key, value in mapping.items():
        if not ENV_KEY_RE.match(str(key)):
            raise DeployScriptError(f"非法配置键：{key}")
        text = str(value if value is not None else "")
        if "\n" in text or "\r" in text or "\x00" in text:
            raise DeployScriptError(f"配置项 {key} 不能包含换行")
        lines.append(f"{key}={_q(text)}")
    return "\n".join(lines) + "\n"


def _slug(value, fallback="default"):
    text = re.sub(r"[^A-Za-z0-9_-]+", "-", str(value or "")).strip("-_")
    text = text[:40]
    return text if text and re.match(r"^[A-Za-z0-9]", text) else fallback


def normalize_target(raw, index=0):
    if not isinstance(raw, dict):
        raise DeployScriptError(f"第 {index + 1} 个部署目标格式不正确")
    root_dir = _abs_path(raw.get("root_dir") or raw.get("work_root"), "代码根目录")
    backend_dir = _abs_path(raw.get("backend_dir"), "后端目录")
    frontend_dir = _abs_path(raw.get("frontend_dir"), "前端目录")
    web_root = _abs_path(raw.get("web_root"), "前端产物目录")
    if not root_dir:
        for candidate in (backend_dir, frontend_dir):
            if candidate:
                root_dir = candidate.rsplit("/", 1)[0] or "/"
                break
    base_name = root_dir.rstrip("/").rsplit("/", 1)[-1] if root_dir else ""
    default_name = _slug(base_name, f"target{index + 1}")
    name = str(raw.get("name") or default_name).strip()
    if not TARGET_NAME_RE.match(name):
        raise DeployScriptError(
            f"目标名「{name}」不合法：只允许字母、数字、_、-，且以字母或数字开头"
        )

    service = str(raw.get("service") or raw.get("service_name") or "").strip()
    if service and not re.match(r"^[A-Za-z0-9@._-]{1,64}$", service):
        raise DeployScriptError(f"目标 {name} 的服务名不合法：{service}")

    python_bin = str(raw.get("python_bin") or "").strip()
    if python_bin.startswith(".") and "/" in python_bin and backend_dir:
        rel_python = python_bin[2:] if python_bin.startswith("./") else python_bin
        python_bin = f"{backend_dir.rstrip('/')}/{rel_python}"

    target_args = str(raw.get("target_args") or raw.get("extra_args") or "").strip()
    for token in target_args.split():
        if not ARG_TOKEN_RE.match(token):
            raise DeployScriptError(f"目标 {name} 的引擎附加参数不合法：{token}")

    frontend_base = str(raw.get("frontend_base") or "/").strip() or "/"
    if not frontend_base.startswith("/"):
        frontend_base = "/" + frontend_base

    return {
        "name": name,
        "root_dir": root_dir,
        "backend_dir": backend_dir,
        "frontend_dir": frontend_dir,
        "web_root": web_root,
        "service": service,
        "health_url": str(raw.get("health_url") or "").strip(),
        "frontend_health_url": str(raw.get("frontend_health_url") or "").strip(),
        "python_bin": python_bin,
        "skip_migrate": bool(raw.get("skip_migrate")),
        "frontend_base": frontend_base,
        "target_args": target_args,
        "env_file": str(raw.get("env_file") or "").strip(),
        "build_cmd": str(raw.get("build_cmd") or "").strip(),
        "restart_cmd": str(raw.get("restart_cmd") or "").strip(),
    }


def target_conf_text(target):
    mapping = {}
    if target["root_dir"]:
        mapping["COLLAB_ROOT"] = target["root_dir"]
    if target["backend_dir"]:
        mapping["BACKEND_DIR"] = target["backend_dir"]
    if target["frontend_dir"]:
        mapping["FRONTEND_DIR"] = target["frontend_dir"]
    if target["web_root"]:
        mapping["WEB_ROOT"] = target["web_root"]
    if target["service"]:
        mapping["SERVICE_NAME"] = target["service"]
    if target["health_url"]:
        mapping["BACKEND_HEALTH_URL"] = target["health_url"]
    mapping["FRONTEND_HEALTH_URL"] = (
        target["frontend_health_url"] or target["health_url"] or ""
    )
    if target["python_bin"]:
        mapping["PYTHON_BIN"] = target["python_bin"]
    mapping["FRONTEND_BASE"] = target["frontend_base"]
    mapping["SKIP_MIGRATE"] = "1" if target["skip_migrate"] else "0"
    mapping["TARGET_ENGINE_ARGS"] = target["target_args"]
    if target["env_file"]:
        mapping["COLLAB_ENV_FILE"] = target["env_file"]
    if target["build_cmd"]:
        mapping["FRONTEND_BUILD_CMD"] = target["build_cmd"]
    if target["restart_cmd"]:
        mapping["RESTART_CMD"] = target["restart_cmd"]
    return _conf_lines(mapping, f"target: {target['name']}")


def capabilities_for_mode(mode, override=None):
    caps = dict(BUILTIN_CAPABILITIES if mode == "builtin" else CUSTOM_CAPABILITIES)
    if isinstance(override, dict):
        for key in ("manages_git", "manages_rollback", "manages_health_check"):
            if key in override:
                caps[key] = bool(override[key])
        if override.get("health_url_from"):
            caps["health_url_from"] = str(override["health_url_from"])[:32]
    return caps


def apply_capabilities(stages, capabilities):
    """按引擎能力返回调整后的 (stages, auto_rollback, notes)，不直接修改入参。"""

    caps = capabilities or {}
    notes = []
    rows = []
    for stage in stages or []:
        row = dict(stage)
        key = str(row.get("key") or "").lower()
        kind = str(row.get("type") or "shell").lower()
        cmd = str(row.get("command") or "")
        is_engine_stage = "{script}" in cmd or "deploy.sh" in cmd
        is_git_dup = bool(
            caps.get("manages_git")
            and not is_engine_stage
            and (key in ("pull", "checkout", "fetch") or cmd.strip().startswith("git "))
        )
        is_health_dup = bool(
            caps.get("manages_health_check")
            and not is_engine_stage
            and (kind == "http" or key == "health")
        )
        yielded = bool(row.get("yielded_by_capability"))
        should_yield = is_git_dup or is_health_dup
        if should_yield and (yielded or row.get("enabled") is not False):
            row["enabled"] = False
            row["yielded_by_capability"] = True
            reason = "部署引擎负责拉取代码" if is_git_dup else "部署引擎负责健康检查"
            notes.append(f"已停用「{row.get('name') or key}」：{reason}")
        elif not should_yield and yielded:
            # 仅恢复「因能力让位而停用」的阶段；用户手动停用的阶段保持 enabled=False
            row["enabled"] = True
            row.pop("yielded_by_capability", None)
            notes.append(f"已恢复「{row.get('name') or key}」：当前引擎不再接管该步骤")
        rows.append(row)
    auto_rollback = None
    if caps.get("manages_rollback"):
        auto_rollback = False
        notes.append("已关闭「失败自动回退生产分支」：部署引擎内置失败回退")
    return rows, auto_rollback, notes


def command_for_target(script_value="{script}", target_name="", scope="all"):
    target_part = f" --target {target_name}" if target_name else ""
    return f"bash {script_value} {scope}{target_part} --branch {{branch}}"


# --------------------------------------------------------------------------- #
# 只读预检
# --------------------------------------------------------------------------- #


def _preflight_script(server, work_root):
    wr = _q(work_root)
    parent = _q(work_root.rstrip("/").rsplit("/", 1)[0] or "/")
    entry = _q(entry_path(server))
    legacy = _q(legacy_script_path(server))
    conf = _q(f"{server.deploy_dir.rstrip('/')}/deploy.conf")
    managed = _q(managed_engine_path(server))

    # 全部命令只读：find/git status/systemctl list-unit-files/sha256sum/curl GET 不落地任何文件
    return PROBE_SCRIPT + f"""
SEP=$(printf '\\034')
get "WORK_ROOT_ARG={work_root}"
PARENT={parent}
WR={wr}
SEEN=""
for CAND_DIR in "$WR" "$PARENT"/*; do
  [ -d "$CAND_DIR" ] || continue
  git -c safe.directory='*' -C "$CAND_DIR" rev-parse --show-toplevel >/dev/null 2>&1 || continue
  CROOT=$(git -c safe.directory='*' -C "$CAND_DIR" rev-parse --show-toplevel 2>/dev/null || true)
  [ -n "$CROOT" ] || continue
  case " $SEEN " in *" $CROOT "*) continue ;; esac
  SEEN="$SEEN $CROOT"
  CREMO=$(git -c safe.directory='*' -C "$CROOT" config --get remote.origin.url 2>/dev/null || true)
  CBR=$(git -c safe.directory='*' -C "$CROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || true)
  CDIRTY=$(git -c safe.directory='*' -C "$CROOT" status --porcelain 2>/dev/null | wc -l | tr -d ' ')
  BDIR=""
  if [ -f "$CROOT/backend/manage.py" ]; then BDIR="$CROOT/backend"
  elif [ -f "$CROOT/NKY-Backend/manage.py" ]; then BDIR="$CROOT/NKY-Backend"
  else
    MP=$(find "$CROOT" -maxdepth 3 -name manage.py -not -path '*/node_modules/*' 2>/dev/null | head -1)
    [ -n "$MP" ] && BDIR=$(dirname "$MP")
  fi
  FDIR=""
  if [ -f "$CROOT/frontend/package.json" ]; then FDIR="$CROOT/frontend"
  elif [ -f "$CROOT/NKY-Frontend/package.json" ]; then FDIR="$CROOT/NKY-Frontend"
  else
    PJ=$(find "$CROOT" -maxdepth 3 -name package.json -not -path '*/node_modules/*' 2>/dev/null | head -1)
    [ -n "$PJ" ] && FDIR=$(dirname "$PJ")
  fi
  VENV=""
  [ -n "$BDIR" ] && [ -x "$BDIR/.venv/bin/python" ] && VENV="$BDIR/.venv/bin/python"
  [ -z "$VENV" ] && [ -x "$CROOT/.venv/bin/python" ] && VENV="$CROOT/.venv/bin/python"
  [ -z "$VENV" ] && VENV="$(command -v python3 2>/dev/null || true)"
  PYVER=""
  [ -n "$VENV" ] && PYVER=$("$VENV" -V 2>&1 || true)
  SVCS=""
  for unit in /etc/systemd/system/*.service /usr/lib/systemd/system/*.service /lib/systemd/system/*.service; do
    [ -f "$unit" ] || continue
    if grep -q -- "$CROOT" "$unit" 2>/dev/null; then
      b=$(basename "$unit" .service)
      case ",$SVCS," in *",$b,"*) ;; *) SVCS="${{SVCS:+$SVCS,}}$b" ;; esac
    fi
  done
  printf 'CAND\\034%s\\034%s\\034%s\\034%s\\034%s\\034%s\\034%s\\034%s\\034%s\\034%s\\n' \\
    "$CROOT" "$CREMO" "$CBR" "$CDIRTY" "$BDIR" "$FDIR" "$VENV" "$PYVER" "$SVCS"
done

for SP in {entry} {legacy} {managed} "$HOME"/.codebuddy/skills/*/scripts/deploy.sh /root/.codebuddy/skills/*/scripts/deploy.sh /www/wwwroot/.codebuddy/skills/*/scripts/deploy.sh; do
  [ -f "$SP" ] || continue
  SHA=$(sha256sum "$SP" 2>/dev/null | awk '{{print $1}}')
  if grep -q 'managed-by: collab-platform' "$SP" 2>/dev/null; then MK=yes; else MK=no; fi
  FIRST=$(head -5 "$SP" 2>/dev/null | tr '\\n' ' ' | tr -d '\\r')
  printf 'SCRIPT\\034%s\\034%s\\034%s\\034%s\\n' "$SP" "$SHA" "$MK" "$FIRST"
done

if [ -r /etc/collab-deploy.conf ]; then
  grep -E '^(COLLAB_ROOT|BACKEND_DIR|FRONTEND_DIR|WEB_ROOT|SERVICE_NAME|BACKEND_HEALTH_URL|FRONTEND_HEALTH_URL|STABLE_BRANCH|PYTHON_BIN)=' /etc/collab-deploy.conf 2>/dev/null | sed 's/^/ETCCONF'\\"$SEP\\"'/' || true
fi
get "LISTEN_PORTS=$(ss -ltn 2>/dev/null | awk 'NR>1 {{print $4}}' | awk -F: '{{print $NF}}' | sort -un | tr '\\n' ',' || true)"
get "SYSCONF_EXISTS=$(test -f /etc/collab-deploy.conf && echo yes || echo no)"
"""


def preflight(server, payload=None):
    payload = payload or {}
    work_root = _abs_path(
        payload.get("work_root") or server.work_root or "/www/wwwroot",
        "工作目录",
        required=True,
    )
    shell = RemoteShell(server)
    try:
        shell.connect()
        code, output = shell.capture(_preflight_script(server, work_root), timeout=60)
    finally:
        shell.close()
    if code != 0 and not output:
        raise DeployScriptError("只读预检失败：服务器没有返回结果")

    facts = _parse_probe(output)
    candidates = []
    scripts = {}
    etc_conf = {}
    for line in (output or "").split("\n"):
        if SEP not in line:
            continue
        parts = line.split(SEP)
        if parts[0] == "CAND" and len(parts) >= 10:
            root, remote, branch, dirty, bdir, fdir, venv, pyver, svcs = parts[1:10]
            if root in {c["root"] for c in candidates}:
                continue
            candidates.append(
                {
                    "root": root,
                    "remote": remote,
                    "branch": branch,
                    "dirty": int(dirty) if str(dirty).isdigit() else 0,
                    "backend_dir": bdir,
                    "frontend_dir": fdir,
                    "python_bin": venv,
                    "python_version": pyver,
                    "services": [s for s in (svcs or "").split(",") if s],
                    "layout": (
                        "collab"
                        if bdir.endswith("/backend") or bdir == f"{root}/backend"
                        else ("nky" if "NKY" in bdir else "custom")
                    ),
                }
            )
        elif parts[0] == "SCRIPT" and len(parts) >= 5:
            path, sha, managed, first = parts[1:5]
            if path not in scripts:
                scripts[path] = {
                    "path": path,
                    "sha256": sha,
                    "managed": managed == "yes",
                    "preview": first[:160],
                }
        elif parts[0] == "ETCCONF" and len(parts) >= 2 and "=" in parts[1]:
            key, value = parts[1].split("=", 1)
            etc_conf[key] = value.strip().strip("'\"")

    facts.update(etc_conf)
    for item in candidates:
        base = item["root"].rstrip("/").rsplit("/", 1)[-1]
        if base.endswith("-new") or base == "new":
            tname = "new"
        elif base.endswith("-old") or base == "old":
            tname = "old"
        else:
            tname = _slug(base, "default")
        item["target_name"] = tname

    # 按现有部署绑定或服务器配置挑选优先候选：优先 work_root 精确命中，其次项目仓库匹配
    preferred = None
    for cand in candidates:
        if cand["root"] == work_root:
            preferred = cand
            break
    if preferred is None and len(candidates) == 1:
        preferred = candidates[0]

    service_default = (
        preferred["services"][0] if preferred and preferred["services"] else server.service_name
    )
    targets = []
    for index, cand in enumerate(candidates[:8]):
        svc = cand["services"][0] if cand["services"] else (
            service_default if cand is preferred else f"{service_default}-{index + 1}"
        )
        health = etc_conf.get("BACKEND_HEALTH_URL", "")
        if not health or (len(candidates) > 1 and cand is not preferred and index > 0):
            port = 8000 + index
            health = f"http://127.0.0.1:{port}/api/"
        targets.append(
            normalize_target(
                {
                    "name": cand["target_name"],
                    "root_dir": cand["root"],
                    "backend_dir": cand["backend_dir"],
                    "frontend_dir": cand["frontend_dir"],
                    "web_root": etc_conf.get("WEB_ROOT", "") if cand is preferred and len(candidates) == 1 else "",
                    "service": svc if svc != "collab-web" or cand["layout"] == "collab" else svc,
                    "health_url": health,
                    "python_bin": cand["python_bin"],
                    "skip_migrate": cand["layout"] == "nky" and cand["target_name"] == "old",
                    "target_args": cand["target_name"]
                    if cand["layout"] == "nky" or cand["target_name"] in ("new", "old")
                    else "",
                },
                index,
            )
        )

    # 确保目标名唯一
    seen_names = set()
    for item in targets:
        base = item["name"]
        seq = 2
        while item["name"] in seen_names:
            item["name"] = f"{base}-{seq}"
            seq += 1
        seen_names.add(item["name"])

    legacy_path = legacy_script_path(server)
    cur_entry = entry_path(server)
    custom_engine_candidates = [
        info["path"]
        for info in scripts.values()
        if not info["managed"] and "/skills/" in info["path"] and "collab-deploy" not in info["path"]
    ]
    # 现有转发器里可能直接写了自定义引擎路径：从 preview 中提取绝对 .sh 路径
    existing_forwarder = None
    for info in scripts.values():
        if info["path"] in (legacy_path, cur_entry) and not info["managed"]:
            if info["path"] == legacy_path or "exec" in info["preview"] or "bash" in info["preview"]:
                existing_forwarder = info["path"]
    legacy_info = scripts.get(legacy_path)
    if legacy_info and not legacy_info["managed"] and existing_forwarder is None:
        existing_forwarder = legacy_path

    custom_engine = custom_engine_candidates[0] if custom_engine_candidates else ""
    entry_info = scripts.get(cur_entry)
    conflicts = []
    if entry_info and not entry_info["managed"]:
        conflicts.append(
            {
                "path": cur_entry,
                "sha256": entry_info["sha256"][:12],
                "kind": "unmanaged_entry",
                "message": f"{cur_entry} 已存在且不是平台托管文件，默认保留不覆盖",
            }
        )
    if legacy_info and not legacy_info["managed"]:
        conflicts.append(
            {
                "path": legacy_path,
                "sha256": legacy_info["sha256"][:12],
                "kind": "legacy_custom_script",
                "message": f"{legacy_path} 为已有自定义脚本，平台下发不会改动它",
            }
        )

    dirty_items = [c for c in candidates if c["dirty"] > 0]
    mode = "builtin"
    if custom_engine and (not preferred or preferred["layout"] != "collab"):
        mode = "custom"

    first_target_name = targets[0]["name"] if targets else ""
    command_target = first_target_name if (targets and len(targets) >= 1) else ""
    suggestion = {
        "mode": mode,
        "custom_engine": custom_engine,
        "existing_script": existing_forwarder or "",
        "engine_script": cur_entry if mode != "existing" else (existing_forwarder or cur_entry),
        "work_root": preferred["root"] if preferred else work_root,
        "repo_branch": (preferred or {}).get("branch") or server.repo_branch or "main",
        "repo_url": (preferred or {}).get("remote") or server.repo_url or "",
        "service_name": service_default or server.service_name,
        "python_bin": (preferred or {}).get("python_bin") or server.python_bin,
        "targets": targets,
        "command_template": command_for_target("{script}", command_target, "all"),
    }

    return {
        "ok": True,
        "work_root": work_root,
        "facts": {
            key: facts.get(key, "")
            for key in (
                "OS_NAME",
                "OS_ID",
                "PM",
                "WHOAMI",
                "SUDO",
                "SYSTEMD",
                "NODE",
                "NPM",
                "PYTHON",
                "GIT",
                "NGINX",
                "LISTEN_PORTS",
                "SYSCONF_EXISTS",
            )
        },
        "candidates": candidates,
        "scripts": list(scripts.values()),
        "etc_conf": etc_conf,
        "conflicts": conflicts,
        "dirty_warnings": [
            f"{item['root']} 有 {item['dirty']} 个未提交改动，发布前建议提交或执行 git stash"
            for item in dirty_items
        ],
        "suggestion": suggestion,
        "managed": {
            "entry": cur_entry,
            "engine": managed_engine_path(server),
            "legacy_untouched": legacy_path,
        },
    }


# --------------------------------------------------------------------------- #
# 下发、备份、回滚、自校验
# --------------------------------------------------------------------------- #


def _remote_states(shell, paths):
    quoted = " ".join(_q(p) for p in paths)
    cmd = (
        f'SEP=$(printf "\\034"); '
        f"for p in {quoted}; do "
        'if [ -f "$p" ]; then '
        'if grep -q "managed-by: collab-platform" "$p" 2>/dev/null; then m=yes; else m=no; fi; '
        'h=$(sha256sum "$p" 2>/dev/null | awk \'{print $1}\'); '
        'printf "STATE\\034%s\\034yes\\034%s\\034%s\\n" "$p" "$m" "$h"; '
        'else printf "STATE\\034%s\\034no\\034no\\034\\n" "$p"; fi; done'
    )
    code, output = shell.capture(cmd, timeout=30)
    if code != 0:
        raise DeployScriptError(f"读取远端脚本状态失败（exit={code}）")
    states = {}
    for line in (output or "").split("\n"):
        if SEP in line:
            parts = line.split(SEP)
            if len(parts) >= 5 and parts[0] == "STATE":
                states[parts[1]] = {
                    "exists": parts[2] == "yes",
                    "managed": parts[3] == "yes",
                    "sha256": parts[4],
                }
    return states


def _sftp_write(sftp, remote_path, content, mode=0o644):
    data = content.encode("utf-8") if isinstance(content, str) else content
    with sftp.open(remote_path, "wb") as handle:
        handle.write(data)
    sftp.chmod(remote_path, mode)


def _create_backup(
    shell,
    existing_paths,
    new_paths,
    previous_binding=None,
    previous_skill_digest="",
):
    all_paths = list(dict.fromkeys(list(existing_paths) + list(new_paths)))
    states = _remote_states(shell, all_paths)
    backup_dir = f"{managed_dir(shell.server)}/backups/{timezone.now().strftime('%Y%m%d-%H%M%S-%f')}"
    binding_json = json.dumps(previous_binding or None, ensure_ascii=False)
    script_lines = [
        f"mkdir -p {_q(backup_dir + '/files')}",
        f": > {_q(backup_dir + '/manifest.txt')}",
        f": > {_q(backup_dir + '/created.txt')}",
        f"printf '%s\\n' {_q(binding_json)} > {_q(backup_dir + '/binding.json')}",
        f"printf '%s\\n' {_q(previous_skill_digest or '')} > {_q(backup_dir + '/skill_digest.txt')}",
    ]
    backed = []
    created = []
    for target, state in states.items():
        rel = target.lstrip("/")
        dest = f"{backup_dir}/files/{rel}"
        script_lines.append(f"mkdir -p {_q(dest.rsplit('/', 1)[0])}")
        if state["exists"]:
            script_lines.append(f"cp -p {_q(target)} {_q(dest)}")
            backed.append(target)
        else:
            created.append(target)
    for target in backed:
        script_lines.append(f"printf '%s\\n' {_q(target)} >> {_q(backup_dir + '/manifest.txt')}")
    for target in created:
        script_lines.append(f"printf '%s\\n' {_q(target)} >> {_q(backup_dir + '/created.txt')}")
    code, out = shell.capture("\n".join(script_lines), timeout=60)
    if code != 0:
        raise DeployScriptError(f"创建下发备份失败（exit={code}）：{out[-200:]}")
    return backup_dir, backed


def _verify_entry(shell, script, targets, mode):
    results = []
    target_args = f" --target {_q(targets[0]['name'])}" if (targets and mode != "existing") else ""

    code, out = shell.capture(f"bash {_q(script)} capabilities{target_args} 2>&1", timeout=30)
    capabilities = None
    for line in reversed((out or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict) and "manages_git" in parsed:
                capabilities = parsed
                break
    results.append({"name": "capabilities", "exit_code": code, "ok": code == 0, "tail": (out or "")[-600:]})

    doctor_args = (
        f" --target {_q(targets[0]['name'])}"
        if (targets and mode != "existing")
        else ""
    )
    code_d, out_d = shell.capture(f"bash {_q(script)} doctor{doctor_args} 2>&1", timeout=60)
    results.append(
        {
            "name": "doctor",
            "exit_code": code_d,
            "ok": code_d == 0,
            "tail": "\n".join((out_d or "").splitlines()[-12:]),
        }
    )

    dry_code = None
    if mode == "builtin":
        branch = str(shell.server.repo_branch or "main")
        args = f"--target {_q(targets[0]['name'])} " if targets else ""
        cmd = f"bash {_q(script)} all {args}--branch {_q(branch)} --dry-run 2>&1"
        dry_code, out_y = shell.capture(cmd, timeout=60)
        results.append(
            {
                "name": "dry-run",
                "exit_code": dry_code,
                "ok": dry_code == 0,
                "tail": "\n".join((out_y or "").splitlines()[-12:]),
            }
        )
    verified = code_d == 0 and (dry_code is None or dry_code == 0)
    return verified, capabilities, results


def upload(server, options=None):
    options = dict(options or {})
    action = str(options.get("action") or "upload")
    if action == "rollback":
        return rollback(server)

    mode = str(options.get("mode") or "builtin").strip()
    if mode not in ("builtin", "custom", "existing"):
        raise DeployScriptError("下发模式只支持 builtin / custom / existing")
    conflict_policy = str(options.get("conflict_policy") or "keep").strip()
    if conflict_policy not in ("keep", "backup", "overwrite"):
        raise DeployScriptError("冲突策略只支持 keep / backup / overwrite")

    custom_engine = str(options.get("custom_engine") or "").strip()
    existing_script = str(options.get("existing_script") or "").strip()
    if custom_engine:
        custom_engine = _abs_path(custom_engine, "自定义引擎路径", required=True)
    if existing_script:
        existing_script = _abs_path(existing_script, "已有脚本路径", required=True)

    raw_targets = options.get("targets")
    if raw_targets is not None and not isinstance(raw_targets, list):
        raise DeployScriptError("部署目标必须是数组")
    targets = [
        normalize_target(item, index) for index, item in enumerate(raw_targets or [])
    ]
    seen = set()
    for item in targets:
        if item["name"] in seen:
            raise DeployScriptError(f"部署目标名重复：{item['name']}")
        seen.add(item["name"])
    if not targets and mode != "existing":
        targets = [
            normalize_target(
                {
                    "name": "default",
                    "root_dir": server.work_root,
                    "backend_dir": f"{server.work_root.rstrip('/')}/backend",
                    "frontend_dir": f"{server.work_root.rstrip('/')}/frontend",
                    "web_root": server.web_root,
                    "service": server.service_name,
                    "health_url": "http://127.0.0.1:8000/api/v1/teams/",
                    "python_bin": "",
                },
                0,
            )
        ]

    skill_root = local_skill_root()
    deploy_local = skill_root / "scripts" / "deploy.sh"
    entry_local = skill_root / "scripts" / "entry.sh"
    if not deploy_local.is_file() or not entry_local.is_file():
        raise DeployScriptError("平台侧缺少 deploy.sh 或 entry.sh")

    cur_entry = entry_path(server)
    legacy = legacy_script_path(server)
    managed_engine = managed_engine_path(server)
    conf_target = entry_conf_path(server)
    target_files = {t["name"]: f"{targets_dir(server)}/{t['name']}.conf" for t in targets}
    all_candidate_paths = [cur_entry, conf_target, legacy, managed_engine, *target_files.values()]

    shell = RemoteShell(server)
    sftp = None
    uploaded = []
    skipped = []
    backed_up = []
    backup_dir = ""
    try:
        shell.connect()
        code_custom = 0
        if custom_engine:
            code_custom, _ = shell.capture(f"test -f {_q(custom_engine)}", timeout=15)
            if code_custom != 0:
                raise DeployScriptError(f"自定义引擎在服务器上不存在：{custom_engine}")
        if mode == "existing":
            if not existing_script:
                # 未指定时优先用当前托管入口或历史脚本
                states_probe = _remote_states(shell, [cur_entry, legacy])
                if states_probe[cur_entry]["exists"]:
                    existing_script = cur_entry
                elif states_probe[legacy]["exists"]:
                    existing_script = legacy
                else:
                    raise DeployScriptError("服务器上没有可绑定的已有部署脚本，请填写已有入口路径")
            code_exist, _ = shell.capture(f"test -f {_q(existing_script)}", timeout=15)
            if code_exist != 0:
                raise DeployScriptError(f"已有入口脚本在服务器上不存在：{existing_script}")

        states = _remote_states(shell, all_candidate_paths)
        preserve_entry = False
        if mode != "existing" and states[cur_entry]["exists"] and not states[cur_entry]["managed"]:
            if conflict_policy == "keep":
                preserve_entry = True
            else:
                # backup / overwrite 都会先备份再覆盖（backup 与 overwrite 区别仅在于语义确认）
                pass

        if preserve_entry:
            # 保留现场自定义入口：它不是薄分发器，不读 deploy.conf/targets/*.conf，
            # 也不一定支持 --target；统一退化为 existing 直接绑定原脚本。
            effective_mode = "existing"
            bound_script = cur_entry
            effective_custom = ""
            targets = []
            target_files = {}
        else:
            effective_mode = mode
            bound_script = existing_script if mode == "existing" else cur_entry
            effective_custom = custom_engine if mode == "custom" else ""

        if mode != "existing":
            if not preserve_entry and conflict_policy == "keep":
                # 未托管的已有目标配置不覆盖、不跳过后静默乱写：从本次下发集合剔除并如实回显
                kept_targets = []
                for item in targets:
                    tpath = f"{targets_dir(server)}/{item['name']}.conf"
                    if states.get(tpath, {}).get("exists") and not states[tpath]["managed"]:
                        skipped.append(tpath)
                    else:
                        kept_targets.append(item)
                targets = kept_targets
                target_files = {
                    t["name"]: f"{targets_dir(server)}/{t['name']}.conf" for t in targets
                }

            write_paths = []
            if effective_mode == "builtin" and not preserve_entry:
                write_paths.append(managed_engine)
            if not preserve_entry:
                write_paths.extend([cur_entry, conf_target])
            write_paths.extend(target_files.values())

            backup_dir = ""
            if write_paths:
                backup_dir, _ = _create_backup(
                    shell,
                    [p for p in write_paths if states.get(p, {}).get("exists")],
                    [p for p in write_paths if not states.get(p, {}).get("exists")],
                    previous_binding=(server.facts or {}).get("deploy_binding"),
                    previous_skill_digest=server.skill_digest or "",
                )

            if write_paths:
                sftp = shell.client.open_sftp()
                remote_dirs = {
                    server.deploy_dir.rstrip("/"),
                    managed_dir(server) + "/engine/scripts",
                    targets_dir(server),
                }

                def ensure_dir(path):
                    current = ""
                    for part in path.strip("/").split("/"):
                        current += "/" + part
                        try:
                            sftp.stat(current)
                        except OSError:
                            sftp.mkdir(current)

                for directory in sorted(remote_dirs):
                    ensure_dir(directory)

                if effective_mode == "builtin" and managed_engine in write_paths:
                    _sftp_write(
                        sftp,
                        managed_engine,
                        deploy_local.read_bytes(),
                        mode=0o755,
                    )
                    uploaded.append(managed_engine)

                if not preserve_entry:
                    _sftp_write(sftp, cur_entry, entry_local.read_bytes(), mode=0o755)
                    uploaded.append(cur_entry)

                    caps_override = options.get("capabilities")
                    entry_conf = {
                        "ENGINE": effective_mode,
                        "PLATFORM_ENGINE": managed_engine,
                        "CUSTOM_ENGINE": effective_custom,
                        "CUSTOM_RAW_ARGS": "0",
                        "TARGETS_DIR": targets_dir(server),
                    }
                    caps = capabilities_for_mode(effective_mode, caps_override)
                    entry_conf["CAP_MANAGES_GIT"] = "true" if caps["manages_git"] else "false"
                    entry_conf["CAP_MANAGES_ROLLBACK"] = "true" if caps["manages_rollback"] else "false"
                    entry_conf["CAP_MANAGES_HEALTH_CHECK"] = "true" if caps["manages_health_check"] else "false"
                    _sftp_write(sftp, conf_target, _conf_lines(entry_conf), mode=0o644)
                    uploaded.append(conf_target)

                for item in targets:
                    path = target_files[item["name"]]
                    _sftp_write(sftp, path, target_conf_text(item), mode=0o644)
                    if path not in uploaded:
                        uploaded.append(path)
                sftp.close()
                sftp = None

        verified, capabilities, verification = _verify_entry(
            shell, bound_script, targets, effective_mode
        )
        if capabilities is None:
            capabilities = capabilities_for_mode(effective_mode)

        facts = dict(server.facts or {})
        facts["DEPLOY_SCRIPT"] = "yes" if verified or effective_mode == "existing" else "no"
        binding = {
            "mode": effective_mode,
            "script": bound_script,
            "entry": bound_script if effective_mode == "existing" else cur_entry,
            "custom_engine": effective_custom,
            "engine_label": (
                "项目自带引擎"
                if effective_mode == "custom"
                else ("已绑定自定义入口" if effective_mode == "existing" else "平台内置引擎")
            ),
            "engine_digest": managed_engine_digest() if effective_mode == "builtin" else "",
            "targets": targets,
            "capabilities": capabilities,
            "verified": verified,
            "backup_dir": backup_dir,
            "project_id": options.get("project_id"),
            "legacy_untouched": legacy if states.get(legacy, {}).get("exists") else "",
            "updated_at": timezone.now().isoformat(),
        }
        facts["deploy_binding"] = binding
        update_fields = ["facts"]
        server.facts = facts
        if effective_mode == "builtin":
            server.skill_digest = managed_engine_digest()
            update_fields.append("skill_digest")
        server.save(update_fields=update_fields)

        return {
            "ok": True if effective_mode == "existing" else verified,
            "verified": verified,
            "mode": effective_mode,
            "root": server.deploy_dir.rstrip("/"),
            "entry": cur_entry if effective_mode != "existing" else "",
            "script": bound_script,
            "custom_engine": effective_custom,
            "files": uploaded,
            "skipped": skipped,
            "preserved_entry": preserve_entry,
            "backup_dir": backup_dir,
            "capabilities": capabilities,
            "verification": verification,
            "untouched": [legacy] if states.get(legacy, {}).get("exists") else [],
            "targets": targets,
            "command_template": command_for_target(
                bound_script,
                targets[0]["name"]
                if (effective_mode in ("builtin", "custom") and targets)
                else "",
                "all",
            ),
            "capabilities_hint": capabilities,
        }
    except DeployScriptError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise DeployScriptError(f"下发部署脚本失败：{exc}") from exc
    finally:
        if sftp is not None:
            sftp.close()
        shell.close()


def _sftp_read_text(sftp, path):
    try:
        with sftp.open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    return data.decode("utf-8") if isinstance(data, bytes) else str(data)


def rollback(server):
    """回滚到最近一次下发前的备份快照（含新建文件清理与绑定元数据恢复）。"""

    binding = (server.facts or {}).get("deploy_binding") or {}
    backup_dir = str(binding.get("backup_dir") or "")
    deploy_root = server.deploy_dir.rstrip("/")
    allowed_prefix = f"{deploy_root}/.collab/backups/"
    if not backup_dir.startswith(allowed_prefix) or ".." in backup_dir:
        raise DeployScriptError("当前服务器没有可回滚的平台下发备份")

    shell = RemoteShell(server)
    try:
        shell.connect()
        restore = f"""
set -u
B={_q(backup_dir)}
ROOT={_q(deploy_root)}
[ -d "$B/files" ] || {{ echo '备份目录不存在'; exit 1; }}
if [ -f "$B/manifest.txt" ]; then
  while IFS= read -r target; do
    [ -n "$target" ] || continue
    case "$target" in *..*) continue ;; esac
    rel="${{target#/}}"
    if [ -f "$B/files/$rel" ]; then
      cp -p "$B/files/$rel" "$target" || exit 1
    fi
  done < "$B/manifest.txt"
fi
if [ -f "$B/created.txt" ]; then
  while IFS= read -r target; do
    [ -n "$target" ] || continue
    case "$target" in "$ROOT"/*) ;; *) continue ;; esac
    case "$target" in *..*) continue ;; esac
    if [ -f "$target" ]; then
      rm -f -- "$target" || exit 1
    fi
  done < "$B/created.txt"
fi
echo ROLLBACK_OK
"""
        code, out = shell.capture(restore, timeout=60)
        if code != 0 or "ROLLBACK_OK" not in (out or ""):
            raise DeployScriptError(f"回滚备份失败（exit={code}）：{out[-200:]}")

        facts = dict(server.facts or {})
        skill_digest = server.skill_digest
        restored_binding = None
        sftp = shell.client.open_sftp()
        try:
            binding_raw = _sftp_read_text(sftp, f"{backup_dir}/binding.json")
            digest_raw = _sftp_read_text(sftp, f"{backup_dir}/skill_digest.txt")
        finally:
            sftp.close()
        if digest_raw is not None:
            skill_digest = digest_raw.strip()
        if binding_raw is not None:
            try:
                parsed = json.loads(binding_raw)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict) and parsed:
                restored_binding = parsed
                facts["deploy_binding"] = restored_binding
            else:
                facts.pop("deploy_binding", None)
        else:
            restored_binding = {
                **binding,
                "rolled_back_from": backup_dir,
            }
            facts["deploy_binding"] = restored_binding

        # 用恢复后的绑定入口重新自校验，而不是检查下发前的入口
        entry_script = (restored_binding or {}).get("script") or entry_path(server)
        restored_mode = (restored_binding or {}).get("mode") or "existing"
        restored_targets = (restored_binding or {}).get("targets") or []
        states = _remote_states(shell, [entry_script])
        exists = bool(states.get(entry_script, {}).get("exists"))
        if exists and restored_mode == "builtin":
            verified, _, _ = _verify_entry(
                shell, entry_script, restored_targets, restored_mode
            )
        else:
            verified = exists
        facts["DEPLOY_SCRIPT"] = "yes" if verified else "no"
        server.facts = facts
        server.skill_digest = skill_digest
        server.save(update_fields=["facts", "skill_digest"])
        return {
            "ok": verified or restored_mode == "existing",
            "verified": verified,
            "rolled_back": True,
            "restored_from": backup_dir,
            "script": entry_script,
            "mode": restored_mode,
            "files": [entry_script],
        }
    finally:
        shell.close()


def sync_builtin_engine(server):
    """部署前自动同步：只更新平台托管的内置引擎 deploy.sh，绝不碰分发器与目标配置。"""

    source = local_skill_root() / "scripts" / "deploy.sh"
    if not source.is_file():
        raise DeployScriptError("平台侧找不到 deploy.sh")
    target = managed_engine_path(server)
    shell = RemoteShell(server)
    sftp = None
    try:
        shell.connect()
        # 如果目标路径存在非平台托管文件，不覆盖
        states = _remote_states(shell, [target])
        if states.get(target, {}).get("exists") and not states[target].get("managed"):
            raise DeployScriptError(f"托管引擎路径被非平台文件占用：{target}")
        shell.run(f"mkdir -p {_q(target.rsplit('/', 1)[0])}", timeout=30)
        sftp = shell.client.open_sftp()
        _sftp_write(sftp, target, source.read_bytes(), mode=0o755)
    finally:
        if sftp is not None:
            sftp.close()
        shell.close()
    server.skill_digest = managed_engine_digest()
    server.save(update_fields=["skill_digest"])
