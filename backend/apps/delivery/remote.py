"""SSH 远程执行：平台只做编排，命令在用户自己的服务器上跑。

安全设计：
- 私钥 / 密码用 apps.agents.crypto 加密落库，接口只回显掩码；
- 主机指纹 TOFU：首次连成功记录 SHA256，之后不一致直接拒绝（防中间人）；
- 只允许从平台发起 SSH，服务器不需要开任何入站端口给平台（反向不需要）；
- 所有路径 / 命令都来自服务端流水线配置，分支等参数先做字符集校验。

依赖 paramiko；未安装时给出明确错误而不是静默失败。
"""

import base64
import hashlib
import hmac
import io
import re
import shlex
import socket
import time
from pathlib import Path

from django.conf import settings

try:
    import paramiko
except ImportError:  # pragma: no cover - 服务器未装依赖时的兜底
    paramiko = None


class RemoteError(RuntimeError):
    """连接/执行失败；消息直接展示给用户。"""


PROBE_SCRIPT = r"""
set -u
get() { printf '%s\n' "$1"; }
get "OS_NAME=$( . /etc/os-release 2>/dev/null; printf '%s' "${PRETTY_NAME:-unknown}" )"
get "OS_ID=$( . /etc/os-release 2>/dev/null; printf '%s' "${ID:-unknown}" )"
get "OS_LIKE=$( . /etc/os-release 2>/dev/null; printf '%s' "${ID_LIKE:-}" )"
get "KERNEL=$(uname -sr)"
get "ARCH=$(uname -m)"
get "WHOAMI=$(id -un)"
get "RUN_USER=$(id -un)"
if command -v dnf >/dev/null 2>&1; then PM=dnf
elif command -v yum >/dev/null 2>&1; then PM=yum
elif command -v apt-get >/dev/null 2>&1; then PM=apt-get
elif command -v apk >/dev/null 2>&1; then PM=apk
else PM=none; fi
get "PM=$PM"
get "SYSTEMD=$(command -v systemctl >/dev/null 2>&1 && echo yes || echo no)"
get "GIT=$(git --version 2>/dev/null || echo none)"
get "NODE=$(node -v 2>/dev/null || echo none)"
get "NPM=$(npm -v 2>/dev/null || echo none)"
get "PYTHON=$(python3 -V 2>&1 || echo none)"
get "NGINX=$(nginx -v 2>&1 || echo none)"
get "SUDO=$(sudo -n true >/dev/null 2>&1 && echo yes || echo no)"
get "DISK=$(df -h / 2>/dev/null | tail -1)"
get "MEM_MB=$(free -m 2>/dev/null | awk '/Mem:/{print $2}')"
get "DMI=$(cat /sys/class/dmi/id/product_name 2>/dev/null || echo none)"
get "VENDOR=$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || echo none)"
"""


def _fingerprint(key):
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _require_paramiko():
    if paramiko is None:
        raise RemoteError(
            "服务器缺少 SSH 依赖：请在平台环境执行 pip install paramiko"
        )


def _load_private_key(text):
    text = (text or "").strip().replace("\r\n", "\n")
    if not text:
        raise RemoteError("没有配置私钥")
    if "ENCRYPTED" in text:
        raise RemoteError(
            "这把私钥带口令（PEM 头里有 Proc-Type: 4,ENCRYPTED），平台不支持口令私钥；"
            "请先执行 openssl rsa -in 原私钥 -out 新私钥 去掉口令（会提示输入原口令）"
        )
    if len(text.splitlines()) < 3:
        raise RemoteError(
            "私钥内容被压成了一行（换行丢失），无法解析；"
            "请重新从原始文件完整复制，或用 openssl rsa -in 原私钥 -out 新私钥 导出后再粘贴"
        )
    buffer = io.StringIO(text if text.endswith("\n") else text + "\n")
    for key_cls in (
        getattr(paramiko, "Ed25519Key", None),
        getattr(paramiko, "ECDSAKey", None),
        getattr(paramiko, "RSAKey", None),
    ):
        if key_cls is None:
            continue
        buffer.seek(0)
        try:
            return key_cls.from_private_key(buffer)
        except paramiko.PasswordRequiredException:
            raise RemoteError(
                "这把私钥带口令，平台不支持口令私钥；"
                "请先执行 ssh-keygen -p -f 私钥文件 去掉口令后重试"
            )
        except Exception:  # noqa: BLE001 - 换一种格式继续尝试
            continue
    buffer.seek(0)
    try:
        return paramiko.PKey.from_private_key(buffer)
    except paramiko.PasswordRequiredException:
        raise RemoteError(
            "这把私钥带口令，平台不支持口令私钥；"
            "请先执行 ssh-keygen -p -f 私钥文件 去掉口令后重试"
        )
    except Exception as exc:  # noqa: BLE001
        raise RemoteError(
            "私钥内容无法解析：确认粘贴的是完整的私钥文件全文"
            "（首行 -----BEGIN ... PRIVATE KEY-----，末行 -----END ... PRIVATE KEY-----）"
        ) from exc


class _PinnedPolicy(paramiko.MissingHostKeyPolicy if paramiko else object):
    """主机指纹固定：预期为空时接受并记录，已有预期时必须完全一致。"""

    def __init__(self, expected):
        self.expected = expected or ""
        self.captured = ""

    def missing_host_key(self, client, hostname, key):
        actual = _fingerprint(key)
        if self.expected and not hmac.compare_digest(actual, self.expected):
            raise RemoteError(
                "服务器主机指纹与首次连接不一致，已拒绝连接；"
                "若确认是重装系统，请在服务器配置里清除指纹后重连"
            )
        self.captured = actual


class RemoteShell:
    """一次部署复用一条 SSH 连接。"""

    def __init__(self, server):
        self.server = server
        self.client = None
        self.fingerprint = ""

    def connect(self):
        _require_paramiko()
        if self.client is not None:
            return self
        credential = self.server.get_credential()
        if not credential:
            raise RemoteError("这台服务器还没有配置私钥或密码")

        client = paramiko.SSHClient()
        client.load_system_host_keys()
        policy = _PinnedPolicy(self.server.host_key_fingerprint)
        client.set_missing_host_key_policy(policy)
        kwargs = {
            "hostname": self.server.host,
            "port": int(self.server.ssh_port or 22),
            "username": self.server.ssh_user,
            "timeout": 12,
            "banner_timeout": 20,
            "auth_timeout": 20,
            "look_for_keys": False,
            "allow_agent": False,
        }
        if self.server.auth_type == "password":
            kwargs["password"] = credential
        else:
            kwargs["pkey"] = _load_private_key(credential)
        try:
            client.connect(**kwargs)
        except RemoteError:
            client.close()
            raise
        except paramiko.AuthenticationException as exc:
            client.close()
            if self.server.auth_type == "password":
                raise RemoteError(
                    "认证失败：服务器拒绝了用户名或密码。常见原因：sshd 关闭了密码登录"
                    "（PasswordAuthentication no）、禁止 root 直接密码登录"
                    "（PermitRootLogin prohibit-password），或允许登录的用户名不是这个"
                ) from exc
            raise RemoteError(
                "认证失败：服务器没有接受这把私钥。请确认公钥已写入目标用户的 "
                "~/.ssh/authorized_keys，且私钥没有口令"
            ) from exc
        except (socket.timeout, TimeoutError) as exc:
            client.close()
            raise RemoteError(
                "连接超时：请检查地址、端口与安全组，"
                "以及平台所在机器能否主动访问该端口"
            ) from exc
        except OSError as exc:
            client.close()
            raise RemoteError(f"网络不可达：{exc}") from exc
        except Exception as exc:  # noqa: BLE001
            client.close()
            raise RemoteError(f"SSH 连接失败：{exc}") from exc

        actual = policy.captured or _fingerprint(
            client.get_transport().get_remote_server_key()
        )
        if not self.server.host_key_fingerprint:
            # TOFU：只在首次成功时写入；后续不一致由 _PinnedPolicy 拦截
            self.server.host_key_fingerprint = actual
            self.server.save(update_fields=["host_key_fingerprint"])
        self.fingerprint = actual
        self.client = client
        return self

    def close(self):
        if self.client is not None:
            try:
                self.client.close()
            except Exception:  # noqa: BLE001
                pass
        self.client = None

    def run(self, command, workdir=None, env=None, timeout=600, writer=None,
            cancel_check=None):
        """执行命令，逐行回调 writer；返回退出码（-9 超时 / -2 取消）。"""
        if self.client is None:
            self.connect()
        parts = []
        if env:
            exports = " ".join(
                f"{key}={shlex.quote(str(value))}" for key, value in env.items()
            )
            parts.append(f"export {exports};")
        if workdir:
            parts.append(f"cd {shlex.quote(workdir)} || exit 97;")
        parts.append(command or "true")
        full = " ".join(parts)

        transport = self.client.get_transport()
        try:
            channel = transport.open_session()
            channel.set_combine_stderr(True)
            channel.settimeout(0.5)
            channel.exec_command(full)
        except Exception as exc:  # noqa: BLE001
            raise RemoteError(f"远端命令启动失败：{exc}") from exc

        started = time.time()
        buffer = ""
        exit_code = None
        while True:
            try:
                chunk = channel.recv(4096)
            except socket.timeout:
                chunk = b""
            except Exception as exc:  # noqa: BLE001
                raise RemoteError(f"读取远端输出失败：{exc}") from exc
            if chunk:
                buffer += chunk.decode("utf-8", "replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    if writer:
                        writer(line.rstrip("\r"))
            if channel.exit_status_ready() and not chunk:
                if buffer and writer:
                    writer(buffer.rstrip("\r"))
                exit_code = channel.recv_exit_status()
                break
            if cancel_check and cancel_check():
                channel.close()
                return -2
            if time.time() - started > timeout:
                if writer:
                    writer(f"!!! 远端命令超时（>{timeout}s），已终止会话")
                channel.close()
                return -9
            time.sleep(0.1)
        channel.close()
        return exit_code

    def capture(self, command, timeout=60):
        lines = []
        code = self.run(command, timeout=timeout, writer=lines.append)
        return code, "\n".join(lines)


def _parse_probe(text):
    facts = {}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        facts[key.strip()] = value.strip()
    return facts


def detect_family(facts):
    raw = " ".join(
        [
            facts.get("OS_ID", ""),
            facts.get("OS_LIKE", ""),
            facts.get("OS_NAME", ""),
        ]
    ).lower()
    if any(word in raw for word in ("debian", "ubuntu", "linuxmint")):
        return "debian"
    if any(
        word in raw
        for word in ("rhel", "centos", "fedora", "rocky", "alma", "openeuler", "anolis")
    ):
        return "rhel"
    if "alpine" in raw:
        return "alpine"
    pm = facts.get("PM", "")
    if pm == "apt-get":
        return "debian"
    if pm in ("dnf", "yum"):
        return "rhel"
    if pm == "apk":
        return "alpine"
    return "other"


def _checks_from_facts(facts, family=None, server=None):
    checks = [
        {
            "key": "os",
            "label": "操作系统",
            "status": "ok" if facts.get("OS_ID") not in ("", "unknown") else "warn",
            "value": facts.get("OS_NAME", "unknown"),
            "hint": f"包管理器：{facts.get('PM', 'none')}",
        },
        {
            "key": "git",
            "label": "Git",
            "status": "ok" if facts.get("GIT", "none") != "none" else "missing",
            "value": facts.get("GIT", "none"),
            "hint": "拉取代码需要",
        },
        {
            "key": "python3",
            "label": "Python 3",
            "status": "ok" if facts.get("PYTHON", "none") != "none" else "missing",
            "value": facts.get("PYTHON", "none"),
            "hint": "后端运行需要 3.10+",
        },
        {
            "key": "node",
            "label": "Node.js",
            "status": "ok" if facts.get("NODE", "none") != "none" else "missing",
            "value": facts.get("NODE", "none"),
            "hint": "前端构建需要 18+（推荐 20）",
        },
        {
            "key": "npm",
            "label": "npm",
            "status": "ok" if facts.get("NPM", "none") != "none" else "missing",
            "value": facts.get("NPM", "none"),
            "hint": "前端依赖安装",
        },
        {
            "key": "nginx",
            "label": "Nginx",
            "status": "ok" if facts.get("NGINX", "none") != "none" else "warn",
            "value": facts.get("NGINX", "none"),
            "hint": "前端产物托管；用其它 Web 服务器可忽略",
        },
        {
            "key": "systemd",
            "label": "systemd",
            "status": "ok" if facts.get("SYSTEMD") == "yes" else "warn",
            "value": facts.get("SYSTEMD", "no"),
            "hint": "服务重启用；Alpine 等可用 rc-service",
        },
        {
            "key": "sudo",
            "label": "sudo 免密",
            "status": (
                "ok"
                if facts.get("WHOAMI") == "root" or facts.get("SUDO") == "yes"
                else "warn"
            ),
            "value": facts.get("WHOAMI", "-"),
            "hint": "安装依赖 / 重启服务需要",
        },
    ]
    if facts.get("DISK"):
        checks.append(
            {
                "key": "disk",
                "label": "根分区",
                "status": "ok",
                "value": facts.get("DISK", "-"),
                "hint": "构建产物建议预留 2GB 以上",
            }
        )
    if server is not None:
        checks.append(_repo_check(facts, server))
        owner_check = _owner_check(facts)
        if owner_check is not None:
            checks.append(owner_check)
        checks.append(
            {
                "key": "deploy_script",
                "label": "部署脚本",
                "status": "ok" if facts.get("DEPLOY_SCRIPT") == "yes" else "warn",
                "value": "已就位" if facts.get("DEPLOY_SCRIPT") == "yes" else "未下发",
                "hint": "平台「下发部署脚本」或初始化时自动同步",
            }
        )
    return checks


def _probe_script(server):
    work_root = shlex.quote(server.work_root or "/")
    script_path = shlex.quote(
        f"{server.deploy_dir.rstrip('/')}/skill/collab-deploy/scripts/deploy.sh"
    )
    return PROBE_SCRIPT + f"""
get "DIR_OWNER=$(stat -c %U {work_root} 2>/dev/null || echo none)"
get "REPO_ROOT=$(git -c safe.directory='*' -C {work_root} rev-parse --show-toplevel 2>/dev/null || echo none)"
get "REPO_REMOTE=$(git -c safe.directory='*' -C {work_root} config --get remote.origin.url 2>/dev/null || echo none)"
get "REPO_BRANCH=$(git -c safe.directory='*' -C {work_root} rev-parse --abbrev-ref HEAD 2>/dev/null || echo none)"
get "DEPLOY_SCRIPT=$(test -f {script_path} && echo yes || echo no)"
"""


def _normalize_repo(url):
    """把同一个仓库的不同写法归一成 "owner/repo"。

    服务器上常见的是 git 配置了 insteadOf 镜像，或者直接用 SSH 地址：
    https://github.com/o/r、git@github.com:o/r、ssh://git@ssh.github.com:443/o/r、
    https://gh-proxy.com/https://github.com/o/r —— 这些在用户眼里是同一个仓库，
    不应该因为写法不同就报"与服务器配置的仓库不一致"。
    """
    text = (url or "").strip().rstrip("/")
    if text.endswith(".git"):
        text = text[:-4]
    text = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", text)
    marker = "github.com/"
    index = text.find(marker)
    if index >= 0:
        return text[index + len(marker):].lower()
    head = text.split("/", 1)[0]
    if "@" in head:
        text = text.split("@", 1)[1]
    match = re.match(r"^[^/:]+(?::\d+)?[/:](.*)$", text)
    if match:
        text = match.group(1)
    return text.strip("/").lower()


def _owner_check(facts):
    """代码目录属主与登录用户不一致时提前告警。

    发版脚本会自动 sudo 切换到属主身份，但如果登录用户没有免密 sudo，
    切换会失败——与其等到发版中途报 Permission denied，不如连接时就提示。
    """
    owner = (facts.get("DIR_OWNER") or "none").strip()
    run_user = (facts.get("RUN_USER") or "").strip()
    if owner in ("", "none") or not run_user:
        return None
    if owner == run_user or run_user == "root":
        return {
            "key": "owner",
            "label": "代码目录属主",
            "status": "ok",
            "value": owner,
            "hint": "与登录用户一致",
        }
    if facts.get("SUDO") != "yes":
        return {
            "key": "owner",
            "label": "代码目录属主",
            "status": "missing",
            "value": f"{owner}（登录用户 {run_user}）",
            "hint": f"登录用户写不了代码目录且没有免密 sudo；请改用 {owner} 登录",
        }
    return {
        "key": "owner",
        "label": "代码目录属主",
        "status": "warn",
        "value": f"{owner}（登录用户 {run_user}）",
        "hint": f"发版脚本会自动 sudo -u {owner} 执行，无需改配置",
    }


def _repo_check(facts, server):
    actual = facts.get("REPO_REMOTE", "none")
    root = facts.get("REPO_ROOT", "none")
    expected = getattr(server, "repo_url", "") or ""
    work_root = getattr(server, "work_root", "") or "工作根目录"
    if actual in ("", "none"):
        if root not in ("", "none"):
            return {
                "key": "repo",
                "label": "代码检出",
                "status": "warn",
                "value": f"仓库缺少 origin（{root}）",
                "hint": f"在 {root} 执行 git remote add origin <仓库地址>",
            }
        hint = (
            f"在 {work_root} 执行 git clone <仓库地址> .，"
            "或在服务器上跑初始化脚本时加 --repo"
        )
        owner = (facts.get("DIR_OWNER") or "none").strip()
        run_user = (facts.get("RUN_USER") or "").strip()
        if owner not in ("", "none") and run_user and owner != run_user:
            hint = f"目录属于 {owner}，登录用户 {run_user} 读不到；请改用 {owner} 登录"
        return {
            "key": "repo",
            "label": "代码检出",
            "status": "missing",
            "value": "未检出",
            "hint": hint,
        }
    if expected and _normalize_repo(expected) != _normalize_repo(actual):
        return {
            "key": "repo",
            "label": "代码检出",
            "status": "warn",
            "value": actual,
            "hint": f"与服务器配置的仓库不一致：{expected}",
        }
    return {
        "key": "repo",
        "label": "代码检出",
        "status": "ok",
        "value": actual,
        "hint": f"分支 {facts.get('REPO_BRANCH', '-')}",
    }


def probe(server):
    shell = RemoteShell(server)
    try:
        shell.connect()
        code, output = shell.capture(_probe_script(server), timeout=45)
    finally:
        shell.close()
    if code != 0 and not output:
        raise RemoteError("环境探测失败：服务器没有返回结果")
    facts = _parse_probe(output)
    family = detect_family(facts)
    checks = _checks_from_facts(facts, family, server)
    return {
        "facts": facts,
        "family": family,
        "checks": checks,
        "fingerprint": shell.fingerprint,
    }


def bootstrap(server, install=False):
    """建目录 + 探测环境；install=True 时用 sudo 安装 git/python3/nginx。"""
    shell = RemoteShell(server)
    try:
        shell.connect()
        for path in (server.work_root, server.web_root, server.deploy_dir):
            code = shell.run(
                f"mkdir -p {shlex.quote(path)}",
                timeout=30,
                writer=None,
            )
            if code != 0:
                raise RemoteError(f"创建目录失败：{path}（exit={code}）")
        code, output = shell.capture(_probe_script(server), timeout=45)
        facts = _parse_probe(output)
        family = detect_family(facts)
        checks = _checks_from_facts(facts, family, server)
        installed = []

        if install:
            from apps.delivery.providers import INSTALL_HINTS

            hints = INSTALL_HINTS.get(family, INSTALL_HINTS["other"])
            can_sudo = facts.get("WHOAMI") == "root" or facts.get("SUDO") == "yes"
            targets = []
            if facts.get("GIT", "none") == "none":
                targets.append("git")
            if facts.get("PYTHON", "none") == "none":
                targets.append("python3")
            if facts.get("NGINX", "none") == "none":
                targets.append("nginx")
            if not can_sudo and targets:
                checks.append(
                    {
                        "key": "install",
                        "label": "自动安装",
                        "status": "warn",
                        "value": "需要 sudo",
                        "hint": "当前用户没有免密 sudo，请手工安装",
                    }
                )
            for item in targets:
                if not can_sudo:
                    break
                command = hints.get(item)
                if not command:
                    continue
                lines = []
                # 兼容预设里带 sudo 的命令：统一改成 sudo -n，root 直接执行
                base = command[5:] if command.startswith("sudo ") else command
                prefix = "" if facts.get("WHOAMI") == "root" else "sudo -n "
                code = shell.run(
                    f"{prefix}bash -lc {shlex.quote(base)}",
                    timeout=600,
                    writer=lines.append,
                )
                installed.append(
                    {
                        "item": item,
                        "status": "ok" if code == 0 else "failed",
                        "command": command,
                        "tail": lines[-5:],
                    }
                )
    finally:
        shell.close()

    return {
        "facts": facts,
        "family": family,
        "checks": checks,
        "installed": installed,
        "ok": not any(item["status"] == "missing" for item in checks),
    }


def local_skill_root():
    root = getattr(settings, "DELIVERY_SKILL_ROOT", "")
    if root:
        return Path(root)
    return Path(settings.BASE_DIR).parent / "deploy" / "skill" / "collab-deploy"


def skill_digest():
    """平台侧部署脚本的内容指纹：文件相对路径 + 内容，与 upload_skill 的上传集合一致。"""
    source = local_skill_root()
    if not source.is_dir():
        return ""
    digest = hashlib.sha256()
    for path in sorted(source.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        digest.update(path.relative_to(source).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def upload_skill(server):
    """把平台自带的部署 Skill 推到服务器，返回远端文件清单。"""
    source = local_skill_root()
    if not source.is_dir():
        raise RemoteError(f"平台侧找不到部署脚本目录：{source}")

    files = []
    for path in sorted(source.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            files.append(path)
    if not files:
        raise RemoteError("部署脚本目录为空")

    remote_root = f"{server.deploy_dir.rstrip('/')}/skill/collab-deploy"
    shell = RemoteShell(server)
    sftp = None
    uploaded = []
    try:
        shell.connect()
        sftp = shell.client.open_sftp()

        def ensure_dir(remote_path):
            current = ""
            for part in remote_path.strip("/").split("/"):
                current += "/" + part
                try:
                    sftp.stat(current)
                except OSError:
                    sftp.mkdir(current)

        ensure_dir(remote_root)
        for path in files:
            relative = path.relative_to(source).as_posix()
            target = f"{remote_root}/{relative}"
            parent = target.rsplit("/", 1)[0]
            ensure_dir(parent)
            sftp.put(str(path), target)
            if path.suffix == ".sh":
                sftp.chmod(target, 0o755)
            uploaded.append(target)
    except RemoteError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RemoteError(f"下发部署脚本失败：{exc}") from exc
    finally:
        if sftp is not None:
            sftp.close()
        shell.close()

    return {
        "root": remote_root,
        "files": uploaded,
        "script": f"{remote_root}/scripts/deploy.sh",
    }
