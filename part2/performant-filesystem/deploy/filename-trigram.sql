CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX CONCURRENTLY IF NOT EXISTS item_filename_trigram_idx
    ON workspace_item USING GIN (upper(name) gin_trgm_ops)
    WHERE kind = 'file';
