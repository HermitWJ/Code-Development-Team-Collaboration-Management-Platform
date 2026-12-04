"""跨域共用的入参校验规则。

分支名等格式原来在 git_ops / stories 里各写了一份，口径不一致时会出现
「接口放过了、执行 git 时才失败」的空档，统一收在这里维护一份。
"""

import os
import re

# 允许字母、数字、点、下划线、斜杠与短横线；
# 不以短横线开头：避免被 git 当成命令行选项（例如 --upload-pack=...）
BRANCH_PATTERN = re.compile(r"^(?!-)[A-Za-z0-9._/\-]+$")

# 仓库 Web 地址白名单：只接受 http(s) / ssh / scp 形式，挡掉 ext:: 这类
# 会执行本地命令的 git 远程助手
REPO_URL_PATTERN = re.compile(r"^(https?://|ssh://|git@)[\w.\-@:/~]+$", re.IGNORECASE)


def is_safe_clone_source(value):
    """git clone 的地址是否安全。

    放行两类：① http(s)/ssh/git@ 远端地址；② 本机绝对路径（同机仓库、烟测）。
    一律拒绝：以 `-` 开头（会被 git 当成命令行选项）与含 `::` 的写法
    （`ext::sh -c ...` 等远程助手会执行本地命令）。
    """
    text = (value or "").strip()
    if not text or text.startswith("-") or "::" in text:
        return False
    # UNC / 协议相对地址（\\host\share、//host/share）：会让服务器去连外部共享
    if text.startswith(("\\\\", "//")):
        return False
    if REPO_URL_PATTERN.fullmatch(text):
        return True
    return os.path.isabs(text)

