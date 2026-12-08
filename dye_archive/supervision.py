"""盲样监督放行（虚构）。

监督台独立掌三样东西：盲样接收名单（哪些复核席获准收样）、允许输出的匿名
标记、以及各席位彼此独立的交件格。取样端只按实际分液、经独立核源的来源
履历，以及与同批基液合同相符的两份对照凭据签样；监督台核验这两份对照后，
才真正把匿名盲样投进指定复核席的交件格。未获准的席位既拿不到样，也不能
凭返回单反推出原管身份（返回单只带匿名标记与结论）。

同批双样账另按席位登记“名义 + 最坏允许变化”两份对照；只有两席都集齐同
一批次的双样，才签发合格双样证明。
"""
from __future__ import annotations

from dataclasses import dataclass, field


class SupervisionError(Exception):
    """监督台拒绝放行：名单、标记、授权、凭据或同批证明任一不成立。"""


@dataclass
class ControlCredential:
    """取样端为一份对照签发的凭据：实际来源样管 + 同批基液合同。"""

    credential_id: str
    order_id: str
    tag: str                      # nominal / worst-case
    base_lot: str                 # 实际取用的基液批次
    source_tubes: dict[str, str]  # 染料 -> 实际来源样管
    contracted_lot: str           # 取样时合同中指定的同批基液
    signed_by_sampler: bool = True
    control_passes: bool = True   # 该对照是否兑现已签色差限

    def verify(self, contract_lot: str | None = None) -> dict:
        problems: list[str] = []
        if not self.signed_by_sampler:
            problems.append(f"{self.credential_id}：未经取样端签发")
        if not self.source_tubes:
            problems.append(f"{self.credential_id}：无实际来源样管")
        if self.base_lot != self.contracted_lot:
            problems.append(
                f"{self.credential_id}：基液 {self.base_lot} 与取样合同 "
                f"{self.contracted_lot} 不符")
        if contract_lot is not None and self.base_lot != contract_lot:
            problems.append(
                f"{self.credential_id}：基液 {self.base_lot} 与当前合同 "
                f"{contract_lot} 不符")
        if not self.control_passes:
            problems.append(f"{self.credential_id}：对照未通过已签色差限")
        return {"ok": not problems, "problems": problems}


@dataclass
class BlindSample:
    sample_id: str
    order_id: str
    tag: str
    marker: str
    base_lot: str
    source_tubes: dict[str, str]
    credential_id: str
    seat: str | None = None
    sequence: int = 0


class SupervisionDesk:
    """监督台：独立持有接收名单、匿名标记白名单、各席交件格与实发台账。"""

    def __init__(self, name: str = "SUPERVISION-7"):
        self.name = name
        self.recipient_roster: set[str] = set()
        self.allowed_markers: set[str] = set()
        self.delivery_slots: dict[str, list[dict]] = {}
        self.issue_ledger: list[dict] = []
        self._sample_seq = 0

    # ---- 名单 / 标记 / 交件格管理（只有监督台能改） ----

    def authorize_seat(self, seat: str) -> None:
        self.recipient_roster.add(seat)

    def revoke_seat(self, seat: str) -> None:
        self.recipient_roster.discard(seat)

    def allow_marker(self, marker: str) -> None:
        self.allowed_markers.add(marker)

    def disallow_marker(self, marker: str) -> None:
        self.allowed_markers.discard(marker)

    def slot_contents(self, seat: str) -> list[dict]:
        return list(self.delivery_slots.get(seat, []))

    def seed_delivered(self, seat: str, specimen: dict) -> None:
        """登记先前已投递的历史样（用于下次抽查对账），不重复核验。"""
        entry = dict(specimen)
        entry.setdefault("seat", seat)
        self.delivery_slots.setdefault(seat, []).append(entry)
        self.issue_ledger.append(dict(entry))
        try:
            self._sample_seq = max(self._sample_seq, int(entry["sample_id"].split("-")[-1]))
        except (KeyError, ValueError):
            pass

    def _next_id(self) -> str:
        self._sample_seq += 1
        return f"BLIND-{self._sample_seq:04d}"

    # ---- 放行：核验凭据后才真正投样 ----

    def _precheck_pair(self, credentials: list[ControlCredential],
                       contract_lot: str, markers: list[str],
                       seat: str, authorization: str) -> list[str]:
        problems: list[str] = []
        if sorted(c.tag for c in credentials) != ["nominal", "worst-case"]:
            problems.append("两份对照标签不是 nominal+worst-case")
        if len(markers) != len(credentials):
            problems.append("匿名标记数量与对照数量不符")
        if seat not in self.recipient_roster:
            problems.append(f"席位 {seat} 不在盲样接收名单，拒绝发样")
        if authorization != seat:
            problems.append(f"授权对象 {authorization} 与指定复核席 {seat} 不符")
        for marker in markers:
            if marker not in self.allowed_markers:
                problems.append(f"匿名标记 {marker} 未获准输出")
        for cred in credentials:
            problems.extend(cred.verify(contract_lot)["problems"])
        return problems

    def _commit(self, credential: ControlCredential, contract_lot: str,
                marker: str, seat: str) -> BlindSample:
        sid = self._next_id()
        entry = {
            "sample_id": sid, "order_id": credential.order_id,
            "tag": credential.tag, "marker": marker,
            "base_lot": contract_lot, "seat": seat,
            "credential_id": credential.credential_id,
        }
        self.delivery_slots.setdefault(seat, []).append(entry)
        self.issue_ledger.append(entry)
        return BlindSample(sid, credential.order_id, credential.tag, marker,
                           contract_lot, dict(credential.source_tubes),
                           credential.credential_id, seat, len(self.issue_ledger))

    def release_pair(self, credentials: list[ControlCredential], contract_lot: str,
                     markers: list[str], seat: str, authorization: str) -> dict:
        """一次性核验两份对照；全部成立才向指定复核席投两份匿名盲样。"""
        problems = self._precheck_pair(credentials, contract_lot, markers,
                                       seat, authorization)
        if problems:
            return {"ok": False, "released": [], "problems": problems, "seat": seat}
        released = [self._commit(c, contract_lot, m, seat)
                    for c, m in zip(credentials, markers)]
        return {"ok": True, "released": released, "problems": [], "seat": seat}

    def return_slip(self, sample: BlindSample, result: str) -> dict:
        """返回单只带匿名标记与结论，不含来源样管，无法反推原管身份。"""
        return {
            "marker": sample.marker, "order_id": sample.order_id,
            "tag": sample.tag, "result": result,
        }


def choose_release_lot(claims: dict[str, list[ControlCredential]],
                       inventory: dict[str, float],
                       per_seat_ml: float = 100.0) -> dict:
    """两间实验室都说领到同批基液时，监督台决定放走哪一批。

    只能放走两方凭据都指向、且余量够所有席位同批双样的那一批；
    不满足则不选任何批次（宁可不发，也不把一方默换成未准批次）。
    """
    lots = set()
    for creds in claims.values():
        for c in creds:
            lots.add(c.base_lot)
    viable = []
    for lot in sorted(lots):
        need = per_seat_ml * len(claims)
        if inventory.get(lot, 0.0) + 1e-9 < need:
            continue
        if all(all(c.base_lot == lot and c.verify(lot)["ok"] for c in creds)
               for creds in claims.values()):
            viable.append({"lot": lot, "need_ml": need,
                           "available_ml": inventory[lot]})
    if not viable:
        return {"ok": False, "lot": None,
                "problems": ["无任一批次同时满足两方凭据与同批余量，不发样"]}
    chosen = viable[0]
    return {"ok": True, "lot": chosen["lot"], "viable": viable,
            "problems": [], "available_ml": chosen["available_ml"],
            "need_ml": chosen["need_ml"]}


@dataclass
class DoubleSampleLedger:
    """同批双样账：按席位登记双份对照，并在同批集齐后签发证明。"""

    by_seat: dict[str, list[dict]] = field(default_factory=dict)
    issue_ledger: list[dict] = field(default_factory=list)
    returns: list[dict] = field(default_factory=list)
    pending: list[dict] = field(default_factory=list)
    receptions: dict[str, dict] = field(default_factory=dict)

    def record_reception(self, seat: str, verdict: dict) -> None:
        """两席现场查验：先办妥一份真实合规的接收，才允许后续双样登记。"""
        self.receptions[seat] = {
            "ok": bool(verdict.get("ok")),
            "problems": list(verdict.get("problems", [])),
        }

    def enqueue(self, seat: str, order_id: str) -> int:
        seq = len([p for p in self.pending if p["seat"] == seat]) + 1
        self.pending.append({"seat": seat, "order_id": order_id, "seq": seq})
        return seq

    def record_issue(self, seat: str, specimen: dict) -> None:
        if not self.receptions.get(seat, {}).get("ok"):
            raise SupervisionError(
                f"席位 {seat} 尚未办妥真实合规的接收，不能登记双样")
        self.by_seat.setdefault(seat, []).append(dict(specimen))
        self.issue_ledger.append({**specimen, "seat": seat})

    def record_return(self, seat: str, sample_id: str, reason: str) -> None:
        for spec in self.by_seat.get(seat, []):
            if spec["sample_id"] == sample_id:
                spec["returned"] = True
                spec["return_reason"] = reason
        self.returns.append({"seat": seat, "sample_id": sample_id,
                             "reason": reason})

    def active(self, seat: str) -> list[dict]:
        return [s for s in self.by_seat.get(seat, []) if not s.get("returned")]

    def pair_batch(self, seat: str) -> str | None:
        tags = {s["tag"]: s["base_lot"] for s in self.active(seat)}
        if ("nominal" in tags and "worst-case" in tags
                and tags["nominal"] == tags["worst-case"]):
            return tags["nominal"]
        return None

    def certificate(self, seats: list[str], approval_id: str) -> dict:
        """同批完成前不签发合格双样证明。"""
        batches = {seat: self.pair_batch(seat) for seat in seats}
        missing = [s for s, b in batches.items() if b is None]
        if missing:
            return {"ok": False, "certificate_id": None, "batches": batches,
                    "problems": [f"席位 {s} 未集齐同批双样" for s in missing]}
        distinct = set(batches.values())
        if len(distinct) != 1:
            return {"ok": False, "certificate_id": None, "batches": batches,
                    "problems": [f"各席批次不一致：{batches}"]}
        batch = next(iter(distinct))
        return {"ok": True, "certificate_id": f"DBL-{approval_id}-{batch}",
                "batch": batch, "seats": list(seats), "batches": batches,
                "problems": []}

    def reconcile(self, seats: list[str]) -> dict:
        """把各席在库双样与实发分录逐条对齐，供下次抽查复核。"""
        inventories = {}
        for seat in seats:
            act = self.active(seat)
            inventories[seat] = {
                "specimens": [{"sample_id": s["sample_id"], "tag": s["tag"],
                               "base_lot": s["base_lot"]} for s in act],
                "pair_batch": self.pair_batch(seat),
            }
        # 每条实发分录都必须恰好落在对应席位的在库清单里（退回件除外）
        ledger_ids = [e["sample_id"] for e in self.issue_ledger]
        in_stock = {s["sample_id"]: seat for seat in seats
                    for s in self.active(seat)}
        returned_ids = {r["sample_id"] for r in self.returns}
        discrepancies = []
        for entry in self.issue_ledger:
            sid = entry["sample_id"]
            if sid not in in_stock and sid not in returned_ids:
                discrepancies.append(f"实发分录 {sid} 在席位清单中查无对应")
            if sid in in_stock and in_stock[sid] != entry["seat"]:
                discrepancies.append(
                    f"实发分录 {sid} 席位 {entry['seat']} 与实存 {in_stock[sid]} 不符")
        for sid in in_stock:
            if sid not in ledger_ids:
                discrepancies.append(f"在库样 {sid} 无实发分录")
        return {
            "inventories": inventories,
            "issue_ledger": [dict(e) for e in self.issue_ledger],
            "returns": [dict(r) for r in self.returns],
            "pending": [dict(p) for p in self.pending],
            "consistent": not discrepancies,
            "discrepancies": discrepancies,
        }
