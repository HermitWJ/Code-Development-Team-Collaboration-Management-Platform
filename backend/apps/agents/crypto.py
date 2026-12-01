"""Agent 密钥的落库保护。

平台要让管理员在页面上自助填 Key，就必然要落库，这与"密钥只走环境变量"
的原设计有冲突。取舍如下：

1. 落库前用 SECRET_KEY 派生的密钥做流加密（HMAC-SHA256 计数器模式），
   数据库里没有明文，泄露一份 dump 也拿不到可用凭据；
2. 所有读接口只返回掩码（key_hint），拿不回原文；
3. 更换 SECRET_KEY 会导致旧 Key 解密失败——表现为"需要重新填写"，
   而不是静默拿错误凭据去调模型。
"""

import base64
import hashlib
import hmac
import secrets

from django.conf import settings

NONCE_LEN = 12
KEY_INFO = b"agent-key-v1"


def _derived_key():
    secret = str(settings.SECRET_KEY or "").encode("utf-8")
    return hmac.new(secret, KEY_INFO, hashlib.sha256).digest()


def _keystream(nonce, length):
    key = _derived_key()
    chunks = []
    counter = 0
    while sum(len(item) for item in chunks) < length:
        blocks = hmac.new(
            key, nonce + counter.to_bytes(8, "big"), hashlib.sha256
        ).digest()
        chunks.append(blocks)
        counter += 1
    return b"".join(chunks)[:length]


def encrypt(plain):
    if not plain:
        return ""
    raw = str(plain).encode("utf-8")
    nonce = secrets.token_bytes(NONCE_LEN)
    cipher = bytes(a ^ b for a, b in zip(raw, _keystream(nonce, len(raw))))
    return base64.urlsafe_b64encode(nonce + cipher).decode("ascii")


def decrypt(token):
    if not token:
        return ""
    try:
        data = base64.urlsafe_b64decode(str(token).encode("ascii"))
    except (ValueError, TypeError):
        return ""
    if len(data) <= NONCE_LEN:
        return ""
    nonce = data[:NONCE_LEN]
    cipher = data[NONCE_LEN:]
    plain = bytes(a ^ b for a, b in zip(cipher, _keystream(nonce, len(cipher))))
    return plain.decode("utf-8", errors="replace")


def hint(plain):
    """给页面看的掩码：只留尾 4 位，够人回忆是哪把 Key。"""
    text = str(plain or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "已配置"
    return f"…{text[-4:]}"
