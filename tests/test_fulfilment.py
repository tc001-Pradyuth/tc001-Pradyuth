"""Comprehensive test suite for the order-fulfilment API.

Covers all positive and negative scenarios specified in the problem statement.
"""

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def order_payload(order_id, items=None, email=None):
    return {
        "order_id": order_id,
        "customer_email": email or f"{order_id.lower()}@example.com",
        "items": items or [{"sku": "SKU-MOUSE", "quantity": 1}],
    }


def send_event(client, order_id, event_id, status):
    return client.post(
        f"/api/orders/{order_id}/events",
        json={"event_id": event_id, "status": status},
    )


# ---------------------------------------------------------------------------
# 1. Successful multi-item creation with stock reservation
# ---------------------------------------------------------------------------

def test_successful_multi_item_creation_reserves_stock(client, db_value):
    response = client.post(
        "/api/orders",
        json=order_payload(
            "ORD-MULTI",
            [
                {"sku": "SKU-KEYBOARD", "quantity": 2},
                {"sku": "SKU-MOUSE", "quantity": 3},
            ],
        ),
    )
    assert response.status_code == 201
    data = response.get_json()
    assert data["order"]["status"] == "CREATED"
    assert len(data["order"]["items"]) == 2
    # Verify inventory was deducted
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-KEYBOARD'"
    ) == 3
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-MOUSE'"
    ) == 7


# ---------------------------------------------------------------------------
# 2. Duplicate-order rejection
# ---------------------------------------------------------------------------

def test_duplicate_order_is_conflict_without_second_reservation(client, db_value):
    assert client.post("/api/orders", json=order_payload("ORD-DUP")).status_code == 201
    response = client.post("/api/orders", json=order_payload("ORD-DUP"))
    assert response.status_code == 409
    assert response.is_json
    # Inventory should only have been deducted once
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-MOUSE'"
    ) == 9


# ---------------------------------------------------------------------------
# 3. Exact-stock acceptance
# ---------------------------------------------------------------------------

def test_exact_stock_is_accepted(client, db_value):
    response = client.post(
        "/api/orders",
        json=order_payload("ORD-EXACT", [{"sku": "SKU-HEADSET", "quantity": 3}]),
    )
    assert response.status_code == 201
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-HEADSET'"
    ) == 0


# ---------------------------------------------------------------------------
# 4. Malformed JSON returns 400
# ---------------------------------------------------------------------------

def test_malformed_json_returns_400(client):
    response = client.post(
        "/api/orders", data="{not-valid-json", content_type="application/json"
    )
    assert response.status_code == 400
    assert response.is_json


# ---------------------------------------------------------------------------
# 5. Invalid input — parametrized
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "payload,description",
    [
        (None, "None body"),
        ([], "List body"),
        ({}, "Empty object"),
        (
            {"order_id": "", "customer_email": "x@example.com", "items": [{"sku": "SKU-MOUSE", "quantity": 1}]},
            "Empty order_id",
        ),
        (
            {"order_id": "O", "customer_email": "invalid", "items": [{"sku": "SKU-MOUSE", "quantity": 1}]},
            "Invalid email",
        ),
        (
            {"order_id": "O", "customer_email": "x@example.com", "items": []},
            "Empty items",
        ),
        (
            {"order_id": "O", "customer_email": "x@example.com", "items": [{"sku": "UNKNOWN", "quantity": 1}]},
            "Unknown SKU",
        ),
        (
            {"order_id": "O", "customer_email": "x@example.com", "items": [{"sku": "SKU-MOUSE", "quantity": 0}]},
            "Zero quantity",
        ),
        (
            {"order_id": "O", "customer_email": "x@example.com", "items": [{"sku": "SKU-MOUSE", "quantity": -1}]},
            "Negative quantity",
        ),
        (
            {"order_id": "O", "customer_email": "x@example.com", "items": [{"sku": "SKU-MOUSE", "quantity": True}]},
            "Boolean quantity",
        ),
        (
            {"order_id": "O", "customer_email": "x@example.com", "items": [{"sku": "SKU-MOUSE", "quantity": "1"}]},
            "String quantity",
        ),
        (
            {
                "order_id": "O",
                "customer_email": "x@example.com",
                "items": [
                    {"sku": "SKU-MOUSE", "quantity": 1},
                    {"sku": "SKU-MOUSE", "quantity": 1},
                ],
            },
            "Duplicate SKU in one order",
        ),
    ],
    ids=lambda x: x if isinstance(x, str) else repr(x),
)
def test_invalid_order_input_returns_400(client, payload, description):
    response = client.post("/api/orders", json=payload)
    assert response.status_code == 400, f"Expected 400 for: {description}"
    assert response.is_json
    assert "error" in response.get_json()


# ---------------------------------------------------------------------------
# 6. Insufficient-inventory rollback
# ---------------------------------------------------------------------------

def test_insufficient_inventory_rolls_back_entire_order(client, db_value):
    response = client.post(
        "/api/orders",
        json=order_payload(
            "ORD-ROLLBACK",
            [
                {"sku": "SKU-MOUSE", "quantity": 2},
                {"sku": "SKU-HEADSET", "quantity": 99},  # exceeds stock
            ],
        ),
    )
    assert response.status_code == 409
    # Order must not exist
    assert client.get("/api/orders/ORD-ROLLBACK").status_code == 404
    # No items should have been inserted
    assert db_value("SELECT COUNT(*) FROM order_items") == 0
    # Inventory should be untouched
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-MOUSE'"
    ) == 10


# ---------------------------------------------------------------------------
# 7. Unknown-order retrieval
# ---------------------------------------------------------------------------

def test_unknown_order_get_returns_404(client):
    response = client.get("/api/orders/DOES-NOT-EXIST")
    assert response.status_code == 404
    assert response.is_json


def test_unknown_order_event_returns_404(client):
    response = send_event(client, "DOES-NOT-EXIST", "EVT-X", "ALLOCATED")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# 8. Valid status path reaches DELIVERED
# ---------------------------------------------------------------------------

def test_valid_status_path_reaches_delivered(client):
    client.post("/api/orders", json=order_payload("ORD-FLOW"))
    assert send_event(client, "ORD-FLOW", "FLOW-A", "ALLOCATED").status_code == 200
    assert send_event(client, "ORD-FLOW", "FLOW-S", "SHIPPED").status_code == 200
    response = send_event(client, "ORD-FLOW", "FLOW-D", "DELIVERED")
    assert response.status_code == 200
    assert response.get_json()["order"]["status"] == "DELIVERED"


# ---------------------------------------------------------------------------
# 9. Status skip is invalid
# ---------------------------------------------------------------------------

def test_status_cannot_be_skipped(client):
    client.post("/api/orders", json=order_payload("ORD-NOSKIP"))
    response = send_event(client, "ORD-NOSKIP", "SKIP-S", "SHIPPED")
    assert response.status_code == 409
    # Status must still be CREATED
    assert client.get("/api/orders/ORD-NOSKIP").get_json()["order"]["status"] == "CREATED"


# ---------------------------------------------------------------------------
# 10. Duplicate-event idempotency
# ---------------------------------------------------------------------------

def test_duplicate_event_idempotency(client, db_value):
    client.post(
        "/api/orders",
        json=order_payload("ORD-IDEM", [{"sku": "SKU-KEYBOARD", "quantity": 1}]),
    )
    first = send_event(client, "ORD-IDEM", "IDEM-A", "ALLOCATED")
    assert first.status_code == 200
    assert first.get_json()["duplicate"] is False

    # Same event_id, same order, same status → idempotent
    retry = send_event(client, "ORD-IDEM", "IDEM-A", "ALLOCATED")
    assert retry.status_code == 200
    assert retry.get_json()["duplicate"] is True


# ---------------------------------------------------------------------------
# 11. Event-ID conflict
# ---------------------------------------------------------------------------

def test_event_id_reuse_with_different_event_is_conflict(client):
    client.post("/api/orders", json=order_payload("ORD-E1"))
    client.post("/api/orders", json=order_payload("ORD-E2"))
    assert send_event(client, "ORD-E1", "SHARED-ID", "ALLOCATED").status_code == 200
    # Same event_id but different order → conflict
    assert send_event(client, "ORD-E2", "SHARED-ID", "ALLOCATED").status_code == 409


# ---------------------------------------------------------------------------
# 12. Cancellation restores inventory once
# ---------------------------------------------------------------------------

def test_cancel_restores_inventory_once_and_retry_is_idempotent(client, db_value):
    client.post(
        "/api/orders",
        json=order_payload("ORD-CANCEL", [{"sku": "SKU-KEYBOARD", "quantity": 2}]),
    )
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-KEYBOARD'"
    ) == 3

    first = send_event(client, "ORD-CANCEL", "CANCEL-1", "CANCELLED")
    assert first.status_code == 200
    assert first.get_json()["duplicate"] is False
    # Inventory restored to original
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-KEYBOARD'"
    ) == 5

    # Retry same cancel event — idempotent, no second restore
    retry = send_event(client, "ORD-CANCEL", "CANCEL-1", "CANCELLED")
    assert retry.status_code == 200
    assert retry.get_json()["duplicate"] is True
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-KEYBOARD'"
    ) == 5


# ---------------------------------------------------------------------------
# 13. Cancellation after shipment is rejected
# ---------------------------------------------------------------------------

def test_cancellation_after_shipment_is_rejected(client, db_value):
    client.post(
        "/api/orders",
        json=order_payload("ORD-SHIPPED", [{"sku": "SKU-HEADSET", "quantity": 2}]),
    )
    send_event(client, "ORD-SHIPPED", "SHIP-A", "ALLOCATED")
    send_event(client, "ORD-SHIPPED", "SHIP-S", "SHIPPED")
    response = send_event(client, "ORD-SHIPPED", "SHIP-C", "CANCELLED")
    assert response.status_code == 409
    # Inventory should NOT have been restored
    assert db_value(
        "SELECT available_quantity FROM inventory WHERE sku = 'SKU-HEADSET'"
    ) == 1


# ---------------------------------------------------------------------------
# 14. Report accuracy after mixed statuses
# ---------------------------------------------------------------------------

def test_report_accuracy_after_mixed_statuses(client):
    # Delivered order with 2 items
    client.post(
        "/api/orders",
        json=order_payload(
            "ORD-DELIVERED",
            [
                {"sku": "SKU-KEYBOARD", "quantity": 1},
                {"sku": "SKU-MOUSE", "quantity": 2},
            ],
        ),
    )
    send_event(client, "ORD-DELIVERED", "D-A", "ALLOCATED")
    send_event(client, "ORD-DELIVERED", "D-S", "SHIPPED")
    send_event(client, "ORD-DELIVERED", "D-D", "DELIVERED")

    # Cancelled order
    client.post(
        "/api/orders",
        json=order_payload("ORD-CANCELLED", [{"sku": "SKU-HEADSET", "quantity": 2}]),
    )
    send_event(client, "ORD-CANCELLED", "C-C", "CANCELLED")

    # Pending (ALLOCATED) order
    client.post(
        "/api/orders",
        json=order_payload("ORD-PENDING", [{"sku": "SKU-MOUSE", "quantity": 4}]),
    )
    send_event(client, "ORD-PENDING", "P-A", "ALLOCATED")

    response = client.get("/api/reports/fulfilment")
    assert response.status_code == 200
    assert response.get_json() == {
        "total_orders": 3,
        "delivered_orders": 1,
        "cancelled_orders": 1,
        "pending_orders": 1,
        "total_ordered_quantity": 9,    # 1+2+2+4
        "total_delivered_quantity": 3,  # 1+2 (from delivered order only)
    }


# ---------------------------------------------------------------------------
# 15. Foreign keys are enabled
# ---------------------------------------------------------------------------

def test_foreign_keys_are_enabled(app):
    from fulfilment.db import get_db

    with app.app_context():
        assert get_db().execute("PRAGMA foreign_keys").fetchone()[0] == 1


# ---------------------------------------------------------------------------
# 16. Empty report before any orders
# ---------------------------------------------------------------------------

def test_empty_report(client):
    response = client.get("/api/reports/fulfilment")
    assert response.status_code == 200
    assert response.get_json() == {
        "total_orders": 0,
        "delivered_orders": 0,
        "cancelled_orders": 0,
        "pending_orders": 0,
        "total_ordered_quantity": 0,
        "total_delivered_quantity": 0,
    }


# ---------------------------------------------------------------------------
# 17. No transition from DELIVERED
# ---------------------------------------------------------------------------

def test_no_transition_from_delivered(client):
    client.post("/api/orders", json=order_payload("ORD-DONE"))
    send_event(client, "ORD-DONE", "DONE-A", "ALLOCATED")
    send_event(client, "ORD-DONE", "DONE-S", "SHIPPED")
    send_event(client, "ORD-DONE", "DONE-D", "DELIVERED")
    # No further transitions allowed
    assert send_event(client, "ORD-DONE", "DONE-X", "CANCELLED").status_code == 409
    assert send_event(client, "ORD-DONE", "DONE-Y", "SHIPPED").status_code == 409
