from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class GroupCandidate:
    platform: str
    title: str
    url: str
    country: str
    description: str = ""
    allows_ads: Optional[bool] = None
    rules_checked: bool = False
    source: str = ""
    chat_id: Optional[str] = None

    @classmethod
    def from_dict(cls, data: dict) -> "GroupCandidate":
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})
