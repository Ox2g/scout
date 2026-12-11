PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS articles (
    id TEXT PRIMARY KEY,
    source_url TEXT,
    normalized_url TEXT UNIQUE,
    relative_path TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    authors_json TEXT NOT NULL DEFAULT '[]',
    published_date TEXT,
    created_date TEXT,
    description TEXT,
    summary TEXT,
    summary_version INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'indexed',
    source_type TEXT NOT NULL DEFAULT 'unknown',
    missing_images_json TEXT NOT NULL DEFAULT '[]',
    frontmatter_snapshot_json TEXT NOT NULL DEFAULT '{}',
    last_synced_tags_json TEXT NOT NULL DEFAULT '[]',
    content_hash TEXT,
    retry_reason TEXT,
    conflict_details TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_articles_created_date ON articles(created_date);
CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
CREATE INDEX IF NOT EXISTS idx_articles_title ON articles(title);

CREATE TABLE IF NOT EXISTS tags (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind TEXT NOT NULL DEFAULT 'topic',
    definition TEXT NOT NULL DEFAULT '',
    aliases_json TEXT NOT NULL DEFAULT '[]',
    examples_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    merged_into_tag_id TEXT REFERENCES tags(id),
    taxonomy_version INTEGER NOT NULL DEFAULT 1,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tags_kind_status ON tags(kind, status);

CREATE TABLE IF NOT EXISTS article_tags (
    article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    source TEXT NOT NULL DEFAULT 'imported_existing',
    suppressed INTEGER NOT NULL DEFAULT 0,
    taxonomy_version INTEGER NOT NULL DEFAULT 1,
    rationale TEXT NOT NULL DEFAULT '',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (article_id, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_article_tags_tag ON article_tags(tag_id, suppressed);

CREATE TABLE IF NOT EXISTS taxonomy_versions (
    version INTEGER PRIMARY KEY,
    action TEXT NOT NULL,
    summary TEXT NOT NULL,
    diff_json TEXT NOT NULL DEFAULT '{}',
    affected_articles_json TEXT NOT NULL DEFAULT '[]',
    rolled_back_by_version INTEGER,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reclassify_jobs (
    id TEXT PRIMARY KEY,
    taxonomy_version INTEGER NOT NULL,
    article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending',
    added_tags_json TEXT NOT NULL DEFAULT '[]',
    removed_tags_json TEXT NOT NULL DEFAULT '[]',
    reason TEXT NOT NULL DEFAULT '',
    updated_at_utc TEXT NOT NULL,
    UNIQUE(taxonomy_version, article_id)
);

CREATE TABLE IF NOT EXISTS operation_journal (
    op_id TEXT PRIMARY KEY,
    op_type TEXT NOT NULL,
    normalized_url TEXT,
    target_path TEXT,
    state TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    error_code TEXT,
    error_message TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_op_journal_url_state ON operation_journal(normalized_url, state);

CREATE TABLE IF NOT EXISTS recommendations (
    id TEXT PRIMARY KEY,
    article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    tier TEXT NOT NULL,
    rationale TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    summary_version INTEGER NOT NULL DEFAULT 0,
    policy_version INTEGER NOT NULL DEFAULT 1,
    is_manual_override INTEGER NOT NULL DEFAULT 0,
    override_reason TEXT NOT NULL DEFAULT '',
    is_current INTEGER NOT NULL DEFAULT 1,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recommendations_article_current ON recommendations(article_id, is_current);

CREATE TABLE IF NOT EXISTS user_preferences (
    id TEXT PRIMARY KEY,
    scope_topics_json TEXT NOT NULL DEFAULT '[]',
    content_formats_json TEXT NOT NULL DEFAULT '[]',
    evidence_preference TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL,
    target_tier TEXT NOT NULL DEFAULT '',
    statement TEXT NOT NULL,
    is_explicit INTEGER NOT NULL DEFAULT 1,
    valid_from_utc TEXT NOT NULL,
    valid_until_utc TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    source_host TEXT NOT NULL DEFAULT 'local',
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_preferences_status ON user_preferences(status);

CREATE TABLE IF NOT EXISTS feedback_events (
    id TEXT PRIMARY KEY,
    dedupe_key TEXT NOT NULL UNIQUE,
    article_id TEXT REFERENCES articles(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    from_tier TEXT,
    to_tier TEXT,
    reason TEXT NOT NULL DEFAULT '',
    topics_json TEXT NOT NULL DEFAULT '[]',
    content_format TEXT NOT NULL DEFAULT '',
    evidence_signals_json TEXT NOT NULL DEFAULT '[]',
    source_host TEXT NOT NULL DEFAULT 'local',
    consumed_by_policy_version INTEGER,
    retracted_by_policy_version INTEGER,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feedback_unconsumed ON feedback_events(consumed_by_policy_version, retracted_by_policy_version);

CREATE TABLE IF NOT EXISTS policy_versions (
    version INTEGER PRIMARY KEY,
    parent_version INTEGER,
    action TEXT NOT NULL,
    summary TEXT NOT NULL,
    rules_before_json TEXT NOT NULL DEFAULT '{}',
    rules_after_json TEXT NOT NULL DEFAULT '{}',
    scope_json TEXT NOT NULL DEFAULT '{}',
    evidence_feedback_ids_json TEXT NOT NULL DEFAULT '[]',
    rationale TEXT NOT NULL DEFAULT '',
    effective_at_utc TEXT NOT NULL,
    source_host TEXT NOT NULL DEFAULT 'local',
    rolled_back_from_version INTEGER,
    is_active INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS reading_events (
    id TEXT PRIMARY KEY,
    article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    source_host TEXT NOT NULL DEFAULT 'macos',
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reading_events_article ON reading_events(article_id, event_type);

CREATE TABLE IF NOT EXISTS tag_candidates (
    id TEXT PRIMARY KEY,
    candidate_name TEXT NOT NULL,
    article_id TEXT REFERENCES articles(id) ON DELETE SET NULL,
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    created_at_utc TEXT NOT NULL
);
