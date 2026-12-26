"""Brand YAML configuration loader."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_LANGUAGES = ("en", "hi", "hinglish", "ta")
DEFAULT_ACTIONS = ("reattempt", "address", "prepaid", "rto")


@dataclass(frozen=True)
class BrandConfig:
    tone: str = "polite"
    brand_name: str = "Dellivery"
    languages: tuple[str, ...] = DEFAULT_LANGUAGES
    allowed_actions: tuple[str, ...] = DEFAULT_ACTIONS
    max_unclear_before_human: int = 2
    max_reattempt_days_ahead: int = 3
    disallow_sunday: bool = True
    reminder_after_seconds: int = 3600
    raw: dict[str, Any] = field(default_factory=dict)

    def allows_action(self, action: str) -> bool:
        return action in self.allowed_actions

    def resolve_language(self, lang: str | None) -> str:
        if lang and lang in self.languages:
            return lang
        return self.languages[0] if self.languages else "en"


def load_brand_config(path: str | Path) -> BrandConfig:
    config_path = Path(path)
    if not config_path.exists():
        return BrandConfig()
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    languages = tuple(str(x) for x in (data.get("languages") or DEFAULT_LANGUAGES))
    allowed_actions = tuple(str(x) for x in (data.get("allowed_actions") or DEFAULT_ACTIONS))
    return BrandConfig(
        tone=str(data.get("tone", "polite")),
        brand_name=str(data.get("brand_name", "Dellivery")),
        languages=languages or DEFAULT_LANGUAGES,
        allowed_actions=allowed_actions or DEFAULT_ACTIONS,
        max_unclear_before_human=int(data.get("max_unclear_before_human", 2)),
        max_reattempt_days_ahead=int(data.get("max_reattempt_days_ahead", 3)),
        disallow_sunday=bool(data.get("disallow_sunday", True)),
        reminder_after_seconds=int(data.get("reminder_after_seconds", 3600)),
        raw=data,
    )
