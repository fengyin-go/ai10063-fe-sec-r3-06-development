"""风险选区接口：原文登记、原文更正、选区复核。

- POST /api/risk_label/{id}/source        登记或更正原文快照（可带高亮描述）
- POST /api/risk_label/{id}/selections/{sid}/actions  按选区复核
- GET  /api/risk_label/{id}/selections/{sid}          查看选区定位与历史

选区一律是 [start, end) 字符偏移，由服务端从提交的文本或偏移解析生成；
提交内容按纯文本处理，尖括号、实体文字与自定义标记都只是原文的一部分。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services import service_for
from app.services.risk_label import RiskLabelService


router = APIRouter(prefix="/api/risk_label", tags=["风险选区"])


class SourceSegment(BaseModel):
    quote: str | None = None
    start: int | None = None
    end: int | None = None


class SourcePayload(BaseModel):
    source: str = Field(min_length=1, max_length=20000)
    origin: str = Field(default="登记", max_length=100)
    actor: str = Field(default="", max_length=50)
    segments: list[SourceSegment] = Field(default_factory=list)


class SelectionAction(BaseModel):
    action: str = Field(min_length=1, max_length=20)
    reviewer: str = Field(default="", max_length=50)
    comment: str = Field(default="", max_length=500)
    relocation: dict[str, Any] | None = None
    segment_version: int | None = None


def _service() -> RiskLabelService:
    service = service_for("risk_label")
    if not isinstance(service, RiskLabelService):  # pragma: no cover - 注册表缺项
        raise HTTPException(404, "风险标注模块未注册")
    return service


@router.post("/{entry_id}/source")
def update_source(entry_id: int, payload: SourcePayload) -> dict[str, Any]:
    service = _service()
    result = service.attach_source(
        entry_id,
        payload.source,
        payload.origin,
        [item.model_dump(exclude_none=True) for item in payload.segments] or None,
        payload.actor,
    )
    return result


@router.get("/{entry_id}/selections")
def list_selections(entry_id: int) -> dict[str, Any]:
    service = _service()
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(404, f"风险标注 {entry_id} 不存在")
    items = []
    for segment in entry.get("segments") or []:
        located = service.locate(entry, segment)
        items.append({
            "id": segment.get("id"),
            "status": segment.get("status"),
            "version": segment.get("version"),
            "quote": segment.get("quote"),
            "reviewer": segment.get("reviewer", ""),
            "comment": segment.get("comment", ""),
            "history": segment.get("history", []),
            "obsolete": segment.get("obsolete"),
            "resolved": located,
        })
    return {
        "id": entry_id,
        "原文版本": entry.get("原文版本"),
        "原文": entry.get("原文"),
        "原文溯源": entry.get("原文溯源", []),
        "待核原件": entry.get("待核原件", ""),
        "selections": items,
    }


@router.get("/{entry_id}/selections/{segment_id}")
def get_selection(entry_id: int, segment_id: int) -> dict[str, Any]:
    service = _service()
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(404, f"风险标注 {entry_id} 不存在")
    segment = next((seg for seg in entry.get("segments") or []
                    if int(seg.get("id", 0)) == segment_id), None)
    if segment is None:
        raise HTTPException(404, f"选区 {segment_id} 不存在")
    located = service.locate(entry, segment)
    return {
        "record": {"id": entry_id, "原文版本": entry.get("原文版本")},
        "source": entry.get("原文"),
        "selection": {
            **{key: segment.get(key) for key in
               ("id", "start", "end", "text", "quote", "status", "version",
                "reviewer", "comment", "history", "obsolete", "origin")},
            "resolved": located,
        },
    }


@router.post("/{entry_id}/selections/{segment_id}/actions")
def run_selection_action(entry_id: int, segment_id: int,
                         payload: SelectionAction) -> dict[str, Any]:
    service = _service()
    result = service.review_segment(
        entry_id, segment_id, payload.action,
        reviewer=payload.reviewer,
        comment=payload.comment,
        relocation=payload.relocation,
        segment_version=payload.segment_version,
    )
    return result
