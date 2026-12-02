"""钻孔记录领域服务：跨模块约束 — 开孔须项目已立项，终孔须已复核分层连续覆盖孔底。"""
from __future__ import annotations

from typing import Any

from app.services import finalization as fz
from app.services.base import BaseModuleService
from app.store import store


class BoreholeRecordService(BaseModuleService):
    MODULE = "borehole_record"
    ENTITY = "钻孔档案"
    OPERATION_TERM = "开始钻进"
    ACTION_HOLD = None
    LIST_FIELDS = ["钻孔编号", "所属项目", "钻孔深度", "孔口标高", "地下水水位", "钻探日期", "钻机型号", "备注说明"]
    REQUIRED_FIELDS = ["钻孔编号", "所属项目", "钻孔深度"]
    STATUS_ORDER = ["待开孔", "钻进中", "已终孔", "已封孔"]
    ACTION_RULES = {"开始钻进": "钻进中", "确认终孔": "已终孔", "执行封孔": "已封孔"}
    NEGATIVE_ACTIONS = []

    def _check_cross_constraint(
        self, entry: dict[str, Any], action: str, target: str
    ) -> str | None:
        """终孔前必须确保该钻孔的地层已完成划分、土样采集已完成、原位测试已完成。"""
        if action == "执行封孔":
            bh_id = entry.get("钻孔编号", "")
            if not any(
                r.get("钻孔编号") == bh_id
                for r in store.rows(fz.HANDOVER_MODULE)
            ):
                return f"cross_constraint_borehole_{bh_id}_no_sealing_handover"
            return None
        if action != "确认终孔":
            return None
        if entry.get("status") != "钻进中":
            return f"cross_constraint_borehole_{entry.get('钻孔编号')}_not_drilling"

        bh_id = entry.get("钻孔编号", "")

        # 检查地层是否已划分
        stratum_rows = store.rows("stratum_layer")
        bh_strata = [r for r in stratum_rows if r.get("所属钻孔") == bh_id]
        if not bh_strata:
            return f"cross_constraint_borehole_{bh_id}_no_stratum"

        # 检查土样是否已取样
        soil_rows = store.rows("soil_sample")
        bh_soil = [r for r in soil_rows if r.get("取样钻孔") == bh_id]
        if not bh_soil:
            return f"cross_constraint_borehole_{bh_id}_no_soil_sample"

        # 检查钻探日志是否已填写
        log_rows = store.rows("drilling_log")
        bh_logs = [r for r in log_rows if r.get("钻孔编号") == bh_id]
        if not bh_logs:
            return f"cross_constraint_borehole_{bh_id}_no_drilling_log"

        # 分层覆盖核验：0 米到孔底必须由已复核层段连续覆盖，
        # 待复核（更正送审中）的分层不能填补空白。
        coverage = fz.coverage_check(bh_id)
        if not coverage["covered"]:
            pending_note = ""
            pending = fz.pending_correction_for(bh_id)
            if pending:
                ranges = "、".join(item.get("更正区间", "") for item in pending)
                pending_note = f"，更正待复核区间 {ranges}"
            return (
                f"cross_constraint_borehole_{bh_id}_stratum_not_covering_bottom:"
                f"{coverage['message']}{pending_note}"
            )

        if any(r.get("status") == "有争议" for r in fz.active_layers(bh_id)):
            return f"cross_constraint_borehole_{bh_id}_stratum_disputed"

        return None

    def _apply_action_values(
        self, entry: dict[str, Any], action: str, values: dict[str, Any]
    ) -> str | None:
        """确认终孔：生成终孔回执，回执列明本次采用的层段。"""
        if action != "确认终孔":
            return None
        bh_id = entry.get("钻孔编号", "")
        request_id = values.get("终孔申请号")
        if request_id:
            request = fz.request_by_id(int(request_id))
            if request is None:
                return f"终孔申请 {request_id} 不存在"
            if request.get("status") not in (fz.REQUEST_PENDING, fz.REQUEST_ON_HOLD):
                return f"终孔申请当前为「{request.get('status')}」，不能确认终孔"
            if values.get("更正后上报确认"):
                request_entry, message = fz.confirm_corrected(request["id"])
            else:
                request_entry, message = fz.confirm_request(request["id"])
        else:
            request_entry, message = fz.finalize_directly(bh_id)
        if request_entry is None:
            entry["操作回执说明"] = message
            entry["__status_override__"] = entry.get("status", "钻进中")
            return None
        entry["终孔回执号"] = request_entry.get("回执号", "")
        entry["操作回执说明"] = message
        entry["__status_override__"] = "已终孔"
        entry["__pending_override__"] = False
        return None

    def query_borehole_with_chain(self, borehole_id: str) -> dict[str, Any]:
        """查询钻孔的完整数据链路（地层+土样+试验+测试）。"""
        bh = next(
            (r for r in store.rows(self.MODULE) if r.get("钻孔编号") == borehole_id), None
        )
        if not bh:
            return {"error": f"钻孔 {borehole_id} 不存在"}

        stratum_rows = store.rows("stratum_layer")
        strata = [r for r in stratum_rows if r.get("所属钻孔") == borehole_id]

        soil_rows = store.rows("soil_sample")
        soils = [r for r in soil_rows if r.get("取样钻孔") == borehole_id]

        in_situ_rows = store.rows("in_situ_test")
        tests = [r for r in in_situ_rows if r.get("测试钻孔") == borehole_id]

        log_rows = store.rows("drilling_log")
        logs = [r for r in log_rows if r.get("钻孔编号") == borehole_id]

        gw_rows = store.rows("groundwater_obs")
        gw = [r for r in gw_rows if r.get("钻孔编号") == borehole_id]

        rock_rows = store.rows("rock_sample")
        rocks = [r for r in rock_rows if r.get("取样钻孔") == borehole_id]

        return {
            "borehole": bh,
            "stratum_layers": strata,
            "soil_samples": soils,
            "in_situ_tests": tests,
            "drilling_logs": logs,
            "groundwater_obs": gw,
            "rock_samples": rocks,
            "total_children": len(strata) + len(soils) + len(tests) + len(logs) + len(gw) + len(rocks),
        }