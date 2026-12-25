# Why this project

All links were opened on 2026-12-24 unless noted. Listings disappear, so treat them as evidence of that day.

## Three candidate problems

| | Supplier claim recovery | Lot recall control | Sales credit-hold release |
| --- | --- | --- | --- |
| **User** | Dock clerk, buyer, accountant | Quality manager | Credit controller |
| **Costly failure** | The bill is paid in full although goods were missing or damaged, and nobody asks for the money back | A recalled lot is shipped again | An order ships to a customer who does not pay |
| **Existing Odoo workflow** | Receipt, return and vendor credit note exist as separate documents | Lots are traceable, and stock can be moved or scrapped | Partner credit limit shows a warning |
| **Missing behavior** | Nothing ties the shortage to the billed units, the return and the credit note, or stops the payment | No coordinated hold and release with an audit trail | No approval that expires when the order changes |
| **Live demo** | 100 billed, 90 arrived, 5 broken. One approval creates the return and the credit note, and the payment of the disputed part is refused | Scan a lot, watch every transfer stop | Raise an order above the limit, release it once |
| Business usefulness (25) | 22 | 21 | 18 |
| Odoo integration (25) | 24 | 19 | 16 |
| Engineering depth (20) | 18 | 16 | 13 |
| Demo clarity (15) | 14 | 13 | 12 |
| Feasibility (15) | 13 | 12 | 13 |
| **Total (100)** | **91** | **81** | **72** |

The scores are my own judgement. The reasons behind the differences:

- **Claim recovery** crosses Purchase, Inventory and Accounting with native documents on every side, and the damage is a
  number everyone understands.
- **Lot recall** is just as useful, but its core is one hold flag that has to be respected everywhere. The OCA has
  `stock_lock_lot` for 18.0, so part of it is already solved.
- **Credit hold** is well covered: `account_financial_risk` and `sale_financial_risk` are available for 19.0.

## What already exists

| Option | What it does | What is left open |
| --- | --- | --- |
| Odoo 19 Community | Receipt, return, vendor credit note, billed and received quantity per order line | A person has to notice the difference, create each document and remember to chase it |
| [Bill control and 3-way matching](https://www.odoo.com/documentation/19.0/applications/inventory_and_mrp/purchase/manage_deals/control_bills.html) | Marks whether a bill should be paid. It is an Enterprise feature | It flags the bill. It does not recover the money or return the goods |
| [OCA rma](https://github.com/OCA/rma) (19.0) | Returns by customers | The supplier side |
| [OCA purchase-workflow](https://github.com/OCA/purchase-workflow) (19.0) | `purchase_exception` and others | No supplier claim. `purchase_order_supplier_return` exists for 18.0 |
| App store: [sh_supplier_dispute](https://apps.odoo.com/apps/modules/19.0/sh_supplier_dispute), [eg_supplier_dispute](https://apps.odoo.com/apps/modules/19.0/eg_supplier_dispute), [bi_supplier_dispute_management](https://apps.odoo.com/apps/modules/19.0/bi_supplier_dispute_management) | According to their descriptions: mark a bill as disputed and block its payment | I found no description that links the dispute to received quantities or creates the return and credit note |

I judged the app store modules by their public descriptions and did not install them.

## Why the winner is more than configuration

No setting in Odoo Community answers "how many units of this order line can still be claimed?". The answer depends on
posted bills, existing credit notes, receipts, open backorders, returns under way and other claims. DockClaim adds that
one definition, enforces it in the database transaction that creates the documents, and derives the outcome from what
really happened to those documents.

## Version

Odoo 19.0 was chosen over the newer 20.0. It is
[supported until September 2028](https://www.odoo.com/documentation/20.0/administration/standard_extended_support.html),
and the OCA repositories I compared already have 19.0 branches. The exact build is pinned in
[docker/Dockerfile](../docker/Dockerfile).
