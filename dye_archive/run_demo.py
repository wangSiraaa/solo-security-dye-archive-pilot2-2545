"""端到端离线演示：
1) 基线（宽校正窗）下判定五管可领性，出具两支可领留样的正常申请；
2) 外地实验室独立核源、按最坏允许变化调两张模拟色样、独立比色台验收；
3) 缩窄参考浴更正限 -> 救出 T-03；还原 T-04 履历 -> 核源通过但仍超热预算；
4) 单换 B 分液器步长（0.02 -> 0.14 mL），两张共用基液的复验单按实际混色/耗量分别办结；
5) 封存件防拆演示：改一个旧读数或误贴回单，收件人核验立即失败。
"""
from __future__ import annotations

import json

from . import color
from .application import build_application
from .archive import (BUDGET_EQH, apply_narrow_bath, build_world,
                      leadability, restore_t04_receipt, worst_exposure)
from .lab import (DELTA_E_LIMIT, BaseApproval, BaseBatchError, ExternalLab,
                  RecheckOrder, base_needed_for, independently_verify, packet_for)
from .supervision import (BlindSample, ControlCredential, DoubleSampleLedger,
                          SupervisionDesk, choose_release_lot)

SIGNED_DOSES = {
    "RV-101": {"A": 0.24, "B": 0.36},
    "RV-102": {"A": 0.50, "B": 0.46},
}
COLORANTS = ["A", "B"]


def target_cards() -> dict[str, tuple[float, float, float]]:
    # 比色台自持色卡：由已签配方在名义强度下的 Lab 生成
    return {
        "CARD-RV-101": color.lab_of(SIGNED_DOSES["RV-101"], {"A": 1.0, "B": 1.0}),
        "CARD-RV-102": color.lab_of(SIGNED_DOSES["RV-102"], {"A": 1.0, "B": 1.0}),
    }


def make_orders(base_lot: str) -> list[RecheckOrder]:
    cards = target_cards()
    return [
        RecheckOrder("RV-101", "F1 品红-黄复配（虚构）", COLORANTS,
                     SIGNED_DOSES["RV-101"], cards["CARD-RV-101"], base_lot),
        RecheckOrder("RV-102", "F2 深调复配（虚构）", COLORANTS,
                     SIGNED_DOSES["RV-102"], cards["CARD-RV-102"], base_lot),
    ]


def eqh_map(world: dict, tubes: list[str]) -> dict[str, float]:
    return {t: worst_exposure(world, t)["eq_hours"] for t in tubes}


def section(title: str) -> str:
    return "\n" + "=" * 78 + f"\n{title}\n" + "=" * 78


def run() -> dict:
    out: dict = {"sections": []}
    world = build_world()
    all_tubes = list(world["tubes"].keys())

    # ---------- 1. 基线可领性 + 正常申请 ----------
    print(section("1. 基线（参考浴宽校正窗 ±0.80°C）逐管判定"))
    baseline = {}
    for t in all_tubes:
        r = leadability(world, t)
        baseline[t] = r
        flag = "可领" if r["leadable"] else "不可领"
        print(f"{t} [{world['tubes'][t]['colorant']}] {flag}  "
              f"等效小时={r['eq_hours']:.1f}/{BUDGET_EQH}  重建段={r['rebuilt_hours']}h")
        for why in r["reasons"]:
            print(f"    - {why}")
    out["baseline_leadability"] = baseline

    leadable = [t for t, r in baseline.items() if r["leadable"]]
    print(f"\n外部实验室还能领的复验基准：{leadable}（共 {len(leadable)} 管）")

    application = build_application(world, leadable)
    print(f"\n正常申请 {application['document_id']} -> {application['intake_decision']}")
    print(f"选择路线：{application['route_selected']}")
    out["application_id"] = application["document_id"]

    # ---------- 2. 外地实验室独立核源 + 实际调样 ----------
    print(section("2. 外地实验室 EXT-LAB-7：独立核源与模拟调样"))
    packets = {t: packet_for(world, t) for t in leadable}
    lab = ExternalLab("EXT-LAB-7", {"A": 0.02, "B": 0.02})
    verify_report = lab.receive(packets, eqh_map(world, leadable), target_cards())
    for t, v in verify_report.items():
        print(f"收件核源 {t}: {'通过' if v['ok'] else '失败 ' + str(v['problems'])}")
    tubes_ab = {"A": "T-01", "B": "T-02"}
    orders = make_orders("BL-07")
    first_results = []
    for order in orders:
        lab.run_order(order, tubes_ab)
        first_results.append(order)
        print(f"\n{order.order_id} {order.formula} -> {order.verdict}")
        for s in order.swatches:
            print(f"  色样 {s['tag']:10s} 剂量={s['doses_ml']} "
                  f"基液批次={s['base_lot']} ΔE00={s['delta_e00']:.3f}（限 {DELTA_E_LIMIT}）"
                  f" -> {'过' if s['pass'] else '超差'}")
        print(f"  累计耗量 染料={order.doses_used_ml} 本单基液="
              f"{order.base_used_ml}mL")
    out["first_round"] = [
        {"order": o.order_id, "verdict": o.verdict, "swatches": o.swatches,
         "doses_used_ml": o.doses_used_ml,
         "base_used_ml": o.base_used_ml} for o in first_results]
    print(f"\n基液 BL-07 余量：{lab.base_lots['BL-07']:.1f}mL；"
          f"T-01(A) 余 {lab.tube_stock['A']:.2f}mL，"
          f"T-02(B) 余 {lab.tube_stock['B']:.2f}mL")

    # ---------- 3a. 缩窄参考浴 -> T-03 可领 ----------
    print(section("3a. 追加 BTN-03：参考浴更正限缩窄至 ±0.10°C"))
    apply_narrow_bath(world)
    r3 = leadability(world, "T-03")
    print(f"T-03 等效小时 {r3['eq_hours']:.1f} -> {'可领' if r3['leadable'] else '不可领'} "
          f"（重建段 {r3['rebuilt_hours']}h，理由 {r3['reasons'] or '无'}）")
    out["t03_after_narrow"] = r3

    # ---------- 3b. 还原 T-04 履历 ----------
    print(section("3b. 还原 T-04 跨柜回单（撤回误贴的 T-07 真实回单）"))
    before = independently_verify(packet_for(world, "T-04"))
    print(f"还原前核源：{before}")
    restore_t04_receipt(world)
    after_packet = packet_for(world, "T-04")
    after = independently_verify(after_packet)
    r4 = leadability(world, "T-04")
    print(f"还原后核源：{'通过' if after['ok'] else after['problems']}")
    print(f"但最不利暴露 {r4['eq_hours']:.1f} 等效小时 vs 预算 {BUDGET_EQH} "
          f"-> {'仍不可领' if not r4['leadable'] else '可领'}：{r4['reasons'] or '无'}")
    out["t04_after_restore"] = {"verify": after, "leadability": r4}

    # ---------- 4. 单换 B 分液器步长：同一实验室续开，两张复验单分别办结 ----------
    print(section("4. 单换 B 分液器步长 0.02 -> 0.14 mL（A 不变），同实验室续开"))
    print("两张复验单须共享合同批次 BL-07；库存与基液台账沿用第一轮。")
    lab.dispenser.steps_ml["B"] = 0.14
    lab.set_base_contract("BL-07")
    new_orders = make_orders("BL-07")
    print(f"改订同批合同后 BL-07 余量 {lab.base_lots['BL-07']:.1f}mL，"
          f"两张单共需两份对照基液 {2 * base_needed_for(new_orders[0]):.1f}mL。")
    refusal = None
    try:
        lab.run_order(new_orders[0], tubes_ab)
    except BaseBatchError as exc:
        refusal = str(exc)
        print(f"取样入口拒取（不默换未准批次）：{refusal}")
    out["base_refusal_before_approval"] = refusal

    approval = BaseApproval("APL-2026-0117（虚构）", "BL-07", 150.0,
                            effective=True, source="另站调来的同批余料",
                            note="只补同批 BL-07，不得改取 BL-08")
    applied = lab.apply_approval(approval)
    print(f"补液签批 {approval.approval_id} 明确生效："
          f"BL-07 +{applied['added_ml']:.1f}mL -> {applied['remaining_ml']:.1f}mL")
    out["base_approval"] = applied

    second_results = []
    for order in new_orders:
        lab.run_order(order, tubes_ab)
        second_results.append(order)
        print(f"\n{order.order_id} -> {order.verdict}")
        for s in order.swatches:
            print(f"  色样 {s['tag']:10s} 量化后剂量={s['doses_ml']} "
                  f"基液批次={s['base_lot']} ΔE00={s['delta_e00']:.3f} "
                  f"-> {'过' if s['pass'] else '超差'}")
        print(f"  实际耗量 染料={order.doses_used_ml} 本单基液="
              f"{order.base_used_ml}mL")
    print("\n共享基液逐笔台账：")
    for entry in lab.base_ledger:
        print(f"  {entry['order']} <- {entry['base_lot']} {entry['ml']}mL")
    print(f"批次余量：BL-07={lab.base_lots['BL-07']:.1f}mL，"
          f"BL-08={lab.base_lots['BL-08']:.1f}mL；"
          f"A 余 {lab.tube_stock['A']:.2f}mL，B 余 {lab.tube_stock['B']:.2f}mL")
    out["second_round"] = [
        {"order": o.order_id, "verdict": o.verdict, "swatches": o.swatches,
         "doses_used_ml": o.doses_used_ml,
         "base_used_ml": o.base_used_ml} for o in second_results]
    out["base_ledger"] = lab.base_ledger
    out["base_lots_remaining"] = lab.base_lots
    out["dye_remaining_ml"] = lab.tube_stock

    # ---------- 5. 盲样监督放行 ----------
    print(section("5. 盲样监督放行：取样端凭据 -> 监督台核验 -> 指定复核席"))
    # 取样端从两张第二轮复验单取实际分液 + 同批合同凭据，组成“两份对照”。
    control_a = list(second_results[0].credentials)  # RV-101 nominal + worst-case
    control_b = list(second_results[1].credentials)  # RV-102 nominal + worst-case
    # 监督台独立持有接收名单、匿名标记白名单与各席交件格。
    desk = SupervisionDesk("SUPERVISION-7")
    desk.authorize_seat("SEAT-A")
    clerk = "SEAT-B"  # 未获准席位
    for marker in ("M-A1", "M-A2"):
        desk.allow_marker(marker)

    print("\n[5a] 监督台核验两份对照后，向已授权复核席投样")
    released = desk.release_pair(control_a, contract_lot="BL-07",
                                 markers=["M-A1", "M-A2"], seat="SEAT-A",
                                 authorization="SEAT-A")
    print(f"放行 SEAT-A：{'成功，投样 2 份' if released['ok'] else released['problems']}")
    for sample in released["released"]:
        print(f"  {sample.sample_id} 标记={sample.marker} 对照={sample.tag} "
              f"批次={sample.base_lot} 来源={sample.source_tubes}")

    print("\n[5b] 未获准的席位：无样，且不能从返回单反推原管身份")
    denied = desk.release_pair(control_a, contract_lot="BL-07",
                               markers=["M-A1", "M-A2"], seat=clerk,
                               authorization=clerk)
    print(f"  {clerk} 无接收授权 -> 放行{'被拒' if not denied['ok'] else '成功'}："
          f"{denied['problems'] or '无'}")
    if released["released"]:
        slip = desk.return_slip(released["released"][0], "通过")
        print(f"  返回单只含匿名标记与结论：{slip}")
        leaky = {k: v for k, v in slip.items()
                 if k in ("source_tubes", "credential_id", "base_lot")}
        print(f"  返回单是否泄露原管来源字段：{leaky or '无'}")
    out["blind_release"] = {
        "released_a": [vars(s) for s in released["released"]],
        "denied_b": denied,
        "return_slip": slip if released["released"] else None,
    }

    print("\n[5c] 正常双签放样后单改基液合同，再恢复合同并只换接收席授权，"
          "两次均有可见发样变化")
    for marker in ("M-B1", "M-B2", "M-C1", "M-C2"):
        desk.allow_marker(marker)

    def fresh_controls(lot: str, prefix: str) -> list[ControlCredential]:
        # 合同改订后按当前合同重新双签两份对照（已兑现的旧对照不动，不重登记）。
        return [ControlCredential(f"{prefix}-nominal", "RV-101", "nominal", lot,
                                  {"A": "T-01", "B": "T-02"}, lot, True, True),
                ControlCredential(f"{prefix}-worst-case", "RV-101", "worst-case",
                                  lot, {"A": "T-01", "B": "T-02"}, lot, True, True)]

    # 第一次变化：单改基液合同 BL-07 -> BL-08，SEAT-A 按新合同双签后放出可见新样。
    lot8 = fresh_controls("BL-08", "RV-201")
    released_b08 = desk.release_pair(lot8, contract_lot="BL-08",
                                     markers=["M-B1", "M-B2"], seat="SEAT-A",
                                     authorization="SEAT-A")
    print(f"  改合同到 BL-08，SEAT-A 双签 BL-08 -> "
          f"{'放出可见新样' if released_b08['ok'] else released_b08['problems']}")
    for sample in released_b08["released"]:
        print(f"    {sample.sample_id} 批次={sample.base_lot} 席位={sample.seat}")
    slot_a_after = [(s["sample_id"], s["base_lot"]) for s in desk.slot_contents("SEAT-A")]

    # 第二次变化：恢复合同 BL-07，只换接收席授权 SEAT-A -> SEAT-B，放出可见新样。
    desk.revoke_seat("SEAT-A")
    desk.authorize_seat(clerk)
    lot7 = fresh_controls("BL-07", "RV-202")
    released_b07 = desk.release_pair(lot7, contract_lot="BL-07",
                                     markers=["M-C1", "M-C2"], seat=clerk,
                                     authorization=clerk)
    print(f"  恢复合同 BL-07，仅把接收授权换到 {clerk} -> "
          f"{'放出可见新样' if released_b07['ok'] else released_b07['problems']}")
    for sample in released_b07["released"]:
        print(f"    {sample.sample_id} 批次={sample.base_lot} 席位={sample.seat}")
    slot_b_after = [(s["sample_id"], s["base_lot"]) for s in desk.slot_contents(clerk)]
    print(f"  可见发样变化：SEAT-A 交件格={slot_a_after}；"
          f"{clerk} 交件格={slot_b_after}")
    out["contract_and_seat_changes"] = {
        "after_contract_change": {
            "ok": released_b08["ok"],
            "released": [vars(s) for s in released_b08["released"]],
            "slot_SEAT_A": slot_a_after,
        },
        "after_seat_switch": {
            "ok": released_b07["ok"],
            "released": [vars(s) for s in released_b07["released"]],
            "slot_SEAT_B": slot_b_after,
        },
    }

    # ---------- 6. 已兑现对照不得重登记为后来批次 ----------
    print(section("6. 已兑现对照不可重登记为后来批次"))
    v1 = lab.relabel_credential("RV-101-nominal", "BL-07")
    v2 = lab.relabel_credential("RV-101-nominal", "BL-08")
    print(f"  按原批次 BL-07 复核：{v1}")
    print(f"  试图改登记为后来批次 BL-08：{v2}")
    out["relabel_guard"] = {"same_lot": v1, "later_lot": v2}

    # ---------- 7. 两席同批双样：旧样保留 + 候领次序 + 实发对账 ----------
    print(section("7. 两席同批双样：甲的旧样、乙的候领次序与最终实发对账"))
    ledger = DoubleSampleLedger()

    print("\n[7a] 两席现场查验：先各办妥一份真实合规的接收")
    for seat in ("SEAT-A", "SEAT-B"):
        verdict = independently_verify(packet_for(world, "T-01"))
        ledger.record_reception(seat, verdict)
        print(f"  {seat} 接收核源：{'合规' if verdict['ok'] else verdict['problems']}")

    print("\n[7b] 两间实验室都说领到同批基液：监督台决定放走哪一批")
    claims = {
        "SEAT-A": [
            ControlCredential("RV-101-nominal", "RV-101", "nominal", "BL-07",
                              {"A": "T-01", "B": "T-02"}, "BL-07"),
            ControlCredential("RV-101-worst-case", "RV-101", "worst-case", "BL-07",
                              {"A": "T-01", "B": "T-02"}, "BL-07"),
        ],
        "SEAT-B": [
            ControlCredential("RV-102-nominal", "RV-102", "nominal", "BL-07",
                              {"A": "T-01", "B": "T-02"}, "BL-07"),
            ControlCredential("RV-102-worst-case", "RV-102", "worst-case", "BL-07",
                              {"A": "T-01", "B": "T-02"}, "BL-07"),
        ],
    }
    # 两方都报 BL-07，但库内只剩够一席的量 -> 同批余量不足，不发样。
    tight = choose_release_lot(claims, {"BL-07": 150.0, "BL-08": 250.0})
    print(f"  余量不足同批两席：放走={tight['lot']}，理由={tight['problems'] or '无'}")
    # 另站调来同批余料后，BL-07 够两席同批双样 -> 选 BL-07。
    after = choose_release_lot(claims, {"BL-07": 250.0, "BL-08": 250.0})
    print(f"  同批余料补足后：放走批次={after['lot']}（需 {after.get('need_ml')}mL，"
          f"有 {after.get('available_ml')}mL）")

    print("\n[7c] 甲的旧样保留、乙的候领次序、最终实发分录")
    # 甲已实领一份旧批 BL-07（名义对照），乙尚未领（在候领队列中）。
    ledger.record_issue("SEAT-A", {
        "sample_id": "BLIND-A-OLD", "order_id": "RV-101", "tag": "nominal",
        "base_lot": "BL-07", "marker": "M-A1"})
    seq_b = ledger.enqueue("SEAT-B", "RV-101")
    print(f"  甲(SEAT-A) 旧样：BLIND-A-OLD 批次 BL-07 名义对照（保留等余料）")
    print(f"  乙(SEAT-B) 候领次序：第 {seq_b} 位，尚未领")
    # 未按同批完成前，证明不能签发。
    early = ledger.certificate(["SEAT-A", "SEAT-B"], "APL-2026-0117")
    print(f"  同批未完成时证明：{'签发' if early['ok'] else '不签发'} "
          f"（{early['problems'][:1] or '无'}）")
    # 另一站调来同批余料，经明确生效的签批补足 BL-07；两席各自两份对照同批办齐。
    ledger.record_issue("SEAT-A", {
        "sample_id": "BLIND-A-WC", "order_id": "RV-101", "tag": "worst-case",
        "base_lot": "BL-07", "marker": "M-A2"})
    ledger.record_issue("SEAT-B", {
        "sample_id": "BLIND-B-N", "order_id": "RV-101", "tag": "nominal",
        "base_lot": "BL-07", "marker": "M-B1"})
    ledger.record_issue("SEAT-B", {
        "sample_id": "BLIND-B-WC", "order_id": "RV-101", "tag": "worst-case",
        "base_lot": "BL-07", "marker": "M-B2"})
    cert = ledger.certificate(["SEAT-A", "SEAT-B"], "APL-2026-0117")
    print(f"  两席同批完成 -> {cert['certificate_id'] or '未签发'}"
          f"（批次 {cert.get('batch')}）")
    if not cert["ok"]:
        print(f"  未按同批完成，证明不签发：{cert['problems']}")
    rec = ledger.reconcile(["SEAT-A", "SEAT-B"])
    print(f"  对账一致：{rec['consistent']}；差异={rec['discrepancies'] or '无'}")
    for seat, inv in rec["inventories"].items():
        print(f"    {seat} 在库="
              f"{[(s['sample_id'], s['tag'], s['base_lot']) for s in inv['specimens']]}"
              f" 双样批次={inv['pair_batch']}")
    out["double_sample"] = {
        "reception": ledger.receptions,
        "lot_choice_tight": tight,
        "lot_choice_after": after,
        "certificate_early": early,
        "certificate": cert,
        "reconcile": rec,
    }

    # ---------- 8. 封存件防拆演示 ----------
    print(section("8. 封存件防拆/误贴核验演示"))
    good = independently_verify(packet_for(build_world(), "T-01"))
    print(f"未改动履历核源：{good}")

    tampered_world = build_world()
    env = tampered_world["probes"].envelopes[10]
    env["body"]["record"]["reading_c"] = 99.9
    bad = independently_verify(packet_for(tampered_world, "T-01"))
    print(f"改写一个已封读数后核源：{bad}")

    mislabeled = independently_verify(packet_for(build_world(), "T-04"))
    print(f"误贴他管真实回单核源：{mislabeled}")
    out["tamper_checks"] = {"clean": good, "altered_reading": bad,
                            "mislabeled_receipt": mislabeled}

    with open("demo_result.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2, default=str)
    print("\n完整结构化结果已写入 demo_result.json")
    return out


if __name__ == "__main__":
    run()
