PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS products (
    product_id        TEXT PRIMARY KEY,
    product_name      TEXT NOT NULL,
    category          TEXT,
    form              TEXT,
    active_ingredient TEXT,
    ingredient_name   TEXT,
    launch_date       DATE
);

CREATE TABLE IF NOT EXISTS campaigns (
    campaign_id   TEXT PRIMARY KEY,
    product_id    TEXT NOT NULL REFERENCES products(product_id),
    campaign_name TEXT,
    start_date    DATE,
    end_date      DATE,
    budget_eur    INTEGER,
    target_age    TEXT
);

CREATE TABLE IF NOT EXISTS posts (
    post_id      TEXT PRIMARY KEY,
    campaign_id  TEXT NOT NULL REFERENCES campaigns(campaign_id),
    platform     TEXT,
    published_at TIMESTAMP,
    impressions  INTEGER,
    likes        INTEGER
);

CREATE TABLE IF NOT EXISTS comments (
    comment_id    TEXT PRIMARY KEY,
    post_id       TEXT REFERENCES posts(post_id),
    post_id_raw   TEXT,
    author_handle TEXT,
    created_at    TIMESTAMP,
    edited_at     TIMESTAMP,
    comment_text  TEXT,
    likes         INTEGER
);