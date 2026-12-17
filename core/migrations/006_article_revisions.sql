CREATE TABLE article_revisions(article_id TEXT PRIMARY KEY, revision INTEGER NOT NULL);
INSERT INTO article_revisions SELECT id, random() FROM articles;
CREATE TRIGGER revisions_deleted AFTER DELETE ON articles BEGIN
    DELETE FROM article_revisions WHERE article_id=OLD.id;
END;
CREATE TRIGGER revisions_articles_INSERT AFTER INSERT ON articles BEGIN
    INSERT INTO article_revisions VALUES(NEW.id, random())
    ON CONFLICT(article_id) DO UPDATE SET revision=excluded.revision;
END;
CREATE TRIGGER revisions_articles_UPDATE AFTER UPDATE ON articles BEGIN
    INSERT INTO article_revisions VALUES(NEW.id, random())
    ON CONFLICT(article_id) DO UPDATE SET revision=excluded.revision;
END;
CREATE TRIGGER revisions_article_tags_INSERT AFTER INSERT ON article_tags BEGIN
    UPDATE article_revisions SET revision=random()
    WHERE article_id IN (NEW.article_id);
END;
CREATE TRIGGER revisions_article_tags_UPDATE AFTER UPDATE ON article_tags BEGIN
    UPDATE article_revisions SET revision=random()
    WHERE article_id IN (OLD.article_id, NEW.article_id);
END;
CREATE TRIGGER revisions_article_tags_DELETE AFTER DELETE ON article_tags BEGIN
    UPDATE article_revisions SET revision=random()
    WHERE article_id IN (OLD.article_id);
END;
CREATE TRIGGER revisions_recommendations_INSERT AFTER INSERT ON recommendations BEGIN
    UPDATE article_revisions SET revision=random()
    WHERE article_id IN (NEW.article_id);
END;
CREATE TRIGGER revisions_recommendations_UPDATE AFTER UPDATE ON recommendations BEGIN
    UPDATE article_revisions SET revision=random()
    WHERE article_id IN (OLD.article_id, NEW.article_id);
END;
CREATE TRIGGER revisions_recommendations_DELETE AFTER DELETE ON recommendations BEGIN
    UPDATE article_revisions SET revision=random()
    WHERE article_id IN (OLD.article_id);
END;
CREATE TRIGGER revisions_tags AFTER UPDATE OF name, status, kind ON tags
WHEN NEW.name IS NOT OLD.name COLLATE BINARY OR NEW.status IS NOT OLD.status OR NEW.kind IS NOT OLD.kind BEGIN
    UPDATE article_revisions SET revision=random()
    WHERE article_id IN (SELECT article_id FROM article_tags WHERE tag_id=NEW.id);
END;
