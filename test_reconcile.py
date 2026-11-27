import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).parent


class ReconcileTests(unittest.TestCase):
    def run_tool(self, shipment=None, receipt=None):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for fn, addition in (("shipments.tsv", shipment), ("receipts.csv", receipt)):
                p = Path(d) / fn
                original = (ROOT / "examples" / fn).read_text(encoding="utf-8")
                p.write_text(original if addition is None else addition(original), encoding="utf-8")
                paths.append(p)
            proc = subprocess.run([sys.executable, str(ROOT / "reconcile.py"), *paths],
                                  text=True, capture_output=True, timeout=10)
        if proc.returncode == 2:
            self.assertEqual(proc.stdout, "")
            return 2, proc.stderr
        return proc.returncode, json.loads(proc.stdout)

    def test_equal_parcel_totals_do_not_mask_item_errors(self):
        code, result = self.run_tool()
        self.assertEqual(code, 1)
        by_track = {p["tracking_number"]: p for p in result["parcels"]}
        p = by_track["000001"]
        self.assertEqual((p["shipped_total"], p["recorded_total"]), (10, 10))
        self.assertEqual(p["status"], "item_difference")
        self.assertEqual([(x["fnsku"], x["difference"], x["status"]) for x in p["items"]],
                         [("DEMO-FN-A", -2, "short"), ("DEMO-FN-B", 2, "over")])
        self.assertEqual(by_track["000002"]["status"], "parcel_evidence_only")
        self.assertEqual(by_track["000002"]["items"], [])
        self.assertEqual(by_track["000003"]["status"], "no_receipt_record")
        self.assertEqual(by_track["000004"]["status"], "item_counts_match")

    def test_single_clean_parcel_returns_zero(self):
        status, report = self.run_tool(lambda x: "\n".join([x.splitlines()[0], x.splitlines()[-1]])+"\n",
                                      lambda x: "\n".join([x.splitlines()[0], x.splitlines()[-1]])+"\n")
        self.assertEqual(status, 0)
        self.assertEqual(report["parcels"][0]["status"], "item_counts_match")

    def test_duplicate_receipt_identity_blocks_all_affected_parcels(self):
        _, report = self.run_tool(receipt=lambda x: x+"DEMO-R1,DEMO-CARRIER,000004,DEMO-FN-E,SELLABLE,2\n")
        by_track = {p["tracking_number"]: p for p in report["parcels"]}
        for key in ("000001", "000004"):
            self.assertEqual(by_track[key]["status"], "ambiguous")
            self.assertEqual(by_track[key]["items"], [])
            self.assertIsNone(by_track[key]["recorded_total"])

    def test_duplicate_shipment_item_and_tracking_reuse_are_ambiguous(self):
        _, report = self.run_tool(shipment=lambda x: x+x.splitlines()[1]+"\n"
                                  +"DEMO-OTHER\t2026-11-05\tDEMO-C\tOTHER-FN\tSELLABLE\t1\tDEMO-CARRIER\t000002\n")
        by_track = {p["tracking_number"]: p for p in report["parcels"]}
        self.assertEqual(by_track["000001"]["status"], "ambiguous")
        self.assertEqual(by_track["000002"]["status"], "ambiguous")

    def test_missing_identity_and_receipt_only_cannot_create_match(self):
        _, report = self.run_tool(shipment=lambda x: x+"DEMO-O\t2026-11-05\tSKU\t\tSELLABLE\t1\tDEMO-CARRIER\t000004\n",
                                  receipt=lambda x: x+"DEMO-R5,DEMO-CARRIER,000077,DEMO-FN-X,SELLABLE,1\n"
                                  +"DEMO-R6,,000004,DEMO-FN-E,SELLABLE,2\n")
        by_track = {p["tracking_number"]: p for p in report["parcels"]}
        self.assertEqual(by_track["000004"]["status"], "ambiguous")
        self.assertEqual(by_track["000077"]["status"], "no_shipment_record")
        self.assertEqual(report["unlinked_rows"][0]["side"], "receipts")

    def test_item_plus_parcel_total_is_never_summed_together(self):
        _, report = self.run_tool(receipt=lambda x: x+"DEMO-R7,DEMO-CARRIER,000001,,,10\n")
        parcel = report["parcels"][0]
        self.assertEqual(parcel["status"], "ambiguous")
        self.assertIsNone(parcel["recorded_total"])

    def test_iso_timestamp_shipment_date_is_allowed(self):
        _, report = self.run_tool(shipment=lambda x: x.replace("2026-11-02", "2026-11-02T15:20:40+00:00"))
        self.assertEqual(report["parcels"][0]["status"], "item_difference")

    def test_bad_quantity_or_order_detail_format_rejected(self):
        for shipment, receipt in (
            (lambda x: x.replace("shipped-quantity", "requested-quantity"), None),
            (None, lambda x: x.replace("SELLABLE,4", "SELLABLE,-4")),
        ):
            with self.subTest():
                code, _ = self.run_tool(shipment, receipt)
                self.assertEqual(code, 2)

    def test_distinct_receipt_events_for_same_item_sum_and_keep_lines(self):
        _, report = self.run_tool(receipt=lambda x: x.replace("DEMO-FN-E,SELLABLE,2", "DEMO-FN-E,SELLABLE,1")
                                  +"DEMO-R8,DEMO-CARRIER,000004,DEMO-FN-E,SELLABLE,1\n")
        self.assertEqual(report["parcels"][-1]["status"], "item_counts_match")
        self.assertEqual(report["parcels"][-1]["items"][0]["receipt_rows"], [5, 6])


if __name__ == "__main__":
    unittest.main()
