import re
import sqlite3
from datetime import datetime, timezone

from flask import Blueprint, jsonify, request

from .db import get_db


api = Blueprint("api", __name__)
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VALID_EVENT_STATUSES = {"ALLOCATED", "SHIPPED", "DELIVERED", "CANCELLED"}
ALLOWED_TRANSITIONS = {
    "CREATED": {"ALLOCATED", "CANCELLED"},
    "ALLOCATED": {"SHIPPED", "CANCELLED"},
    "SHIPPED": {"DELIVERED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def error_response(code, message, status, **details):
    """Return a consistent JSON error response."""
    body = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return jsonify(body), status


def serialize_order(db, order_id):
    order = db.execute(
        "SELECT order_id, customer_email, status, created_at FROM orders WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if order is None:
        return None

    items = db.execute(
        "SELECT sku, quantity FROM order_items WHERE order_id = ? ORDER BY id",
        (order_id,),
    ).fetchall()
    return {
        "order_id": order["order_id"],
        "customer_email": order["customer_email"],
        "status": order["status"],
        "created_at": order["created_at"],
        "items": [dict(item) for item in items],
    }


def validate_order_payload(payload):
    """Validate all fields of an order creation request.

    Returns (normalized_data, None) on success or (None, error_response) on failure.
    """
    if not isinstance(payload, dict):
        return None, error_response(
            "VALIDATION_ERROR", "Request body must be a JSON object", 400
        )

    order_id = payload.get("order_id")
    customer_email = payload.get("customer_email")
    items = payload.get("items")

    # order_id: non-empty string
    if not isinstance(order_id, str) or not order_id.strip():
        return None, error_response(
            "VALIDATION_ERROR", "order_id must be a non-empty string", 400
        )

    # customer_email: plausibly valid email
    if (
        not isinstance(customer_email, str)
        or not EMAIL_PATTERN.match(customer_email.strip())
    ):
        return None, error_response(
            "VALIDATION_ERROR", "customer_email must be a valid email address", 400
        )

    # items: non-empty array
    if not isinstance(items, list) or not items:
        return None, error_response(
            "VALIDATION_ERROR", "items must be a non-empty array", 400
        )

    normalized_items = []
    seen_skus = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            return None, error_response(
                "VALIDATION_ERROR", "Each item must be an object", 400, index=index
            )

        sku = item.get("sku")
        quantity = item.get("quantity")

        # sku: non-empty string
        if not isinstance(sku, str) or not sku.strip():
            return None, error_response(
                "VALIDATION_ERROR", "sku must be a non-empty string", 400, index=index
            )
        sku = sku.strip()

        # Duplicate SKU within the same order
        if sku in seen_skus:
            return None, error_response(
                "VALIDATION_ERROR", "A SKU may appear only once", 400, sku=sku
            )

        # quantity: positive integer (bool is a subclass of int, so reject bools first)
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            return None, error_response(
                "VALIDATION_ERROR",
                "quantity must be a positive integer",
                400,
                index=index,
            )

        seen_skus.add(sku)
        normalized_items.append({"sku": sku, "quantity": quantity})

    return (
        {
            "order_id": order_id.strip(),
            "customer_email": customer_email.strip(),
            "items": normalized_items,
        },
        None,
    )


@api.get("/health")
def health():
    return jsonify({"status": "ok"})


@api.post("/api/orders")
def create_order():
    # Validate payload before any database operation
    normalized, validation_error = validate_order_payload(
        request.get_json(silent=True)
    )
    if validation_error is not None:
        return validation_error

    db = get_db()
    try:
        # Single atomic transaction for the entire order
        db.execute("BEGIN IMMEDIATE")

        # Check for duplicate order_id
        duplicate = db.execute(
            "SELECT 1 FROM orders WHERE order_id = ?", (normalized["order_id"],)
        ).fetchone()
        if duplicate is not None:
            db.rollback()
            return error_response(
                "DUPLICATE_ORDER", "The order_id already exists", 409
            )

        # Validate inventory for all items before any writes
        for item in normalized["items"]:
            inventory = db.execute(
                "SELECT available_quantity FROM inventory WHERE sku = ?",
                (item["sku"],),
            ).fetchone()
            if inventory is None:
                db.rollback()
                return error_response(
                    "UNKNOWN_SKU", "The SKU does not exist", 400, sku=item["sku"]
                )
            # Fix: use < instead of <= so exact stock is accepted
            if inventory["available_quantity"] < item["quantity"]:
                db.rollback()
                return error_response(
                    "INSUFFICIENT_INVENTORY",
                    "Insufficient inventory",
                    409,
                    sku=item["sku"],
                    available=inventory["available_quantity"],
                )

        # All validations passed — insert order and items atomically
        db.execute(
            "INSERT INTO orders(order_id, customer_email, status, created_at) VALUES (?, ?, 'CREATED', ?)",
            (normalized["order_id"], normalized["customer_email"], utc_now()),
        )
        for item in normalized["items"]:
            db.execute(
                "INSERT INTO order_items(order_id, sku, quantity) VALUES (?, ?, ?)",
                (normalized["order_id"], item["sku"], item["quantity"]),
            )
            db.execute(
                "UPDATE inventory SET available_quantity = available_quantity - ? WHERE sku = ?",
                (item["quantity"], item["sku"]),
            )

        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return error_response("DATA_INTEGRITY_ERROR", "Order could not be saved", 409)
    except Exception:
        db.rollback()
        raise

    return jsonify({"order": serialize_order(db, normalized["order_id"])}), 201


@api.get("/api/orders/<order_id>")
def get_order(order_id):
    db = get_db()
    order = serialize_order(db, order_id)
    if order is None:
        return error_response("ORDER_NOT_FOUND", "Order not found", 404)
    return jsonify({"order": order}), 200


@api.post("/api/orders/<order_id>/events")
def add_event(order_id):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            "VALIDATION_ERROR", "Request body must be a JSON object", 400
        )

    event_id = payload.get("event_id")
    new_status = payload.get("status")

    # Validate event_id
    if not isinstance(event_id, str) or not event_id.strip():
        return error_response(
            "VALIDATION_ERROR", "event_id must be a non-empty string", 400
        )

    # Validate status
    if not isinstance(new_status, str) or not new_status.strip():
        return error_response(
            "VALIDATION_ERROR", "status must be a non-empty string", 400
        )

    event_id = event_id.strip()
    new_status = new_status.strip().upper()

    # Check for supported status values
    if new_status not in VALID_EVENT_STATUSES:
        return error_response(
            "VALIDATION_ERROR", "Unsupported event status", 400, status=new_status
        )

    db = get_db()
    try:
        # Single atomic transaction for the entire event
        db.execute("BEGIN IMMEDIATE")

        # Idempotency check: look for an existing event with this event_id
        existing_event = db.execute(
            "SELECT event_id, order_id, new_status FROM order_events WHERE event_id = ?",
            (event_id,),
        ).fetchone()
        if existing_event is not None:
            if (
                existing_event["order_id"] == order_id
                and existing_event["new_status"] == new_status
            ):
                # Same event retry — idempotent duplicate
                db.rollback()
                return (
                    jsonify(
                        {
                            "event_id": event_id,
                            "duplicate": True,
                            "order": serialize_order(db, order_id),
                        }
                    ),
                    200,
                )
            # event_id reused for a different event
            db.rollback()
            return error_response(
                "EVENT_ID_CONFLICT",
                "event_id has already been used for a different event",
                409,
            )

        # Verify order exists
        order = db.execute(
            "SELECT order_id, status FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if order is None:
            db.rollback()
            return error_response("ORDER_NOT_FOUND", "Order not found", 404)

        # Validate status transition
        if new_status not in ALLOWED_TRANSITIONS[order["status"]]:
            db.rollback()
            return error_response(
                "INVALID_TRANSITION",
                "Invalid status transition",
                409,
                current_status=order["status"],
                requested_status=new_status,
            )

        # Insert event and update order status
        db.execute(
            "INSERT INTO order_events(event_id, order_id, new_status, created_at) VALUES (?, ?, ?, ?)",
            (event_id, order_id, new_status, utc_now()),
        )
        db.execute("UPDATE orders SET status = ? WHERE order_id = ?", (new_status, order_id))

        # Restore inventory on cancellation (once, within the same transaction)
        if new_status == "CANCELLED":
            items = db.execute(
                "SELECT sku, quantity FROM order_items WHERE order_id = ?", (order_id,)
            ).fetchall()
            for item in items:
                db.execute(
                    "UPDATE inventory SET available_quantity = available_quantity + ? WHERE sku = ?",
                    (item["quantity"], item["sku"]),
                )

        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return error_response(
            "DATA_INTEGRITY_ERROR", "The event could not be processed", 409
        )
    except Exception:
        db.rollback()
        raise

    return (
        jsonify(
            {
                "event_id": event_id,
                "duplicate": False,
                "order": serialize_order(db, order_id),
            }
        ),
        200,
    )


@api.get("/api/reports/fulfilment")
def fulfilment_report():
    db = get_db()
    # Use independent subqueries to avoid row multiplication from JOINs
    report = db.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM orders) AS total_orders,
            (SELECT COUNT(*) FROM orders WHERE status = 'DELIVERED') AS delivered_orders,
            (SELECT COUNT(*) FROM orders WHERE status = 'CANCELLED') AS cancelled_orders,
            (SELECT COUNT(*) FROM orders WHERE status IN ('CREATED', 'ALLOCATED', 'SHIPPED')) AS pending_orders,
            (SELECT COALESCE(SUM(quantity), 0) FROM order_items) AS total_ordered_quantity,
            (
                SELECT COALESCE(SUM(oi.quantity), 0)
                FROM order_items oi
                JOIN orders o ON o.order_id = oi.order_id
                WHERE o.status = 'DELIVERED'
            ) AS total_delivered_quantity
        """
    ).fetchone()
    return jsonify({key: int(report[key]) for key in report.keys()}), 200
