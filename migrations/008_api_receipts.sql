CREATE TABLE IF NOT EXISTS api_request_receipts (
    request_id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
    task VARCHAR(32) NOT NULL,
    operation VARCHAR(16) NOT NULL,
    payload_hash CHAR(64) CHARACTER SET ascii NOT NULL,
    response_json JSON NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB;
