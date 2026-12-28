# 协作平台部署拓扑

## 多云拓扑

```mermaid
flowchart LR
    P["平台（Django）"] -->|SSH 22| S1["腾讯云 CVM<br/>Ubuntu 22.04"]
    P -->|SSH 22| S2["阿里云 ECS<br/>Alibaba Cloud Linux"]
    P -->|SSH 22| S3["AWS EC2<br/>Ubuntu / Amazon Linux"]
    P -->|SSH 22| S4["自建机房<br/>Rocky / openEuler"]
    S1 --> W["Nginx → Vue dist"]
    S1 --> G["gunicorn → Django"]
    G --> M[("MySQL")]
```

平台只依赖 SSH，不需要在服务器上装 Agent，也不需要服务器回连平台。

## 自动探测项

| 项 | 来源 | 用途 |
| --- | --- | --- |
| 发行版 | `/etc/os-release` | 选包管理器与安装命令 |
| 包管理器 | `dnf / yum / apt-get / apk / zypper` | doctor --install、依赖补齐 |
| init 系统 | `systemctl / rc-service / supervisorctl` | 服务重载策略 |
| Node | PATH → `/usr/local/bin` → nvm | 前端构建 |
| Python | `.venv/bin/python` → `python3` | 迁移与 collectstatic |
| 云厂商 | `/sys/class/dmi/id/sys_vendor` | 报告展示与排错线索 |

## 机器与进程

| 项 | 值 |
| --- | --- |
| 入口 | Nginx 80/443，静态站点根 `/www/wwwroot/collab-web` |
| API | Nginx `location /api/` → `127.0.0.1:8000` |
| 后端 | gunicorn（`collab-web.service` 或 openrc/supervisor 同名服务） |
| 同步 worker | `python manage.py code_sync_worker`（可选常驻） |
| 数据库 | MySQL 8.0，库名 `collab` |
| 媒体 | `<backend>/media/` |
| 静态 | `<backend>/staticfiles/` |
| 镜像仓库 | `<backend>/.git-mirrors/` |
| 部署日志 | `<backend>/.deploy-logs/`（平台写入） |
| 备份 | `/www/wwwroot/.deploy-backups/<时间戳>/` |

## 环境变量（平台侧）

| 变量 | 说明 |
| --- | --- |
| `DELIVERY_EXECUTOR` | `shell`（生产）/ `demo`（本地演示） |
| `DELIVERY_LOG_ROOT` | 部署日志目录，默认 `backend/.deploy-logs` |
| `DELIVERY_RUN_TIMEOUT` | 单次部署整体时限（秒），默认 1800 |
| `DELIVERY_SKILL_ROOT` | 平台侧 Skill 目录，默认仓库根 `deploy/skill/collab-deploy` |
| `COLLAB_MIRROR` | `cn`（默认）用国内 pip/npm 镜像，`global` 用官方源 |
| `PIP_INDEX_URL` / `NPM_REGISTRY` | 覆盖镜像地址；初始化脚本会写入 `/etc/collab-deploy.conf` |
| `SSH` 相关 | 无额外环境变量；凭据在「服务器配置」里加密保存 |

## 发布顺序

```mermaid
flowchart LR
    A["平台：运行流水线"] --> B["SSH 连接目标服务器"]
    B --> C["阶段 1 拉取代码"]
    C --> D["阶段 2 安装依赖"]
    D --> E["阶段 3 构建/迁移"]
    E --> F["阶段 4 重启服务"]
    F --> G["阶段 5 健康检查"]
    G -->|失败| H["回退生产分支"]
    H --> I["记录留痕"]
```

流水线按「项目 + 检出目录」互斥：同一项目的并发发布会被拒绝，不同项目共用同一 `work_dir` 也会在保存或触发时被拦截；不同项目使用独立目录时可以并行发布。下发脚本时每个站点对应 `targets/<名称>.conf`，命令通过 `bash {script} all --target <名称> --branch {branch}` 选择。

## 权限

- 查看流水线/记录/服务器：团队成员；
- 新建、修改、测试、初始化、下发脚本、删除服务器：负责人 / 管理员；
- 触发、取消、回退：团队成员，但分支必须在白名单内；
- 命令只在服务端配置里维护，接口请求体不接受命令字段。
