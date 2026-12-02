"""钻孔终孔核验、终孔回执与封孔交接领域逻辑。

终孔准入条件：从孔口（0 米）到孔底，必须由**已复核**层段连续覆盖。
待复核层段/更正不能填补缺段；一次终孔只能依据同一套已复核分层，回执逐段
列出实际采用的层序、层界与孔底。封孔交接只能依据已出具的回执收料，收料
时把回执中的分层版、各层界和孔底固化在交接记录里，之后的地层更正不能
改写已实收的交接。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.store import store

MODULE = "finalization"
LAYER_MODULE = "stratum_layer"
CORRECTION_MODULE = "stratum_correction"
REQUEST_MODULE = "finalization_request"
RECEIPT_MODULE = "finalization_receipt"
HANDOVER_MODULE = "sealing_handover"

REVIEWED = "已复核"
PENDING_REVIEW = "待复核"
CORRECTION_PENDING = "待复核"
CORRECTION_APPROVED = "已核准"

REQUEST_PENDING = "待确认"
REQUEST_DONE = "已终孔"
REQUEST_ON_HOLD = "暂挂"

EPS = 1e-6


# ---------------------------------------------------------------------------
# 深度与层段格式化
# ---------------------------------------------------------------------------

def parse_depth(raw: Any, default: float | None = None) -> float | None:
    """把 12 / '12m' / '12 米' / '0-4 米' 等写法解析成米数。"""
    if raw is None or raw == "":
        return default
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip().lower().replace("米", "").replace("m", "").replace(" ", "")
    if not text:
        return default
    match = re.match(r"[（(]?([-+]?\d+(?:\.\d+)?)[-–~至]([-+]?\d+(?:\.\d+)?)", text)
    if match:
        return float(match.group(2))
    try:
        return float(text)
    except ValueError:
        return default


def parse_interval(raw: Any) -> tuple[float | None, float | None]:
    """解析 '7-9' / '7–9 米' 这样的区间。"""
    if raw is None or raw == "":
        return None, None
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        return parse_depth(raw[0]), parse_depth(raw[1])
    text = str(raw).strip().lower().replace("米", "").replace("m", "").replace(" ", "")
    match = re.match(
        r"[（(]?([-+]?\d+(?:\.\d+)?)[-–~至]([-+]?\d+(?:\.\d+)?)", text
    )
    if not match:
        return None, parse_depth(text)
    return float(match.group(1)), float(match.group(2))


def fmt_depth(value: float) -> str:
    """12.0 -> '12'，7.5 -> '7.5'。"""
    rounded = round(float(value), 4)
    if abs(rounded - round(rounded)) < EPS:
        return str(int(round(rounded)))
    return f"{rounded:g}"


def fmt_interval(top: float, bottom: float) -> str:
    return f"{fmt_depth(top)}–{fmt_depth(bottom)} 米"


# ---------------------------------------------------------------------------
# 通用仓库辅助
# ---------------------------------------------------------------------------

def next_id(module: str) -> int:
    rows = store.rows(module)
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def layer_top(row: dict[str, Any]) -> float:
    explicit = parse_depth(row.get("层顶深度"))
    if explicit is not None:
        return explicit
    # 兼容没有层顶字段的既有记录：以同孔上一层的层底作为层顶
    bottom = parse_depth(row.get("层底深度"), 0.0) or 0.0
    same_bh = [
        r for r in store.rows(LAYER_MODULE)
        if r.get("所属钻孔") == row.get("所属钻孔")
        and not r.get("已停用")
    ]
    upper = [
        parse_depth(r.get("层底深度"), 0.0) or 0.0
        for r in same_bh
        if (parse_depth(r.get("层底深度"), 0.0) or 0.0) < bottom - EPS
    ]
    return max(upper) if upper else 0.0


def layer_bottom(row: dict[str, Any]) -> float:
    return parse_depth(row.get("层底深度"), 0.0) or 0.0


def layer_key(row: dict[str, Any]) -> str:
    return str(row.get("层序编号", "")) or f"#{row.get('id')}"


def layer_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    """回执/交接里固化的单层信息。"""
    return {
        "层序编号": layer_key(row),
        "层顶深度": fmt_depth(layer_top(row)),
        "层底深度": fmt_depth(layer_bottom(row)),
        "岩土名称": str(row.get("岩土名称", "")),
        "分层记录ID": row.get("id"),
    }


def active_layers(borehole_id: str) -> list[dict[str, Any]]:
    """当前参与核验的分层（排除已停用的旧层）。"""
    return [
        r for r in store.rows(LAYER_MODULE)
        if r.get("所属钻孔") == borehole_id and not r.get("已停用")
    ]


def reviewed_layers(borehole_id: str) -> list[dict[str, Any]]:
    return [r for r in active_layers(borehole_id) if r.get("status") == REVIEWED]


def pending_layers(borehole_id: str) -> list[dict[str, Any]]:
    return [r for r in active_layers(borehole_id) if r.get("status") == PENDING_REVIEW]


def borehole_depth(row: dict[str, Any], default: float = 0.0) -> float:
    return parse_depth(row.get("钻孔深度"), default) or default


def find_borehole(borehole_id: str) -> dict[str, Any] | None:
    return next(
        (r for r in store.rows("borehole_record") if r.get("钻孔编号") == borehole_id),
        None,
    )


# ---------------------------------------------------------------------------
# 层段覆盖核验
# ---------------------------------------------------------------------------

def coverage_check(borehole_id: str, target_depth: float | None = None) -> dict[str, Any]:
    """核验已复核层段是否从孔口连续覆盖到孔底。

    返回值：
      covered          已复核层段是否连续覆盖 0 → 孔底
      target_depth     本次要覆盖到的孔底
      reviewed_gaps    已复核层段之间的空隙（含孔底以上未覆盖部分）
      pending_ranges   待复核层段区间（不能补缺，单独列出）
      reviewed_segments 已复核层段（按层顶排序）
      问题优先返回最早的空缺，便于前端直接显示。
    """
    bh = find_borehole(borehole_id)
    if bh is None:
        return {
            "covered": False,
            "error": f"钻孔 {borehole_id} 不存在",
            "target_depth": target_depth,
            "reviewed_gaps": [],
            "pending_ranges": [],
            "reviewed_segments": [],
        }
    target = borehole_depth(bh) if target_depth is None else float(target_depth)
    rows = reviewed_layers(borehole_id)
    segments: list[dict[str, Any]] = []
    for row in rows:
        segments.append({
            "层序编号": layer_key(row),
            "层顶深度": fmt_depth(layer_top(row)),
            "层底深度": fmt_depth(layer_bottom(row)),
            "岩土名称": str(row.get("岩土名称", "")),
        })
    segments.sort(key=lambda item: float(item["层顶深度"]))
    covered_to = 0.0
    gaps: list[dict[str, Any]] = []
    for seg in segments:
        top = float(seg["层顶深度"])
        bottom = float(seg["层底深度"])
        if top > covered_to + EPS:
            gaps.append({"from": fmt_depth(covered_to), "to": fmt_depth(top)})
        covered_to = max(covered_to, bottom)
    if covered_to < target - EPS:
        gaps.append({"from": fmt_depth(covered_to), "to": fmt_depth(target)})

    pending: list[dict[str, Any]] = []
    for row in pending_layers(borehole_id):
        top, bottom = layer_top(row), layer_bottom(row)
        pending.append({
            "层序编号": layer_key(row),
            "from": fmt_depth(top),
            "to": fmt_depth(bottom),
            "状态": str(row.get("status", "")),
        })

    covered = not gaps
    return {
        "borehole_id": borehole_id,
        "target_depth": fmt_depth(target),
        "covered": covered,
        "reviewed_gaps": gaps,
        "pending_ranges": pending,
        "reviewed_segments": segments,
        "message": (
            "已复核层段连续覆盖孔底"
            if covered
            else "已复核层段未连续覆盖孔底，缺段：" + "、".join(
                fmt_interval(float(g["from"]), float(g["to"])) for g in gaps
            )
        ),
    }


def pending_correction_for(borehole_id: str) -> list[dict[str, Any]]:
    """本孔仍在送审（待复核）的更正申请。"""
    return [
        r for r in store.rows(CORRECTION_MODULE)
        if r.get("钻孔编号") == borehole_id
        and r.get("status") == CORRECTION_PENDING
        and not r.get("已停用")
    ]


def approved_correction_for(borehole_id: str) -> list[dict[str, Any]]:
    return [
        r for r in store.rows(CORRECTION_MODULE)
        if r.get("钻孔编号") == borehole_id
        and r.get("status") == CORRECTION_APPROVED
        and not r.get("已停用")
    ]


# ---------------------------------------------------------------------------
# 终孔回执
# ---------------------------------------------------------------------------

def receipt_for_borehole(borehole_id: str) -> dict[str, Any] | None:
    """本孔最近一次终孔回执。"""
    receipts = [
        r for r in store.rows(RECEIPT_MODULE) if r.get("钻孔编号") == borehole_id
    ]
    return receipts[-1] if receipts else None


def receipt_by_id(receipt_id: int) -> dict[str, Any] | None:
    return next((r for r in store.rows(RECEIPT_MODULE) if r.get("id") == receipt_id), None)


def build_receipt(
    request: dict[str, Any],
    borehole: dict[str, Any],
    layers: list[dict[str, Any]],
    *,
    note: str = "",
    segments_override: list[dict[str, Any]] | None = None,
    version_override: str | None = None,
) -> dict[str, Any]:
    if segments_override is not None:
        segments = sorted(
            (dict(seg) for seg in segments_override),
            key=lambda seg: float(seg["层顶深度"]),
        )
    else:
        segments = sorted(
            (layer_snapshot(r) for r in layers),
            key=lambda seg: float(seg["层顶深度"]),
        )
    bottom = borehole_depth(borehole)
    return {
        "终孔回执号": f"FR-{request['id']:04d}-{next_id(RECEIPT_MODULE)}",
        "终孔申请号": request["id"],
        "钻孔编号": borehole.get("钻孔编号", ""),
        "钻孔记录ID": borehole.get("id"),
        "采用分层版": version_override or str(request.get("分层版", "")),
        "层段": segments,
        "层段数量": len(segments),
        "孔底深度": fmt_depth(bottom),
        "层界": "、".join(seg["层底深度"] for seg in segments),
        "出具时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "备注": note,
    }


def save_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    row = {"id": next_id(RECEIPT_MODULE), **receipt, "status": "已出具"}
    store.rows(RECEIPT_MODULE).append(row)
    return row


# ---------------------------------------------------------------------------
# 终孔申请
# ---------------------------------------------------------------------------

def request_by_id(request_id: int) -> dict[str, Any] | None:
    return next(
        (r for r in store.rows(REQUEST_MODULE) if r.get("id") == request_id), None
    )


def approved_layers_for_current_plan(borehole_id: str) -> list[dict[str, Any]]:
    """原分层方案的已复核层段（忽略更正后新出现的层）。"""
    return [
        r for r in reviewed_layers(borehole_id)
        if not r.get("由更正新增")
    ]


# ---------------------------------------------------------------------------
# 状态流转：由 services 调用，路由层不做业务判断
# ---------------------------------------------------------------------------

def submit_request(borehole_id: str, plan: str = "原分层方案") -> dict[str, Any] | None:
    """工长提交终孔申请。返回申请记录；准入不通过时抛 ValueError。"""
    bh = find_borehole(borehole_id)
    if bh is None:
        raise ValueError(f"钻孔 {borehole_id} 不存在")
    if bh.get("status") not in ("钻进中",):
        raise ValueError(f"钻孔 {borehole_id} 当前状态为「{bh.get('status')}」，不能提交终孔申请")

    check = coverage_check(borehole_id)
    if not check["covered"]:
        raise ValueError("终孔准入未通过：" + check["message"])

    request = {
        "id": next_id(REQUEST_MODULE),
        "钻孔编号": borehole_id,
        "钻孔记录ID": bh.get("id"),
        "分层方案": plan,
        "分层版": _next_plan_version(borehole_id, plan),
        "status": REQUEST_PENDING,
        "提交时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "回执号": "",
        "孔底深度": "",
        "备注": "",
    }
    store.rows(REQUEST_MODULE).append(request)
    return request


def _next_plan_version(borehole_id: str, plan: str) -> str:
    existing = [
        r for r in store.rows(REQUEST_MODULE) if r.get("钻孔编号") == borehole_id
    ]
    return f"{plan}-v{len(existing) + 1}"


def confirm_request(request_id: int) -> tuple[dict[str, Any] | None, str]:
    """工长凭申请确认终孔并生成回执。

    - 申请原分层方案：只采用已复核且属于原方案的层段，回执写明原层界。
    - 若存在核准后的更正，要求走更正方案（调用 confirm_corrected）。
    """
    request = request_by_id(request_id)
    if request is None:
        return None, f"终孔申请 {request_id} 不存在"
    if request.get("status") == REQUEST_DONE:
        return request, "该申请已完成终孔，不能重复确认"
    if request.get("status") == REQUEST_ON_HOLD:
        return None, "该申请已暂挂，请核准更正后再上报"

    bh = find_borehole(request.get("钻孔编号", ""))
    if bh is None:
        return None, f"钻孔 {request.get('钻孔编号')} 不存在"
    if bh.get("status") != "钻进中":
        return None, f"钻孔当前状态为「{bh.get('status')}」，不能确认终孔"

    check = coverage_check(request.get("钻孔编号", ""), borehole_depth(bh))
    if not check["covered"]:
        return None, "终孔准入未通过：" + check["message"]

    layers = approved_layers_for_current_plan(request.get("钻孔编号", ""))
    if not layers:
        return None, "没有已复核层段可采用，不能出具回执"
    if any(r.get("status") == "有争议" for r in active_layers(request.get("钻孔编号", ""))):
        return None, "存在争议分层，不能确认终孔"

    receipt = build_receipt(
        request, bh, layers,
        note="按原分层方案上报，沿用原层界",
    )
    saved = save_receipt(receipt)
    request["status"] = REQUEST_DONE
    request["回执号"] = saved["终孔回执号"]
    request["孔底深度"] = saved["孔底深度"]
    request["备注"] = "按原分层方案确认终孔"

    bh["status"] = "已终孔"
    bh["pending"] = False
    bh["终孔回执号"] = saved["终孔回执号"]
    bh["终孔孔底深度"] = saved["孔底深度"]
    bh["终孔层界"] = saved["层界"]
    bh["终孔采用分层版"] = saved["采用分层版"]
    return request, f"终孔回执已出具：{saved['终孔回执号']}"


def hold_request(request_id: int, reason: str = "") -> tuple[dict[str, Any] | None, str]:
    request = request_by_id(request_id)
    if request is None:
        return None, f"终孔申请 {request_id} 不存在"
    if request.get("status") == REQUEST_DONE:
        return None, "该申请已完成终孔，不能暂挂"
    request["status"] = REQUEST_ON_HOLD
    request["备注"] = reason or "暂挂，等更正核准后重新上报"
    return request, "终孔申请已暂挂"


def confirm_corrected(request_id: int) -> tuple[dict[str, Any] | None, str]:
    """更正核准后，从原申请继续上报，采用更正后的新层界。

    在已终结的同一终孔申请上补出更正版回执（不另立终孔），
    保证一次终孔只依据一套已复核分层，并与“更正后补出回执”路径一致。
    """
    request = request_by_id(request_id)
    if request is None:
        return None, f"终孔申请 {request_id} 不存在"
    if request.get("status") == REQUEST_DONE:
        return None, "该申请已完成终孔，不能重复确认"
    bh = find_borehole(request.get("钻孔编号", ""))
    if bh is None:
        return None, f"钻孔 {request.get('钻孔编号')} 不存在"
    if bh.get("status") not in ("钻进中", "已终孔"):
        return None, f"钻孔当前状态为「{bh.get('status')}」，不能确认终孔"

    corrections = approved_correction_for(request.get("钻孔编号", ""))
    if not corrections:
        return None, "没有已核准的更正，不能走更正后方案"

    check = coverage_check(request.get("钻孔编号", ""), borehole_depth(bh))
    if not check["covered"]:
        return None, "终孔准入未通过：" + check["message"]

    layers = reviewed_layers(request.get("钻孔编号", ""))
    receipt = build_receipt(
        request, bh, layers,
        note="更正核准后沿原申请上报",
        version_override=str(request.get("分层版", "")) + "+更正",
    )
    saved = save_receipt(receipt)
    request["status"] = REQUEST_DONE
    request["回执号"] = saved["终孔回执号"]
    request["孔底深度"] = saved["孔底深度"]
    request["备注"] = "更正核准后确认终孔"
    request["分层版"] = saved["采用分层版"]

    bh["status"] = "已终孔"
    bh["pending"] = False
    bh["终孔回执号"] = saved["终孔回执号"]
    bh["终孔孔底深度"] = saved["孔底深度"]
    bh["终孔层界"] = saved["层界"]
    bh["终孔采用分层版"] = saved["采用分层版"]
    return request, f"终孔回执已出具：{saved['终孔回执号']}"


def finalize_directly(borehole_id: str) -> tuple[dict[str, Any] | None, str]:
    """兼容旧兼容路径：没有终孔申请时直接确认终孔（仍执行同一套准入核验）。"""
    bh = find_borehole(borehole_id)
    if bh is None:
        return None, f"钻孔 {borehole_id} 不存在"
    check = coverage_check(borehole_id)
    if not check["covered"]:
        return None, "终孔准入未通过：" + check["message"]
    layers = reviewed_layers(borehole_id)
    if not layers:
        return None, "没有已复核层段可采用，不能出具回执"
    request = {
        "id": next_id(REQUEST_MODULE),
        "钻孔编号": borehole_id,
        "钻孔记录ID": bh.get("id"),
        "分层方案": "原分层方案",
        "分层版": _next_plan_version(borehole_id, "原分层方案"),
        "status": REQUEST_PENDING,
        "提交时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "回执号": "",
        "孔底深度": "",
        "备注": "直接确认终孔",
    }
    store.rows(REQUEST_MODULE).append(request)
    return confirm_request(request["id"])


def finalization_summary(borehole_id: str) -> dict[str, Any]:
    bh = find_borehole(borehole_id)
    if bh is None:
        return {"error": f"钻孔 {borehole_id} 不存在"}
    check = coverage_check(borehole_id)
    requests = [
        r for r in store.rows(REQUEST_MODULE) if r.get("钻孔编号") == borehole_id
    ]
    corrections = [
        r for r in store.rows(CORRECTION_MODULE) if r.get("钻孔编号") == borehole_id
    ]
    return {
        "borehole": bh,
        "coverage": check,
        "pending_corrections": pending_correction_for(borehole_id),
        "approved_corrections": approved_correction_for(borehole_id),
        "requests": requests,
        "latest_request": requests[-1] if requests else None,
        "receipt": receipt_for_borehole(borehole_id),
        "handovers": [
            r for r in store.rows(HANDOVER_MODULE) if r.get("钻孔编号") == borehole_id
        ],
        "layer_count": len(active_layers(borehole_id)),
        "reviewed_count": len(reviewed_layers(borehole_id)),
        "pending_count": len(pending_layers(borehole_id)),
    }


# ---------------------------------------------------------------------------
# 地层更正
# ---------------------------------------------------------------------------

def submit_correction(
    borehole_id: str,
    from_depth: float,
    to_depth: float,
    target_layer_id: int | None,
    applicant: str = "",
) -> dict[str, Any]:
    """更正人提交把 [from_depth, to_depth) 改归某层的申请，状态为待复核。"""
    bh = find_borehole(borehole_id)
    if bh is None:
        raise ValueError(f"钻孔 {borehole_id} 不存在")
    if to_depth <= from_depth:
        raise ValueError("更正区间上界必须小于下界")
    target = next(
        (r for r in store.rows(LAYER_MODULE) if r.get("id") == target_layer_id), None
    )
    if target is None or target.get("所属钻孔") != borehole_id:
        raise ValueError("更正目标层不存在或不属于该钻孔")
    correction = {
        "id": next_id(CORRECTION_MODULE),
        "钻孔编号": borehole_id,
        "更正区间": fmt_interval(from_depth, to_depth),
        "起深": fmt_depth(from_depth),
        "止深": fmt_depth(to_depth),
        "改归层序": layer_key(target),
        "改归层ID": target.get("id"),
        "改归岩土名称": str(target.get("岩土名称", "")),
        "申请状态": CORRECTION_PENDING,
        "status": CORRECTION_PENDING,
        "更正人": applicant or "更正人",
        "送审时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "备注": "",
    }
    store.rows(CORRECTION_MODULE).append(correction)
    return correction


def review_correction(correction_id: int) -> tuple[dict[str, Any] | None, str]:
    """更正复核：核准新层界，把更正区间末端的那条层界整体移到区间起点。

    例如 7–9 米改归下层：原 9 米层界移到 7 米——上层变为 4–7 米，下层变为 7–12 米。
    原 9 米层界保留在更正记录里；已出具的终孔回执与已实收的交接不被改写。
    """
    correction = next(
        (r for r in store.rows(CORRECTION_MODULE) if r.get("id") == correction_id), None
    )
    if correction is None:
        return None, f"更正申请 {correction_id} 不存在"
    if correction.get("status") != CORRECTION_PENDING:
        return correction, "该更正已复核，不能重复复核"

    bh_id = correction.get("钻孔编号", "")
    top = float(correction.get("起深", 0))
    bottom = float(correction.get("止深", 0))

    layers = active_layers(bh_id)
    target = next(
        (r for r in layers if r.get("id") == correction.get("改归层ID")), None
    )
    if target is None:
        return None, "更正目标层不存在"

    moved_bottom = False
    moved_top = False
    for layer in layers:
        lt, lb = layer_top(layer), layer_bottom(layer)
        # 层底正好压在旧层界上：收紧到新层界
        if abs(lb - bottom) < EPS and lt < bottom - EPS:
            layer["层顶深度"] = fmt_depth(lt)
            layer["层底深度"] = fmt_depth(top)
            moved_bottom = True
        # 层顶正好从旧层界开始：上提到新层界
        if abs(lt - bottom) < EPS and lb > bottom + EPS:
            layer["层顶深度"] = fmt_depth(top)
            layer["层底深度"] = fmt_depth(lb)
            moved_top = True

    if not moved_top and not moved_bottom:
        return None, (
            "更正区间末端没有可移动的层界，请先确认该区间与现有分层的位置"
        )
    if not moved_top:
        # 下层没有独立记录：给目标层补上层顶，确保新层界可查
        target["层顶深度"] = fmt_depth(top)
        target["层底深度"] = fmt_depth(layer_bottom(target))

    correction["status"] = CORRECTION_APPROVED
    correction["申请状态"] = CORRECTION_APPROVED
    correction["原层界"] = f"{fmt_depth(bottom)} 米"
    correction["核准层界"] = fmt_interval(top, bottom)
    correction["复核时间"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    correction["复核人"] = "复核人"
    correction["层界迁移"] = f"{fmt_depth(bottom)} → {fmt_depth(top)}"
    return correction, (
        f"更正已核准：{correction['更正区间']} 改归 {correction.get('改归层序')}，"
        f"层界 {correction['层界迁移']} 米"
    )


def split_layer(
    layer_id: int,
    at_depth: float,
    end_depth: float | None = None,
    upper_status: str = PENDING_REVIEW,
) -> tuple[dict[str, Any] | None, str]:
    """在 [at_depth, end_depth) 留出一段，并从原已复核层中剥除。

    - 若 end_depth 等于该层层底：上段新建为待复核，原记录改作下段（其余保持复核）。
    - 若区间在层内：原记录改作下段并保留复核，上段（待复核）与原层之间的
      其余部分另建一条已复核层，保证除留出段外套层仍连续。
    """
    layer = next((r for r in store.rows(LAYER_MODULE) if r.get("id") == layer_id), None)
    if layer is None:
        return None, f"地层记录 {layer_id} 不存在"
    top, bottom = layer_top(layer), layer_bottom(layer)
    end = bottom if end_depth is None else float(end_depth)
    if not (top - EPS <= at_depth < bottom - EPS):
        return None, "拆分深度必须位于该层上下界之间"
    if not (at_depth + EPS < end <= bottom + EPS):
        return None, "留出段下界必须位于拆分深度与该层层底之间"

    def new_row(seg_top: float, seg_bottom: float, status: str, suffix: str) -> dict[str, Any]:
        return {
            "id": next_id(LAYER_MODULE),
            "status": status,
            "pending": status != REVIEWED,
            "abnormal": False,
            "所属钻孔": layer.get("所属钻孔", ""),
            "层序编号": f"{layer_key(layer)}-{suffix}",
            "层顶深度": fmt_depth(seg_top),
            "层底深度": fmt_depth(seg_bottom),
            "岩土名称": layer.get("岩土名称", ""),
            "颜色描述": layer.get("颜色描述", ""),
            "包含物": layer.get("包含物", ""),
            "记录人": layer.get("记录人", ""),
            "备注说明": f"由 {layer_key(layer)} 在 {fmt_depth(at_depth)} 米拆分",
            "拆分自": layer.get("id"),
        }

    if abs(end - bottom) < EPS:
        upper = new_row(top, at_depth, upper_status, "U")
        store.rows(LAYER_MODULE).append(upper)
        layer["层顶深度"] = fmt_depth(at_depth)
        layer["层底深度"] = fmt_depth(bottom)
        return upper, (
            f"已留出 {fmt_interval(top, at_depth)} 为「{upper_status}」，"
            f"下段 {fmt_interval(at_depth, bottom)} 保持复核"
        )

    above = new_row(top, at_depth, REVIEWED, "R")
    store.rows(LAYER_MODULE).append(above)
    gap = new_row(at_depth, end, upper_status, "U")
    store.rows(LAYER_MODULE).append(gap)
    layer["层顶深度"] = fmt_depth(end)
    layer["层底深度"] = fmt_depth(bottom)
    return gap, (
        f"已留出 {fmt_interval(at_depth, end)} 为「{upper_status}」，"
        f"其余仍为已复核层段"
    )


def correction_summary(borehole_id: str) -> dict[str, Any]:
    return {
        "borehole_id": borehole_id,
        "pending": pending_correction_for(borehole_id),
        "approved": approved_correction_for(borehole_id),
    }


# ---------------------------------------------------------------------------
# 封孔交接
# ---------------------------------------------------------------------------

def reviewed_segment_snapshots(borehole_id: str) -> list[dict[str, Any]]:
    """当前已复核分层按层顶排序后的固化快照（用于更正后重新发料）。"""
    return sorted(
        (layer_snapshot(r) for r in reviewed_layers(borehole_id)),
        key=lambda seg: float(seg["层顶深度"]),
    )


def create_handover(
    borehole_id: str,
    receipt_id: int | None = None,
    signer: str = "",
    handover_unit: str = "封孔班",
    remark: str = "",
    received: bool = True,
    basis: str = "终孔回执",
    segments: list[dict[str, Any]] | None = None,
    layer_version: str | None = None,
    replace_id: int | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """据终孔回执实际收料。

    - 必须存在已出具的终孔回执；待复核的申请不能替代回执。
    - 实收记录固化分层版、各层界和孔底，之后更正不会改写。
    - received=False 表示只在库房发料、封孔班尚未收料（可用于更正后重新发料）。
    """
    bh = find_borehole(borehole_id)
    if bh is None:
        return None, f"钻孔 {borehole_id} 不存在"
    elif bh.get("status") == "已终孔":
        # 用户明确从原终孔号查回交接并再发材料：允许在已终孔上继续办理交接
        pass
    else:
        return None, f"钻孔尚未终孔（当前「{bh.get('status')}」），不能办理封孔交接"

    receipt = None
    if receipt_id is not None:
        receipt = receipt_by_id(receipt_id)
        if receipt is None:
            return None, f"终孔回执 {receipt_id} 不存在"
        if receipt.get("钻孔编号") != borehole_id:
            return None, "终孔回执不属于该钻孔"
    else:
        receipt = receipt_for_borehole(borehole_id)
    if receipt is None:
        return None, "缺少终孔回执，不能按待复核申请收料"

    used_segments = list(segments) if segments is not None else list(receipt.get("层段", []))
    used_bottom = (
        fmt_depth(max((float(s["层底深度"]) for s in used_segments), default=borehole_depth(bh)))
        if segments is not None
        else receipt.get("孔底深度", "")
    )
    used_version = layer_version or receipt.get("采用分层版", "")
    used_boundaries = "、".join(seg["层底深度"] for seg in used_segments)

    if replace_id is not None:
        previous = handover_by_id(replace_id)
        if previous is None:
            return None, f"原交接 {replace_id} 不存在"
        if previous.get("接收状态") != "已发料":
            return None, "已签收的交接保留原层界和原签字，不能按更正重新发料"

    state = "已签收" if signer else ("已收料" if received else "已发料")
    handover = {
        "id": next_id(HANDOVER_MODULE),
        "交接号": f"SH-{borehole_id}-{next_id(HANDOVER_MODULE)}",
        "钻孔编号": borehole_id,
        "钻孔记录ID": bh.get("id"),
        "终孔回执号": receipt["终孔回执号"],
        "终孔申请号": receipt.get("终孔申请号"),
        "采用分层版": used_version,
        "发料依据": basis,
        "实收层段": used_segments,
        "实收各层底": [seg["层底深度"] for seg in used_segments],
        "实收孔底深度": used_bottom,
        "实收层界": used_boundaries,
        "收料单位": handover_unit,
        "签收人": signer,
        "接收状态": state,
        "status": state,
        "发料确认": "已发料",
        "收料确认": "已收料" if received else "未收料",
        "收料时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "备注": remark,
        "锁定": state == "已签收",
    }
    if replace_id is not None:
        previous = handover_by_id(replace_id)
        if previous is not None:
            previous["接收状态"] = "已被更正替代"
            previous["status"] = "已被更正替代"
            previous["替代交接号"] = handover["交接号"]
            handover["替代交接"] = previous["交接号"]

    store.rows(HANDOVER_MODULE).append(handover)
    bh["封孔交接号"] = handover["交接号"]
    bh["封孔实收孔底"] = handover["实收孔底深度"]
    bh["封孔实收层界"] = handover["实收层界"]
    bh["封孔实收分层版"] = handover["采用分层版"]
    bh["封孔签收"] = handover["接收状态"]
    bh["status"] = "已封孔" if state != "已发料" else "已终孔"
    bh["pending"] = state == "已发料"
    return handover, (
        f"封孔交接已按回执 {receipt['终孔回执号']} {state}，"
        f"孔底 {handover['实收孔底深度']} 米，层界 {handover['实收层界']}"
    )


def handover_by_id(handover_id: int) -> dict[str, Any] | None:
    return next((r for r in store.rows(HANDOVER_MODULE) if r.get("id") == handover_id), None)


def sign_handover(handover_id: int, signer: str) -> tuple[dict[str, Any] | None, str]:
    """封孔班补签收；实收层界和孔底保持收料/发料时的原值。"""
    handover = handover_by_id(handover_id)
    if handover is None:
        return None, f"封孔交接 {handover_id} 不存在"
    if handover.get("接收状态") in ("已签收", "已被更正替代"):
        return handover, f"该交接当前为「{handover.get('接收状态')}」，不能签收"
    if not signer:
        return None, "缺少签收人"
    handover["签收人"] = signer
    handover["接收状态"] = "已签收"
    handover["status"] = "已签收"
    handover["收料确认"] = "已收料"
    handover["签收时间"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    handover["锁定"] = True
    bh = find_borehole(handover.get("钻孔编号", ""))
    if bh:
        bh["封孔签收"] = "已签收"
        bh["status"] = "已封孔"
        bh["pending"] = False
    return handover, f"封孔交接已签收（{signer}）"


def reissue_receipt(borehole_id: str, reason: str = "") -> tuple[dict[str, Any] | None, str]:
    """更正核准后为同一终孔申请补出回执，采用新层界。

    只在本孔尚未按原回执实收材料时允许；已签收、已收料的交接保留原值。
    """
    bh = find_borehole(borehole_id)
    if bh is None:
        return None, f"钻孔 {borehole_id} 不存在"
    if bh.get("status") != "已终孔":
        return None, f"钻孔当前状态为「{bh.get('status')}」，不能补出终孔回执"
    corrections = approved_correction_for(borehole_id)
    if not corrections:
        return None, "没有已核准的更正，不能补出更正后的回执"
    for row in store.rows(HANDOVER_MODULE):
        if row.get("钻孔编号") == borehole_id and row.get("接收状态") in ("已收料", "已签收"):
            return None, f"已按原回执实收（{row.get('交接号')}），不能改写出回执"
    request = next(
        (
            r for r in store.rows(REQUEST_MODULE)
            if r.get("钻孔编号") == borehole_id and r.get("status") == REQUEST_DONE
        ),
        None,
    )
    if request is None:
        return None, "没有已完成的终孔申请，不能补出回执"
    check = coverage_check(borehole_id, borehole_depth(bh))
    if not check["covered"]:
        return None, "更正后已复核层段未连续覆盖孔底：" + check["message"]
    layers = reviewed_layers(borehole_id)
    receipt = build_receipt(
        request, bh, layers,
        note=reason or "更正核准后补出回执，采用新层界",
    )
    saved = save_receipt(receipt)
    bh["终孔回执号"] = saved["终孔回执号"]
    bh["终孔孔底深度"] = saved["孔底深度"]
    bh["终孔层界"] = saved["层界"]
    bh["终孔采用分层版"] = saved["采用分层版"]
    return saved, f"终孔回执已补出：{saved['终孔回执号']}（层界 {saved['层界']}）"


def handover_summary(borehole_id: str) -> dict[str, Any]:
    bh = find_borehole(borehole_id)
    if bh is None:
        return {"error": f"钻孔 {borehole_id} 不存在"}
    return {
        "borehole": bh,
        "handovers": [
            r for r in store.rows(HANDOVER_MODULE) if r.get("钻孔编号") == borehole_id
        ],
        "receipt": receipt_for_borehole(borehole_id),
    }


def reseal_discrepancy(handover: dict[str, Any]) -> list[dict[str, Any]]:
    """对照当前分层与交接登记，列出层界差异（只读，用于详情页提示）。"""
    layers = reviewed_layers(handover.get("钻孔编号", ""))
    current = sorted(
        (layer_snapshot(r) for r in layers),
        key=lambda seg: float(seg["层顶深度"]),
    )
    recorded = handover.get("实收层段", [])
    diffs: list[dict[str, Any]] = []
    recorded_bottoms = {
        str(seg.get("层序编号")): str(seg.get("层底深度")) for seg in recorded
    }
    for seg in current:
        key = str(seg["层序编号"])
        was = recorded_bottoms.get(key)
        if was is not None and was != str(seg["层底深度"]):
            diffs.append({
                "层序编号": key,
                "登记层底": was,
                "当前层底": seg["层底深度"],
                "说明": "后续更正已生效，但不改写已实收交接",
            })
    if handover.get("实收孔底深度") != fmt_depth(borehole_depth(find_borehole(handover.get("钻孔编号", "")) or {})):
        bh = find_borehole(handover.get("钻孔编号", ""))
        if bh:
            diffs.append({
                "层序编号": "孔底",
                "登记层底": handover.get("实收孔底深度"),
                "当前层底": fmt_depth(borehole_depth(bh)),
                "说明": "孔底与交接登记不同，交接保持原值",
            })
    return diffs
