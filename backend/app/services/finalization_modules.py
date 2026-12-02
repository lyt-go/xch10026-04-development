"""地层更正申请领域服务：更正人送审、复核人核准新层界。"""
from __future__ import annotations

from typing import Any

from app.services import finalization as fz
from app.services.base import BaseModuleService
from app.store import store


class StratumCorrectionService(BaseModuleService):
    MODULE = fz.CORRECTION_MODULE
    ENTITY = "地层更正申请"
    OPERATION_TERM = "提交更正"
    ACTION_HOLD = None
    LIST_FIELDS = ["钻孔编号", "更正区间", "改归层序", "改归岩土名称", "更正人", "送审时间", "复核时间", "申请状态"]
    REQUIRED_FIELDS = ["钻孔编号", "更正区间", "改归层序"]
    STATUS_ORDER = ["待复核", "已核准", "已退回"]
    ACTION_RULES = {"复核核准": "已核准", "退回更正": "已退回"}
    NEGATIVE_ACTIONS = ["退回更正"]

    def create_entry(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, ["register_missing_" + field for field in missing]
        from_depth, to_depth = fz.parse_interval(values.get("更正区间"))
        if from_depth is None or to_depth is None:
            return None, ["correction_interval_unreadable_更正区间"]
        target_id = values.get("改归层ID")
        if target_id is None:
            # 按层序编号找目标层
            target = next(
                (
                    r for r in store.rows(fz.LAYER_MODULE)
                    if str(r.get("层序编号")) == str(values.get("改归层序"))
                    and r.get("所属钻孔") == values.get("钻孔编号")
                ),
                None,
            )
            target_id = target.get("id") if target else None
        with store.edit(self.MODULE):
            try:
                correction = fz.submit_correction(
                    str(values.get("钻孔编号")),
                    from_depth,
                    to_depth,
                    int(target_id) if target_id is not None else None,
                    str(values.get("更正人") or ""),
                )
            except ValueError as exc:
                return None, [f"correction_rejected_{exc}"]
            correction["备注说明"] = str(values.get("备注说明") or "")
            return correction, []
        return None, ["correction_create_failed"]

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        if action in ("复核核准", "退回更正"):
            if entry.get("status") != fz.CORRECTION_PENDING:
                return f"correction_not_pending_{entry.get('status')}"
        return None

    def _apply_action_values(
        self, entry: dict[str, Any], action: str, values: dict[str, Any]
    ) -> str | None:
        if action != "复核核准":
            return None
        _, message = fz.review_correction(entry["id"])
        if entry.get("status") != fz.CORRECTION_APPROVED:
            return message
        return None

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)


class FinalizationRequestService(BaseModuleService):
    MODULE = fz.REQUEST_MODULE
    ENTITY = "终孔申请"
    OPERATION_TERM = "提交终孔申请"
    ACTION_HOLD = None
    LIST_FIELDS = ["钻孔编号", "分层方案", "分层版", "提交时间", "回执号", "孔底深度", "备注"]
    REQUIRED_FIELDS = ["钻孔编号", "分层方案"]
    STATUS_ORDER = [fz.REQUEST_PENDING, fz.REQUEST_DONE, fz.REQUEST_ON_HOLD]
    ACTION_RULES = {
        "确认终孔": fz.REQUEST_DONE,
        "暂挂申请": fz.REQUEST_ON_HOLD,
        "更正后上报确认": fz.REQUEST_DONE,
    }
    NEGATIVE_ACTIONS = []

    def create_entry(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, ["register_missing_" + field for field in missing]
        with store.edit(self.MODULE):
            try:
                request = fz.submit_request(
                    str(values.get("钻孔编号")),
                    str(values.get("分层方案") or "原分层方案"),
                )
            except ValueError as exc:
                return None, [f"finalization_rejected_{exc}"]
            return request, []
        return None, ["finalization_create_failed"]

    def _apply_action_values(
        self, entry: dict[str, Any], action: str, values: dict[str, Any]
    ) -> str | None:
        if action == "确认终孔":
            _, message = fz.confirm_request(entry["id"])
            if entry.get("status") != fz.REQUEST_DONE:
                return message
            entry["备注"] = message
        elif action == "暂挂申请":
            _, message = fz.hold_request(entry["id"], str(values.get("备注") or entry.get("备注") or ""))
            entry["备注"] = message
        elif action == "更正后上报确认":
            _, message = fz.confirm_corrected(entry["id"])
            if entry.get("status") != fz.REQUEST_DONE:
                return message
            entry["备注"] = message
        return None

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        if action in ("确认终孔", "暂挂申请"):
            if entry.get("status") != fz.REQUEST_PENDING:
                return f"request_not_pending_{entry.get('status')}"
        if action == "更正后上报确认":
            if entry.get("status") not in (fz.REQUEST_PENDING, fz.REQUEST_ON_HOLD):
                return f"request_not_ready_{entry.get('status')}"
        return None


class FinalizationReceiptService(BaseModuleService):
    MODULE = fz.RECEIPT_MODULE
    ENTITY = "终孔回执"
    OPERATION_TERM = "出具回执"
    ACTION_HOLD = None
    LIST_FIELDS = ["终孔回执号", "终孔申请号", "钻孔编号", "采用分层版", "层段数量", "层界", "孔底深度", "出具时间"]
    REQUIRED_FIELDS = ["终孔回执号", "钻孔编号"]
    STATUS_ORDER = ["已出具", "已作废"]
    ACTION_RULES = {"与更正层界对照": "已出具"}
    NEGATIVE_ACTIONS = []

    def _apply_action_values(
        self, entry: dict[str, Any], action: str, values: dict[str, Any]
    ) -> str | None:
        if action == "与更正层界对照":
            bh_id = entry.get("钻孔编号", "")
            new, message = fz.reissue_receipt(
                bh_id, str(values.get("备注") or "更正核准后补出回执")
            )
            if new is None:
                return message
            entry["对照结果"] = message
        return None

    def create_entry(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str]]:
        # 回执只能由终孔流程产生，不接受直接登记
        return None, ["receipt_readonly_由终孔申请确认生成"]


class SealingHandoverService(BaseModuleService):
    MODULE = fz.HANDOVER_MODULE
    ENTITY = "封孔交接"
    OPERATION_TERM = "据回执实收"
    ACTION_HOLD = None
    LIST_FIELDS = ["交接号", "钻孔编号", "终孔回执号", "采用分层版", "实收层界", "实收孔底深度", "签收人", "接收状态"]
    REQUIRED_FIELDS = ["钻孔编号"]
    STATUS_ORDER = ["已发料", "已收料", "已签收", "已被更正替代"]
    ACTION_RULES = {"登记签收": "已签收", "更正后重新发料": "已发料"}
    NEGATIVE_ACTIONS = []

    def create_entry(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str]]:
        borehole_id = str(values.get("钻孔编号") or "").strip()
        if not borehole_id:
            return None, ["register_missing_钻孔编号"]
        replace_id = values.get("替代交接ID")
        source = None
        if replace_id is not None:
            source = fz.handover_by_id(int(replace_id))
            if source is None:
                return None, [f"handover_rejected_原交接 {replace_id} 不存在"]
        with store.edit(self.MODULE):
            if source is not None:
                # 从钻孔详情重开的原交接：只有尚未被收下才可按更正继续发料
                if source.get("接收状态") != "已发料":
                    return None, [
                        f"handover_rejected_原交接为「{source.get('接收状态')}」，"
                        "已签收/已收料保留原层界和原签字，不能按更正重新发料"
                    ]
                approved = fz.approved_correction_for(borehole_id)
                if not approved:
                    return None, ["handover_rejected_没有已核准的更正，不能按更正重新发料"]
                handover, message = fz.create_handover(
                    borehole_id,
                    signer="",
                    handover_unit=source.get("收料单位", "封孔班"),
                    remark="更正核准后按新层界重新发料",
                    received=False,
                    basis="核准后的更正",
                    segments=fz.reviewed_segment_snapshots(borehole_id),
                    layer_version=str(source.get("采用分层版", "")) + "+更正",
                    replace_id=source["id"],
                )
            else:
                handover, message = fz.create_handover(
                    borehole_id,
                    receipt_id=int(values["回执ID"]) if values.get("回执ID") else None,
                    signer=str(values.get("签收人") or ""),
                    handover_unit=str(values.get("收料单位") or "封孔班"),
                    remark=str(values.get("备注说明") or ""),
                    received=bool(values.get("received", True)),
                )
            if handover is None:
                return None, [f"handover_rejected_{message}"]
            return handover, []
        return None, ["handover_create_failed"]

    def _apply_action_values(
        self, entry: dict[str, Any], action: str, values: dict[str, Any]
    ) -> str | None:
        if action == "登记签收":
            signer = str(values.get("签收人") or "").strip()
            if not signer:
                return "缺少签收人"
            _, message = fz.sign_handover(entry["id"], signer)
            if entry.get("接收状态") != "已签收":
                return message
        elif action == "更正后重新发料":
            if entry.get("接收状态") != "已发料":
                return "只有原材料尚未被收下时，才可按核准后的更正继续发料"
            borehole_id = entry.get("钻孔编号", "")
            bh = fz.find_borehole(borehole_id)
            if bh is None:
                return "钻孔不存在"
            approved = fz.approved_correction_for(borehole_id)
            if not approved:
                return "没有已核准的更正"
            layers = fz.reviewed_layers(borehole_id)
            segments = sorted(
                (fz.layer_snapshot(r) for r in layers),
                key=lambda seg: float(seg["层顶深度"]),
            )
            new, message = fz.create_handover(
                borehole_id,
                receipt_id=None,
                signer="",
                handover_unit=entry.get("收料单位", "封孔班"),
                remark="更正核准后按新层界重新发料",
                received=False,
                basis="核准后的更正",
                segments=segments,
                layer_version=str(entry.get("采用分层版", "")) + "+更正",
                replace_id=entry["id"],
            )
            if new is None:
                return message
            entry["备注"] = message
            entry["__status_override__"] = "已被更正替代"
            entry["__pending_override__"] = False
        return None

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        if action == "登记签收" and entry.get("接收状态") != "已发料" and entry.get("接收状态") != "已收料":
            return f"handover_not_receivable_{entry.get('接收状态')}"
        return None
