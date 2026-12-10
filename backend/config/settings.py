import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path):
    """加载本地 .env（不存在就跳过，缺省无副作用）。

    进程环境变量优先：文件里只补"当前进程还没设置"的键，保证 CI 与生产
    注入的值不会被本地文件悄悄覆盖。
    """
    if not path.exists():
        return
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key in os.environ:
            continue
        os.environ[key] = value.strip().strip('"').strip("'")


_load_env_file(BASE_DIR / ".env")


def _env_bool(key, default):
    raw = os.environ.get(key)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# 仅用于本地开发；生产必须由环境变量注入，不要提交真实密钥
DEV_SECRET_KEY = "dev-only-insecure-key-do-not-use-in-prod"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or DEV_SECRET_KEY
DEBUG = _env_bool("DJANGO_DEBUG", True)
# 生产必须显式给域名；线上不配这一项，所有请求都会被 Django 拦成 400
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        "ALLOWED_HOSTS", "127.0.0.1,localhost,testserver"
    ).split(",")
    if host.strip()
]
# 生产用 HTTP 对外时由 Nginx 反代过来，这里显式声明信任代理传来的协议头
if _env_bool("TRUST_X_FORWARDED_PROTO", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# 失败即关闭：生产（DEBUG=false）仍用开发默认密钥时直接拒绝启动，
# 避免带着"人人可见"的 SECRET_KEY 上线（session / Agent 密钥都依赖它）
if not DEBUG and SECRET_KEY == DEV_SECRET_KEY:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured(
        "生产环境必须通过 DJANGO_SECRET_KEY 注入随机密钥（当前仍是开发默认值）"
    )

# ---- 传输与会话安全（默认跟随 DEBUG；可用环境变量单独覆盖） ----
SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SECURE = _env_bool("CSRF_COOKIE_SECURE", not DEBUG)
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False  # 前端需从 cookie 读取 csrftoken 的场景保留可读
SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
CSRF_COOKIE_SAMESITE = os.environ.get("CSRF_COOKIE_SAMESITE", "Lax")
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
# 是否强制 HTTPS 跳转与 HSTS 交给部署方决定：反代配置不当时强制跳转会死循环
SECURE_SSL_REDIRECT = _env_bool("SECURE_SSL_REDIRECT", False)
SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", "0"))
if SECURE_HSTS_SECONDS:
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = _env_bool("SECURE_HSTS_PRELOAD", False)
# 反代/网关层终止 TLS 时，CSRF 校验需要显式信任线上域名（逗号分隔）
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "apps.accounts",
    "apps.teams",
    "apps.stories",
    "apps.code",
    "apps.delivery",
    "apps.ai_review",
    "apps.agents",
    "apps.mcp",
    "apps.notifications",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

DB_ENGINE = os.environ.get("DB_ENGINE", "mysql").lower()
if DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            # 允许把演示库放到别处：提交前自检会用临时库，避免动到正在跑服务的库
            "NAME": os.environ.get("SQLITE_DB_PATH") or BASE_DIR / "db.sqlite3",
        }
    }
else:
    import pymysql

    pymysql.install_as_MySQLdb()
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "NAME": os.environ.get("DB_NAME", "collab"),
            "USER": os.environ.get("DB_USER", "root"),
            "PASSWORD": os.environ.get("DB_PASSWORD", ""),
            "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
            "PORT": os.environ.get("DB_PORT", "3306"),
            "OPTIONS": {"charset": "utf8mb4"},
        }
    }

AUTH_PASSWORD_VALIDATORS = []
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = os.environ.get("STATIC_ROOT", str(BASE_DIR / "staticfiles"))
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # 全局限流：防止撞库、刷接口与预览接口被当成免费模型代理滥用。
    # 单进程默认缓存即可兜底；多进程部署想把限额做成全局精确值需接 Redis。
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.environ.get("THROTTLE_ANON", "60/min"),
        "user": os.environ.get("THROTTLE_USER", "600/min"),
        # 登录单独限得更紧：同一 IP 每分钟最多 10 次，显著抬高撞库成本
        "login": os.environ.get("THROTTLE_LOGIN", "10/min"),
        # 注册与验证码：注册接口防批量建号，发码接口防被当免费邮件代理
        # 阈值按 NAT 后的办公网取：同一出口 IP 下十几个人同时注册也不会被误伤
        "register": os.environ.get("THROTTLE_REGISTER", "20/min"),
        "send_code": os.environ.get("THROTTLE_SEND_CODE", "10/min"),
    },
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.StandardPagination",
    "PAGE_SIZE": 20,
    "EXCEPTION_HANDLER": "apps.common.exceptions.api_exception_handler",
}

# ---------------------------------------------------------------------------
# 邮件（注册验证码）
# 未配置 EMAIL_HOST 时退回 console 后端：验证码只打印到后端日志，不外发，
# 本地联调不必准备邮箱；生产通过环境变量注入 SMTP（QQ/163/企业邮/云厂商）。
# ---------------------------------------------------------------------------
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "465"))
EMAIL_USE_SSL = _env_bool("EMAIL_USE_SSL", True)
# SSL 与 STARTTLS 互斥，同时为真会让 smtplib 直接报错，这里强制二选一
EMAIL_USE_TLS = _env_bool("EMAIL_USE_TLS", False) and not EMAIL_USE_SSL
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "10"))
DEFAULT_FROM_EMAIL = os.environ.get(
    "DEFAULT_FROM_EMAIL", "协作平台 <noreply@localhost>"
)
EMAIL_BACKEND = os.environ.get(
    "EMAIL_BACKEND",
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST
    else "django.core.mail.backends.console.EmailBackend",
)

# 注册通道：邮箱验证码默认跟随 SMTP 是否配置（可用环境变量强制开/关）；邀请始终可用
REGISTRATION_EMAIL_ENABLED = _env_bool(
    "REGISTRATION_EMAIL_ENABLED", bool(EMAIL_HOST)
)
REGISTRATION_CODE_TTL_MINUTES = int(
    os.environ.get("REGISTRATION_CODE_TTL_MINUTES", "5")
)
REGISTRATION_INVITE_TTL_DAYS = int(os.environ.get("REGISTRATION_INVITE_TTL_DAYS", "7"))

# ---------------------------------------------------------------------------
# AI 代码评审（AICR）
# 模型调用是出网行为：密钥只从环境变量读、只走内存，绝不入库；
# 未配置 AI_API_KEY 时评审任务直接失败并给出提示，不会退化成"假评审"。
# 烟测可通过 AI_REVIEW_PROVIDER=fixture 走本地确定性桩，不产生网络请求。
# ---------------------------------------------------------------------------
AI_REVIEW_ENABLED = os.environ.get("AI_REVIEW_ENABLED", "true").lower() in (
    "1",
    "true",
    "yes",
)
AI_REVIEW_PROVIDER = os.environ.get("AI_REVIEW_PROVIDER", "openai").lower()
# DeepSeek 官方给的 base_url 是 https://api.deepseek.com（兼容 /v1）
AI_API_BASE = os.environ.get("AI_API_BASE", "https://api.deepseek.com")
AI_API_KEY = os.environ.get("AI_API_KEY", "")
AI_MODEL = os.environ.get("AI_MODEL", "deepseek-flash")
# 同步执行：本地调试与烟测用；生产走 ai_review_worker 轮询队列
AI_REVIEW_SYNC = os.environ.get("AI_REVIEW_SYNC", "false").lower() in (
    "1",
    "true",
    "yes",
)
# head 变化后自动复评：默认关闭（复评要花钱、要时间，由评审人手点）
# 关闭时仍会实时刷新「评论汇总 + commit 汇总」，并把旧结论标成已过期
AI_REVIEW_AUTO_REFRESH = os.environ.get(
    "AI_REVIEW_AUTO_REFRESH", "false"
).lower() in ("1", "true", "yes")
AI_REVIEW_MAX_STEPS = int(os.environ.get("AI_REVIEW_MAX_STEPS", "12"))
# 整轮时限：手动触发已改为后台执行，这里可以放宽；单轮仍受单片时限约束
AI_REVIEW_TIMEOUT = int(os.environ.get("AI_REVIEW_TIMEOUT", "600"))
AI_REVIEW_MAX_CONTEXT_KB = int(os.environ.get("AI_REVIEW_MAX_CONTEXT_KB", "60"))
AI_REVIEW_MAX_DIFF_KB = int(os.environ.get("AI_REVIEW_MAX_DIFF_KB", "40"))
AI_REVIEW_SHARD_KB = int(os.environ.get("AI_REVIEW_SHARD_KB", "8"))
# 分片并行度：片之间互不依赖，串行只会白白拖长等待
AI_REVIEW_SHARD_WORKERS = int(os.environ.get("AI_REVIEW_SHARD_WORKERS", "3"))
# 一次最多逐文件评审多少个文件，超出的按改动量取前 N 并在结论里声明
AI_REVIEW_MAX_FILES = int(os.environ.get("AI_REVIEW_MAX_FILES", "20"))
# 快速档：只评改动最大的 N 个文件、单次调用、不跑工具循环
AI_REVIEW_QUICK_FILES = int(os.environ.get("AI_REVIEW_QUICK_FILES", "6"))
# 快速档单次请求的 diff 上限（KB），超出部分不评并在结论里声明
AI_REVIEW_QUICK_KB = int(os.environ.get("AI_REVIEW_QUICK_KB", "96"))
# 深入档：单个文件、工具循环最多几步
AI_REVIEW_DEEP_STEPS = int(os.environ.get("AI_REVIEW_DEEP_STEPS", "5"))
# 单轮 token 预算：到顶即停并保留已完成部分
AI_REVIEW_TOKEN_BUDGET = int(os.environ.get("AI_REVIEW_TOKEN_BUDGET", "60000"))
AI_REVIEW_MAX_ISSUES = int(os.environ.get("AI_REVIEW_MAX_ISSUES", "8"))
AI_REVIEW_MAX_FILE_LINES = int(os.environ.get("AI_REVIEW_MAX_FILE_LINES", "200"))
AI_REVIEW_MAX_FILE_READS = int(os.environ.get("AI_REVIEW_MAX_FILE_READS", "6"))
AI_REVIEW_PROMPT_VERSION = os.environ.get("AI_REVIEW_PROMPT_VERSION", "v1")
AI_REVIEW_TEMPERATURE = float(os.environ.get("AI_REVIEW_TEMPERATURE", "0.2"))
# 智能体平台：外部运行时回连本系统 MCP 的地址。
# 生产必须配绝对地址（如 https://collab.example.com/api/v1/mcp/），
# 否则外部平台拿到的相对路径无法访问。
AGENT_MCP_PUBLIC_URL = os.environ.get("AGENT_MCP_PUBLIC_URL", "")

# ---------------------------------------------------------------------------
# 交付部署域
# 执行器：shell=真跑阶段命令（服务器）；demo=只输出模拟日志（本地 Windows / 烟测）
# ---------------------------------------------------------------------------
DELIVERY_EXECUTOR = os.environ.get("DELIVERY_EXECUTOR", "shell").lower()
# 部署任务执行位置：thread=Web 进程内线程（本地）；queue=独立 worker 轮询
# 平台部署自身时必须用 queue，否则重启 Web 会把执行线程一起杀掉
DELIVERY_WORKER = os.environ.get("DELIVERY_WORKER", "thread").lower()
# 部署日志落盘目录；默认在 backend/.deploy-logs，不提交仓库
DELIVERY_LOG_ROOT = os.environ.get("DELIVERY_LOG_ROOT") or str(
    BASE_DIR / ".deploy-logs"
)
# 单次部署整体时限（秒），超过即标记超时
DELIVERY_RUN_TIMEOUT = int(os.environ.get("DELIVERY_RUN_TIMEOUT", "1800"))
# 平台自带的部署 Skill 目录；为空时用仓库根的 deploy/skill/collab-deploy
DELIVERY_SKILL_ROOT = os.environ.get("DELIVERY_SKILL_ROOT", "") or str(
    BASE_DIR.parent / "deploy" / "skill" / "collab-deploy"
)
# 依赖源：cn=国内镜像（默认），global=官方源；细粒度阶段也会注入这两个变量
DELIVERY_MIRROR = os.environ.get("DELIVERY_MIRROR", "cn").lower()
DELIVERY_PIP_INDEX_URL = os.environ.get("DELIVERY_PIP_INDEX_URL") or (
    "https://pypi.tuna.tsinghua.edu.cn/simple"
    if DELIVERY_MIRROR == "cn"
    else ""
)
DELIVERY_NPM_REGISTRY = os.environ.get("DELIVERY_NPM_REGISTRY") or (
    "https://registry.npmmirror.com" if DELIVERY_MIRROR == "cn" else ""
)
