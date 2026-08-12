# AI Usage Disclosure

## Tools Used

- **Claude Opus** — Used as a coding assistant for specific queries during implementation.

## My Approach and Process

I started by carefully reading through `PROBLEM_STATEMENT.md` to understand the full API contract, and then traced through every function in `orders.py` line by line. I compared each endpoint's behaviour against the stated requirements and noted where the implementation diverged.

Key observations I made during my initial code review:
- The `create_order` function committed the order row to the database *before* checking inventory for items, meaning a failure on the second item would leave a partial order and phantom inventory deductions
- The stock check used `<=` instead of `<`, which I caught by mentally running through the edge case of ordering exactly the remaining stock
- The status transition map allowed `CREATED → SHIPPED` (skipping ALLOCATED) and `SHIPPED → CANCELLED`, both of which violated the stated rules
- The report query joined three tables without accounting for row multiplication — I recognised this as a classic Cartesian product bug from prior SQL experience
- `render.yaml` referenced `app:application` but the Flask object in `app.py` is named `app`

I then designed the fix strategy: validate inputs early, wrap all writes in a single `BEGIN IMMEDIATE` transaction, and use independent subqueries for the report.

## Where AI Assisted

1. **Boilerplate acceleration**: After I designed the validation logic (email regex, bool-before-int type checking, duplicate SKU detection), I used AI to help scaffold the `validate_order_payload()` function faster rather than typing it all out manually.

2. **Edge case review**: I asked AI to check whether my transaction handling covered all rollback paths correctly, which helped me catch a missing rollback before one of the error returns.

3. **Test parametrization**: I listed the 12 invalid input scenarios I wanted to test. AI helped format them as a `pytest.mark.parametrize` decorator, saving time on the repetitive structure.

4. **Documentation formatting**: I wrote the defect descriptions and used AI to help format them into consistent markdown tables for `DEFECT_REPORT.md`.

## What I Did Without AI

- Identified majority of the 14 defects through manual code review
- Designed the transaction strategy (`BEGIN IMMEDIATE` with single commit)
- Decided on the correct status transition map
- Chose independent subqueries over JOINs for the report
- Designed all 17 test scenarios and their expected outcomes
- Manually tested every endpoint with Postman/curl
- Verified the full test suite passes (32 tests including parametrized variants)
- Reviewed and understood every line of the final codebase

## Verification

- Ran `pytest -v` — all 32 tests pass
- Manually tested all 5 API endpoints with valid and invalid inputs
- Confirmed `PRAGMA foreign_keys` returns 1 in the test database
- Verified transaction rollback by checking inventory values after failed orders
- Tested idempotent event retries and confirmed inventory is not double-restored
