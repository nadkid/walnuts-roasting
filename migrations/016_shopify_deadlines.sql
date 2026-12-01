-- Match the Shopify import schedule in imports.py. created_at is normalized to UTC.
WITH placed AS (
    SELECT id, date(created_at, '+9 hours') AS local_date,
        CAST(strftime('%w', created_at, '+9 hours') AS INTEGER) AS weekday
    FROM orders
    WHERE source='shopify' AND due_at IS NULL AND created_at IS NOT NULL
        AND cancelled=0 AND closed_at IS NULL
        AND EXISTS (SELECT 1 FROM lines WHERE order_id=orders.id AND unfulfilled>0)
)
UPDATE orders
SET due_at=(
    SELECT strftime('%Y-%m-%dT14:59:00+00:00', local_date,
        printf('+%d days', CASE WHEN weekday BETWEEN 1 AND 3 THEN 4-weekday
            WHEN weekday=0 THEN 1 ELSE 8-weekday END))
    FROM placed WHERE placed.id=orders.id
)
WHERE id IN (SELECT id FROM placed);
