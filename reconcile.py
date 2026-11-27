"""Compare an FBA removal shipment TSV with warehouse receipt evidence."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime
import json
from pathlib import Path
import re
import sys


SHIP = ("order-id", "shipment-date", "fnsku", "disposition",
        "shipped-quantity", "carrier", "tracking-number")
RECEIPT = ("receipt_id", "carrier", "tracking_number", "fnsku",
           "disposition", "quantity")


def records(path, side, delimiter, fields, quantity_field):
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter, strict=True)
        header = [x.strip() for x in next(reader, [])]
        if not set(fields).issubset(header) or len(header) != len(set(header)):
            raise ValueError(f"{side}: expected unique columns including {', '.join(fields)}")
        while True:
            line = reader.line_num + 1
            try:
                row = next(reader)
            except StopIteration:
                break
            if not row or all(not x.strip() for x in row):
                continue
            if len(row) != len(header):
                raise ValueError(f"{side} line {line}: wrong number of fields")
            values = {k: v.strip() for k, v in zip(header, row) if k in fields}
            if not re.fullmatch(r"[0-9]{1,12}", values[quantity_field]) or int(values[quantity_field]) < 1:
                raise ValueError(f"{side} line {line}: quantity must be a positive integer")
            if side == "shipments":
                try:
                    when = values["shipment-date"]
                    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", when):
                        date.fromisoformat(when)
                    elif re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}", when):
                        datetime.fromisoformat(when.removesuffix("Z") + ("+00:00" if when.endswith("Z") else ""))
                    else:
                        raise ValueError
                except ValueError:
                    raise ValueError(f"{side} line {line}: expected ISO shipment date or timestamp") from None
            yield dict(values, line=line, qty=int(values[quantity_field]))


def item(row):
    return row["fnsku"], row["disposition"]


def compare_parcel(key, left, right, repeated_ids, unlinked_tracking):
    defects = set()
    if key[1] in unlinked_tracking:
        defects.add("same_tracking_has_row_without_carrier")
    if any(not all((*item(s), s["order-id"])) for s in left):
        defects.add("missing_shipment_identity")
    if len({(s["order-id"], s["shipment-date"]) for s in left}) > 1:
        defects.add("multiple_order_or_shipment_date")
    if len(left) != len({item(s) for s in left}):
        defects.add("multiple_shipment_rows_for_same_item")
    if any(not r["receipt_id"] or r["receipt_id"] in repeated_ids for r in right):
        defects.add("missing_or_repeated_receipt_id")
    detailed = any(all(item(r)) for r in right)
    totals = [r for r in right if not any(item(r))]
    if any(any(item(r)) and not all(item(r)) for r in right):
        defects.add("incomplete_receipt_item_key")
    if len(totals) > 1 or (totals and detailed):
        defects.add("multiple_or_mixed_parcel_totals")

    result = dict(carrier=key[0], tracking_number=key[1],
                  shipment_rows=[r["line"] for r in left],
                  receipt_rows=[r["line"] for r in right],
                  shipped_total=None, recorded_total=None, items=[], reasons=sorted(defects))
    if defects:
        return dict(result, status="ambiguous")
    result.update(shipped_total=sum(x["qty"] for x in left) if left else None,
                  recorded_total=sum(x["qty"] for x in right) if right else None)
    if not right:
        return dict(result, status="no_receipt_record")
    if not left:
        return dict(result, status="no_shipment_record")
    if not detailed:
        return dict(result, status="parcel_evidence_only")

    shipped = {item(s): s for s in left}
    received = defaultdict(list)
    for r in right:
        received[item(r)].append(r)
    for fnsku, disposition in sorted(shipped.keys() | received.keys()):
        k = (fnsku, disposition)
        s = shipped.get(k)
        rs = received.get(k, [])
        sent = s["qty"] if s else 0
        counted = sum(r["qty"] for r in rs)
        delta = counted - sent
        result["items"].append(dict(fnsku=fnsku, disposition=disposition,
                                     shipped=sent, recorded=counted, difference=delta,
                                     status="over" if delta > 0 else "short" if delta < 0 else "match",
                                     shipment_rows=[s["line"]] if s else [],
                                     receipt_rows=[r["line"] for r in rs]))
    return dict(result, status="item_difference" if any(x["difference"] for x in result["items"])
                else "item_counts_match")


def reconcile(shipment_rows, receipt_rows):
    parcel_rows = defaultdict(lambda: ([], []))
    unlinked_tracking = set()
    unlinked = []
    id_counts = Counter(r["receipt_id"] for r in receipt_rows)
    if not shipment_rows and not receipt_rows:
        raise ValueError("no shipment or receipt records in either file")
    for i, (name, source, tracking_field) in enumerate(
        (("shipments", shipment_rows, "tracking-number"), ("receipts", receipt_rows, "tracking_number"))
    ):
        for r in source:
            carrier, tracking = r["carrier"].casefold(), r[tracking_field]
            if not carrier or not tracking:
                unlinked.append(dict(side=name, row=r["line"], reason="missing_carrier_or_tracking"))
                if tracking:
                    unlinked_tracking.add(tracking)
                continue
            parcel_rows[(carrier, tracking)][i].append(r)
    repeated_ids = {k for k, n in id_counts.items() if n > 1}
    parcels = [compare_parcel(k, *parcel_rows[k], repeated_ids, unlinked_tracking)
               for k in sorted(parcel_rows)]
    summary = dict(sorted(Counter(p["status"] for p in parcels).items()))
    return dict(schema_version=1, summary=summary, parcels=parcels, unlinked_rows=unlinked)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("shipments", type=Path, help="Amazon Removal Shipment Detail TSV")
    p.add_argument("receipts", type=Path, help="warehouse CSV with the documented headers")
    args = p.parse_args()
    try:
        report = reconcile(list(records(args.shipments, "shipments", "\t", SHIP, "shipped-quantity")),
                           list(records(args.receipts, "receipts", ",", RECEIPT, "quantity")))
    except (OSError, UnicodeError, csv.Error, ValueError) as e:
        print(f"Input error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return int(bool(report["unlinked_rows"]) or any(
        p["status"] != "item_counts_match" for p in report["parcels"]))


if __name__ == "__main__":
    sys.exit(main())
