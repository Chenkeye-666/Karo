ALTER TABLE brain_note ADD COLUMN deleted_at DATETIME(3) NULL COMMENT '软删除时间（UTC，NULL 表示未删除）';
