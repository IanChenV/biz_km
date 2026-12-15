"""PII 摘要与小工具。

库里不存手机号与邮箱明文：名册录入（P7 步 C' 的自建用户写端）只需要「等值匹配」与「展示后四位」，
两者分别用带 pepper 的 HMAC 摘要与显式尾号列满足。存明文会同时违反两条既有约束
（日志脱敏、送出前脱敏），一旦有人把用户对象整体写进日志就泄漏。

pepper 由**调用方显式传入**，空白即拒——静默退化成无密钥哈希会让不同部署
产出可比对的摘要，等于把整张名册的结构交给任何能看到库的人。
（2026-12-15 之前这里写的是「pepper 只从环境变量读取」，与下面的签名对不上：
`digest_pii` 的 pepper 是位置参数，`src/` 里也没有任何一处读那个环境变量——这个名字唯一的
命中是那句 `RuntimeError` 的文本，而它今天只被 `tests/test_db_identity.py` 断到。
本模块在 `src/` 里**零 import**，所以「从哪取 pepper」这一格还没人定，属步 C' 要一并判的事；
`PII_HASH_PEPPER` 也不在 `Settings` 里，因此不走 `make env-example` 的模板面。）
"""

from __future__ import annotations

import hashlib
import hmac

PHONE_LAST4_LENGTH = 4


def normalize_phone(value: str) -> str:
    """去掉分隔符与前缀国家码之外的非数字字符，保证等值匹配稳定。"""
    digits = "".join(ch for ch in value if ch.isdigit())
    if digits.startswith("0086"):
        digits = digits[2:]
    if digits.startswith("86") and len(digits) > 11:
        digits = digits[2:]
    return digits


def normalize_email(value: str) -> str:
    return value.strip().lower()


def digest_pii(value: str, pepper: str, *, normalizer=None) -> str:
    """带 pepper 的 HMAC-SHA256 摘要。"""
    if not pepper.strip():
        raise RuntimeError("PII_HASH_PEPPER is not configured")
    normalized = value if normalizer is None else normalizer(value)
    if not normalized:
        raise ValueError("cannot digest an empty PII value")
    return hmac.new(pepper.encode("utf-8"), normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def digest_phone(value: str, pepper: str) -> str:
    return digest_pii(value, pepper, normalizer=normalize_phone)


def digest_email(value: str, pepper: str) -> str:
    return digest_pii(value, pepper, normalizer=normalize_email)


def phone_last4(value: str) -> str:
    digits = normalize_phone(value)
    return digits[-PHONE_LAST4_LENGTH:] if digits else ""
