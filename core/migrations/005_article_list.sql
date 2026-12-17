CREATE INDEX IF NOT EXISTS idx_articles_list
ON articles(COALESCE(created_date, '') DESC, updated_at_utc DESC);
