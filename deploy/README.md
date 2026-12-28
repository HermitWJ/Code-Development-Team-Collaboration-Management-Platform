# 交付部署：服务器对接包（多云）

本目录是「流水线」在服务器侧的执行层。平台负责鉴权、服务器接入、分支白名单、串行、日志与审计；
这里负责**把一条分支真正发布上线**，并适配不同云厂商与 Linux 发行版。

```
deploy/
├── README.md                          ← 本文件
├── skill/collab-deploy/
│   ├── SKILL.md                       初始化 + 部署说明（Agent 可直接调用）
│   ├── scripts/install.sh             一键首次部署（初始化 + 发布 + 建管理员）
│   ├── scripts/bootstrap.sh           全新服务器初始化（依赖/用户/目录/Nginx/systemd）
│   ├── scripts/deploy.sh              发布引擎（doctor/status/capabilities/frontend/backend/all，支持 --target）
│   ├── scripts/entry.sh               平台下发的薄分发器模板（转发内置或自定义引擎）
│   └── references/topology.md         路径、端口、环境变量
├── systemd/collab-web.service.example gunicorn 单元模板
├── systemd/collab-web-worker.service.example 独立部署 worker 单元
└── nginx/collab.conf.example          站点与 /api 反代模板
```

## 全新服务器：一条命令完成首次部署

平台「服务器配置 → 接入指引」可以直接下载 `install.sh`，上传到服务器后执行：

```bash
sudo bash install.sh \
  --repo https://github.com/org/repo.git --branch main \
  --domain collab.example.com \
  --user collab --ssh-pubkey "ssh-ed25519 AAAA..." \
  --admin-user admin
```

它会串起：系统依赖 → Node 20 → MySQL（本机没有则安装）→ 部署用户/目录/代码/venv →
Nginx/systemd（web + worker）→ 迁移/collectstatic/构建前端 → 启动服务 → 建管理员/团队 → 健康检查。
结束打印访问地址与初始密码。重复执行只补缺失项。

只初始化环境、不发布时仍可单独用 `bootstrap.sh`。

## 只初始化环境（bootstrap.sh）

```bash
sudo bash bootstrap.sh --user collab \
  --ssh-pubkey "ssh-ed25519 AAAA... platform-deploy" \
  --repo https://github.com/org/repo.git --branch main \
  --db-name collab --db-user collab --db-password '***'
```

脚本会完成 9 个步骤：系统依赖、Node 20、部署用户、目录、代码克隆、venv/npm 依赖、
MySQL 库与账号、Nginx 站点、systemd 服务（`collab-web` + `collab-web-worker`）、
`/etc/collab-deploy.conf` 与 `/etc/collab/collab.env`。
重复执行只补缺失项；`--check` 只看现状，`--dry-run` 只打印计划。

## 支持范围

| 维度 | 支持 |
| --- | --- |
| 云厂商 | 腾讯云 CVM、阿里云 ECS、华为云 ECS、AWS EC2、Azure VM、GCP CE、自建/物理机、其他 |
| 发行版 | Ubuntu / Debian、RHEL / CentOS / Rocky / Alma / openEuler、Alpine、Amazon Linux |
| 服务管理 | systemd、openrc（Alpine）、supervisorctl |
| 包管理器 | dnf / yum / apt-get / apk / zypper |
| 前端包管理 | npm ci、pnpm、yarn（按锁文件自动选） |
| 登录方式 | SSH 私钥（推荐）或密码 |

平台不要求服务器安装任何 Agent，只要求 SSH 可达。凭据加密存在平台侧，服务器不需要回连平台。
Windows Server 不在支持范围：请用 WSL2，或改用同厂商的 Linux 实例。

## 国内网络与依赖源

- 初始化默认 `--mirror auto`：npm 官方不可达时切国内镜像（pip 清华、npm npmmirror）；
- `--mirror cn` 强制国内；Node 优先从 npmmirror 下载 20.x，失败回退 NodeSource；
- `--mirror global` 全部官方源；
- `--apt-mirror aliyun|tuna` 仅 Debian/Ubuntu，备份后替换 apt 源；
- 部署时 `COLLAB_MIRROR=cn`（默认）让 `pip install` / `npm ci` / `pnpm` 走镜像，
  `/etc/collab-deploy.conf` 里可改 `COLLAB_MIRROR=global` 或直接指定 `PIP_INDEX_URL` / `NPM_REGISTRY`；
- 平台细粒度阶段也会注入 `PIP_INDEX_URL` / `NPM_CONFIG_REGISTRY`，由 `DELIVERY_MIRROR` 控制。

## 仓库绑定逻辑

平台**不 clone 仓库**，只操作服务器上已有的检出：

1. 初始化脚本 `--repo` 把仓库 clone 到 `work_root`；
2. 流水线的 `work_dir` 指向检出里的子目录（单体仓库是 `backend/` 或 `frontend/`）；
3. 流水线阶段里的 `git fetch / checkout` 在这个 `work_dir` 执行，git 会向上找到仓库根；
4. 流水线的 `repo_url` 只是说明与默认值；服务器上的 `repo_url` 用于初始化与一致性检查；
5. 连接测试会检查检出根、`remote.origin.url`、当前分支，与配置不一致时报告 warn。

## 先 doctor，再部署

```bash
cd /www/wwwroot/deploy/skill/collab-deploy
bash scripts/deploy.sh doctor
bash scripts/deploy.sh doctor --install   # 只自动装 git / python3 / nginx
```

`doctor` 会打印发行版、包管理器、init 系统、云厂商标识、依赖完整度、服务状态与磁盘；
它是排查“为什么这台机器部署失败”的第一入口。

## 和平台怎么连

平台的「服务器配置」页把接入流程做成三步：**服务器初始化 → 填地址与凭据 → 测试并下发**。

1. 在服务器上执行 `bootstrap.sh`（上一节），拿到用户、目录、服务名与配置文件路径；
2. 平台「添加服务器」：填公网 IP、SSH 端口、登录用户、与 `--ssh-pubkey` 配对的私钥；
3. 测试连接：平台用 paramiko 连上去，记录主机指纹（TOFU），返回系统与依赖报告；
4. 初始化检查：复核 `work_root / web_root / deploy_dir` 与 git/python/node/nginx/systemd；
5. 下发部署脚本：把本目录推到 `deploy_dir/skill/collab-deploy`；
6. 新建流水线时选这台服务器，阶段命令写：

```bash
bash {script} backend  --branch {branch}
bash {script} frontend --branch {branch}
```

没有选服务器的流水线在平台本机执行（适合同机部署）。

## 服务器首次接入（手工）

推荐直接用 `bootstrap.sh`；下面是它展开后的等价动作，便于理解或定制：

```bash
git clone <仓库地址> /www/wwwroot/collab
mkdir -p /www/wwwroot/deploy
cp -r /www/wwwroot/collab/deploy/* /www/wwwroot/deploy/
chmod +x /www/wwwroot/deploy/skill/collab-deploy/scripts/*.sh

sudo tee /etc/collab-deploy.conf >/dev/null <<'EOF'
COLLAB_ROOT=/www/wwwroot/collab
WEB_ROOT=/www/wwwroot/collab-web
SERVICE_NAME=collab-web
STABLE_BRANCH=main
DB_NAME=collab
DB_USER=root
DB_PASSWORD=REPLACE_ME
BACKEND_HEALTH_URL=http://127.0.0.1:8000/api/v1/teams/
EOF
sudo chmod 600 /etc/collab-deploy.conf

bash /www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh doctor
bash /www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh all --branch main --dry-run
```

systemd 与 Nginx 模板见 `systemd/`、`nginx/`，改完域名与路径后启用。
Alpine 等没有 systemd 的机器，把 `SERVICE_NAME` 指向 openrc 服务或 supervisor 程序名即可。

## 云厂商差异（只影响准备动作）

| 厂商 | 默认用户 | 必做 |
| --- | --- | --- |
| 腾讯云 CVM | root / ubuntu | 安全组放行 22，建议限制来源 IP |
| 阿里云 ECS | root / ecs-user | 安全组放行 22 |
| 华为云 ECS | root | 安全组放行 22 |
| AWS EC2 | ubuntu / ec2-user | 只支持密钥；Security Group 放行 22 |
| Azure VM | azureuser | NSG 放行 22 |
| GCP CE | 自定义 | VPC 防火墙 + 实例元数据 SSH Key |
| 自建/物理机 | root | ufw / firewalld / iptables 三层都要看 |

## 自部署（同机）

平台和发布目标是同一台机器时，流水线「执行服务器」留空即可走本机；但必须用独立 worker：

- `/etc/collab/collab.env` 写 `DELIVERY_WORKER=queue`（bootstrap 已写）；
- `systemctl start collab-web-worker`；
- Web 只创建 `queued` 任务，worker 领取执行；发布后端时只重启 `collab-web`，worker 继续跑完。

完整步骤见 `docs/多人协作管理平台_单服务器自举与部署实验指南.md`。

## 安全边界

- 平台不暴露 shell：分支先过字符集校验（禁止 `..`、首尾斜杠），再过白名单；
- 同一团队同一时刻只跑一条流水线，避免两个目标互相踩检出目录；
- SSH 主机指纹首次成功后固定，变更即拒绝连接（防中间人）；
- 凭据用平台 `SECRET_KEY` 派生密钥加密落库，接口只回显掩码；
- 初始化脚本只在用户自己的服务器上由 root 执行，平台只提供下载，不远程执行；
- 初始化会创建部署用户并配置免密 sudo，建议只放行办公网段 SSH，必要时手工收紧 sudo 范围；
- 部署命令只来自服务端流水线配置，页面无法提交命令；
- 建议给服务单独建系统用户，`/etc/collab-deploy.conf` 权限 600。

## 常见问题

| 现象 | 处理 |
| --- | --- |
| `远端没有分支 xxx` | 先 `git push`；或分支名拼错 |
| `npm ci` 慢/失败 | Node 版本与 lockfile 不匹配；`doctor` 看 node 版本，推荐 20.x |
| 迁移前没有备份 | 检查 `mysqldump` 是否安装 |
| 健康检查 502 | 后端没起来：`journalctl -u collab-web -n 100` |
| 服务重载失败 | `doctor` 看 init 系统；Alpine 用 rc-service，容器用 supervisorctl |
| 部署日志为空 | 平台 `DELIVERY_EXECUTOR` 配成了 `demo`，生产应为 `shell` |
