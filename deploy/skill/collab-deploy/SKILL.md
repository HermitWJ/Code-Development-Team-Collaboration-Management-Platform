---
name: collab-deploy
description: 在任意云厂商的 Linux 服务器上部署 Vue + Django 项目（内置适配多人协作管理平台，也支持通过薄分发器与目标拓扑配置接入多站点或项目自带部署引擎）。当用户提到部署、发版、上线、拉取最新代码、重启 collab-web、构建前端、跑迁移、初始化服务器、排查流水线阶段失败时使用。脚本会自动识别 Ubuntu/Debian、RHEL 系、Alpine、Amazon Linux，以及 systemd/openrc/supervisor。
allowed-tools: Bash, Read, Grep, Glob
---

# 协作平台部署（初始化 + 发布，多云 / 多发行版）

本 Skill 有两步：

1. **`bootstrap.sh`：把一台空服务器变成可接入平台的标准环境**（装依赖、建用户、建目录、克隆代码、venv、Nginx、systemd、配置文件）；
2. **`deploy.sh`：之后的每次发布**（拉分支、构建、迁移、重启、健康检查、回退）。

平台侧只需要 SSH 可达与凭据，不需要在服务器上常驻 Agent。

## Agent 执行准则（用户只说“装一下”时）

用户不应该看到十几条命令。**你（Agent）负责全部执行**，只在信息缺失时问一个问题。

1. **先探测**：`uname -a`、`/etc/os-release`、`whoami`、`df -h /`、`free -m`、
   是否已有 `git`/`python3`/`node`/`nginx`/`mysqld`；
2. **找仓库地址**：如果当前目录是 git 仓库，取 `git remote get-url origin`；
   找不到就只问用户一句「平台代码仓库地址是什么？」，不要问其它参数；
3. **推断域名**：优先用用户给的域名；没有就取云厂商元数据或公网 IP（腾讯云
   `http://metadata.tencentyun.com/latest/meta-data/public-ipv4`）；
4. **执行一键部署**（不要手工拆成 bootstrap + deploy）：

   ```bash
   sudo bash scripts/install.sh --yes --repo "<仓库地址>" --domain "<域名或IP>"
   ```

   `--yes` 会自动：建管理员、生成数据库口令、创建后端/前端自部署流水线；
   用户已经给了公钥时加 `--ssh-pubkey "<公钥>"`，否则先装完再提醒补；
5. **解读结果**：从输出里取访问地址、管理员账号、初始密码（只出现一次）；
   只向用户汇报这三样 + 服务名，不要贴整段日志；
6. **失败时自己修**：读输出最后 20 行，按下面「排错」判断；修完直接重跑
   `install.sh --yes`（幂等），不要把报错原样丢给用户；
7. **验证**：`systemctl is-active collab-web collab-web-worker`、
   `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/api/v1/teams/`（401 正常）。

**唯一必须问用户的**：仓库地址（如果无法从 git 推断）。
域名、数据库口令、管理员密码、部署用户都可以自动生成或推断。

## 0. 一键首次部署（推荐）

新服务器上执行一条命令，脚本会完成初始化 + 首次发布 + 建管理员 + 启动服务：

```bash
sudo bash install.sh \
  --repo https://github.com/org/repo.git --branch main \
  --domain collab.example.com \
  --user collab --ssh-pubkey "ssh-ed25519 AAAA..." \
  --admin-user admin
```

Agent 场景可以直接 `--yes` 省掉所有可选参数，并自动创建自部署流水线：

```bash
sudo bash install.sh --yes --repo https://github.com/org/repo.git
```

不填数据库口令会自动生成并写入 `/etc/collab/collab.env`；本机没有 MySQL 时会自动安装（`--no-mysql` 可关闭）。

结束后会打印：

- 访问地址（`http://域名/`）；
- 管理员账号与初始密码（只显示一次）；
- 数据库口令位置、服务名、排错命令。

脚本内部依次调用 `bootstrap.sh` → `deploy.sh` → 启动 `SERVICE` 与 `SERVICE-worker` → `bootstrap_platform`。
重复执行是幂等的：已有配置不覆盖、已有管理员不重置密码（`--reset-password` 才重置）。

## 0.1 只初始化环境（bootstrap.sh）

如果只想把机器准备好，不立刻发布，可以用 `bootstrap.sh`：

```bash
sudo bash bootstrap.sh --user collab \
  --ssh-pubkey "ssh-ed25519 AAAA... platform-deploy" \
  --repo https://github.com/org/repo.git --branch main \
  --db-name collab --db-user collab --db-password '***'
```

只检查、不改机器：

```bash
bash bootstrap.sh --check
```

先看计划再执行：

```bash
sudo bash bootstrap.sh --user collab --dry-run
```

脚本按顺序完成 9 件事：

> 国内网络：`--mirror auto`（默认）会在 npm 官方不通时自动切国内；也可显式 `--mirror cn`
> 使用清华 pip + npmmirror（Node 从 npmmirror 下载），`--apt-mirror aliyun|tuna` 仅 Debian/Ubuntu 换 apt 源。

| 步骤 | 内容 |
| --- | --- |
| 1 | 安装 git / curl / rsync / sudo / 编译工具 / python3 / venv / pip / nginx / MySQL 客户端 |
| 2 | 安装 Node.js 20（NodeSource，失败回退发行版仓库） |
| 3 | 创建部署用户，写入 `authorized_keys`，配置免密 sudo |
| 4 | 创建 `/www/wwwroot/collab/{backend,frontend}`、`collab-web`、`deploy`、备份目录 |
| 5 | 克隆仓库，创建 venv，安装 pip / npm 依赖，并把仓库里的 `deploy/` 同步到 `deploy_dir` |
| 6 | 可选创建 MySQL 库与账号（云数据库场景会打印手工 SQL） |
| 7 | 写 Nginx 站点（SPA 回退、`/api/` 反代、static/media）并重载 |
| 8 | 写 systemd 单元（`collab-web` + `collab-web-worker`）并 enable |
| 9 | 写 `/etc/collab-deploy.conf` 与 `/etc/collab/collab.env`（含随机 SECRET_KEY） |

幂等：重复执行只补缺失项；已有配置默认不覆盖，`--force` 才会覆盖并先备份。
`--check` 不需要 root；`--dry-run` 不会修改机器。

执行完脚本会打印「接入平台需要的信息」：地址、用户、工作目录、服务名、配置文件路径。
把这些填进平台「服务器配置」，点「测试连接」即可。

## 仓库从哪来（平台不 clone）

- 初始化脚本用 `--repo` 把仓库 **clone 一次**到 `work_root`（默认 `/www/wwwroot/collab`）；
- 流水线的 `work_dir` 必须指向该检出里的子目录（单体仓库：`backend/` 或 `frontend/`）；
- 平台只执行 `git fetch / checkout`、构建、迁移，**不会因为流水线里填了 repo_url 就自动 clone**；
- 连接测试会读 `git rev-parse --show-toplevel` / `remote.origin.url` / 当前分支，
  与「服务器配置」里的默认仓库不一致时给 warn。

## 先跑 doctor，不要凭猜测部署

```bash
bash scripts/deploy.sh doctor
```

输出会给出：发行版、包管理器、init 系统、云厂商标识、git/python/node/nginx/mysql 是否齐全、服务状态、磁盘。
缺依赖时可加 `--install` 自动安装 git / python3 / nginx（不会自动装 Node，避免覆盖系统包）。

```bash
bash scripts/deploy.sh doctor --install
```

## 两种使用方式

### 1. 平台流水线（推荐）

平台「服务器配置」页已经完成：选云厂商 → 填地址与凭据 → 测试连接 → 初始化 → 下发部署脚本。
初始化脚本本身可以在「接入指引」里下载，用 scp 传到新服务器执行；也可以在服务器上直接 clone 仓库运行。
之后流水线阶段直接写标准契约：

```bash
bash {script} backend --branch {branch}
bash {script} all --branch {branch}
bash {script} all --target new --branch {branch}   # 多站点/变体
```

平台「下发部署脚本」会先只读预检再确认下发，产物分为三层（互不覆盖自定义文件）：

```
<部署脚本目录>/
├── deploy.sh                         # 薄分发器（统一入口，支持 --target / capabilities）
├── deploy.conf                       # 模式配置：builtin / custom / existing
├── targets/<目标名>.conf             # 每个目标的目录、解释器、服务、健康检查、跳过迁移等
└── .collab/engine/scripts/deploy.sh  # 平台内置引擎（只托管同步这一个文件）
```

- 若服务器已有自定义部署引擎（如 `nky-deploy`），选择「薄分发器转发到项目自带引擎」：平台只写薄分发器与 `targets/<名称>.conf`，`--target` 会转成目标里的 `TARGET_ENGINE_ARGS`（如 `new`）传给自定义引擎；也可以在「已有脚本」模式直接绑定服务器已有入口而不写任何文件。
- 若目标路径已有非平台托管文件，默认策略 `keep` 保留自定义入口并直接绑定它；`backup`/`overwrite` 覆盖前会把旧文件备份到 `.collab/backups/<时间戳>/`，界面支持「回滚上一版」。
- 平台内置引擎读取顺序：`/etc/collab-deploy.conf` → `--config` → `targets/<目标>.conf` → CLI 参数；因此检查报告与发版使用的是同一个目标解释器和 `SERVICE_NAME`。
- 能力标签：`bash {script} capabilities --target <名称>` 返回 `manages_git` / `manages_rollback` / `manages_health_check`。内置引擎默认全接管，平台会自动让位重复的拉取代码、健康检查与失败自动回退阶段。

平台会注入 `{branch}`、`{script}`、`{work_dir}`，并把 stdout 实时写进部署日志。
凭据只存在平台侧（加密），服务器不需要开放任何入站端口给平台。

### 2. 服务器命令行

```bash
bash scripts/deploy.sh doctor
bash scripts/deploy.sh status
bash scripts/deploy.sh backend  --branch main
bash scripts/deploy.sh frontend --branch feature/xxx
```

先看 `doctor` / `status` 再发版；没指明范围时不要替用户决定前端还是后端——**发后端会重启服务**。

## 自动适配了什么

只面向 Linux 服务器；Windows Server 请用 WSL2，或换成同厂商的 Linux 实例。

| 维度 | 处理方式 |
| --- | --- |
| 发行版 | 读 `/etc/os-release`，识别 Debian/Ubuntu、RHEL/CentOS/Rocky/Alma/openEuler、Alpine、Amazon Linux |
| 包管理器 | 依次探测 dnf / yum / apt-get / apk / zypper |
| 服务管理 | systemd（reload→restart）→ rc-service → supervisorctl，都没有则明确报错 |
| Node | `command -v node` → `/usr/local/bin` → nvm（`$HOME/.nvm/nvm.sh`）兜底，非登录 shell 也能找到 |
| 前端包管理器 | 有 `pnpm-lock.yaml` 用 pnpm、`yarn.lock` 用 yarn、`package-lock.json` 用 npm ci |
| Python | 优先 `backend/.venv/bin/python`，没有则用系统 python3 + `-m pip` |
| 健康检查 | curl 优先，退化为 wget；2xx/3xx/4xx 视为服务存活 |
| SELinux | Enforcing 时对 Web 根目录执行 `restorecon` |

云厂商矩阵（只影响默认用户与提示，不改变执行逻辑）：

| 厂商 | 默认用户 | 注意 |
| --- | --- | --- |
| 腾讯云 CVM | root / ubuntu | 安全组放行 22；Ubuntu 镜像常见 ubuntu |
| 阿里云 ECS | root / ecs-user | 安全组；Alibaba Cloud Linux 用 dnf |
| 华为云 ECS | root | EulerOS 用 dnf |
| AWS EC2 | ubuntu / ec2-user | 只支持密钥；Security Group 放行 22 |
| Azure VM | azureuser | NSG 放行 22 |
| GCP CE | 自定义 | VPC 防火墙 + 元数据 SSH Key |
| 自建/物理机 | root | 防火墙三层：ufw / firewalld / iptables |

## 脚本做了什么

- **前端**：快照 `dist` → `git fetch` + `checkout -B` + `reset --hard` → 依赖变化时安装 → 构建 → 校验 `dist/index.html` → 写版本戳 → `rsync` 到 Web 根目录 → 健康检查。
- **后端**：快照代码 → 拉分支 → 安装依赖 → 有待执行迁移时先 `mysqldump` 备份再 `migrate` → `collectstatic` → 按 init 系统重载 → 健康检查。
- **失败回退**：按快照还原 `dist` 与代码并重启；发布的是联调分支时，再尝试重新发布稳定分支（默认 `main`）。

**数据库不自动回滚**：迁移已执行但代码回退后 schema 比代码新，用备份覆盖会丢部署后写入的数据。脚本只打印备份路径。

## 配置

优先读 `/etc/collab-deploy.conf`（`source` 语义），没有就用内置默认值：

```bash
COLLAB_ROOT=/www/wwwroot/collab
BACKEND_DIR=$COLLAB_ROOT/backend
FRONTEND_DIR=$COLLAB_ROOT/frontend
WEB_ROOT=/www/wwwroot/collab-web
SERVICE_NAME=collab-web
STABLE_BRANCH=main
DB_NAME=collab
DB_USER=root
DB_PASSWORD=          # 600 权限，不要入库
BACKEND_HEALTH_URL=http://127.0.0.1:8000/api/v1/teams/
```

平台「服务器配置」里的工作目录 / 服务名 / Python 路径会写进流水线命令或部署脚本，二者保持一致即可。

## 首次接入清单

1. 云控制台：放行 22（最好只放行办公出口 IP），准备密钥或密码；
2. 把 `bootstrap.sh` 传到新服务器（平台「接入指引」可下载），执行第 0 节的初始化命令；
3. 平台「服务器配置」：地址、用户、私钥 → 测试连接（应在线）；
4. 「初始化检查」复核依赖（正常应全部 ok）；
5. 新建流水线，选这台服务器，阶段写 `bash {script} backend --branch {branch}`；
6. 先 `deploy.sh ... --dry-run` 核对，再正式发布。

## 出问题怎么判断

| 现象 | 排查 |
| --- | --- |
| 平台报“认证失败” | 用户名与镜像不匹配（Ubuntu 常见 ubuntu），或私钥带口令 |
| 平台报“连接超时” | 安全组/防火墙没放行 22，或 IP 不是公网地址 |
| 主机指纹不一致 | 服务器重装过；确认后到「服务器配置」清空指纹再连 |
| `npm run build` 失败 | 代码问题；把编译错误原文交回开发者，不要手改服务器代码 |
| `migrate` 失败 | 看 `$BACKUP_DIR/db/` 是否有 dump；先回滚代码再人工处理数据库 |
| 健康检查一直非 2xx/3xx | `systemctl status collab-web` / `journalctl -u collab-web -n 100` |
| 服务名不存在 | 用 `doctor` 确认 init 系统，再改 `SERVICE_NAME` |
| 前端 404 / 老页面 | 产物没同步：确认 `WEB_ROOT` 与 Nginx `root` 一致 |

## 不要做

- 不要在服务器上直接改代码后再发布，下次 `reset --hard` 会覆盖；
- 不要把 `DB_PASSWORD`、`DJANGO_SECRET_KEY`、AI Key 写进仓库；
- 不要在未确认备份的情况下手工 `migrate`；
- 不要为了绕过失败删除备份目录。
