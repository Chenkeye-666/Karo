ALTER TABLE solve_session ADD COLUMN needs_review TINYINT(1) NOT NULL DEFAULT 0 AFTER knowledge_tags;
