"""离线回归测试（标准库 unittest，无需联网或第三方依赖）。"""
from __future__ import annotations

import unittest

from dye_archive.archive import (BUDGET_EQH, apply_narrow_bath, build_world,
                                 leadability, restore_t04_receipt)
from dye_archive.color import ciede2000, lab_of
from dye_archive.lab import (DELTA_E_LIMIT, BaseApproval, BaseBatchError,
                             ExternalLab, RecheckOrder, independently_verify,
                             packet_for)
from dye_archive.run_demo import SIGNED_DOSES, eqh_map, make_orders, target_cards
from dye_archive.sealing import GENESIS, verify_envelope
from dye_archive.supervision import (ControlCredential, DoubleSampleLedger,
                                     SupervisionDesk, SupervisionError,
                                     choose_release_lot)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.world = build_world()

    def test_baseline_only_two_tubes_leadable(self):
        result = {t: leadability(self.world, t) for t in self.world["tubes"]}
        leadable = {t for t, r in result.items() if r["leadable"]}
        self.assertEqual(leadable, {"T-01", "T-02"})

    def test_narrowing_bath_rescues_t03(self):
        wide = leadability(self.world, "T-03")
        self.assertFalse(wide["leadable"])
        apply_narrow_bath(self.world)
        narrow = leadability(self.world, "T-03")
        self.assertTrue(narrow["leadable"])
        self.assertLess(narrow["eq_hours"], wide["eq_hours"])

    def test_t04_mislabeled_then_restored_still_over_budget(self):
        bad = independently_verify(packet_for(self.world, "T-04"))
        self.assertFalse(bad["ok"])
        apply_narrow_bath(self.world)
        restore_t04_receipt(self.world)
        good = independently_verify(packet_for(self.world, "T-04"))
        self.assertTrue(good["ok"])
        final = leadability(self.world, "T-04")
        self.assertFalse(final["leadable"])
        self.assertGreater(final["eq_hours"], BUDGET_EQH)

    def test_tampered_reading_breaks_chain(self):
        env = self.world["probes"].envelopes[5]
        ok, _ = verify_envelope(env, GENESIS if env is self.world["probes"].envelopes[0]
                                else self.world["probes"].envelopes[4]["hash"])
        self.assertTrue(ok)
        env["body"]["record"]["reading_c"] = 42.0
        tip = self.world["probes"].envelopes[4]["hash"]
        ok2, _ = verify_envelope(env, tip)
        self.assertFalse(ok2)

    def test_envelope_covers_gap_and_oot(self):
        from dye_archive.archive import hourly_envelope
        kinds = {r["kind"] for r in hourly_envelope(self.world, "T-05")}
        self.assertIn("gap-clamp", kinds)
        self.assertIn("oot-clamp", kinds)
        self.assertIn("sealed-raw", kinds)


class ColorTests(unittest.TestCase):
    def test_identity_zero(self):
        lab = lab_of({"A": 0.2, "B": 0.3}, {"A": 1.0, "B": 1.0})
        self.assertLess(ciede2000(lab, lab), 1e-12)

    def test_orders_pass_then_step_change_splits_verdict(self):
        world = build_world()
        leadable = ["T-01", "T-02"]
        lab = ExternalLab("T", {"A": 0.02, "B": 0.02})
        lab.receive({t: packet_for(world, t) for t in leadable},
                    eqh_map(world, leadable), target_cards())
        tubes = {"A": "T-01", "B": "T-02"}
        first = make_orders("BL-07")
        for order in first:
            lab.run_order(order, tubes)
            self.assertTrue(all(s["pass"] for s in order.swatches))
            self.assertLessEqual(max(s["delta_e00"] for s in order.swatches),
                                 DELTA_E_LIMIT)

        lab.dispenser.steps_ml["B"] = 0.14
        lab.set_base_contract("BL-07")
        second = make_orders("BL-07")
        # 余量不足两份对照时，取样入口拒绝默换未准批次。
        with self.assertRaises(BaseBatchError):
            lab.run_order(second[0], tubes)
        # 只有明确生效的补液签批才能补足并续办。
        lab.apply_approval(BaseApproval("APL-T", "BL-07", 150.0, effective=True))
        for order in second:
            lab.run_order(order, tubes)
        verdicts = {(order.order_id, all(s["pass"] for s in order.swatches))
                    for order in second}
        self.assertEqual(dict(verdicts), {"RV-101": True, "RV-102": False})
        # 两张单都按实际混色办结，且共享合同批次被逐笔记录、全程不默换批次。
        self.assertTrue(all(o.status == "closed" for o in second))
        lots = {e["base_lot"] for e in lab.base_ledger}
        self.assertEqual(lots, {"BL-07"})

    def test_lab_rejects_without_verified_tube(self):
        world = build_world()
        lab = ExternalLab("T", {"A": 0.02, "B": 0.02})
        # 未 receive 任何经核源样管
        order = RecheckOrder("X", "f", ["A", "B"], SIGNED_DOSES["RV-101"],
                             target_cards()["CARD-RV-101"], "BL-07")
        lab.run_order(order, {"A": "T-01", "B": "T-02"})
        self.assertEqual(order.status, "rejected")


class SupervisionTests(unittest.TestCase):
    @staticmethod
    def _cred(tag, lot, oid="RV-101", passes=True, signed=True):
        return ControlCredential(f"{oid}-{tag}", oid, tag, lot,
                                 {"A": "T-01", "B": "T-02"}, lot,
                                 signed, passes)

    def test_release_requires_roster_marker_and_matching_batches(self):
        desk = SupervisionDesk()
        desk.authorize_seat("SEAT-A")
        desk.allow_marker("M1")
        desk.allow_marker("M2")
        pair = [self._cred("nominal", "BL-07"), self._cred("worst-case", "BL-07")]
        ok = desk.release_pair(pair, "BL-07", ["M1", "M2"], "SEAT-A", "SEAT-A")
        self.assertTrue(ok["ok"])
        self.assertEqual([s.sample_id for s in ok["released"]], ["BLIND-0001", "BLIND-0002"])
        # 未获准席位不发样
        denied = desk.release_pair(pair, "BL-07", ["M1", "M2"], "SEAT-B", "SEAT-B")
        self.assertFalse(denied["ok"])
        self.assertEqual(desk.slot_contents("SEAT-B"), [])
        # 合同不符拒发
        mismatch = desk.release_pair(pair, "BL-08", ["M1", "M2"], "SEAT-A", "SEAT-A")
        self.assertFalse(mismatch["ok"])
        # 未生效/未通过对照均拒发
        bad = [self._cred("nominal", "BL-07", passes=False),
               self._cred("worst-case", "BL-07")]
        self.assertFalse(desk.release_pair(bad, "BL-07", ["M1", "M2"],
                                           "SEAT-A", "SEAT-A")["ok"])

    def test_return_slip_does_not_leak_tube_identity(self):
        desk = SupervisionDesk()
        desk.authorize_seat("SEAT-A")
        desk.allow_marker("M1")
        desk.allow_marker("M2")
        rel = desk.release_pair([self._cred("nominal", "BL-07"),
                                 self._cred("worst-case", "BL-07")],
                                "BL-07", ["M1", "M2"], "SEAT-A", "SEAT-A")
        slip = desk.return_slip(rel["released"][0], "通过")
        for k in ("source_tubes", "credential_id", "base_lot"):
            self.assertNotIn(k, slip)

    def test_certificate_withheld_until_both_seats_same_batch(self):
        ledger = DoubleSampleLedger()
        ledger.record_reception("A", {"ok": True})
        ledger.record_reception("B", {"ok": True})
        ledger.record_issue("A", {"sample_id": "A1", "tag": "nominal", "base_lot": "BL-07"})
        ledger.enqueue("B", "RV-101")
        early = ledger.certificate(["A", "B"], "APL")
        self.assertFalse(early["ok"])  # 同批未完成前不签发
        ledger.record_issue("A", {"sample_id": "A2", "tag": "worst-case", "base_lot": "BL-07"})
        ledger.record_issue("B", {"sample_id": "B1", "tag": "nominal", "base_lot": "BL-07"})
        ledger.record_issue("B", {"sample_id": "B2", "tag": "worst-case", "base_lot": "BL-07"})
        cert = ledger.certificate(["A", "B"], "APL")
        self.assertTrue(cert["ok"])
        self.assertEqual(cert["batch"], "BL-07")
        self.assertTrue(ledger.reconcile(["A", "B"])["consistent"])

    def test_issue_requires_real_reception(self):
        ledger = DoubleSampleLedger()
        with self.assertRaises(SupervisionError):
            ledger.record_issue("A", {"sample_id": "A1", "tag": "nominal",
                                      "base_lot": "BL-07"})

    def test_choose_release_lot_refuses_when_same_batch_short(self):
        pair = lambda oid: [ControlCredential(f"{oid}-n", oid, "nominal", "BL-07",
                                              {"A": "T-01"}, "BL-07"),
                            ControlCredential(f"{oid}-w", oid, "worst-case", "BL-07",
                                              {"A": "T-01"}, "BL-07")]
        claims = {"A": pair("RV-101"), "B": pair("RV-102")}
        short = choose_release_lot(claims, {"BL-07": 150.0, "BL-08": 300.0})
        self.assertFalse(short["ok"])
        self.assertIsNone(short["lot"])
        enough = choose_release_lot(claims, {"BL-07": 250.0, "BL-08": 300.0})
        self.assertTrue(enough["ok"])
        self.assertEqual(enough["lot"], "BL-07")

    def test_certificate_rejects_cross_batch(self):
        ledger = DoubleSampleLedger()
        ledger.record_reception("A", {"ok": True})
        ledger.record_reception("B", {"ok": True})
        ledger.record_issue("A", {"sample_id": "A1", "tag": "nominal", "base_lot": "BL-07"})
        ledger.record_issue("A", {"sample_id": "A2", "tag": "worst-case", "base_lot": "BL-07"})
        ledger.record_issue("B", {"sample_id": "B1", "tag": "nominal", "base_lot": "BL-08"})
        ledger.record_issue("B", {"sample_id": "B2", "tag": "worst-case", "base_lot": "BL-08"})
        self.assertFalse(ledger.certificate(["A", "B"], "APL")["ok"])


if __name__ == "__main__":
    unittest.main()
