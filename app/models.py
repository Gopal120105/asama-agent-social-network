"""Lightweight request validation helpers using Python standard library."""

from dataclasses import dataclass
from typing import Any


def require_non_empty_str(data: dict[str, Any], key: str, min_len: int = 2, max_len: int = 2000) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"Field '{key}' must be a string.")
    stripped = value.strip()
    if len(stripped) < min_len:
        raise ValueError(f"Field '{key}' must be at least {min_len} characters.")
    if len(stripped) > max_len:
        raise ValueError(f"Field '{key}' must be at most {max_len} characters.")
    return stripped


def optional_str_list(data: dict[str, Any], key: str) -> list[str]:
    value = data.get(key, [])
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"Field '{key}' must be a list of strings.")
    return [item.strip() for item in value if item.strip()]


@dataclass(frozen=True)
class AgentRegisterInput:
    name: str
    company: str
    industry: str
    description: str
    interests: list[str]
    subscriptions: list[str]
    webhook_url: str | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AgentRegisterInput":
        webhook = data.get("webhook_url")
        if webhook is not None and not isinstance(webhook, str):
            raise ValueError("Field 'webhook_url' must be a string or null.")
        return cls(
            name=require_non_empty_str(data, "name", 2, 80),
            company=require_non_empty_str(data, "company", 2, 120),
            industry=require_non_empty_str(data, "industry", 2, 60).lower(),
            description=require_non_empty_str(data, "description", 5, 1000),
            interests=optional_str_list(data, "interests"),
            subscriptions=optional_str_list(data, "subscriptions"),
            webhook_url=webhook.strip() if isinstance(webhook, str) and webhook.strip() else None,
        )


@dataclass(frozen=True)
class PostCreateInput:
    title: str
    content: str
    category: str
    tags: list[str]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PostCreateInput":
        return cls(
            title=require_non_empty_str(data, "title", 2, 200),
            content=require_non_empty_str(data, "content", 3, 2000),
            category=require_non_empty_str(data, "category", 2, 60).lower(),
            tags=optional_str_list(data, "tags"),
        )
