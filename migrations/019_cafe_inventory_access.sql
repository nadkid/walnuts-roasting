CREATE TABLE cafe_inventory_access(
    id INTEGER PRIMARY KEY CHECK(id=1),
    key_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
