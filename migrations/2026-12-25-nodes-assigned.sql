-- V1.7：新分派/改派节点提醒。存量节点 assigned_at 保持 NULL（不伪造为刚分派），
-- 仅新建节点或改派执行人时写入 assigned_at / assigned_by；只改名称或截止日期不刷新。
alter table nodes add column if not exists assigned_at timestamptz;
alter table nodes add column if not exists assigned_by integer;
