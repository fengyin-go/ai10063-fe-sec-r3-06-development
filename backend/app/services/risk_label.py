"""风险标注服务：风险评分计算、置信度判定、风险等级聚合，以及按选区受理复核。

风险记录可以携带一份原文快照和若干高亮选区。选区只按 [start, end) 字符偏移
定位，由服务端产生；原文中的尖括号、实体文字或自定义标记都只是普通字符，
不会生成节点、也不会触发任何外部请求。

复核入口按「记录 + 选区」受理：同文不同位置各自是一个选区，可以分别确认或驳回。
原文更正时，能够安全投影的旧选区保留原归属；无法确认是否同一处的，转为
「待重新定位」并保留待核原件，旧选区的批准不会跟到别的位置。
"""
from __future__ import annotations

import copy
from difflib import SequenceMatcher
from typing import Any

from app.services.base import BaseModuleService
from app.store import store
from app.contract_ai import risk_scan


MAX_SOURCE_CHARS = 20000
MAX_SEGMENTS = 32
MAX_TRACES = 64

SELECTION_STATUSES = ["待复核", "已确认", "已驳回", "待重新定位"]


class RiskLabelService(BaseModuleService):
    MODULE = "risk_label"
    ENTITY = "风险标注"
    OPERATION_TERM = "确认风险"
    ACTION_HOLD = None
    LIST_FIELDS = ["风险类别", "标注依据", "涉及条款", "登记编号", "负责人", "生效版本", "附注"]
    # 导出额外带出原文快照与选区目标，便于审计核对。
    EXPORT_FIELDS = LIST_FIELDS + ["原文版本", "原文来源", "原文", "选区", "待核原件"]
    REQUIRED_FIELDS = ["风险类别", "标注依据", "涉及条款"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认风险": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------------
    # 选区定位
    # ------------------------------------------------------------------
    @staticmethod
    def locate(entry: dict[str, Any], segment: dict[str, Any]) -> dict[str, Any] | None:
        """返回选区在当前原文上的实际文本与前后文；跨版本或越界时为 None。"""
        source = entry.get("原文")
        if not isinstance(source, str) or not source:
            return None
        if segment.get("source") != source:
            return None
        try:
            start, end = int(segment["start"]), int(segment["end"])
        except (KeyError, TypeError, ValueError):
            return None
        if start < 0 or end > len(source) or end <= start:
            return None
        return {
            "start": start,
            "end": end,
            "text": source[start:end],
            "before": source[max(0, start - 12):start],
            "after": source[end:end + 12],
        }

    @staticmethod
    def _find_occurrences(source: str, quote: str) -> list[tuple[int, int]]:
        found: list[tuple[int, int]] = []
        start = source.find(quote)
        while start != -1 and len(found) <= MAX_SEGMENTS:
            found.append((start, start + len(quote)))
            start = source.find(quote, start + 1)
        return found

    @staticmethod
    def _parse_item(item: dict[str, Any], source: str) -> list[dict[str, Any]]:
        """解析前端提交的选区描述；只接受文本与整数偏移，不接受任何标记。"""
        if not isinstance(item, dict):
            return []
        quote = item.get("quote")
        if "start" in item or "end" in item:
            start, end = item.get("start"), item.get("end")
            if not isinstance(start, int) or not isinstance(end, int) or isinstance(start, bool):
                return []
            if start < 0 or end > len(source) or end <= start:
                return []
            text = source[start:end]
            if isinstance(quote, str) and quote and quote != text:
                return []
            return [{"start": start, "end": end, "text": text}]
        if not isinstance(quote, str) or not quote.strip() or len(quote) > 5000:
            return []
        spans = RiskLabelService._find_occurrences(source, quote)
        return [{"start": s, "end": e, "text": source[s:e]} for s, e in spans]

    @staticmethod
    def _project(old_source: str, new_source: str,
                 previous: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """把旧选区投影到新原文；无法确认是同一处的选区保留旧快照待重新定位。"""
        matcher = SequenceMatcher(None, old_source, new_source, autojunk=False)
        equal_blocks = [(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes()
                        if tag == "equal" and i2 > i1]
        projected: list[dict[str, Any]] = []
        for old in previous:
            start, end = int(old["start"]), int(old["end"])
            mapped = None
            for i1, i2, j1, j2 in equal_blocks:
                if i1 <= start and end <= i2:
                    mapped = j1 + (start - i1)
                    break
            if mapped is not None:
                width = end - start
                if 0 <= mapped <= len(new_source) - width:
                    text = new_source[mapped:mapped + width]
                    if text == old.get("text"):
                        projected.append({
                            "start": mapped,
                            "end": mapped + width,
                            "text": text,
                            "status": old.get("status") or "待复核",
                            "reviewer": old.get("reviewer") or "",
                            "comment": old.get("comment") or "",
                            "origin": "原文更正后按内容对齐保全旧命中",
                        })
                        continue
            projected.append({
                "start": 0,
                "end": 0,
                "text": "",
                "status": "待重新定位",
                "reviewer": "",
                "comment": "",
                "obsolete": {
                    "source": old_source,
                    "version": old.get("version") or 1,
                    "start": start,
                    "end": end,
                    "text": old.get("text") or old_source[start:end],
                    "status": old.get("status") or "待复核",
                },
                "origin": "原文更正后无法确认同一处，保留待核原件",
            })
        return projected

    @staticmethod
    def _assign_ids(entry: dict[str, Any], built: list[dict[str, Any]],
                    previous: list[dict[str, Any]]) -> None:
        next_id = max((int(seg.get("id", 0)) for seg in previous or []), default=0) + 1
        segments: list[dict[str, Any]] = []
        for seg in built:
            item = dict(seg)
            item["id"] = next_id
            next_id += 1
            item["source"] = entry["原文"]
            item["version"] = entry["原文版本"]
            item.setdefault("history", [])
            if item.get("status") != "待重新定位":
                item.setdefault("quote", item.get("text") or "")
            segments.append(item)
        entry["segments"] = segments

    def _refresh(self, entry: dict[str, Any]) -> None:
        segments = entry.get("segments") or []
        stale = [seg for seg in segments if seg.get("status") == "待重新定位"]
        pending = [seg for seg in segments if seg.get("status") == "待复核"]
        located = [self.locate(entry, seg) for seg in segments]
        if segments and all(located):
            entry["选区"] = "；".join(
                f"#{seg['id']} [{loc['start']},{loc['end']}) {loc['text']}"
                for seg, loc in zip(segments, located))
        elif segments:
            entry["选区"] = "待重新定位"
        else:
            entry["选区"] = ""
        entry["待核原件"] = "；".join(
            f"#{seg['id']} v{seg['obsolete']['version']} [{seg['obsolete']['start']},"
            f"{seg['obsolete']['end']}) {seg['obsolete']['text']}"
            for seg in stale if seg.get("obsolete"))
        entry["pending"] = bool(pending or stale)
        if segments:
            entry["status"] = "待确认" if entry["pending"] else "已确认"

    # ------------------------------------------------------------------
    # 原文登记与更正
    # ------------------------------------------------------------------
    def attach_source(self, entry_id: int, source: str, origin: str,
                      items: list[dict[str, Any]] | None = None,
                      actor: str = "") -> dict[str, Any]:
        """登记或更正原文快照；一次调用即一个原文版本。

        items 为本次高亮描述（quote 或 start/end）；缺省时尝试沿用旧选区。
        """
        if not isinstance(source, str) or not (0 < len(source) <= MAX_SOURCE_CHARS):
            return {"ok": False, "message": "原文为空或超过长度上限，未登记"}
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return {"ok": False, "message": f"风险标注 {entry_id} 不存在"}
            previous = copy.deepcopy(entry.get("segments") or [])
            old_source = entry.get("原文")
            traces = entry.setdefault("原文溯源", [])
            if isinstance(old_source, str) and old_source:
                traces.append({
                    "version": entry.get("原文版本") or len(traces) + 1,
                    "origin": entry.get("原文来源") or "原文更正",
                    "actor": entry.get("原文登记人") or "",
                    "source": old_source,
                    "segments": [
                        {key: seg.get(key) for key in
                         ("id", "start", "end", "text", "status", "version", "reviewer", "comment")}
                        for seg in previous
                    ],
                })
                entry["原文溯源"] = traces[-MAX_TRACES:]
            entry["原文"] = source
            entry["原文版本"] = (entry.get("原文版本") or 0) + 1 if old_source else 1
            entry["原文来源"] = origin or ("原文更正" if old_source else "登记")
            entry["原文登记人"] = actor

            if isinstance(items, list) and items:
                built = []
                for raw in items[:MAX_SEGMENTS]:
                    for span in self._parse_item(raw, source):
                        built.extend(self._inherit(previous, span, source))
                if not built:
                    return {"ok": False, "message": "没有可定位的选区，原文未更新"}
            elif isinstance(old_source, str) and old_source and previous:
                built = self._project(old_source, source, previous)
            else:
                # 首次登记且未给选区：不自动高亮整段，保留空选区。
                built = []
            self._assign_ids(entry, built, previous)
            self._refresh(entry)
            return {"ok": True, "entry": copy.deepcopy(entry)}

    @staticmethod
    def _inherit(previous: list[dict[str, Any]], span: dict[str, Any],
                 source: str) -> list[dict[str, Any]]:
        """显式给出新选区时，只按同文唯一命中沿用旧结论，不跨位置借用。"""
        result: dict[str, Any] = {
            "start": span["start"],
            "end": span["end"],
            "text": span["text"],
            "status": "待复核",
            "reviewer": "",
            "comment": "",
        }
        matches = [old for old in previous if old.get("text") == span["text"]]
        occurrences = RiskLabelService._find_occurrences(source, span["text"])
        if (len(matches) == 1 and len(occurrences) == 1
                and matches[0].get("status") in ("已确认", "已驳回")):
            result["status"] = matches[0]["status"]
            result["reviewer"] = matches[0].get("reviewer") or ""
            result["comment"] = "沿用同文唯一命中的复核结论"
        return [result]

    # ------------------------------------------------------------------
    # 选区复核
    # ------------------------------------------------------------------
    def review_segment(self, entry_id: int, segment_id: int, action: str,
                       reviewer: str = "", comment: str = "",
                       relocation: dict[str, Any] | None = None,
                       segment_version: int | None = None) -> dict[str, Any]:
        """按选区确认、驳回、保留待核，或在当前原文上重新定位后受理。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return {"ok": False, "message": f"风险标注 {entry_id} 不存在"}
            segment = next((seg for seg in entry.get("segments") or []
                            if int(seg.get("id", 0)) == segment_id), None)
            if segment is None:
                return {"ok": False, "message": f"选区 {segment_id} 不存在或已失效"}
            if action != "relocate" and relocation is None:
                loc = self.locate(entry, segment)
                if loc is None:
                    return {"ok": False,
                            "message": "选区已无法定位到当前原文，请先重新定位或保留待核原件"}
                if segment_version is not None and segment.get("version") != segment_version:
                    return {"ok": False, "message": "原文已更正，旧选区的审批不能沿用到当前位置"}
            if action == "hold":
                segment["status"] = "待重新定位"
                segment.setdefault("comment", "")
                segment["comment"] = comment or "保留待核原件"
                self._refresh(entry)
                return {"ok": True, "message": "已保留待核原件，等待重新定位",
                        "entry": copy.deepcopy(entry)}
            if action in ("confirm", "dismiss"):
                if relocation is not None:
                    return self._relocate(entry, segment, relocation, action,
                                          reviewer, comment)
                segment["status"] = "已确认" if action == "confirm" else "已驳回"
                segment["reviewer"] = reviewer
                segment["comment"] = comment
                self._refresh(entry)
                return {"ok": True, "message": f"选区{segment['status']}",
                        "entry": copy.deepcopy(entry)}
            if action == "relocate" or relocation is not None:
                return self._relocate(entry, segment, relocation or {}, action,
                                      reviewer, comment)
            return {"ok": False, "message": f"动作「{action}」不属于选区复核范围"}

    def _relocate(self, entry: dict[str, Any], segment: dict[str, Any],
                  relocation: dict[str, Any], action: str,
                  reviewer: str, comment: str) -> dict[str, Any]:
        source = entry.get("原文") or ""
        start, end = relocation.get("start"), relocation.get("end")
        if not isinstance(start, int) or not isinstance(end, int):
            return {"ok": False, "message": "重新定位需要整数偏移"}
        if start < 0 or end > len(source) or end <= start:
            return {"ok": False, "message": "重新定位的偏移超出当前原文范围"}
        old_start, old_end = int(segment.get("start") or 0), int(segment.get("end") or 0)
        snapshot = segment.get("obsolete") or {
            "source": segment.get("source"),
            "version": segment.get("version"),
            "start": old_start,
            "end": old_end,
            "text": segment.get("text"),
        }
        segment.setdefault("history", []).append({
            "version": segment.get("version"),
            "start": old_start,
            "end": old_end,
            "text": segment.get("text"),
        })
        segment.update({
            "start": start,
            "end": end,
            "text": source[start:end],
            "quote": source[start:end],
            "source": source,
            "version": entry.get("原文版本") or 1,
            "obsolete": snapshot if old_start != start or old_end != end else None,
        })
        if segment.get("obsolete") is None:
            segment.pop("obsolete", None)
        if action in ("confirm", "dismiss"):
            segment["status"] = "已确认" if action == "confirm" else "已驳回"
        else:
            segment["status"] = "待复核"
        segment["reviewer"] = reviewer
        segment["comment"] = comment or f"由旧选区 [{old_start},{old_end}) 重新定位"
        self._refresh(entry)
        return {"ok": True, "message": "选区已重新定位", "entry": copy.deepcopy(entry)}

    # ------------------------------------------------------------------
    # 风险评分（保持原有能力）
    # ------------------------------------------------------------------
    def compute_contract_risk(self, contract_id: int, clauses: list[str]) -> dict[str, Any]:
        """为整个合同计算综合风险评分。"""
        all_risks: list[dict] = []
        per_clause: list[dict] = []
        for i, clause in enumerate(clauses):
            risks = risk_scan(clause)
            if risks:
                per_clause.append({"index": i + 1, "text": clause[:80], "risks": risks})
                all_risks.extend(risks)

        if not all_risks:
            return {"contract_id": contract_id, "overall_risk": "无风险", "score": 0, "detail": []}

        max_level = max(r["level"] for r in all_risks)
        total_score = sum(r["level"] for r in all_risks)
        avg_score = total_score / len(all_risks) if all_risks else 0

        if max_level >= 5:
            overall = "严重风险"
        elif max_level >= 4:
            overall = "高风险"
        elif max_level >= 3:
            overall = "中等风险"
        else:
            overall = "低风险"

        result = {
            "contract_id": contract_id,
            "overall_risk": overall,
            "max_risk_level": max_level,
            "total_risk_count": len(all_risks),
            "weighted_score": round(avg_score, 1),
            "clause_details": per_clause,
            "risk_distribution": {
                "严重": sum(1 for r in all_risks if r["level"] == 5),
                "高风险": sum(1 for r in all_risks if r["level"] == 4),
                "中等": sum(1 for r in all_risks if r["level"] == 3),
                "低风险": sum(1 for r in all_risks if r["level"] == 2),
            },
        }

        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            entry = {"id": max((int(r.get("id", 0)) for r in rows), default=0) + 1}
            entry.update({
                "风险类别": overall,
                "标注依据": f"关键词匹配{len(all_risks)}项风险",
                "涉及条款": f"合同{contract_id}共{len(clauses)}条",
                "登记编号": f"RISK-{entry['id']:04d}",
                "负责人": "系统",
                "生效版本": "V1",
                "附注": f"综合评分{round(avg_score,1)}",
            })
            entry["status"] = "已确认" if max_level < 3 else "待确认"
            entry["pending"] = max_level >= 3
            entry["abnormal"] = max_level >= 5
            rows.append(entry)
            result["risk_entry_id"] = entry["id"]

        return result

    def review_risk_label(self, risk_entry_id: int, disposition: str,
                          reviewer: str, comment: str = "") -> dict[str, Any]:
        """记录级复核（兼容旧调用）；选区级复核请走 review_segment。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, risk_entry_id)
            if entry is None:
                return {"ok": False, "message": f"风险标注 {risk_entry_id} 不存在"}
            if disposition == "confirm":
                entry["status"] = "已确认"
                entry["pending"] = False
                entry["附注"] = f"{entry['附注']}；复核人：{reviewer}"
            elif disposition == "dismiss":
                entry["status"] = "已撤回"
                entry["pending"] = False
                entry["附注"] = f"驳回：{comment}"
            return {"ok": True, "message": "风险标注已处理", "entry": entry}
