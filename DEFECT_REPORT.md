# Defect Report

Each defect found in the starter application, its root cause, the fix applied, and the test that proves the fix.

## Defect 1 — Missing/Malformed JSON Handling

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py` |
| **Root Cause** | `request.get_json(silent=True) or {}` silently accepts `None` (malformed JSON) and empty payloads, letting them reach database operations and producing HTTP 500 errors. |
| **Fix** | Added `validate_order_payload()` that checks `isinstance(payload, dict)` and returns HTTP 400 with a JSON error before any DB operation. Same check added for event processing. |
| **Proving Test** | `test_malformed_json_returns_400`, `test_invalid_order_input_returns_400` (None/list/empty cases) |

## Defect 2 — Missing Input Validation

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py` |
| **Root Cause** | Empty order IDs, invalid emails, unknown SKUs, zero/negative/boolean/string quantities, and duplicate SKUs within an order were not validated. |
| **Fix** | `validate_order_payload()` validates: order_id is non-empty string; email matches regex `^[^@\s]+@[^@\s]+\.[^@\s]+$`; items is non-empty list; each item has valid string SKU (no duplicates); quantity is `int`, not `bool`, and > 0. Unknown SKUs are checked during the transaction. |
| **Proving Test** | `test_invalid_order_input_returns_400` (12 parametrized variants) |

## Defect 3 — Duplicate Order Unhandled

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py` |
| **Root Cause** | A duplicate `order_id` primary key raised an unhandled `sqlite3.IntegrityError` → HTTP 500. |
| **Fix** | Within the transaction, check if order_id already exists before inserting. Return HTTP 409 with `DUPLICATE_ORDER` error. Also catch `IntegrityError` as safety net. |
| **Proving Test** | `test_duplicate_order_is_conflict_without_second_reservation` |

## Defect 4 — Exact Stock Rejected

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py`, line 62 |
| **Root Cause** | Comparison `available_quantity <= quantity` rejects orders that request exactly the available stock. |
| **Fix** | Changed to `available_quantity < quantity` so exact stock is accepted. |
| **Proving Test** | `test_exact_stock_is_accepted` |

## Defect 5 — Non-Atomic Order Creation

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py` |
| **Root Cause** | The order row was committed (`db.commit()`) before item validation/insertion, and each item was committed separately. A failure after the first item left a partial order and reduced inventory. |
| **Fix** | Use `BEGIN IMMEDIATE` to start a single transaction. Validate all inventory first, then insert order + all items + deduct inventory. Only commit once at the end. Roll back on any failure. |
| **Proving Test** | `test_insufficient_inventory_rolls_back_entire_order` |

## Defect 6 — Foreign Keys Disabled and Missing Constraints

| Field | Detail |
|---|---|
| **Files** | `fulfilment/db.py`, `schema.sql` |
| **Root Cause** | SQLite foreign-key enforcement is off by default. Schema lacked CHECK and UNIQUE constraints. |
| **Fix** | `PRAGMA foreign_keys = ON` executed per connection. `isolation_level=None` for manual transaction control. Schema adds: `CHECK` on `orders.status`, `inventory.available_quantity >= 0`, `order_items.quantity > 0`, `order_events.new_status`; `UNIQUE(order_id, sku)` on `order_items`; `UNIQUE` on `event_id` in `order_events`. |
| **Proving Test** | `test_foreign_keys_are_enabled` |

## Defect 7 — Missing Order Returns 200

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py` |
| **Root Cause** | `GET /api/orders/{id}` returned HTTP 200 with `{"order": null}` when the order didn't exist. |
| **Fix** | Check if `serialize_order()` returns `None` and return HTTP 404 with a JSON error body. |
| **Proving Test** | `test_unknown_order_get_returns_404` |

## Defect 8 — Incorrect Status Transition Rules

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py`, lines 100–106 |
| **Root Cause** | `CREATED` allowed `SHIPPED` (skip), and `SHIPPED` allowed `CANCELLED` (post-shipment cancel). |
| **Fix** | Corrected transition map: `CREATED → {ALLOCATED, CANCELLED}`, `ALLOCATED → {SHIPPED, CANCELLED}`, `SHIPPED → {DELIVERED}`, `DELIVERED → {}`, `CANCELLED → {}`. |
| **Proving Test** | `test_status_cannot_be_skipped`, `test_cancellation_after_shipment_is_rejected`, `test_no_transition_from_delivered` |

## Defect 9 — Event Validation Missing

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py` |
| **Root Cause** | Missing/invalid `event_id` and `status` fields were not validated before transaction. |
| **Fix** | Validate that `event_id` and `status` are non-empty strings, and that `status` is one of the valid event statuses (`ALLOCATED`, `SHIPPED`, `DELIVERED`, `CANCELLED`). Return HTTP 400 for unsupported values. |
| **Proving Test** | `test_invalid_order_input_returns_400` (general validation), event tests |

## Defect 10 — Event Idempotency Missing

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py`, `schema.sql` |
| **Root Cause** | `event_id` had no uniqueness constraint and duplicate events were not detected. |
| **Fix** | Added `UNIQUE` constraint on `event_id` in schema. In code, check for existing event with same `event_id`: if same order + status → return HTTP 200 with `duplicate: true`; if different → return HTTP 409. |
| **Proving Test** | `test_duplicate_event_idempotency`, `test_event_id_reuse_with_different_event_is_conflict` |

## Defect 11 — Event Processing Not Atomic

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py` |
| **Root Cause** | Event insert, status update, and inventory restoration were each committed independently (`db.commit()` called 3+ times). |
| **Fix** | Wrap the entire event processing (insert event, update status, restore inventory on cancel) in a single `BEGIN IMMEDIATE` transaction with one `db.commit()` at the end. |
| **Proving Test** | `test_cancel_restores_inventory_once_and_retry_is_idempotent` |

## Defect 12 — Cancellation Can Restore Inventory Multiple Times

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py` |
| **Root Cause** | Nothing prevented cancellation after shipment, and inventory could be restored more than once since there was no idempotency guard. |
| **Fix** | Cancellation is only allowed from `CREATED` or `ALLOCATED` (transition map). Idempotent event retry returns `duplicate: true` without re-executing side effects. Inventory restore happens exactly once within the atomic transaction. |
| **Proving Test** | `test_cancel_restores_inventory_once_and_retry_is_idempotent`, `test_cancellation_after_shipment_is_rejected` |

## Defect 13 — Report Inflated by JOIN

| Field | Detail |
|---|---|
| **File** | `fulfilment/orders.py`, lines 155–168 |
| **Root Cause** | The report query joined `orders`, `order_items`, and `order_events`, producing a Cartesian product that multiplied counts and quantities. |
| **Fix** | Replaced with independent scalar subqueries: `(SELECT COUNT(*) FROM orders)`, etc. `total_delivered_quantity` uses a targeted JOIN of `order_items` with `orders` filtered to `DELIVERED` status only. |
| **Proving Test** | `test_report_accuracy_after_mixed_statuses`, `test_empty_report` |

## Defect 14 — Render Deployment Configuration

| Field | Detail |
|---|---|
| **File** | `render.yaml` |
| **Root Cause** | `startCommand: gunicorn app:application` references `application`, but the WSGI object in `app.py` is named `app`. Gunicorn fails to start. |
| **Fix** | Changed to `gunicorn app:app`. |
| **Proving Test** | Manual: `/health` returns 200 on deployed service. |
