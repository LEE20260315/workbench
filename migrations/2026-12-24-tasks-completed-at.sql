-- V1.3 2026-12-24: 任务完成时间（幂等迁移，可重复执行）
-- 自动完结 / 完结审批通过 / 手动完结 时写入；退回进行中时清空。
alter table if exists tasks add column if not exists completed_at timestamptz;
