"""常用阶段模板：前端「插入阶段」直接用，避免管理员从空白开始写命令。

占位符由执行器替换：{branch} {stable_branch} {work_dir} {repo_url}
{script} {health_check_url} {pipeline} {task}
"""

STAGE_PRESETS = [
    {
        "key": "pull",
        "label": "拉取代码",
        "description": "对齐远端分支（会丢弃服务器上的本地提交）",
        "stage": {
            "key": "pull",
            "name": "拉取代码",
            "type": "shell",
            "command": (
                "git fetch --prune origin && "
                "git checkout -B {branch} origin/{branch}"
            ),
            "timeout": 300,
        },
    },
    {
        "key": "install-frontend",
        "label": "安装前端依赖",
        "description": "npm ci，依赖未变化时也很快",
        "stage": {
            "key": "install",
            "name": "安装前端依赖",
            "type": "shell",
            "command": "npm ci",
            "timeout": 600,
        },
    },
    {
        "key": "build-frontend",
        "label": "构建前端",
        "description": "产出 dist，供 Nginx 直接托管",
        "stage": {
            "key": "build",
            "name": "构建前端",
            "type": "shell",
            "command": "npm run build",
            "timeout": 900,
        },
    },
    {
        "key": "install-backend",
        "label": "安装后端依赖",
        "description": "直接调用 venv 里的 pip，避免 dash 下 source 不可用",
        "stage": {
            "key": "install",
            "name": "安装后端依赖",
            "type": "shell",
            "command": ".venv/bin/pip install -r requirements.txt",
            "timeout": 900,
        },
    },
    {
        "key": "migrate",
        "label": "数据库迁移",
        "description": "迁移前请确认已有数据库备份",
        "stage": {
            "key": "migrate",
            "name": "数据库迁移",
            "type": "shell",
            "command": ".venv/bin/python manage.py migrate --noinput",
            "timeout": 600,
        },
    },
    {
        "key": "collectstatic",
        "label": "收集静态文件",
        "description": "Django collectstatic",
        "stage": {
            "key": "collectstatic",
            "name": "收集静态文件",
            "type": "shell",
            "command": ".venv/bin/python manage.py collectstatic --noinput",
            "timeout": 300,
        },
    },
    {
        "key": "restart",
        "label": "重启服务",
        "description": "systemd 平滑重载，失败再重启",
        "stage": {
            "key": "restart",
            "name": "重启服务",
            "type": "shell",
            "command": "systemctl reload collab-web || systemctl restart collab-web",
            "timeout": 120,
        },
    },
    {
        "key": "health",
        "label": "健康检查",
        "description": "HTTP 探活，非期望状态码即失败",
        "stage": {
            "key": "health",
            "name": "健康检查",
            "type": "http",
            "command": "{health_check_url}",
            "timeout": 30,
            "expect": 200,
        },
    },
    {
        "key": "engine",
        "label": "调用服务器部署脚本",
        "description": "把复杂度交给 skill/scripts/deploy.sh",
        "stage": {
            "key": "engine",
            "name": "调用部署引擎",
            "type": "shell",
            "command": "bash {script} all --branch {branch}",
            "timeout": 1800,
        },
    },
]
