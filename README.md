# TC Fulfilment API

An order-fulfilment REST API built with Python, Flask, and SQLite. Accepts customer orders, reserves inventory, processes fulfilment events, and produces a summary report.

## Local Setup

```bash
python -m venv .venv
source .venv/bin/activate        # macOS/Linux
# .venv\Scripts\Activate.ps1     # Windows PowerShell
pip install -r requirements.txt
python app.py
```

The service starts on `http://localhost:5000` and automatically creates and seeds its SQLite database.

### Seeded Inventory

| SKU | Initial Quantity |
|---|---:|
| `SKU-KEYBOARD` | 5 |
| `SKU-MOUSE` | 10 |
| `SKU-HEADSET` | 3 |

## Running Tests

```bash
pytest -v
```

The test suite includes 3 smoke tests and 17+ comprehensive tests (29+ including parametrized variants) covering:
- Order creation, validation, and atomicity
- Duplicate order rejection
- Exact stock acceptance
- Malformed/invalid input handling
- Inventory rollback on failure
- Status transitions and restrictions
- Event idempotency and conflict detection
- Cancellation with inventory restoration
- Report accuracy
- Database integrity (foreign keys)

## API Endpoints

### Health Check
```
GET /health
```
Returns `{"status": "ok"}` with HTTP 200.

### Create an Order
```
POST /api/orders
Content-Type: application/json

{
  "order_id": "ORD-1001",
  "customer_email": "customer@example.com",
  "items": [
    {"sku": "SKU-KEYBOARD", "quantity": 2},
    {"sku": "SKU-MOUSE", "quantity": 1}
  ]
}
```
- **201**: Order created successfully.
- **400**: Invalid input (missing fields, bad email, invalid quantities, unknown SKU, duplicate SKU).
- **409**: Duplicate order ID or insufficient inventory.

### Retrieve an Order
```
GET /api/orders/{order_id}
```
- **200**: Order found.
- **404**: Order not found.

### Process an Order Event
```
POST /api/orders/{order_id}/events
Content-Type: application/json

{
  "event_id": "EVT-1001-A",
  "status": "ALLOCATED"
}
```

Status flow: `CREATED → ALLOCATED → SHIPPED → DELIVERED`

Cancellation: Allowed from `CREATED` or `ALLOCATED` only. Restores inventory.

- **200**: Event processed (or idempotent duplicate with `"duplicate": true`).
- **400**: Invalid event_id/status.
- **404**: Order not found.
- **409**: Invalid transition or event ID conflict.

### Fulfilment Report
```
GET /api/reports/fulfilment
```
Returns order counts and quantities without double-counting.

## Deployment (Render)

The application is configured for deployment on Render Free tier via `render.yaml`:

```yaml
services:
  - type: web
    name: tc-fulfilment-assessment
    runtime: python
    plan: free
    buildCommand: pip install -r requirements.txt
    startCommand: gunicorn app:app
    healthCheckPath: /health
```

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_PATH` | `fulfilment.db` | Path to the SQLite database file |
| `PORT` | `5000` | Server port (used by `app.py` directly) |

## Documentation

- [`PROBLEM_STATEMENT.md`](PROBLEM_STATEMENT.md) — Original assessment requirements
- [`DEFECT_REPORT.md`](DEFECT_REPORT.md) — All 14 defects found, root causes, fixes, and proving tests
- [`AI_USAGE.md`](AI_USAGE.md) — AI tool usage disclosure
