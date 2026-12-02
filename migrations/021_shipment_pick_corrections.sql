-- A correction supersedes individual picks while preserving the original ledger.
CREATE TABLE fulfillment_pick_corrections(
    pick_id INTEGER PRIMARY KEY REFERENCES fulfillment_picks(id),
    movement_id TEXT NOT NULL REFERENCES movements(id)
);

CREATE VIEW current_fulfillment_picks AS
    SELECT p.* FROM fulfillment_picks p
    WHERE NOT EXISTS(SELECT 1 FROM fulfillment_pick_corrections c WHERE c.pick_id=p.id)
    AND NOT EXISTS(SELECT 1 FROM movements m WHERE m.reversal_of=p.movement_id);
