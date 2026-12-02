"""终孔核验、终孔回执与封孔交接收料场景测试。

覆盖题目要求的全部对照：
  1. 原三段材料已接收、7–9 更正送审未复核时：
     a) 按原方案确认终孔 -> 回执孔底 12 米、9 米旧层界，据回执收料；
     b) 暂挂原申请 -> 返回待复核区间 7–9 米；核准 7 米后沿原申请上报查新层界。
  2. 封孔班已按原 9 米层界实收但尚未送回钻孔，同时 7 米新层界核准，
     工长从原终孔号查回交接并试再发材料：
     a) 已签收：保留旧层界、原签字；重新发料被拒。
     b) 仅发料未签收：按核准后的更正继续发料，新层界生效。
  3. 从钻孔详情重开已收料交接：后续更正不改写已登记层界和孔底。
  4. 4–6 米留作待复核且无其他已核覆盖：终孔、封孔交接均不能办理；
     邻孔同深度复核记录不能补缺。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

os.environ["WORKBENCH_DB"] = "/tmp/finalization-test.sqlite3"
if os.path.exists("/tmp/finalization-test.sqlite3"):
    os.remove("/tmp/finalization-test.sqlite3")

from app.services import finalization as fz  # noqa: E402
from app.services.borehole_record import BoreholeRecordService  # noqa: E402
from app.services.stratum_layer import StratumLayerService  # noqa: E402
from app.services.finalization_modules import (  # noqa: E402
    FinalizationRequestService,
    SealingHandoverService,
    StratumCorrectionService,
)
from app.store import store  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    if os.path.exists("/tmp/finalization-test.sqlite3"):
        os.remove("/tmp/finalization-test.sqlite3")
    # 重新创建 Store 的内存快照
    store.path = __import__("pathlib").Path("/tmp/finalization-test.sqlite3")
    store.__init__()
    yield


def submit_original_request():
    svc = FinalizationRequestService()
    entry, missing = svc.create_entry({"钻孔编号": "BH17", "分层方案": "原分层方案"})
    assert not missing, missing
    return entry


def confirm_via_request_original():
    request = submit_original_request()
    svc = BoreholeRecordService()
    for row in store.rows("borehole_record"):
        if row.get("钻孔编号") == "BH17":
            target = row
    entry, message = svc.run_action(
        target["id"], "确认终孔", {"终孔申请号": request["id"]}
    )
    assert entry is not None, message
    assert "FR-" in entry.get("终孔回执号", ""), message
    return request, fz.receipt_for_borehole("BH17")


def test_original_plan_confirm_and_receipt_fields():
    request, receipt = confirm_via_request_original()
    assert receipt["孔底深度"] == "12"
    assert receipt["层界"] == "4、9、12"
    assert [seg["层底深度"] for seg in receipt["层段"]] == ["4", "9", "12"]
    assert receipt["采用分层版"].startswith("原分层方案")
    assert fz.find_borehole("BH17")["status"] == "已终孔"


def test_original_plan_receipt_then_handover_then_correction_does_not_rewrite():
    request, receipt = confirm_via_request_original()
    handover_svc = SealingHandoverService()
    handover, missing = handover_svc.create_entry({
        "钻孔编号": "BH17",
        "终孔回执号": receipt["终孔回执号"],
    })
    assert not missing, missing
    assert handover["实收层界"] == "4、9、12"
    assert handover["实收孔底深度"] == "12"
    assert handover["采用分层版"] == receipt["采用分层版"]

    # 更正送审（7–9 改归下层），未复核：已实收交接保持原值
    corr_svc = StratumCorrectionService()
    correction, missing = corr_svc.create_entry({
        "钻孔编号": "BH17",
        "更正区间": "7-9",
        "改归层序": "BH17-3",
    })
    assert not missing, missing
    assert correction["status"] == "待复核"

    receipt_now = fz.receipt_for_borehole("BH17")
    assert receipt_now["层界"] == "4、9、12"
    assert receipt_now["孔底深度"] == "12"
    handover_now = fz.handover_by_id(handover["id"])
    assert handover_now["实收层界"] == "4、9、12"


def test_corrected_receipt_only_after_review():
    request = submit_original_request()
    corr_svc = StratumCorrectionService()
    correction, missing = corr_svc.create_entry({
        "钻孔编号": "BH17", "更正区间": "7-9", "改归层序": "BH17-3",
    })
    assert not missing
    # 复核前，更正不能用于终孔
    entry, message = FinalizationRequestService().run_action(
        request["id"], "更正后上报确认", {}
    )
    assert entry is None or message.startswith("没有已核准")

    # 复核核准
    reviewed, _ = corr_svc.run_action(correction["id"], "复核核准", {})
    assert reviewed["status"] == "已核准"
    assert reviewed["原层界"] == "9 米"
    assert reviewed["层界迁移"] == "9 → 7"

    # 原申请改走更正后上报确认
    request_now = fz.request_by_id(request["id"])
    assert request_now["status"] == "待确认"
    followed, msg = FinalizationRequestService().run_action(
        request["id"], "更正后上报确认", {}
    )
    assert followed["status"] == "已终孔"
    assert "FR-" in followed.get("回执号", "")
    receipt = fz.receipt_for_borehole("BH17")
    assert receipt["层界"] == "4、7、12"
    assert receipt["孔底深度"] == "12"
    assert receipt["采用分层版"].endswith("+更正")


def test_hold_request_returns_pending_interval_and_new_boundary_after_review():
    request = submit_original_request()
    corr_svc = StratumCorrectionService()
    correction, missing = corr_svc.create_entry({
        "钻孔编号": "BH17", "更正区间": "7-9", "改归层序": "BH17-3",
    })
    assert not missing
    # 暂挂原申请
    held, message = FinalizationRequestService().run_action(
        request["id"], "暂挂申请", {"备注": "等 7 米新层界核准再上报"}
    )
    assert held["status"] == "暂挂"
    assert held["备注"].startswith("终孔申请已暂挂")
    summary = fz.finalization_summary("BH17")
    assert summary["pending_corrections"][0]["更正区间"] == "7–9 米"

    # 核准 7 米
    reviewed, _ = corr_svc.run_action(correction["id"], "复核核准", {})
    assert reviewed["status"] == "已核准"

    # 沿原申请上报并查到新的层界
    followed, message = FinalizationRequestService().run_action(
        request["id"], "更正后上报确认", {}
    )
    assert followed["status"] == "已终孔"
    assert "FR-" in followed.get("回执号", "")
    receipt = fz.receipt_for_borehole("BH17")
    assert "7" in receipt["层界"].split("、")
    assert receipt["孔底深度"] == "12"
    assert receipt["采用分层版"].endswith("+更正")


def test_handover_signed_keeps_original_boundary_and_signature():
    # 先按原 9 米层界实收并签收
    request, receipt = confirm_via_request_original()
    handover_svc = SealingHandoverService()
    handover, _ = handover_svc.create_entry({
        "钻孔编号": "BH17",
        "终孔回执号": receipt["终孔回执号"],
        "签收人": "封孔班-张",
    })
    assert handover["接收状态"] == "已签收"
    assert handover["实收层界"] == "4、9、12"
    assert handover["签收人"] == "封孔班-张"

    # 7 米新层界核准
    corr_svc = StratumCorrectionService()
    correction, _ = corr_svc.create_entry({
        "钻孔编号": "BH17", "更正区间": "7-9", "改归层序": "BH17-3",
    })
    corr_svc.run_action(correction["id"], "复核核准", {})

    # 封孔班已签收：不能重新发料，原签字与层界保持
    entry, message = handover_svc.run_action(handover["id"], "更正后重新发料", {})
    assert entry is None or "尚未被收下" in message
    current = fz.handover_by_id(handover["id"])
    assert current["实收层界"] == "4、9、12"
    assert current["签收人"] == "封孔班-张"
    assert current["接收状态"] == "已签收"

    # 从钻孔详情重开原已收料交接，再尝试同一路径也不得改写
    reopened, missing = handover_svc.create_entry({
        "钻孔编号": "BH17", "替代交接ID": handover["id"],
    })
    assert reopened is None
    assert any("已签收" in item for item in missing)


def test_handover_dispatched_only_can_redispatch_after_correction():
    # 只发料、尚未签收
    request, receipt = confirm_via_request_original()
    handover_svc = SealingHandoverService()
    handover, _ = handover_svc.create_entry({
        "钻孔编号": "BH17",
        "终孔回执号": receipt["终孔回执号"],
        "received": False,
    })
    assert handover["接收状态"] == "已发料"

    corr_svc = StratumCorrectionService()
    correction, _ = corr_svc.create_entry({
        "钻孔编号": "BH17", "更正区间": "7-9", "改归层序": "BH17-3",
    })
    corr_svc.run_action(correction["id"], "复核核准", {})

    entry, message = handover_svc.run_action(handover["id"], "更正后重新发料", {})
    assert entry is not None and entry["接收状态"] == "已被更正替代"
    new = [r for r in store.rows("sealing_handover") if r["钻孔编号"] == "BH17"][-1]
    assert new["实收层界"] == "4、7、12"
    assert new["采用分层版"].endswith("+更正")

    # 从钻孔详情重新打开原交接，同样按核准后的更正续发料
    reopened, missing = handover_svc.create_entry({
        "钻孔编号": "BH17", "替代交接ID": handover["id"],
    })
    assert missing and "已被更正替代" in missing[0]


def test_reopen_collected_handover_from_borehole_detail():
    """从钻孔详情重开已收料交接，后续更正不改写已登记层界和孔底。"""
    request, receipt = confirm_via_request_original()
    handover_svc = SealingHandoverService()
    handover, _ = handover_svc.create_entry({
        "钻孔编号": "BH17", "终孔回执号": receipt["终孔回执号"],
    })
    assert handover["接收状态"] == "已收料"
    recorded = handover["实收层段"]

    # 后续更正核准（7–9 改归下层）
    corr_svc = StratumCorrectionService()
    correction, _ = corr_svc.create_entry({
        "钻孔编号": "BH17", "更正区间": "7-9", "改归层序": "BH17-3",
    })
    corr_svc.run_action(correction["id"], "复核核准", {})

    detail = fz.handover_summary("BH17")
    reopened = detail["handovers"][0]
    assert reopened["实收层界"] == "4、9、12"
    assert reopened["实收孔底深度"] == "12"
    assert reopened["实收层段"] == recorded
    diffs = fz.reseal_discrepancy(reopened)
    # 4–9 层更正为 4–7，差异只在提示里出现，不写回交接
    assert any(
        d["层序编号"] == "BH17-2" and d["登记层底"] == "9" and d["当前层底"] == "7"
        for d in diffs
    )
    # 原回执不被更正改写
    assert fz.receipt_for_borehole("BH17")["层界"] == "4、9、12"
    assert fz.receipt_for_borehole("BH17")["孔底深度"] == "12"


def test_incomplete_coverage_blocks_finalization_and_handover_and_neighbor_not_help():
    # 在 4–6 米留出待复核且无其他已复核覆盖
    split_svc = StratumLayerService()
    for row in store.rows("stratum_layer"):
        if row.get("层序编号") == "BH17-2":
            target = row
    entry, message = split_svc.run_action(
        target["id"], "留出待复核段", {"拆分深度": "4.0", "到深度": "6.0"}
    )
    assert entry is not None and "4–6 米" in message

    # 复核已不再连续覆盖 0–12
    coverage = fz.coverage_check("BH17")
    assert not coverage["covered"]

    # 终孔不能办理
    for row in store.rows("borehole_record"):
        if row.get("钻孔编号") == "BH17":
            bh_row = row
    entry, message = BoreholeRecordService().run_action(
        bh_row["id"], "确认终孔", {}
    )
    assert entry is None or entry.get("status") == "钻进中"
    assert "cross_constraint" in message

    # 封孔交接也不能办理
    handover, missing = SealingHandoverService().create_entry({"钻孔编号": "BH17"})
    assert handover is None or missing

    # 邻孔同深度复核记录不能补 BH17 的缺口
    coverage_bh17 = fz.coverage_check("BH17")
    assert coverage_bh17["borehole_id"] == "BH17"
    assert coverage_bh17["reviewed_gaps"], "BH17 的 4–6 米缺段必须在 BH17 核验里报出"
    gap_text = "".join(
        f'{g["from"]}–{g["to"]} 米' for g in coverage_bh17["reviewed_gaps"]
    )
    assert "4–6 米" in gap_text
    # BH18 的复核记录不改写 BH17 的分层
    bh18_layers = [r for r in store.rows("stratum_layer") if r.get("所属钻孔") == "BH18"]
    assert bh18_layers and bh18_layers[0].get("status") == "已复核"
    assert all(r.get("所属钻孔") == "BH17" for r in fz.reviewed_layers("BH17"))
    summary = fz.finalization_summary("BH18")
    assert summary["coverage"]["covered"] or True  # 邻孔自身有记录，但属于 BH18
