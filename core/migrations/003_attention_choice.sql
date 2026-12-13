ALTER TABLE articles ADD COLUMN attention_choice TEXT
    CHECK (attention_choice IN ('ignore', 'original'));

CREATE TRIGGER clear_resolved_attention
AFTER UPDATE OF status, source_url, conflict_details ON articles
WHEN OLD.attention_choice IS NOT NULL AND (
    NEW.status != OLD.status OR NEW.source_url IS NOT OLD.source_url
    OR NEW.conflict_details IS NOT OLD.conflict_details
)
BEGIN
    UPDATE articles SET attention_choice = NULL WHERE id = NEW.id;
END;
