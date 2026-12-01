CREATE TABLE packed_lot_sources(
    lot_id TEXT NOT NULL REFERENCES batches(id),
    source_batch_id TEXT NOT NULL REFERENCES batches(id),
    quantity_mg INTEGER NOT NULL CHECK(quantity_mg>0),
    PRIMARY KEY(lot_id,source_batch_id),
    CHECK(lot_id<>source_batch_id)
);
CREATE INDEX packed_lot_source_batch ON packed_lot_sources(source_batch_id);
