ALTER TABLE walmart_competitor_item_logs
    ADD COLUMN IF NOT EXISTS category VARCHAR(255) NULL AFTER item_id,
    ADD COLUMN IF NOT EXISTS product_line VARCHAR(255) NULL AFTER category;

ALTER TABLE walmart_competitor_snapshots
    ADD COLUMN IF NOT EXISTS category VARCHAR(255) NULL AFTER item_id,
    ADD COLUMN IF NOT EXISTS product_line VARCHAR(255) NULL AFTER category;
