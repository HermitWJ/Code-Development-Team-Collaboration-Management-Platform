"""Agent 密钥的落库保护。

平台要让管理员在页面上自助填 Key，就必然要落库，这与"密钥只走环境变量"
的原设计有冲突。取舍如下：

1. 落库前用 SECRET_KEY 派生的密钥做流加密（HMAC-SHA256 计数器模式），
   数据库里没有明文，泄露一份 dump 也拿不到可用凭据；
2. 密文带 HMAC 完整性标签（v2 格式）：库里的密文被改过就解密失败，
   而不是把被篡改的字节当成可用凭据去调模型；
3. 所有读接口只返回掩码（key_hint），拿不回原文；
4. 更换 SECRET_KEY 会导致旧 Key 解密失败——表现为"需要重新填写"，
   而不是静默拿错误凭据去调模型。

兼容性：早期写入的是不带标签的裸密文（无 `v2:` 前缀），仍然可以解密，
下次保存时自动升级成 v2。
"""

import base64
import hashlib
import hmac
import secrets

from django.conf import settings

NONCE_LEN = 12
MAC_LEN = 32
VERSION_PREFIX = "v2:"
KEY_INFO = b"agent-key-v1"
MAC_INFO = b"agent-key-v1-mac"


def _derive(info):
    secret = str(settings.SECRET_KEY or "").encode("utf-8")
    return hmac.new(secret, info, hashlib.sha256).digest()


def _derived_key():
    return _derive(KEY_INFO)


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


def _xor(raw, nonce):
    return bytes(a ^ b for a, b in zip(raw, _keystream(nonce, len(raw))))


def _tag(nonce, cipher):
    return hmac.new(_derive(MAC_INFO), nonce + cipher, hashlib.sha256).digest()


def encrypt(plain):
    if not plain:
        return ""
    raw = str(plain).encode("utf-8")
    nonce = secrets.token_bytes(NONCE_LEN)
    cipher = _xor(raw, nonce)
    payload = base64.urlsafe_b64encode(
        nonce + cipher + _tag(nonce, cipher)
    ).decode("ascii")
    return VERSION_PREFIX + payload


def decrypt(token):
    if not token:
        return ""
    text = str(token)
    signed = text.startswith(VERSION_PREFIX)
    payload = text[len(VERSION_PREFIX):] if signed else text
    try:
        data = base64.urlsafe_b64decode(payload.encode("ascii"))
    except (ValueError, TypeError):
        return ""
    if signed:
        if len(data) <= NONCE_LEN + MAC_LEN:
            return ""
        nonce = data[:NONCE_LEN]
        cipher = data[NONCE_LEN:-MAC_LEN]
        if not hmac.compare_digest(data[-MAC_LEN:], _tag(nonce, cipher)):
            return ""
    else:
        if len(data) <= NONCE_LEN:
            return ""
        nonce = data[:NONCE_LEN]
        cipher = data[NONCE_LEN:]
    return _xor(cipher, nonce).decode("utf-8", errors="replace")


def hint(plain):
    """给页面看的掩码：只留尾 4 位，够人回忆是哪把 Key。"""
    text = str(plain or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "已配置"
    return f"…{text[-4:]}"
