from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app import config, database as db
from app.models.models import AppSetting
from app.utils.files import normalize_extensions


class SettingsModel(BaseModel):
    download_dir: str = str(config.DEFAULT_DOWNLOAD_DIR)
    extensions: list[str] = ["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx"]
    max_concurrent: int = Field(3, ge=1, le=8)
    include_inline: bool = False
    detect_duplicates: bool = True
    organize_by_sender: bool = True
    validate_content: bool = True
    auto_recover: bool = True  # restore interrupted sessions as "paused" after a restart
    theme: Literal["light", "dark"] = "light"

    @field_validator("extensions")
    @classmethod
    def _norm(cls, v):
        return normalize_extensions(v)


def get_settings() -> dict:
    with db.session_scope() as s:
        stored = {r.key: json.loads(r.value) for r in s.query(AppSetting).all()}
    return SettingsModel(**{**SettingsModel().model_dump(), **stored}).model_dump()


def save_settings(patch: dict) -> dict:
    merged = SettingsModel(**{**get_settings(), **{k: v for k, v in patch.items() if v is not None}}).model_dump()
    with db.session_scope() as s:
        for k, v in merged.items():
            row = s.get(AppSetting, k)
            if row:
                row.value = json.dumps(v)
            else:
                s.add(AppSetting(key=k, value=json.dumps(v)))
    return merged
