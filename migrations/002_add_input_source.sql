ALTER TABLE walmart_snapshot_runs
    ADD COLUMN IF NOT EXISTS source_type
        ENUM('DINGTALK_DOCUMENT', 'INLINE_DIALOG')
        NOT NULL DEFAULT 'DINGTALK_DOCUMENT'
        AFTER snapshot_date,
    ADD COLUMN IF NOT EXISTS source_reference VARCHAR(255) NULL AFTER source_type,
    MODIFY COLUMN document_id VARCHAR(255) NULL;
