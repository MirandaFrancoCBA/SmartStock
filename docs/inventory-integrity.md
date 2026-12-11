# Inventory integrity (pre-v2)

## API contract

- Product creation accepts nonnegative initial stock. Initial stock is not yet recorded as a movement.
- Product PUT/PATCH may omit stock. If supplied, stock must equal the current locked value; otherwise the API returns HTTP 400. Use inventory movements for stock changes.
- Product adjust_stock accepts a nonzero signed integer amount; insufficient stock and overflow are rejected. Stock and StockMovement are committed atomically.
- The legacy inventory-movements POST endpoint locks the product and validates the resulting balance before saving. Its existing signal applies the change once.
- Legacy movement API records cannot be edited or deleted. Django admin disallows legacy movement mutations and direct product stock edits.
- Products with either kind of movement and categories containing products cannot be deleted; the API returns HTTP 400 with a detail message.

## Remaining limitations

StockMovement and InventoryMovement remain separate historical models. Direct ORM writes, scripts and bulk operations are not covered by the API guarantees; the legacy signal is not independently transactional. Do not use these paths for commercial stock mutations. Before sales integration, establish a canonical movement service and history policy, including initial balances, and review existing data without deleting historical records.

## Verification

CI checks static asset collection, migration consistency and pytest with PostgreSQL 16. Run frontend build and smoke-test product editing, stock movements and protected deletion before deployment.
