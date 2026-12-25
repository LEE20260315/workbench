-- V1.6：代完结留痕。forceClose 将未勾选节点置完成时写 closed_via='boss_force'；
-- 手动勾选/重开/编辑取消勾选时清除为 null。可空列，对旧代码向后兼容。
alter table nodes add column if not exists closed_via text;
