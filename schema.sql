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

CREATE TABLE IF NOT EXISTS openfda_reactions (
    ingredient_name TEXT NOT NULL,
    reaction_term   TEXT NOT NULL,
    report_count    INTEGER NOT NULL CHECK (report_count >= 0),
    fetched_at      TEXT NOT NULL,
    PRIMARY KEY (ingredient_name, reaction_term)
);

CREATE TABLE IF NOT EXISTS comment_analysis (
    comment_id       TEXT PRIMARY KEY REFERENCES comments(comment_id),
    topic            TEXT NOT NULL CHECK (topic IN
                         ('effect','side_effect','price_availability','usage_question','other','spam')),
    sentiment        TEXT NOT NULL CHECK (sentiment IN ('positive','neutral','negative')),
    side_effect_flag INTEGER NOT NULL CHECK (side_effect_flag IN (0, 1)),
    reason           TEXT NOT NULL,
    analysed_text    TEXT,
    decided_by       TEXT NOT NULL CHECK (decided_by IN
                         ('llm','keyword_override','llm_failed','no_text')),
    analysed_hash    TEXT NOT NULL,
    prompt_hash      TEXT,
    model            TEXT,
    raw_response     TEXT,
    analysed_at      TEXT NOT NULL,
    CHECK ((topic = 'side_effect') = (side_effect_flag = 1))
);

CREATE INDEX IF NOT EXISTS idx_comment_analysis_hash
    ON comment_analysis(analysed_hash);

-- Which delivery folders were processed (written by every run, read by watch.py, Bonus B).
CREATE TABLE IF NOT EXISTS deliveries (
    folder       TEXT PRIMARY KEY,
    fingerprint  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('done', 'incomplete', 'failed')),
    processed_at TEXT NOT NULL,
    summary      TEXT
);
