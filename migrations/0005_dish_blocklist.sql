CREATE TABLE dish_blocklist (
    name_key TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 100)
);
