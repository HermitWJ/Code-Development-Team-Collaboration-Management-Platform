"""AICR 运行时配置。

全部来自 Django settings（由环境变量覆盖），代码里不出现任何默认密钥；
未配置 API Key 时评审直接失败并给出可操作的提示，不会退化成"假评审"。
"""

from django.conf import settings

DEFAULTS = {
    "AI_REVIEW_ENABLED": True,
    "AI_REVIEW_PROVIDER": "openai",
    "AI_API_BASE": "https://api.deepseek.com/v1",
    "AI_API_KEY": "",
    "AI_MODEL": "deepseek-chat",
    "AI_REVIEW_SYNC": False,
    "AI_REVIEW_MAX_STEPS": 12,
    "AI_REVIEW_TIMEOUT": 600,
    "AI_REVIEW_MAX_CONTEXT_KB": 60,
    "AI_REVIEW_MAX_DIFF_KB": 40,
    "AI_REVIEW_SHARD_KB": 8,
    "AI_REVIEW_SHARD_WORKERS": 3,
    "AI_REVIEW_SHARD_TIMEOUT": 120,
    "AI_REVIEW_MAX_FILES": 20,
    "AI_REVIEW_QUICK_FILES": 6,
    "AI_REVIEW_QUICK_KB": 96,
    "AI_REVIEW_DEEP_STEPS": 5,
    "AI_REVIEW_TOKEN_BUDGET": 60000,
    "AI_REVIEW_MAX_ISSUES": 8,
    "AI_REVIEW_MAX_FILE_LINES": 200,
    "AI_REVIEW_MAX_FILE_READS": 6,
    "AI_REVIEW_PROMPT_VERSION": "v1",
    "AI_REVIEW_TEMPERATURE": 0.2,
}


def cfg(name):
    return getattr(settings, name, DEFAULTS[name])


def enabled():
    return bool(cfg("AI_REVIEW_ENABLED"))


def provider_name():
    return str(cfg("AI_REVIEW_PROVIDER") or "openai").lower()


def api_base():
    return str(cfg("AI_API_BASE") or "").rstrip("/")


def api_key():
    return str(cfg("AI_API_KEY") or "")


def model_name():
    return str(cfg("AI_MODEL") or "")


def run_inline():
    """同步执行：本地开发与烟测用；生产走 worker 轮询。"""
    return bool(cfg("AI_REVIEW_SYNC"))


def max_steps():
    return max(1, int(cfg("AI_REVIEW_MAX_STEPS")))


def timeout_seconds():
    return max(10, int(cfg("AI_REVIEW_TIMEOUT")))


def max_diff_kb():
    return max(4, int(cfg("AI_REVIEW_MAX_DIFF_KB")))


def shard_kb():
    return max(2, int(cfg("AI_REVIEW_SHARD_KB")))


def shard_workers():
    """并行跑几片：片之间互不依赖，串行只会无谓地拖长等待。"""
    return max(1, min(6, int(cfg("AI_REVIEW_SHARD_WORKERS"))))


def shard_timeout():
    """单片时限：一片超时只跳过这一片，不连累其余片。"""
    return max(30, int(cfg("AI_REVIEW_SHARD_TIMEOUT")))


def max_files():
    """一次最多逐文件评审多少个文件；超出的按改动量取前 N，并在结论里声明。"""
    return max(1, int(cfg("AI_REVIEW_MAX_FILES")))


def quick_files():
    """快速档最多看几个文件：只挑改动最大的几个，换来秒级出结论。"""
    return max(1, min(20, int(cfg("AI_REVIEW_QUICK_FILES"))))


def quick_kb():
    """快速档单次请求的 diff 上限：一次调用只塞这么多，超出的文件不评。"""
    return max(4, int(cfg("AI_REVIEW_QUICK_KB")))


def deep_steps():
    """深入档单片最多几步：工具循环是成本放大器，必须封顶。"""
    return max(1, min(8, int(cfg("AI_REVIEW_DEEP_STEPS"))))


def token_budget():
    """单轮 token 预算；到顶即停并保留已完成部分，避免"越跑越贵"。"""
    return max(2000, int(cfg("AI_REVIEW_TOKEN_BUDGET")))


def max_issues():
    return max(1, int(cfg("AI_REVIEW_MAX_ISSUES")))


def max_file_lines():
    return max(20, int(cfg("AI_REVIEW_MAX_FILE_LINES")))


def max_file_reads():
    return max(1, int(cfg("AI_REVIEW_MAX_FILE_READS")))


def prompt_version():
    return str(cfg("AI_REVIEW_PROMPT_VERSION"))


def temperature():
    return float(cfg("AI_REVIEW_TEMPERATURE"))
