CREATE TABLE fulfillment_replacements(
    fulfillment_id TEXT PRIMARY KEY REFERENCES fulfillment_events(id),
    kept_id TEXT NOT NULL REFERENCES fulfillment_events(id),
    request_id TEXT NOT NULL UNIQUE,
    CHECK(fulfillment_id<>kept_id)
);
CREATE INDEX fulfillment_replacements_kept ON fulfillment_replacements(kept_id);
CREATE INDEX fulfillment_events_order ON fulfillment_events(order_id);

-- A posted physical pick still counts until it is reversed, even if Shopify
-- later cancels the paperwork. Keep its audit and inventory entries intact.
CREATE VIEW active_fulfillment_events AS
    SELECT f.* FROM fulfillment_events f
    WHERE NOT EXISTS(SELECT 1 FROM fulfillment_replacements r WHERE r.fulfillment_id=f.id)
    AND (
        UPPER(COALESCE(json_extract(f.payload,'$.status'),'SUCCESS'))='SUCCESS'
        OR EXISTS(
            SELECT 1 FROM fulfillment_picks p WHERE p.fulfillment_id=f.id
            AND NOT EXISTS(SELECT 1 FROM movements m WHERE m.reversal_of=p.movement_id)
        )
    );
