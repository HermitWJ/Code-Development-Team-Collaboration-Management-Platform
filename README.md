# 多人协作管理平台

> 全栈实现：需求单 + 代码工程 + 协作与代码评审域 · Vue 3 + Django + MySQL · 更新 2026-12-01
> 需求与架构依据：`docs/多人协作管理平台_需求架构设计_需求单管理页.md`（v1.3）
> 评审域依据：`docs/多人协作管理平台_协作与代码评审域_功能设计.md`
> AI CR 下钻：`docs/多人协作管理平台_AI代码评审AICR_范围与上下文设计.md`
> 交付部署：`docs/多人协作管理平台_交付部署域_流水线与部署记录设计.md`
> 视觉依据：`前端视觉设计调研与设计准则.md`（本地设计稿，按 .git/info/exclude 不入库）

## 方向声明

**工程控制台（Engineering Console）**：这是给多人协作团队用的开发者工作台，不是作品集。近黑三层底、1px 结构线、等宽字承载单号与编号、单一低饱和青绿只标记「当前所在」与主动作；全无衬线 / 等宽字体，**不用中文艺术字、纸感 ins 风、渐变光晕**。科技感来自信息密度与秩序，不来自霓虹特效。

第二次评审后确定的三条硬约束：

1. **平台级命名**：侧栏品牌 / 登录页 / 浏览器标题是「协作平台」；当前页 H1 是「需求单」；面包屑 `协作平台 / 项目管理 / 需求单`。导航按平台能力域分组（项目管理 / 代码工程 / 交付部署 / 洞察），Git 仓库、分支查看、流水线、部署记录等 9 项已占位。
2. **状态即路径**：列表每行是 6 段迷你进度条，详情是带节点、连线与每步时间的横向流程图；已挂起 / 已取消走旁路标注，不硬塞进主线。
3. **一屏一个焦点**：需求表格与进度是主角，顶部只给上下文，不做 KPI 卡片或统计大屏。

联网调研结论、设计令牌与反模式清单在 `前端视觉设计调研与设计准则.md`；平台定位与导航扩展位在 v1.3 设计文档。

## 本次交付

| 层 | 内容 |
| --- | --- |
| 后端 | Django + DRF：团队域、需求单域、发号、状态机（含验收通过）、乐观锁、commit 标题模板、成员反查鉴权、统一错误码；**代码工程域**（仓库只读接入、迁出点、提交树、webhook 同步）；**协作与代码评审域**（变更集、评审轮次、行级意见与回复、双待办、发布门禁、自动建单、Git 合并检测、轻量 state 接口）；**交付部署域**（多云服务器接入、SSH 远程执行、流水线、串行锁、增量日志、失败回退、部署审计） |
| 前端 | Vue 3 + Vite + Pinia + Vue Router：平台级导航、团队/项目切换、需求单页、分支提交树、代码提交与 diff；**代码评审工作台**（待我评审 / 待我处理、三页签详情、行内 SVG 评论、P0-P2、回复与解决、门禁与验收按钮）；**服务器配置**（云厂商引导、私钥/密码接入、连接测试与环境报告）；**流水线**（阶段编排、分支白名单、运行弹窗与实时控制台）；**部署记录**（筛选汇总、阶段时间线、增量日志、回退） |
| 可视化 | `StoryProgress.vue`：6 段迷你进度条 + 详情横向流程图；评审页球权提示、门禁清单、评审轮次；流水线阶段条与实时日志控制台 |
| 数据 | 需求/团队/代码工程/评审/交付部署域自建表 + Django 内置用户表；MySQL 8.0 为正式库，sqlite 为本地烟测分支 |
| 辅助 | `seed_demo.py` 演示数据、`smoke_test.py` 端到端验收（76 组）、`.env.example` 变量清单、`deploy/` 多云部署引擎与 Skill、`docs/` 设计文档 |

```mermaid
flowchart TB
    A["Vue3 页面<br/>App Shell"] --> B["Vite 代理<br/>/api"]
    B --> C["Django DRF<br/>鉴权与序列化"]
    C --> D["领域层<br/>取号 状态机 标题"]
    D --> E["MySQL<br/>或本地 sqlite"]
```

## 技术栈与版本

| 项 | 版本 / 说明 |
| --- | --- |
| Python | 3.10（本机验证环境） |
| Django | `>=3.2.25,<5.0`，本机 3.2.25 |
| DRF | `>=3.12,<3.16` |
| 数据库驱动 | `PyMySQL>=1.1,<2.0`（纯 Python，Windows 无需编译 mysqlclient） |
| SSH | `paramiko>=3.4,<4.0`（平台连接用户服务器；本地 demo 模式不需要） |
| Node | 22（本机验证环境） |
| Vue / Router / Pinia | `^3.4.21` / `^4.3.0` / `^2.1.7` |
| Vite | `^5.2.8` |

前端**不依赖任何 UI 组件库**，也没有 axios（用原生 `fetch` 封装），依赖只有 vue / vue-router / pinia / vite。

## 目录

```
docs/                     设计文档（需求、代码工程、评审、通知、AI CR）
backend/
  manage.py  requirements.txt  .env.example
  seed_demo.py            本地演示数据
  smoke_test.py           端到端验收（38 组检查）
  test/                   单元测试（按 app 分子目录、按主题拆成 test_*.py）
  config/                 settings / urls / wsgi / asgi
  apps/common/            权限类、异常、查询隔离、分页
  apps/accounts/          登录 / 注册（邀请链接、邮箱验证码）/ 当前用户 / 退出 / 用户搜索
  apps/teams/             Team / TeamMember / TeamCounter + 成员管理
  apps/stories/           Story / StoryTransition + 发号、状态机、commit 标题
  apps/code/              CodeBranch / SyncTask / ChangeSet / CodeReview / ReviewComment
                          git 只读操作、迁出点、webhook、评审服务与门禁
  apps/delivery/          DeployServer / Pipeline / Deployment + 多云 SSH 执行器
  apps/mcp/              MCP 能力外接：令牌 / JSON-RPC / 工具注册表 / 调用审计
                         tools/story.py 需求单工具；review、delivery 后续接入
frontend/
  package.json  vite.config.js  index.html  .env.example
  src/config/menuConfig.js      平台导航唯一数据源（按能力域分组）
  src/config/constants.js       展示用中文标签 + 六步状态主线 + P0-P2 + 部署状态
  src/styles/                   tokens.css / base.css / components.css（深色设计系统）
  src/router / stores / api / utils
  src/layouts/AppShell.vue
  src/components/               SideNav / TopBar / TeamSwitcher / TeamManageDrawer / ToastHost
  src/views/Login.vue
  src/views/story/              StoryManage + components/
                                （含 StoryProgress.vue 状态流程图）
  src/views/code/               项目管理 / 分支查看 / 代码提交 / commit 详情
                                / ReviewList / ReviewDetail
  src/views/code/components/    ReviewCommentCard.vue（行内评论卡片）
  src/views/agents/             AssistantHome.vue（平台助手）
                                / McpAccess.vue（能力外接：令牌与审计）
  src/views/delivery/           EnvironmentList / PipelineList / DeploymentList
  src/views/delivery/components ServerFormModal / ServerReportModal / RunPipelineModal
                                / PipelineFormModal / DeployLog
  src/components/GitGraph.vue   分支提交树（手写 SVG 泳道图）
deploy/                         服务器侧：初始化/部署引擎、Skill、systemd/Nginx 模板
  skill/collab-deploy/          SKILL.md + scripts/install.sh + scripts/bootstrap.sh
                                + scripts/deploy.sh + references/topology.md
```

## 设计文档

所有设计稿统一放在 `docs/`，不再散落在仓库根目录：

- `docs/多人协作管理平台_需求架构设计_需求单管理页.md`
- `docs/多人协作管理平台_代码工程域_仓库同步与分支树设计.md`
- `docs/多人协作管理平台_协作与代码评审域_功能设计.md`
- `docs/多人协作管理平台_通知与协作触达_方案设计.md`
- `docs/多人协作管理平台_实时通知渠道_方案评估.md`
- `docs/多人协作管理平台_AI代码评审AICR_范围与上下文设计.md`
- `docs/多人协作管理平台_交付部署域_流水线与部署记录设计.md`
- `docs/多人协作管理平台_能力MCP外置与智能体瘦身设计.md`
- `docs/多人协作管理平台_单服务器自举与部署实验指南.md`

视觉调研稿 `前端视觉设计调研与设计准则.md` 属于本地个人设计材料，按 `.git/info/exclude` 不入库。

## 快速启动

以下命令用 Git Bash（Windows）执行；PowerShell 把 `export VAR=x` 换成 `$env:VAR="x"`。

### A. 本地烟测：不需要 MySQL 服务

```bash
# 终端 1：后端
cd backend
python -m venv .venv
source .venv/Scripts/activate
pip install -r requirements.txt
export DB_ENGINE=sqlite
python manage.py migrate
python seed_demo.py
python manage.py test
python smoke_test.py
python manage.py runserver 127.0.0.1:8000

# 终端 2：前端（另开一个）
cd frontend
npm install
npm run dev
```

浏览器打开 `http://127.0.0.1:5173`，用演示账号登录。Vite 把 `/api` 代理到 `8000`，所以不需要 CORS 配置。

### B. 接 MySQL 8.0（正式库）

```bash
mysql -u root -p -e "CREATE DATABASE collab DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"

cd backend
export DB_ENGINE=mysql
export DB_NAME=collab DB_USER=root DB_PASSWORD='<你的口令>' DB_HOST=127.0.0.1 DB_PORT=3306
export DJANGO_SECRET_KEY='<随机字符串>'
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

口令只通过环境变量注入，不要写进任何提交文件；仓库里只有 `.env.example` 变量清单。

### C. 演示账号

| 账号 | 角色 | 口令 |
| --- | --- | --- |
| `zhangsan` | 星河项目组 owner | `demo12345` |
| `lisi` | 成员 | `demo12345` |
| `wangwu` | **不属于该团队**（用于验证 403） | `demo12345` |

口令可用 `DEMO_PASSWORD` 环境变量覆盖。**`seed_demo.py` 仅用于本地演示，生产环境不要执行，也不要沿用这些账号与口令。**

演示库预置 8 条历史需求（`STAR-1016` ~ `STAR-1023`），计数器停在 1023，所以登录后新建的第一条正好是 `STAR-1024`，与设计文档的贯穿例子一致。

## 环境变量清单

| 变量 | 默认值 | 用途 |
| --- | --- | --- |
| `DB_ENGINE` | `mysql` | `mysql` / `sqlite` |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` / `DB_HOST` / `DB_PORT` | `collab` / `root` / 空 / `127.0.0.1` / `3306` | MySQL 连接 |
| `DJANGO_SECRET_KEY` | 开发占位值 | 生产必须注入 |
| `DJANGO_DEBUG` | `true` | 生产设为 `false` |
| `DEMO_PASSWORD` | `demo12345` | 仅 `seed_demo.py` 与 `smoke_test.py` 使用 |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost,testserver` | **生产必配**（如 `hermitwj.site,www.hermitwj.site`）；不配的话线上请求会被 Django 拦成 400 |
| `STATIC_ROOT` | `backend/staticfiles` | `collectstatic` 的落点 |
| `GIT_MIRROR_ROOT` | `backend/.git-mirrors` | 镜像仓库根目录，生产建议放大盘 |
| `GIT_WEBHOOK_SECRET` | 空 | webhook 签名密钥；**不配则 webhook 一律拒绝**（安全默认） |
| `DELIVERY_EXECUTOR` | `shell` | 部署执行器：`shell` 真跑命令（服务器）/ `demo` 只输出模拟日志（本地） |
| `DELIVERY_WORKER` | `thread` | 执行位置：`thread` Web 线程（本地）/ `queue` 独立 worker（平台自部署必须） |
| `DELIVERY_LOG_ROOT` | `backend/.deploy-logs` | 部署日志落盘目录，不入库 |
| `DELIVERY_RUN_TIMEOUT` | `1800` | 单次部署整体时限（秒） |
| `DELIVERY_SKILL_ROOT` | `deploy/skill/collab-deploy` | 平台侧部署 Skill 目录（下发脚本的源） |
| `DELIVERY_MIRROR` | `cn` | 依赖源：`cn` 走清华 pip / npmmirror，`global` 用官方源 |
| `DELIVERY_PIP_INDEX_URL` / `DELIVERY_NPM_REGISTRY` | 空 | 覆盖镜像地址；细粒度阶段会注入到目标服务器 |
| `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | 空 / `465` / 空 / 空 | 注册验证码 SMTP；`EMAIL_HOST` 为空时自动关闭邮箱注册（只剩邀请注册） |
| `EMAIL_USE_SSL` / `EMAIL_USE_TLS` | `true` / `false` | 465 用 SSL，587 用 STARTTLS；两者互斥，同开时以 SSL 为准 |
| `DEFAULT_FROM_EMAIL` | `协作平台 <noreply@localhost>` | 验证码邮件的发件人显示名 |
| `REGISTRATION_EMAIL_ENABLED` | 跟随 `EMAIL_HOST` 是否配置 | 强制开/关邮箱注册；邀请链接注册始终可用 |
| `REGISTRATION_CODE_TTL_MINUTES` / `REGISTRATION_INVITE_TTL_DAYS` | `5` / `7` | 验证码有效期（分钟）/ 邀请链接有效期（天） |
| `THROTTLE_REGISTER` / `THROTTLE_SEND_CODE` | `20/min` / `10/min` | 注册与发码接口限流（按 IP） |

程序只读进程环境变量，不会自动加载 `.env` 文件；`.env.example` 只是清单。

## 接口摘要

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/api/v1/auth/login/` | 登录，返回 `Token` |
| `GET` | `/api/v1/auth/register/options/` | 注册能力探测：是否开放邮箱验证码 |
| `POST` | `/api/v1/auth/register/send-code/` | 发注册验证码（同邮箱 60 秒冷却、每小时 5 次） |
| `POST` | `/api/v1/auth/register/` | 邮箱验证码注册 |
| `GET` / `POST` | `/api/v1/auth/register/invite/{token}/` | 邀请预览 / 凭邀请注册并自动入队（团队设了邀请码时须带 `team_code`） |
| `GET` / `POST` | `/api/v1/auth/register/admin-key/{token}/` | 管理员密钥预览 / 凭密钥注册并获得建团资格 |
| `GET` / `POST` / `DELETE` | `/api/v1/teams/{id}/invites/...` | 生成 / 查看 / 撤销注册邀请（管理员） |
| `GET` / `POST` / `DELETE` | `/api/v1/teams/{id}/invite-code/` | 查看状态 / 生成或轮换 / 停用团队邀请码（管理员，原文只返回一次） |
| `GET` / `POST` | `/api/v1/platform/team-admin-keys/` | 平台超管：查看 / 发放团队管理员密钥（不绑定团队，原文只返回一次） |
| `DELETE` | `/api/v1/platform/team-admin-keys/{id}/` | 平台超管：作废未使用的密钥 |
| `GET` / `POST` | `/api/v1/teams/` | 我的团队 / 建团（仅团队管理员，平台超管也不行） |
| `GET` / `POST` / `DELETE` | `/api/v1/teams/{id}/members/...` | 成员管理 |
| `GET` / `POST` | `/api/v1/teams/{id}/stories/` | 需求单列表（分页/筛选）/ 新建 |
| `GET` / `PATCH` | `/api/v1/teams/{id}/stories/{sid}/` | 详情（含 `commit_title` 与流转记录）/ 编辑 |
| `GET` / `POST` | `.../{sid}/transitions/` | 流转历史 / 状态轮转 |
| `GET` | `/api/v1/teams/{id}/code/branches/` | 分支列表（迁出点 / HEAD / 同步状态） |
| `GET` | `/api/v1/teams/{id}/code/graph/` | 分支提交树（节点 + 父提交关系） |
| `GET` | `/api/v1/teams/{id}/code/commits/{sha}/diff/` | commit 变更文件与 diff（实时取自镜像仓库，不入库） |
| `GET` / `POST` | `/api/v1/teams/{id}/code/change-sets/` | 变更集列表 / 基于分支创建或刷新 |
| `GET` | `/api/v1/teams/{id}/code/change-sets/{cid}/` | 变更集详情：文件、相对基线的 commit、评审轮次、意见 |
| `GET` | `/api/v1/teams/{id}/code/change-sets/{cid}/state/` | 轻量状态：评论/回复/解决后刷新，不重算 diff |
| `POST` | `.../change-sets/{cid}/reviews/` | 提交一轮评审结论 |
| `GET` / `POST` | `.../change-sets/{cid}/comments/` | 行级意见列表 / 新增意见或回复 |
| `PATCH` | `.../comments/{id}/` | 编辑 / 标记已解决 |
| `GET` | `/api/v1/teams/{id}/code/review-inbox/` | 评审工作台：待我评审 / 待我处理 |
| `POST` | `/api/v1/teams/{id}/code/sync/` | 手动立即同步一条分支 |
| `POST` | `/api/v1/teams/{id}/code/projects/inspect/` | 检查仓库连通性并列出远端分支 |
| `POST` | `/api/v1/webhooks/git/{token}/` | Git push 事件入口（公开，靠 token + 签名鉴权） |

交付部署域（前缀 `/api/v1/teams/{team_id}/delivery/`）：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `providers/` | 云厂商 / 系统预设目录 |
| `GET` | `bootstrap-script/` | 下载全新服务器初始化脚本（团队鉴权） |
| `GET` | `install-script/` | 下载一键首次部署脚本（初始化 + 发布 + 建管理员） |
| `GET` | `skill-package/` | 下载整个 Skill 包（zip，解压到 `~/.codebuddy/skills/`） |
| `GET` / `POST` | `servers/` | 服务器列表（含统计）/ 添加（负责人/管理员） |
| `GET` / `PATCH` / `DELETE` | `servers/{id}/` | 详情（含绑定流水线）/ 修改 / 删除（被占用时 409） |
| `POST` | `servers/{id}/test/` | SSH 连接 + 环境探测，回写状态与 facts |
| `POST` | `servers/{id}/bootstrap/` | 建目录 + 依赖检查（`install=true` 尝试安装基础依赖） |
| `POST` | `servers/{id}/upload-skill/` | 通过 SFTP 下发部署脚本 |
| `POST` | `servers/{id}/reset-fingerprint/` | 重装系统后清空主机指纹 |
| `GET` / `POST` | `pipelines/` | 流水线列表（含统计/阶段模板）/ 新建（负责人/管理员） |
| `GET` / `PATCH` / `DELETE` | `pipelines/{id}/` | 详情（含最近 5 次）/ 修改 / 删除 |
| `POST` | `pipelines/{id}/run/` | 触发发布，202 返回部署记录 |
| `GET` | `pipelines/{id}/branches/` | 分支候选（项目分支 + 白名单） |
| `GET` | `deployments/` | 部署记录：状态/流水线/分支/操作人/时间范围 + 汇总 + 分页 |
| `GET` | `deployments/{id}/` | 记录详情（阶段状态、退出码、错误） |
| `GET` | `deployments/{id}/log/` | 增量日志（`offset` / `tail`） |
| `POST` | `deployments/{id}/cancel/` | 取消（发起人或管理员） |
| `POST` | `deployments/{id}/rollback/` | 回退生产分支（生成新记录） |

认证头：`Authorization: Token <token>`。URL 里的 `team_id` 只是查询线索，服务端一律用登录态反查 `team_member`，查不到返回 `403 NOT_TEAM_MEMBER`。

**commit 标题格式已定稿**：`{type}: {title} --story={no_seq}`，例如 `feat: 支持导出月报 --story=1024`。模板只在后端 `apps/stories/commit_title.py` 一处，接口返回 `commit_title` 成品，前端只负责复制到剪贴板——平台不会自动创建 commit、也不校验你是否用了这个标题。但代码工程域会**只读接入**远程仓库：记录 commit 的标题、作者、时间、增删行数与父提交关系，用来画分支提交树；diff 实时从镜像仓库取，**不入库**。

## 与设计文档的实现级偏离

| 项 | 设计文档 | 实现 | 理由 |
| --- | --- | --- | --- |
| UI 组件库 | 建议 Element Plus / TDesign | 手写 CSS，零组件库 | 组件库默认外观正是「平均化审美」的主要来源；目录与组件命名仍按文档保留 |
| 认证 | 建议 simplejwt | DRF 内置 `TokenAuthentication` | 本机未装 simplejwt，内置 Token 零额外依赖；接口形态不变，后续可平替 |
| 数据库 | MySQL 8.0 | MySQL + `DB_ENGINE=sqlite` 本地分支 | 本机无 MySQL 客户端；sqlite 只用于本地验证 |
| 表格列 | 列表含更新时间 | 去掉该列，时间保留在页头与详情 | 避免重复指标；去掉后八列在常见桌面视口内全部可见 |
| 导航配置 | 菜单项含 `icon`，4 项 | 不设 icon；按 4 个能力域分 10 项，9 项「待开放」 | 平台要能一眼看出还有 Git 仓库、分支、流水线、部署等能力 |
| **视觉方向（v2.0 改）** | 初版「档案台账」纸感 + 宋体艺术字 | **「工程控制台」深色近黑 + 青绿强调 + 等宽/无衬线** | 评审否决艺术字与 ins 风，要求程序员工作科技风 |
| **平台级命名（v1.3 改）** | 初版侧栏品牌写成「需求台账 · 多人协作 · 需求单管理」 | 侧栏/登录页/浏览器标题「协作平台」，H1「需求单」，面包屑 `协作平台 / 项目管理 / 需求单` | 这是平台不是单页面 |
| **状态呈现（v1.3 改）** | 状态文字标签 | 列表 4 段进度条 + 详情横向流程图（节点/连线/每步时间/旁路） | 评审要求：单文字不够一目了然当前进展 |
| 行点击 | 整行打开详情 | 整行可点 + 标题可聚焦按钮 | 键盘可达，`:focus-visible` 有焦点环 |

状态机（规划中 → 开发中 → 待测试 → 待验收 → 验收通过 → 已发布，取消/挂起走旁路）、单号规则、需求类型枚举、commit 标题格式、团队隔离、代码评审门禁、导航栏扩展位与接口契约，**按 v1.3 与评审域设计文档实现**。

## 验证记录（本机实跑）

| 检查 | 结果 |
| --- | --- |
| `python manage.py check` | 0 issues |
| `python manage.py test` | 77 个单测全通过（统一放在 `backend/test/`） |
| `python manage.py makemigrations --check` + `migrate` | 无待生成迁移；7 个 app 建表成功 |
| `python smoke_test.py` | 81 组全通过：发号、状态机、验收两步、评审角色、门禁、双待办、通知、分支同步、webhook 验签、流水线白名单/串行/增量日志/失败回退、服务器凭据与绑定等 |
| `npm run build` | 成功，132 modules，JS 约 420 KB / CSS 约 186 KB |
| 浏览器实拍 | 需求单六步进度、分支树、代码评审三页签、行内评论、待我评审 / 待我处理、验收按钮均正常；控制台 0 个 error |

评审域还额外处理了三类易错点：变更集按「需求单 + 分支」复用但不会串单；评论不再触发 diff 重算；合并状态由 Git 自动检测，不参与评审门禁。

## 后续功能怎么加

导航栏预留不是空框。`frontend/src/config/menuConfig.js` 已按平台能力域分组；需求单、项目管理、需求单分支、代码提交、代码评审已开放，其余显示灰色「待开放」：

| 能力域 | 模块 |
| --- | --- |
| 项目管理 | 需求单（已实现）、迭代（待开放）、缺陷（待开放） |
| 代码工程 | 项目管理（已实现）、需求单分支（已实现）、代码提交（已实现）、代码评审（已实现） |
| 交付部署 | 服务器配置（已实现）、流水线（已实现）、部署记录（已实现） |
| 洞察 | 数据报表（待开放） |

加一个功能只需三步：

1. 在 `menuConfig.js` 把该项改成 `enabled: true`（或新增一项）；
2. 在 `src/router/index.js` 加一条 `/teams/:teamId/<path>` 路由，指向 `src/views/<域>/` 下的新页面；
3. 后端在 `backend/apps/` 新建 app，复用 `apps/common/permissions.py` 的 `IsTeamMember`，在 `config/urls.py` 加一行 `include`。

团队上下文（`useTeamStore.currentTeamId`）、成员关系与鉴权、以及新业务表的 `team_id` 约定都已就位，不需要改 Shell 或权限模型。

## 仓库接入与自动同步

代码工程域以**只读**方式接入远程仓库：平台不写回仓库、不自动 push、不代替 GitHub 做合并；代码评审在平台内完成，diff 原文实时从镜像读取、不入库。

```mermaid
flowchart LR
    A["成员 git push"] --> B["GitHub push 事件"]
    B --> C["webhook 验签"]
    C --> D["sync_task 入队"]
    D --> E["worker 拉镜像"]
    E --> F["算迁出点"]
    F --> G["增量落库"]
    G --> H["提交树 + 分支页"]
```

| 环节 | 做法 |
| --- | --- |
| 事件入口 | `POST /api/v1/webhooks/git/{token}/`，HMAC-SHA256 验签（GitLab 用 `X-Gitlab-Token` 头），验签不过直接 401；只入队并立刻返回 202 |
| 拉取 | 平台维护只读镜像仓库（`GIT_MIRROR_ROOT`），只 clone / fetch；仓库地址变了自动作废旧镜像重建 |
| 迁出点 | `git merge-base <基线> <分支>` 存进 `code_branch.fork_point_sha`；记录只算基线之后的新增提交 |
| 幂等 | `(项目, 分支, sha)` 唯一约束，重复推送不会重复计数 |
| 兜底 | worker 定时校准镜像里的分支 head，补齐漏投事件 |
| 需求单关联 | commit 标题里的 `--story=1024` 由后端反查回填 |

生产部署（腾讯云 + 宝塔）：Nginx 托管 `frontend/dist` 并反代 `/api`，`gunicorn` 跑 Django，同步 worker 用 Supervisor 常驻：

```bash
python manage.py code_sync_worker          # 常驻：消费任务 + 定时校准
python manage.py code_sync_worker --once   # 排障：只跑一轮
```

凭证只放环境变量（只读 Deploy Key、`GIT_WEBHOOK_SECRET`），不入库、不下发前端。完整设计见 `docs/多人协作管理平台_代码工程域_仓库同步与分支树设计.md`。

## 多云交付部署：服务器、流水线与部署记录

每个团队用自己的云主机：先在「服务器配置」里选厂商、填地址与凭据（加密落库、只回显掩码），
测试连接后平台会自动识别发行版、包管理器、init 系统与依赖；再建流水线，把发布阶段发到这台机器上。

```mermaid
flowchart LR
    A["服务器配置<br/>选厂商 + 凭据"] --> B["测试连接<br/>记录主机指纹"]
    B --> C["初始化检查<br/>装依赖 / 下发脚本"]
    C --> D["流水线绑定服务器"]
    D --> E["选分支（白名单）"]
    E --> F["SSH 阶段串行执行"]
    F --> G["实时日志"]
    G --> H{"成功？"}
    H -->|是| I["记录成功 + 提交号"]
    H -->|否| J["自动回退生产分支"]
```

| 能力 | 做法 |
| --- | --- |
| 多云服务器 | 服务器是团队级资源：厂商预设（腾讯云/阿里云/华为云/AWS/Azure/GCP/自建）、SSH 私钥或密码、加密落库 |
| 新机初始化 | `bootstrap.sh` 一次完成依赖、Node、部署用户、目录、代码、venv、Nginx、systemd、配置文件；幂等可重跑 |
| 连接与探测 | 平台用 paramiko 主动 SSH（服务器无需开入站端口）；首次记录主机指纹，之后不一致拒绝 |
| 初始化 | 创建目录、探测发行版/包管理器/依赖；缺依赖给出对应安装命令，可 `sudo -n` 自动装 git/python3/nginx |
| 下发脚本 | 通过 SFTP 把 `deploy/skill/collab-deploy` 推到服务器，流水线阶段直接调用 |
| 阶段编排 | `stages` 存命令模板，支持 `{branch}` `{script}` `{work_dir}` 占位；`shell` 与 `http` 两种阶段 |
| 分支白名单 | 字符集校验（挡 `..`、首尾斜杠）+ 精确列表 + 通配符，服务端二次校验 |
| 串行 | 团队级行锁，同一时刻只允许一条流水线运行，第二个请求返回 `409` |
| 自部署 | `DELIVERY_WORKER=queue`：Web 只建任务，独立 `collab-web-worker` 领取执行；发布平台后端重启 Web 不会杀掉执行进程 |
| 实时日志 | 远程/本机输出逐行写文件，前端按 `offset` 每 900ms 增量拉取 |
| 失败回退 | 非生产分支失败自动发一条 `rollback` 记录，回到 `production_branch`；`rollback_of` 防递归 |
| 审计 | 操作人、触发方式、分支、提交、执行服务器、每阶段耗时/退出码、错误信息全部落库 |
| 权限 | 查看/触发：团队成员；增删改服务器与流水线、测试/初始化/下发脚本：负责人/管理员；命令只来自服务端配置 |

**本地演示**（Windows 不用装服务器依赖）：`DELIVERY_EXECUTOR=demo python manage.py runserver`，
运行时只输出模拟日志；种子数据已含 2 台服务器占位、3 条流水线与 9 条历史记录。

**服务器对接**：新机器用平台「接入指引」下载的 `install.sh` 一条命令完成
「初始化 + 首次发布 + 建管理员 + 启动服务」；也提供只初始化环境的 `bootstrap.sh`。
如果服务器上装了 CodeBuddy，把 Skill 包解压到 `~/.codebuddy/skills/`，直接对它说
「用 collab-deploy 把协作平台装到这台机器上」，Agent 会执行 `install.sh --yes` 并汇报结果。
之后流水线阶段写成 `bash {script} backend --branch {branch}` 即可。脚本用 `doctor` 自动识别
Ubuntu/Debian、RHEL 系、Alpine、Amazon Linux 与 systemd/openrc/supervisor，
负责快照、拉取、安装、构建、迁移前备份、重启与健康检查，失败按快照还原。
安装与排错见 `deploy/README.md` 和 `deploy/skill/collab-deploy/SKILL.md`。

## 能力外接（MCP）

平台不再跑通用智能体循环：需求单、代码评审、流水线部署以 MCP 端点外置，
团队成员在「智能能力 / 能力外接」按角色勾选能力、生成个人访问令牌，
填进 CodeBuddy / Claude / Cursor 等客户端即可调用。导航里只保留两个入口：
「平台助手」（只读介绍）与「能力外接」。

| 端点 | 状态 | 说明 |
| --- | --- | --- |
| `POST /api/v1/mcp/story/` | 可用 | 需求单查询、建单、改单、指派、流转、验收门禁 |
| `POST /api/v1/mcp/review/` | 可用 | 变更集、diff、多轮评审、评审结论 |
| `POST /api/v1/mcp/delivery/` | 可用 | 流水线预检、运行、状态、日志、回退 |

- 令牌格式 `mcp_<前缀>_<随机串>`，只在生成时显示一次；库里只存前缀与 SHA-256。
- 团队只从令牌取，角色每次调用实时查 `TeamMember`；`review:accept`、`story:accept`、
  `deploy:prod` 只对管理员 / 验收负责人可见、可执行。
- 最终动作要求 `confirm` 精确回显目标（单号 + version / 变更集 + head / 流水线 + commit）。
- 生产部署要求 `deploy:prod` + 管理员/验收负责人，并在预检后回显分支最新 commit；
  页面「强制人工批准」开关尚未启用，当前以身份 + 精确回显 + 预检快照控制。
- 每次工具调用写 `mcp_invocation`，页面可看最近调用、拒绝与错误码。

设计见 `docs/多人协作管理平台_能力MCP外置与智能体瘦身设计.md`。

## 本地生成物与仓库

仓库已初始化并推送到 GitHub（`main` 分支，按模块拆成多个 Conventional Commits）。本地生成物与个人调研文档用 `.git/info/exclude` 排除在提交之外（正式设计文档与 README 正常入库）：

```bash
# 仓库已初始化并推送过，无需再执行 git init
cat >> .git/info/exclude <<'EOF'
frontend/node_modules/
frontend/dist/
backend/.venv/
backend/db.sqlite3
backend/media/
backend/.git-mirrors/
backend/**/__pycache__/
前端视觉设计调研与设计准则.md
EOF
```
