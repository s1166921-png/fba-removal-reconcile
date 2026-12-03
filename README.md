# FBA Removal Reconcile · FBA 移除件到仓核对

**箱子总数对上了，里头的货也对吗？** 离线对照亚马逊 FBA 移除发货明细和海外仓收货明细，按运输单号、FNSKU 和商品状态核对数量。只读文件、输出 JSON，不接 Amazon API、仓储系统或账套。

| 虚构包裹 | 亚马逊发货 | 仓库记录 | 核对结果 |
| --- | --- | --- | --- |
| 000001 | 商品 A 6 件、B 4 件 | A 4 件、B 6 件 | 总数都是 10，但 A 少 2、B 多 2 |
| 000002 | 商品 C 3 件 | 只记录包裹共 3 件 | 只有包裹总数，不能确认商品明细 |
| 000003 | 商品 D 5 件 | 没有记录 | 在本次输入中未见收货记录，不等于丢失 |
| 000004 | 商品 E 2 件 | E 2 件 | 两份文件的商品数量一致 |

## 试用 / Quick start

Python 3.10+，无需第三方依赖。Windows 可将 `python` 换成 `py -3`。

```sh
git clone https://github.com/s1166921-png/fba-removal-reconcile.git
cd fba-removal-reconcile
python reconcile.py examples/shipments.tsv examples/receipts.csv
python -m unittest -v
```

样例故意包含异常：第一条命令退出码 `1` 但正常输出 JSON；`0` 是本批次未标记异常，`2` 是输入错误（无报告）。JSON 带原始文件行号与差异（仓库记录数量减发货数量）。

### 同一移除单分两天到仓 / One removal order, two receiving days

[Amazon 说明](https://sellercentral.amazon.com/help/hub/reference/external/G201436560?+language=en_US)：同一移除单可能分多批到货，各有运单号。每批实收后都可以核对：固定同一份发货 TSV，用包含截至当日全部实收行的 CSV 重跑。不要把单日增量 CSV 当成累计收货，也不要把还没出现在收货文件里的包裹判为丢件。

同一个虚构订单分成两个包裹。保存为 `split-shipments.tsv`（保留制表符）：

```text
order-id	shipment-date	fnsku	disposition	shipped-quantity	carrier	tracking-number
DEMO-SPLIT	2026-12-01	DEMO-FN-A	SELLABLE	2	DEMO-CARRIER	000101
DEMO-SPLIT	2026-12-01	DEMO-FN-B	SELLABLE	3	DEMO-CARRIER	000102
```

第一天只收到第一箱。保存为 `split-day1.csv`：

```csv
receipt_id,carrier,tracking_number,fnsku,disposition,quantity
DEMO-GRN-A/10,DEMO-CARRIER,000101,DEMO-FN-A,SELLABLE,2
```

第二天收到第二箱。另存 `split-day2.csv`，保留前一天的记录并新增实际收货行：

```csv
receipt_id,carrier,tracking_number,fnsku,disposition,quantity
DEMO-GRN-A/10,DEMO-CARRIER,000101,DEMO-FN-A,SELLABLE,2
DEMO-GRN-B/10,DEMO-CARRIER,000102,DEMO-FN-B,SELLABLE,3
```

```sh
python reconcile.py split-shipments.tsv split-day1.csv
python reconcile.py split-shipments.tsv split-day2.csv
```

| 截至 / As of | 000101 | 000102 | 退出码 / Exit |
| --- | --- | --- | --- |
| 第一天 / Day 1 | `item_counts_match` | `no_receipt_record` | `1` |
| 第二天 / Day 2 | `item_counts_match` | `item_counts_match` | `0` |

Keep the shipment file fixed and compare it with **cumulative actual item receipts** after each delivery. Day 1 means the second package has no receipt row in that snapshot. It does not establish carrier status, loss, or reimbursement. Day 2 means the supplied item counts agree.

## 输入与匹配 / Inputs and matching

- Amazon 端使用 [FBA Removal Shipment Detail Report](https://developer-docs.amazon/sp-api/docs/report-type-values-fba#fba-removals-reports) TSV，而不是 Removal Order Detail 的申请数量。必需列：`order-id, shipment-date, fnsku, disposition, shipped-quantity, carrier, tracking-number`。发货日期用 YYYY-MM-DD 或 ISO 时间戳；当前不按日期猜匹配。
- 仓库端使用通用 CSV：`receipt_id, carrier, tracking_number, fnsku, disposition, quantity`。`receipt_id` 是可信、唯一的收货行编号，不是包裹号；同一商品多个独立收货事件可汇总。纯包裹级行把 `fnsku` 和 `disposition` 都留空，数量须为实收件数而非箱数；同包裹不要混用总数和商品明细。
- 两份文件均为 UTF-8，可带 BOM。每次只核对同一卖家、站点、目的仓和相关时间范围内的一批记录；仓库可在导出时筛好。编号按文本处理，保留前导零；承运商名称忽略大小写，但不猜别名。追踪号、FNSKU、商品状态按原值精确匹配（去首尾空白）。
- 追踪号重复不一定有问题。同包裹不同商品可以分别匹配；同一包裹商品重复发货行、同一运输单号在同一承运商下指向不同订单或发货时间、重复收货行编号等情况保留为待复核，不强行累加。
- 未看到记录不意味着没有收货、没有发货或货物丢失。即使逐商品数量一致，也仅表示提供的两个文件一致，不验证真实库存、货物状况、服务费或赔付资格。

### 仓库导出怎么填 `receipt_id`？ / Warehouse receipt IDs

一张收货单可以有多行。比如虚构收货单 `GRN-42` 的第 10 行记录 A 实收 6 件，第 20 行记录 B 实收 4 件。若两行都填 `GRN-42`，工具会报 `missing_or_repeated_receipt_id`。如果仓库系统确认「单号 + 行号」在本次数据范围内唯一且稳定，可分别填 `GRN-42/10` 和 `GRN-42/20`。数量填已确认的实收件数，不填预期件数；不要用 CSV 行号临时造 ID，否则重复导出可能被当成新收货。

Use a stable receipt-line key, not the document number alone. For example, use `GRN-42/10` and `GRN-42/20` only if the source system guarantees those keys are stable and unique for the batch. Use actual received units, not expected units, and never substitute CSV row positions for source IDs.

## English

Compare Amazon's FBA Removal Shipment Detail TSV with a local warehouse CSV. Match carrier and tracking first, then exact FNSKU and disposition. A matching parcel total can still hide item differences; a parcel-only receipt cannot verify its contents. Preserve source line references and send ambiguous keys to review. Use only a single seller, marketplace, destination warehouse and relevant time window in each run. Do not publish real shipment or customer records in Issues.

[MIT](LICENSE)
