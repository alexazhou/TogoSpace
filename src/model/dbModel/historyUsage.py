from __future__ import annotations

from dataclasses import dataclass

CompactStage = str
_VALID_COMPACT_STAGES = {"none", "pre", "post"}


@dataclass
class HistoryUsage:
    estimated_prompt_tokens: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    compact_stage: CompactStage = "none"
    overflow_retry: bool = False
    #: 本次推理**实际使用**的模型标识（`model@provider`，解析后的值），#480 起写入。
    #: 历史行没有这个字段（`None`）——统计侧对此回落到 `agents.model`，并在返回值里把
    #: 「按回落归属」的行数单独计数（`legacy_count`），避免把回落值当成精确值展示。
    #: 放在最后而不是中间：`to_json()` 只输出非 None 字段，追加尾部不会打乱存量 payload 的键序。
    model: str | None = None

    def __post_init__(self) -> None:
        if self.compact_stage not in _VALID_COMPACT_STAGES:
            raise ValueError(f"invalid compact_stage: {self.compact_stage}")

    def to_json(self) -> dict:
        """仅输出显式有值的字段，保持存储 payload 简洁。"""
        result: dict = {}
        for key, value in self.__dict__.items():
            if value is not None:
                result[key] = value
        return result
