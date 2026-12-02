CREATE TABLE IF NOT EXISTS walmart_inventory_snapshot_runs (
    run_id VARCHAR(36) NOT NULL,
    run_date DATE NOT NULL,
    source_type ENUM('DINGTALK_DOCUMENT', 'INLINE_DIALOG') NOT NULL,
    source_reference VARCHAR(255) NULL,
    document_id VARCHAR(255) NULL,
    started_at DATETIME(6) NOT NULL,
    last_activity_at DATETIME(6) NOT NULL,
    finished_at DATETIME(6) NULL,
    status ENUM('SUCCESS', 'PARTIAL_SUCCESS', 'FAILED', 'BLOCKED') NULL,
    total_items INT UNSIGNED NOT NULL DEFAULT 0,
    successful_items INT UNSIGNED NOT NULL DEFAULT 0,
    not_found_items INT UNSIGNED NOT NULL DEFAULT 0,
    failed_items INT UNSIGNED NOT NULL DEFAULT 0,
    blocked_items INT UNSIGNED NOT NULL DEFAULT 0,
    not_executed_items INT UNSIGNED NOT NULL DEFAULT 0,
    error_code VARCHAR(100) NULL,
    error_type VARCHAR(100) NULL,
    error_message TEXT NULL,
    error_detail LONGTEXT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (run_id),
    KEY idx_inventory_runs_date (run_date),
    KEY idx_inventory_runs_activity (finished_at, last_activity_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS walmart_inventory_item_logs (
    item_log_id VARCHAR(36) NOT NULL,
    run_id VARCHAR(36) NOT NULL,
    item_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    source_rows LONGTEXT NULL,
    started_at DATETIME(6) NOT NULL,
    finished_at DATETIME(6) NULL,
    status ENUM('SUCCESS', 'NOT_FOUND', 'FAILED', 'BLOCKED', 'NOT_EXECUTED') NULL,
    error_code VARCHAR(100) NULL,
    error_type VARCHAR(100) NULL,
    error_message TEXT NULL,
    error_detail LONGTEXT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (item_log_id),
    UNIQUE KEY uq_inventory_run_item (run_id, item_id),
    KEY idx_inventory_item_status (run_id, status),
    CONSTRAINT fk_inventory_item_run FOREIGN KEY (run_id)
        REFERENCES walmart_inventory_snapshot_runs (run_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS walmart_inventory_snapshots (
    snapshot_date DATE NOT NULL,
    item_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    run_id VARCHAR(36) NOT NULL,
    item_log_id VARCHAR(36) NOT NULL,
    snapshot_status ENUM('READ', 'NOT_FOUND') NOT NULL,
    product_url TEXT NULL,
    quantity_state ENUM('VALUE', 'NULL_VALUE', 'NO_SHIPPING_OPTION') NULL,
    available_quantity BIGINT UNSIGNED NULL,
    captured_at DATETIME(6) NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY (snapshot_date, item_id),
    KEY idx_inventory_snapshot_item_date (item_id, snapshot_date),
    KEY idx_inventory_snapshot_run (run_id),
    CONSTRAINT fk_inventory_snapshot_run FOREIGN KEY (run_id)
        REFERENCES walmart_inventory_snapshot_runs (run_id),
    CONSTRAINT fk_inventory_snapshot_log FOREIGN KEY (item_log_id)
        REFERENCES walmart_inventory_item_logs (item_log_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
