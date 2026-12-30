// 行政后勤工作台 - 动态服务端 (Node 22, 仅内置模块)
// 数据: QW Pages 注入的 Supabase (SUPABASE_URL / SUPABASE_ANON_KEY) 经 PostgREST。
// 权限: 每人登录(姓名+口令)-> HMAC 令牌; 成员只见自己+协作任务, 负责人(负责人)见全部。
// 流程: 人人可发起/删除/完结; 只涉本人直接生效, 涉他人须负责人审批(settings 存申请, 无新表)。
// 本服务不含 SMTP 凭据: 只算提醒 + 记录; 发信由外部发送器(任意常开电脑上的脚本)完成。
const http = require('http');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const PORT = process.env.PORT || 8081;
const HOST = process.env.HOST || '0.0.0.0';
const SB_URL = (process.env.SUPABASE_URL || '').replace(/\/+$/, '');
const SB_KEY = process.env.SUPABASE_ANON_KEY || '';
const TOKEN_TTL = 1000 * 60 * 60 * 24 * 30; // 30 天
const SITE_URL = process.env.PUBLIC_URL || 'http://localhost:8081';
const PRIORITIES = ['高', '中', '低'];
const LOCK_TTL_MS = 3 * 60 * 1000;
const LOCK_KEY = id => 'task_lock:' + id;

function hdr(extra = {}) {
  return Object.assign({ apikey: SB_KEY, Authorization: 'Bearer ' + SB_KEY, 'Content-Type': 'application/json', Accept: 'application/json' }, extra);
}
async function getRows(table, query) {
  const r = await fetch(`${SB_URL}/rest/v1/${table}?${query}`, { headers: hdr() });
  if (!r.ok) throw new Error(`${table} GET ${r.status} ${await r.text()}`);
  return r.json();
}
async function patch(table, filter, body) {
  const r = await fetch(`${SB_URL}/rest/v1/${table}?${filter}`, { method: 'PATCH', headers: hdr({ Prefer: 'return=representation' }), body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`${table} PATCH ${r.status} ${await r.text()}`);
  return r.json();
}
async function post(table, body, opts = {}) {
  const r = await fetch(`${SB_URL}/rest/v1/${table}`, { method: 'POST', headers: hdr(opts.prefer ? { Prefer: opts.prefer } : {}), body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`${table} POST ${r.status} ${await r.text()}`);
  const t = await r.text();
  return t ? JSON.parse(t) : [];
}
async function del(table, filter) {
  const r = await fetch(`${SB_URL}/rest/v1/${table}?${filter}`, { method: 'DELETE', headers: hdr() });
  if (!r.ok) throw new Error(`${table} DELETE ${r.status} ${await r.text()}`);
  return r.text();
}

// ---- 应用密钥(存 DB, 供令牌签名) ----
let SECRET = null;
async function getSecret() {
  if (SECRET) return SECRET;
  const rows = await getRows('settings', 'key=eq.app_secret&select=value');
  const value = rows[0] && rows[0].value;
  if (!value || !String(value).trim()) throw new Error('app_secret 未配置');
  SECRET = String(value);
  return SECRET;
}
function b64u(s) { return Buffer.from(s).toString('base64url'); }
function hashPwd(pw) { const salt = crypto.randomBytes(16).toString('hex'); return salt + ':' + crypto.scryptSync(String(pw), salt, 32).toString('hex'); }
function verifyPwd(pw, stored) { try { const [salt, h] = String(stored).split(':'); const calc = crypto.scryptSync(String(pw), salt, 32).toString('hex'); const a = Buffer.from(h, 'hex'), b = Buffer.from(calc, 'hex'); return a.length === b.length && crypto.timingSafeEqual(a, b); } catch { return false; } }
// 登录节流(内存,单实例近似): 每 IP+姓名 60s 内失败超过 12 次则拦截
const _rl = new Map();
function isThrottled(key) { const e = _rl.get(key); if (!e) return false; if (Date.now() > e.reset) { _rl.delete(key); return false; } return e.n > 12; }
function bumpFail(key) { const now = Date.now(); const e = _rl.get(key); if (!e || now > e.reset) _rl.set(key, { n: 1, reset: now + 60000 }); else e.n++; }
function rateClear(key) { _rl.delete(key); }
async function logActivity(task_id, member_id, actor, action) {
  try { await post('wflog', [{ task_id: task_id || null, member_id: member_id || null, actor: actor || null, action: String(action).slice(0, 300) }]); } catch (e) { console.error('[activity]', e && e.message || e); }
}
async function signToken(payload) {
  const secret = await getSecret();
  const body = b64u(JSON.stringify(payload));
  const sig = crypto.createHmac('sha256', secret).update(body).digest('base64url');
  return body + '.' + sig;
}
async function verifyToken(token) {
  if (!token) return null;
  const secret = await getSecret();
  const [body, sig] = String(token).split('.');
  if (!body || !sig) return null;
  const expect = crypto.createHmac('sha256', secret).update(body).digest('base64url');
  if (sig.length !== expect.length || !crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(expect))) return null;
  try { const p = JSON.parse(Buffer.from(body, 'base64url').toString()); if (p.e && p.e < Date.now()) return null; if (p.r && !p.role) p.role = p.r; return p; } catch { return null; }
}
// 令牌吊销表: 内存 + settings 持久化（token_revoke:<digest>），服务重启后仍保持退出吊销。
const REVOKED = new Map();
const REVOKED_PREFIX = 'token_revoke:';
function readToken(req) {
  const a = req.headers['authorization'] || '';
  return a.startsWith('Bearer ') ? a.slice(7) : (new URL(req.url, 'http://x').searchParams.get('t'));
}
function tokenDigest(token) { return crypto.createHash('sha256').update(String(token)).digest('hex'); }
function isRevoked(token) {
  const k = tokenDigest(token), exp = REVOKED.get(k);
  if (!exp) return false;
  if (exp <= Date.now()) { REVOKED.delete(k); return false; }
  return true;
}
async function hydrateRevocations() {
  try {
    const rows = await getRows('settings', `key=like.${encodeURIComponent(REVOKED_PREFIX + '*')}&select=key,value`);
    const now = Date.now();
    for (const r of rows) {
      const k = String(r.key || '').slice(REVOKED_PREFIX.length);
      let exp = 0; try { exp = +(JSON.parse(r.value).exp || 0); } catch (e) { exp = 0; }
      if (k && exp > now) REVOKED.set(k, exp);
      else { try { await del('settings', `key=eq.${encodeURIComponent(r.key)}`); } catch (e) {} }
    }
  } catch (e) { console.error('[revoke-hydrate]', e && e.message || e); }
}
async function revokeToken(token, exp) {
  const now = Date.now();
  for (const [k, v] of REVOKED) if (v <= now) REVOKED.delete(k);
  const digest = tokenDigest(token);
  const until = Math.min(+exp || now + TOKEN_TTL, now + TOKEN_TTL);
  REVOKED.set(digest, until);
  const key = REVOKED_PREFIX + digest, value = JSON.stringify({ exp: until });
  try {
    const up = await patch('settings', `key=eq.${encodeURIComponent(key)}`, { value });
    if (!up || !up.length) await post('settings', [{ key, value }]);
  } catch (e) { console.error('[revoke-persist]', e && e.message || e); }
}
async function credentialVersion(codeHash) {
  const secret = await getSecret();
  return crypto.createHmac('sha256', secret).update(String(codeHash || '')).digest('base64url').slice(0, 22);
}
async function viewer(req) {
  const token = readToken(req);
  if (!token || isRevoked(token)) return null;
  const p = await verifyToken(token);
  if (!p || !p.m) return null;
  const m = (await getRows('members', `id=eq.${+p.m}&select=id,name,role,active,code_hash&limit=1`))[0];
  if (!m || m.active === false) return null;
  const current = await credentialVersion(m.code_hash || '');
  const got = Buffer.from(String(p.cv || '')), want = Buffer.from(current);
  if (got.length !== want.length || !crypto.timingSafeEqual(got, want)) return null;
  // 角色与姓名以数据库当前值为准; 口令变更/重置后 cv 不匹配自动失效。
  return { ...p, role: m.role, n: m.name, m: m.id };
}

// ---- 日期工具 ----
function bjDate() { const n = new Date(Date.now() + 8 * 3600 * 1000); return n.toISOString().slice(0, 10); }
function addDays(s, n) { const d = new Date(s + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }
function diff(a, b) { return Math.round((new Date(a) - new Date(b)) / 86400000); }
function progressOf(ns) { if (!ns.length) return null; return Math.round(ns.filter(n => n.done).length / ns.length * 100); }

// ---- 任务编辑软锁 ----
// 锁记录存 settings（不新增表/列）。token 是 fencing token：旧编辑者超时或被强释后，
// 即使拿着旧表单也不能覆盖新内容。3 分钟无操作由前端不再续期而自然过期。
function parseLockValue(raw) {
  try { const o = JSON.parse(String(raw || '')); return o && typeof o === 'object' ? o : null; } catch { return null; }
}
function lockActive(lock, now = Date.now()) { return !!(lock && Number.isFinite(+lock.expires_at) && +lock.expires_at > now); }
function lockSummary(lock) { return lock ? { holder_id: +lock.holder_id, holder_name: lock.holder_name || '', expires_at: +lock.expires_at } : null; }
async function readLockRows(taskId) {
  return await getRows('settings', `key=eq.${encodeURIComponent(LOCK_KEY(taskId))}&select=key,value`);
}
async function readTaskLock(taskId) {
  const rows = await readLockRows(taskId); const now = Date.now();
  const active = rows.map(r => parseLockValue(r.value)).filter(l => lockActive(l, now));
  if (!active.length) return null;
  return active.sort((a, b) => +b.expires_at - +a.expires_at)[0];
}
async function acquireTaskLock(v, taskId) {
  const key = LOCK_KEY(taskId);
  for (let attempt = 0; attempt < 6; attempt++) {
    const now = Date.now();
    let rows = await readLockRows(taskId);
    if (!rows.length) {
      const candidate = { holder_id: +v.m, holder_name: v.n || '', token: crypto.randomBytes(18).toString('hex'), acquired_at: now, expires_at: now + LOCK_TTL_MS };
      try { await post('settings', [{ key, value: JSON.stringify(candidate) }]); }
      catch (e) { if (!/409/.test(String(e && e.message))) throw e; }
      rows = await readLockRows(taskId);
      if (!rows.length) continue;
      if (rows.length === 1) {
        const cur = parseLockValue(rows[0].value);
        if (cur && cur.token === candidate.token) return { ok: true, lock: cur };
        if (cur && lockActive(cur, now)) {
          if (+cur.holder_id === +v.m) return { ok: true, lock: cur, reused: true };
          return { ok: false, code: 'LOCKED', lock: cur };
        }
        continue;
      }
    }
    if (rows.length > 1) {
      // settings.key 没有唯一约束时可能出现并发重复行：按 acquired_at + token 选唯一胜者，清理败者。
      const parsed = rows.map(r => ({ row: r, lock: parseLockValue(r.value) })).filter(x => x.lock);
      const active = parsed.filter(x => lockActive(x.lock, now)).sort((a, b) => (+a.lock.acquired_at || 0) - (+b.lock.acquired_at || 0) || String(a.lock.token).localeCompare(String(b.lock.token)));
      if (!active.length) { await del('settings', `key=eq.${encodeURIComponent(key)}`); continue; }
      const winner = active[0];
      for (const x of parsed) {
        if (x === winner || x.lock.token === winner.lock.token) continue;
        try { await del('settings', `key=eq.${encodeURIComponent(key)}&value=eq.${encodeURIComponent(x.row.value)}`); } catch (e) {}
      }
      if (+winner.lock.holder_id === +v.m) return { ok: true, lock: winner.lock, reused: true };
      return { ok: false, code: 'LOCKED', lock: winner.lock };
    }
    const row = rows[0]; const old = row.value; const cur = parseLockValue(old);
    if (cur && lockActive(cur, now)) {
      if (+cur.holder_id === +v.m) return { ok: true, lock: cur, reused: true };
      return { ok: false, code: 'LOCKED', lock: cur };
    }
    const candidate = { holder_id: +v.m, holder_name: v.n || '', token: crypto.randomBytes(18).toString('hex'), acquired_at: now, expires_at: now + LOCK_TTL_MS };
    const out = await patch('settings', `key=eq.${encodeURIComponent(key)}&value=eq.${encodeURIComponent(old)}`, { value: JSON.stringify(candidate) });
    if (out && out.length) return { ok: true, lock: candidate };
  }
  return { ok: false, code: 'LOCKED' };
}
async function releaseTaskLock(taskId, token) {
  if (!token) return;
  const rows = await readLockRows(taskId);
  for (const r of rows) {
    const l = parseLockValue(r.value);
    if (l && l.token === String(token)) {
      await del('settings', `key=eq.${encodeURIComponent(LOCK_KEY(taskId))}&value=eq.${encodeURIComponent(r.value)}`);
    }
  }
}
async function heartbeatTaskLock(v, taskId, token) {
  const rows = await readLockRows(taskId); const now = Date.now();
  const found = rows.find(r => {
    const l = parseLockValue(r.value);
    return l && l.token === String(token) && +l.holder_id === +v.m && lockActive(l, now);
  });
  if (!found) return { ok: false, code: 'LOCK_LOST' };
  const old = parseLockValue(found.value);
  const next = { ...old, expires_at: now + LOCK_TTL_MS };
  const out = await patch('settings', `key=eq.${encodeURIComponent(LOCK_KEY(taskId))}&value=eq.${encodeURIComponent(found.value)}`, { value: JSON.stringify(next) });
  if (!out || !out.length) return { ok: false, code: 'LOCK_LOST' };
  return { ok: true, lock: next };
}
// token 为空时：无锁则临时获取，操作后释放；有别人锁则 423。
// token 非空时：必须是当前有效锁的持有者；是否在成功后释放由调用方决定。
async function beginTaskWrite(v, taskId, token) {
  if (token) {
    const rows = await readLockRows(taskId); const now = Date.now();
    const found = rows.find(r => {
      const l = parseLockValue(r.value);
      return l && l.token === String(token) && +l.holder_id === +v.m && lockActive(l, now);
    });
    if (!found) return { error: { status: 409, body: { error: '编辑权已失效（超时或已被负责人释放），请关闭后重新打开任务', code: 'LOCK_LOST' } } };
    return { external: true, release: async () => { try { await del('settings', `key=eq.${encodeURIComponent(LOCK_KEY(taskId))}&value=eq.${encodeURIComponent(found.value)}`); } catch (e) {} } };
  }
  const got = await acquireTaskLock(v, taskId);
  if (!got.ok) return { error: { status: 423, body: { error: '该任务正在被 ' + ((got.lock && got.lock.holder_name) || '其他成员') + ' 编辑，请稍后再试', code: 'LOCKED', lock: lockSummary(got.lock) } } };
  return { external: false, release: async () => { try { await releaseTaskLock(taskId, got.lock.token); } catch (e) {} } };
}
async function canSetPriority(v, taskId) {
  if (v.role === 'boss') return true;
  const rows = await getRows('task_members', `task_id=eq.${+taskId}&member_id=eq.${+v.m}&is_owner=eq.true&select=member_id`);
  return rows.length > 0;
}

// ---- 发起/删除/完结 审批 ----
// 申请记录存 settings（key=approval:<id>，不新增表/列）。kind: publish|delete|complete。
// 规则：只涉及申请人本人 → 直接生效；涉及其他同事 → 负责人(负责人)审批后生效。
const APPR_PREFIX = 'approval:';
const APPR_KINDS = ['publish', 'delete', 'complete', 'reopen'];
const TASK_STATUSES = ['todo', 'doing', 'review', 'done'];
function parseAppr(raw) {
  try { const o = JSON.parse(String(raw || '')); return o && typeof o === 'object' && o.id && o.kind ? o : null; } catch { return null; }
}
function newApprId() { return 'ap' + Date.now().toString(36) + crypto.randomBytes(4).toString('hex'); }
async function getApprovals() {
  let rows = [];
  try { rows = await getRows('settings', `key=like.${encodeURIComponent(APPR_PREFIX + '*')}&select=key,value`); } catch (e) { return []; }
  const out = [];
  for (const r of rows) { const o = parseAppr(r.value); if (o && APPR_KINDS.includes(o.kind)) out.push(o); }
  return out;
}
async function findAppr(id) {
  if (!/^ap[0-9a-z]{4,40}$/.test(String(id || ''))) return null;
  const key = APPR_PREFIX + id;
  const rows = await getRows('settings', `key=eq.${encodeURIComponent(key)}&select=key,value`);
  if (!rows.length) return null;
  return { key, raw: rows[0].value, data: parseAppr(rows[0].value) };
}
// CAS 更新：仅当 value 仍等于读取时的原值才写入，防止并发双审批。
async function casAppr(rec, next) {
  const out = await patch('settings', `key=eq.${encodeURIComponent(rec.key)}&value=eq.${encodeURIComponent(rec.raw)}`, { value: JSON.stringify(next) });
  return !!(out && out.length);
}
async function saveApproval(a) { await post('settings', [{ key: APPR_PREFIX + a.id, value: JSON.stringify(a) }]); }
async function createTaskApproval(v, kind, t, d, payload) {
  const a = {
    id: newApprId(), kind, task_id: t ? +t.id : null,
    title: t ? t.title : String((d && d.title) || '').slice(0, 200),
    requester_id: +v.m, requester_name: v.n || '', status: 'pending',
    created_at: new Date().toISOString(),
    payload: kind === 'publish' ? d : (payload || null),
  };
  await saveApproval(a);
  return a;
}
// 删除任务时顺带清理该任务的待处理申请
async function purgeTaskApprovals(taskId, exceptId) {
  const all = await getApprovals();
  for (const a of all) {
    if (+a.task_id === +taskId && a.status === 'pending' && a.id !== exceptId) {
      try { await del('settings', `key=eq.${encodeURIComponent(APPR_PREFIX + a.id)}`); } catch (e) {}
    }
  }
}
function apprPublic(a, withSummary) {
  const p = {
    id: a.id, kind: a.kind, task_id: a.task_id || null, title: a.title || '',
    requester_id: +a.requester_id || null, requester_name: a.requester_name || '',
    status: a.status, created_at: a.created_at || null,
    resolved_at: a.resolved_at || null, resolved_by: a.resolved_by || '', note: a.note || '',
  };
  if (withSummary && a.kind === 'publish' && a.payload) {
    const d = a.payload;
    p.summary = {
      owners: d.owners || [], collaborators: d.collaborators || [],
      nodes: (d.nodes || []).map(n => ({ name: n.name, member_id: n.member_id || null })),
      due_date: d.due_date || null, priority: d.priority || '中', category: d.category || '',
    };
  }
  if (withSummary && a.kind === 'reopen') {
    const pl = a.payload || {};
    p.summary = { node_name: pl.node_name || '', target_status: pl.status || '' };
  }
  return p;
}
// 任务是否只涉及 me 一人（主办唯一且是本人、无协作人、节点不指派他人）
function taskSolo(t, me) {
  return (t.owners || []).length === 1 && +t.owners[0] === +me
    && !(t.collaborators || []).length
    && (t.nodes || []).every(n => !n.member_id || +n.member_id === +me);
}
async function isTaskOwner(v, taskId) {
  if (!v) return false;
  if (v.role === 'boss') return true;
  const tm = await getRows('task_members', `task_id=eq.${+taskId}`);
  return tm.some(x => x.is_owner === true && +x.member_id === +v.m);
}
// 完整任务编辑权限：负责人可编辑全部任务，普通成员仅可编辑自己主办的任务。
async function canEditTask(v, taskId) {
  if (!v) return false;
  if (v.role === 'boss') return true;
  return isTaskOwner(v, taskId);
}
// V1.16：非负责人编辑已有任务时，不得改变“涉他”成员关系。
// 否则主办人可自己删协作人/把别人的节点改派给自己，使任务变成 solo 后直接完结，
// 或把别人拉进来而不走发布审批，整套审批形同虚设。
async function memberRelationGuard(v, id, b) {
  const me = +v.m;
  const sameSet = (a, c) => a.length === c.length && a.every(x => c.includes(x));
  const tm = await getRows('task_members', `task_id=eq.${+id}&select=member_id,is_owner`);
  if (Array.isArray(b.owners)) {
    const want = [...new Set(b.owners.map(Number).filter(Boolean))];
    const cur = [...new Set(tm.filter(x => x.is_owner === true).map(x => +x.member_id))];
    if (!sameSet(want, cur)) return '主办成员的变更需由负责人操作';
  }
  if (Array.isArray(b.collaborators)) {
    const want = [...new Set(b.collaborators.map(Number).filter(Boolean))];
    const cur = [...new Set(tm.filter(x => x.is_owner !== true).map(x => +x.member_id))];
    if (!sameSet(want, cur)) return '协作参与人的增减需由负责人操作';
  }
  if (Array.isArray(b.nodes) || Array.isArray(b.node_delete)) {
    const old = await getRows('nodes', `task_id=eq.${+id}&select=id,member_id,done`);
    const byId = {};
    for (const n of old) byId[+n.id] = { m: n.member_id == null ? null : +n.member_id, done: !!n.done };
    for (const nid of (b.node_delete || []).map(Number).filter(Boolean)) {
      const o = byId[nid];
      if (o && o.m !== null && o.m !== me) return '只能删除自己负责的节点，删除他人节点需由负责人操作';
    }
    for (const n of (b.nodes || [])) {
      if (!n || !String(n.name || '').trim()) continue;
      const nextM = n.member_id ? +n.member_id : null;
      if (!n.id) { if (nextM && nextM !== me) return '把节点指派给其他同事需由负责人操作'; continue; }
      const o = byId[+n.id];
      if (!o) continue;
      // 执行人原样保留（含他人节点）允许；只要改动涉及他人即拦截
      if (nextM !== o.m) {
        const involvesOther = (o.m !== null && o.m !== me) || (nextM !== null && nextM !== me);
        if (involvesOther) return '改派节点执行人需由负责人操作';
      }
      if (!!n.done !== o.done && o.m !== null && o.m !== me) return '他人负责的节点不能代勾，需由负责人操作';
    }
  }
  return null;
}
// 把某任务仍待审的完结申请统一置为 status（approved/withdrawn/invalid），备注 note。
async function closePendingComplete(taskId, status, note, by, exceptId) {
  for (const a of (await getApprovals())) {
    if (a.status !== 'pending' || a.kind !== 'complete' || +a.task_id !== +taskId) continue;
    if (exceptId && a.id === exceptId) continue;
    try {
      const rec = await findAppr(a.id);
      if (rec) await casAppr(rec, { ...a, status, note: note || '', resolved_at: new Date().toISOString(), resolved_by: by || '' });
    } catch (e) {}
  }
}
// 节点勾选/重开后同步任务状态（方案 A）：
// - 勾选：全部节点完成 → 负责人或仅涉本人则直接完结；涉他人则自动替勾选人提交完结申请（已有待审申请则不重复）。
//         未全部完成且任务仍是待开始 → 自动转进行中。
// - 取消勾选：任务若已完成/待验收 → 自动退回进行中；并撤回该任务待审的完结申请。
async function syncTaskAfterNodeToggle(v, taskId, checked) {
  const tid = +taskId;
  const rows = await getRows('tasks', `id=eq.${tid}`);
  const t = rows[0];
  if (!t) return { status: null, pending: false };
  const nodes = await getRows('nodes', `task_id=eq.${tid}&order=id.asc`);
  let status = t.status;
  if (checked) {
    const allDone = nodes.length > 0 && nodes.every(n => !!n.done);
    if (!allDone) {
      if (t.status === 'todo') {
        await patch('tasks', `id=eq.${tid}`, { status: 'doing' });
        await logActivity(tid, +v.m, v.n, '开始执行：首个节点已完成，任务自动转为进行中');
        return { status: 'doing', pending: false };
      }
      return { status: t.status, pending: false };
    }
    if (t.status === 'done') {
      if (!t.completed_at) await patch('tasks', `id=eq.${tid}`, { completed_at: new Date().toISOString() });
      return { status: 'done', pending: false };
    }
    const tm = await getRows('task_members', `task_id=eq.${tid}`);
    const owners = tm.filter(x => x.is_owner === true).map(x => +x.member_id);
    const collaborators = tm.filter(x => x.is_owner !== true).map(x => +x.member_id);
    if (v.role === 'boss' || taskSolo({ ...t, owners, collaborators, nodes }, +v.m)) {
      await patch('tasks', `id=eq.${tid}`, { status: 'done', completed_at: new Date().toISOString() });
      await logActivity(tid, +v.m, v.n, '节点全部完成，任务自动完结');
      await closePendingComplete(tid, 'approved', '负责人直接完结', v.n || '');
      return { status: 'done', pending: false };
    }
    const pendingComplete = (await getApprovals()).find(a => a.status === 'pending' && a.kind === 'complete' && +a.task_id === tid);
    if (pendingComplete) return { status: t.status, pending: true, approval_id: pendingComplete.id, kind: 'complete' };
    const a = await createTaskApproval(v, 'complete', t);
    await logActivity(tid, +v.m, v.n, '节点全部完成，自动提交完结申请（待负责人审批）');
    return { status: t.status, pending: true, approval_id: a.id, kind: 'complete' };
  }
  if (t.status === 'done' || t.status === 'review') {
    await patch('tasks', `id=eq.${tid}`, { status: 'doing', completed_at: null });
    await logActivity(tid, +v.m, v.n, '重开节点，任务自动退回进行中');
    status = 'doing';
  }
  await closePendingComplete(tid, 'withdrawn', '节点重开，申请撤回', v.n || '');
  return { status, pending: false };
}
// 从请求体构造规范化任务草稿；节点未指派时默认归主办人
function buildDraft(b, v) {
  const owners = (Array.isArray(b.owners) ? b.owners : []).map(Number).filter(Boolean);
  if (!owners.length) owners.push(+v.m);
  const collaborators = (Array.isArray(b.collaborators) ? b.collaborators : []).map(Number).filter(x => x && !owners.includes(x));
  const nodes = (Array.isArray(b.nodes) ? b.nodes : [])
    .filter(n => n && n.name && String(n.name).trim())
    .map(n => ({ name: String(n.name).trim(), member_id: +n.member_id || owners[0] || null, due_date: n.due_date || null }));
  const links = (Array.isArray(b.links) ? b.links : [])
    .map(x => ({ name: String((x && x.name) || '').slice(0, 80), url: String((x && x.url) || '').trim().slice(0, 500) }))
    .filter(x => x.url && /^https?:\/\//i.test(x.url));
  return {
    title: String(b.title).trim(),
    category: b.category || null,
    ttype: owners.length + collaborators.length > 1 ? 'collab' : 'independent',
    status: TASK_STATUSES.includes(b.status) ? b.status : 'todo',
    priority: PRIORITIES.includes(b.priority) ? b.priority : '中',
    due_date: b.due_date || null,
    description: (typeof b.description === 'string' && b.description.trim()) ? b.description.trim() : null,
    links, owners, collaborators, nodes,
  };
}
function draftInvolvesOthers(d, me) {
  return d.owners.some(x => +x !== +me) || d.collaborators.length > 0 || d.nodes.some(n => n.member_id && +n.member_id !== +me);
}
async function persistDraft(actor, d, actionLabel) {
  const task = (await post('tasks', [{
    title: d.title, category: d.category, ttype: d.ttype, status: d.status,
    priority: d.priority, due_date: d.due_date, description: d.description, links: d.links,
  }], { prefer: 'return=representation' }))[0];
  if (!task || !task.id) throw new Error('任务创建失败(未返回 id)');
  const tm = [];
  d.owners.forEach(m => tm.push({ task_id: task.id, member_id: m, is_owner: true }));
  d.collaborators.forEach(m => tm.push({ task_id: task.id, member_id: m, is_owner: false }));
  if (tm.length) await post('task_members', tm, { prefer: 'resolution=merge-duplicates' });
  const nowIso = new Date().toISOString();
  const nodes = d.nodes.map(n => ({ task_id: task.id, name: n.name, member_id: n.member_id, due_date: n.due_date, done: false, assigned_at: nowIso, assigned_by: +actor.m || null }));
  if (nodes.length) await post('nodes', nodes);
  await logActivity(task.id, +actor.m, actor.n, actionLabel || ('发起任务：' + d.title));
  return task.id;
}
async function purgeTask(id) {
  await del('nodes', `task_id=eq.${id}`);
  await del('task_members', `task_id=eq.${id}`);
  await del('comments', `task_id=eq.${id}`);
  await del('wflog', `task_id=eq.${id}`);
  await del('tasks', `id=eq.${id}`);
  try { await releaseTaskLock(id, (await readTaskLock(id) || {}).token); } catch (e) {}
  await purgeTaskApprovals(id);
}

async function assemble() {
  const [members, tasks, nodes, tm, cmts, lockRows] = await Promise.all([
    getRows('members', 'active=eq.true&order=id.asc'),
    getRows('tasks', 'order=due_date.asc.nullslast'),
    getRows('nodes', 'order=due_date.asc'),
    getRows('task_members', 'select=*'),
    getRows('comments', 'select=task_id,member_id,author,created_at').catch(() => []),
    getRows('settings', 'select=key,value').catch(() => []),
  ]);
  const byTask = {}; nodes.forEach(n => (byTask[n.task_id] = byTask[n.task_id] || []).push(n));
  const owners = {}; const collaborators = {};
  tm.forEach(x => {
    const bucket = x.is_owner === true ? owners : collaborators;
    (bucket[x.task_id] = bucket[x.task_id] || []).push(x.member_id);
  });
  const cc = {}; cmts.forEach(c => (cc[c.task_id] = (cc[c.task_id] || 0) + 1));
  const locks = {}; const now = Date.now();
  for (const r of lockRows) {
    const key = String(r.key || '');
    if (!key.startsWith('task_lock:')) continue;
    const tid = +key.slice('task_lock:'.length); const l = parseLockValue(r.value);
    if (!tid || !lockActive(l, now)) continue;
    if (!locks[tid] || +l.expires_at > +locks[tid].expires_at) locks[tid] = l;
  }
  const full = tasks.map(t => ({
    ...t,
    nodes: byTask[t.id] || [],
    owners: owners[t.id] || [],
    collaborators: collaborators[t.id] || [],
    lock: locks[t.id] ? lockSummary(locks[t.id]) : null,
    progress: progressOf(byTask[t.id] || []),
    comment_count: cc[t.id] || 0,
  }));
  const cmtCursors = {}, assignCursors = {};
  for (const r of lockRows) {
    const k = String(r.key || '');
    if (k.startsWith(CMT_READ_PREFIX)) {
      const mid = +k.slice(CMT_READ_PREFIX.length);
      if (mid > 0) cmtCursors[mid] = parseCmtCursorMap(r.value);
    } else if (k.startsWith(ASSIGN_SEEN_PREFIX)) {
      const mid = +k.slice(ASSIGN_SEEN_PREFIX.length);
      if (mid > 0) assignCursors[mid] = Number(r.value) || 0;
    }
  }
  return { members, tasks: full, cmtMeta: cmts, cmtCursors, assignCursors };
}
function filterFor(mine, v) {
  // 负责人看全部; 成员只看自己参与的(负责 或 有我的节点 或 我是协作人)
  if (v.role === 'boss') return mine.tasks;
  return mine.tasks.filter(t => t.owners.includes(+v.m) || (t.collaborators || []).includes(+v.m) || t.nodes.some(n => n.member_id === +v.m));
}
// ---- 沟通未读提醒：每个成员一条 settings KV（cmt_read:<memberId>），记录 { 任务id: 已读到的时间戳ms } ----
const CMT_READ_PREFIX = 'cmt_read:';
// 单成员游标上限取 40：既覆盖全部常用在办任务，又保证下面 value=eq.<原文> 做 CAS 时编码后的 URL 约 1KB（不撞 URL 长度上限）。
const CMT_READ_MAX_TASKS = 40;
const cmtReadKey = (mid) => CMT_READ_PREFIX + (+mid);

function parseCmtCursorMap(raw) {
  try {
    const o = JSON.parse(raw || '{}');
    if (!o || typeof o !== 'object' || Array.isArray(o)) return {};
    const out = {};
    for (const [k, val] of Object.entries(o)) {
      const tid = +k, ts = Number(val);
      if (Number.isInteger(tid) && tid > 0 && Number.isFinite(ts) && ts > 0) out[String(tid)] = ts;
    }
    return out;
  } catch { return {}; }
}

// 纯函数：只统计“别人写的、且晚于我已读游标”的评论，且只统计调用方已鉴权可见的任务集合。
// 返回 { unread: { taskId: { count, last_at, last_author, since } }, totals: { taskId: 评论总数 } }（不含评论正文，轻量）。
function computeUnreadComments(tasks, cmts, cursorMap, myId) {
  const allowed = new Set((tasks || []).map(t => +t.id));
  const unread = {}, totals = {};
  for (const c of (cmts || [])) {
    const tid = +c.task_id;
    if (!allowed.has(tid)) continue;
    totals[tid] = (totals[tid] || 0) + 1;
    if (+c.member_id === +myId) continue; // 自己写的对自己永远不算未读
    const ts = Date.parse(c.created_at) || 0;
    const cursor = cursorMap[String(tid)] || 0;
    if (ts <= cursor) continue;
    if (!unread[tid]) unread[tid] = { count: 0, last_at: c.created_at, last_author: c.author || '', since: cursor };
    unread[tid].count++;
    if (ts >= (Date.parse(unread[tid].last_at) || 0)) { unread[tid].last_at = c.created_at; unread[tid].last_author = c.author || ''; }
  }
  return { unread, totals };
}

async function getUnreadCommentsFor(v, tasks) {
  const [cmts, rows] = await Promise.all([
    getRows('comments', 'select=task_id,member_id,author,created_at').catch(() => []),
    getRows('settings', `key=eq.${encodeURIComponent(cmtReadKey(v.m))}&select=value`).catch(() => []),
  ]);
  const map = rows[0] ? parseCmtCursorMap(rows[0].value) : {};
  return computeUnreadComments(tasks, cmts, map, +v.m);
}

// 已读游标只能向前推进且封顶于 min(seen_at, 服务器当前时间)：
// 1) seen_at 由客户端传“界面实际渲染出的最新一条评论时间”，避免拉取列表后才到达的新评论被误标已读；
// 2) 单调递增 + CAS（value 原文比对）避免多端同时阅读互相回退或覆盖丢更新；支持批量单次原子合并。
async function advanceCmtCursors(memberId, updates) {
  const clean = {};
  for (const [k, val] of Object.entries(updates || {})) {
    const tid = +k, ts = Number(val);
    if (Number.isInteger(tid) && tid > 0 && Number.isFinite(ts) && ts > 0) clean[String(tid)] = Math.min(Math.max(1, Math.floor(ts)), Date.now());
  }
  const keysIn = Object.keys(clean);
  if (!keysIn.length) return { ok: true, applied: 0 };
  const key = cmtReadKey(memberId);
  for (let i = 0; i < 5; i++) {
    const rows = await getRows('settings', `key=eq.${encodeURIComponent(key)}&select=value`);
    const cur = rows[0];
    const map = cur ? parseCmtCursorMap(cur.value) : {};
    const nextMap = Object.assign({}, map);
    for (const k of keysIn) nextMap[k] = Math.max(map[k] || 0, clean[k]);
    // 裁剪最久未读的条目（按游标时间排序保留最新 N 个）
    const keys = Object.keys(nextMap);
    let trimmed = nextMap;
    if (keys.length > CMT_READ_MAX_TASKS) {
      const keep = new Set(keys.sort((a, b) => nextMap[b] - nextMap[a]).slice(0, CMT_READ_MAX_TASKS));
      trimmed = {};
      for (const k of keys) if (keep.has(k)) trimmed[k] = nextMap[k];
    }
    const value = JSON.stringify(trimmed);
    if (cur && cur.value === value) return { ok: true, applied: keysIn.length };
    if (cur) {
      const out = await patch('settings', `key=eq.${encodeURIComponent(key)}&value=eq.${encodeURIComponent(cur.value)}`, { value });
      if (out && out.length) return { ok: true, applied: keysIn.length };
    } else {
      try {
        await post('settings', [{ key, value }]);
        return { ok: true, applied: keysIn.length };
      } catch (e) { /* 并发插入撞主键：重试走 CAS 分支 */ }
    }
  }
  return { ok: false };
}
async function advanceCmtCursor(memberId, taskId, seenAtMs) {
  const r = await advanceCmtCursors(memberId, { [+taskId]: seenAtMs });
  return { ok: r.ok };
}

// ---- 审批结果未读红点：每个成员一条 settings KV（appr_seen:<memberId>，value 为时间戳 ms 字符串）----
// 首次使用先落一条“当前时间”基线（ensureApprSeenBaseline），历史已处理审批不轰炸；之后新处理结果才亮红点。
const APPR_SEEN_PREFIX = 'appr_seen:';
const apprSeenKey = (mid) => APPR_SEEN_PREFIX + (+mid);
async function readApprSeenState(memberId) {
  const rows = await getRows('settings', `key=eq.${encodeURIComponent(apprSeenKey(memberId))}&select=value`);
  return { exists: !!rows[0], ts: rows[0] ? (Number(rows[0].value) || 0) : 0 };
}
async function ensureApprSeenBaseline(memberId) {
  const st = await readApprSeenState(memberId);
  if (st.exists) return st.ts;
  const ts = Date.now();
  try { await post('settings', [{ key: apprSeenKey(memberId), value: String(ts) }]); } catch (e) { /* 并发已建 */ }
  return ts;
}
// 通用单值时间戳游标（value 为 ms 字符串）：单调递增、封顶到服务器当前时间、CAS 重试 5 次
async function advanceNumericSettingCursor(key, seenAtMs) {
  const cand = Math.min(Math.max(1, Math.floor(Number(seenAtMs) || 0)), Date.now());
  for (let i = 0; i < 5; i++) {
    const rows = await getRows('settings', `key=eq.${encodeURIComponent(key)}&select=value`);
    const cur = rows[0];
    if (cur) {
      const next = Math.max(Number(cur.value) || 0, cand);
      if (String(next) === String(cur.value)) return { ok: true };
      const out = await patch('settings', `key=eq.${encodeURIComponent(key)}&value=eq.${encodeURIComponent(cur.value)}`, { value: String(next) });
      if (out && out.length) return { ok: true };
    } else {
      try {
        await post('settings', [{ key, value: String(cand) }]);
        return { ok: true };
      } catch (e) { /* 并发插入：重试 */ }
    }
  }
  return { ok: false };
}
async function advanceApprSeenCursor(memberId, seenAtMs) {
  return advanceNumericSettingCursor(apprSeenKey(memberId), seenAtMs);
}

// ---- 新分派/改派节点提醒：assigned_at / assigned_by 记录最后一次「分派给谁」的时间与操作人 ----
// 规则：派给本人、未完成、且晚于本人游标；本人自己分派给自己的不亮红点（与评论作者豁免一致）。
// 首次 bootstrap 以当前时间落基线（ensureAssignBaseline），历史存量节点不会一次性全亮。
const ASSIGN_SEEN_PREFIX = 'node_assign:';
const assignSeenKey = (mid) => ASSIGN_SEEN_PREFIX + (+mid);
async function readAssignSeenState(memberId) {
  const rows = await getRows('settings', `key=eq.${encodeURIComponent(assignSeenKey(memberId))}&select=value`);
  return { exists: !!rows[0], ts: rows[0] ? (Number(rows[0].value) || 0) : 0 };
}
async function ensureAssignBaseline(memberId) {
  const st = await readAssignSeenState(memberId);
  if (st.exists) return st.ts;
  const ts = Date.now();
  try { await post('settings', [{ key: assignSeenKey(memberId), value: String(ts) }]); } catch (e) { /* 并发已建 */ }
  return ts;
}
async function advanceAssignCursor(memberId, seenAtMs) {
  return advanceNumericSettingCursor(assignSeenKey(memberId), seenAtMs);
}
// 纯函数：在已鉴权可见的任务集合中筛出指定成员「尚未知悉的新分派/改派未完成节点」
function computeAssignUnseen(tasks, memberId, cursorTs) {
  const unread = {}, nodesByTask = {};
  for (const t of (tasks || [])) {
    for (const n of (t.nodes || [])) {
      if (!n || n.done) continue;
      if (+n.member_id !== +memberId) continue;
      if (n.assigned_by != null && +n.assigned_by === +memberId) continue;
      const ts = n.assigned_at ? (Date.parse(n.assigned_at) || 0) : 0;
      if (ts <= cursorTs) continue;
      if (!unread[t.id]) unread[t.id] = { count: 0, last_at: n.assigned_at, since: cursorTs };
      unread[t.id].count++;
      if (ts >= (Date.parse(unread[t.id].last_at) || 0)) unread[t.id].last_at = n.assigned_at;
      (nodesByTask[t.id] = nodesByTask[t.id] || []).push(n);
    }
  }
  return { unread, nodesByTask };
}
// 任务级授权: 先确认任务存在, 再检查负责人或参与关系(负责/协作/节点成员)。
async function taskAccess(v, taskId) {
  const id = +taskId;
  if (!Number.isInteger(id) || id <= 0) return 400;
  const tasks = await getRows('tasks', `id=eq.${id}&select=id`);
  if (!tasks.length) return 404;
  if (v.role === 'boss') return 200;
  const [tm, nd] = await Promise.all([
    getRows('task_members', `task_id=eq.${id}&member_id=eq.${+v.m}&select=task_id`),
    getRows('nodes', `task_id=eq.${id}&member_id=eq.${+v.m}&select=id`),
  ]);
  return (tm.length || nd.length) ? 200 : 403;
}
function accessError(status) {
  return status === 404 ? '任务不存在' : (status === 400 ? '缺少任务 id' : '只有负责人或该任务参与者可查看或操作');
}
function full(m) { return { id: m.id, name: m.name, color: m.color, role: m.role, category: m.category, email: m.email, wechat_notify: m.wechat_notify, active: m.active !== false }; }
function brief(m) { return { id: m.id, name: m.name, color: m.color, role: m.role }; } // 隐藏他人邮箱/口令
async function bootstrapFor(v) {
  const mine = await assemble();
  const today = bjDate();
  const isBoss = v.role === 'boss';
  const allAppr = await getApprovals();
  const closingIds = new Set(allAppr.filter(a => a.status === 'pending' && a.kind === 'complete' && a.task_id).map(a => +a.task_id));
  const tasks = filterFor(mine, v).map(t => ({ ...t, closing: closingIds.has(+t.id) }));
  // 负责人/自己看得到自己的邮箱，普通成员看不到别人的邮箱
  // 负责人管理页需要看到停用成员才能恢复，因此负责人的成员列表包含全部；任务指派仍只使用启用成员。
  const allMembers = isBoss ? await getRows('members', 'order=id.asc') : mine.members;
  const members = allMembers.map(m => (isBoss || m.id === +v.m) ? full(m) : brief(m));
  const meRow = mine.members.find(m => m.id === +v.m) || {};
  const pendings = allAppr.filter(a => a.status === 'pending' && (isBoss || +a.requester_id === +v.m));
  pendings.sort((x, y) => String(y.created_at).localeCompare(String(x.created_at)));
  const approvals = pendings.slice(0, 50).map(a => apprPublic(a, isBoss));
  const [cmtUnreadRes, apprSeenTs, assignSeenTs] = await Promise.all([
    getUnreadCommentsFor(v, tasks),
    ensureApprSeenBaseline(+v.m),
    ensureAssignBaseline(+v.m),
  ]);
  const apprResultUnread = allAppr.filter(a => +a.requester_id === +v.m
    && (a.status === 'approved' || a.status === 'rejected') && a.resolved_at
    && (Date.parse(a.resolved_at) || 0) > apprSeenTs).length;
  const assignUnread = computeAssignUnseen(tasks, +v.m, assignSeenTs).unread;
  return { today, role: v.role, me: +v.m, isBoss, me_profile: { name: meRow.name, email: meRow.email || '', category: meRow.category || '' }, members, tasks, approvals, unread_comments: cmtUnreadRes.unread, appr_result_unread: apprResultUnread, assign_unread: assignUnread };
}
async function computeReminders(v, opts) {
  const mine = await assemble();
  const today = bjDate(); const warn = addDays(today, 1);
  const pool = v && v.role !== 'boss' ? mine.members.filter(m => m.id === +v.m) : mine.members;
  const allAppr = await getApprovals();
  const closingIds = new Set(allAppr.filter(a => a.status === 'pending' && a.kind === 'complete' && a.task_id).map(a => +a.task_id));
  const staleBefore = Date.now() - 24 * 3600 * 1000;
  const items = [];
  for (const m of pool) {
    const entries = [];
    const listedNodeIds = new Set();
    for (const t of mine.tasks) {
      if (t.status === 'done' || closingIds.has(+t.id)) continue;
      const involved = t.owners.includes(m.id) || t.nodes.some(n => n.member_id === m.id);
      if (!involved) continue;
      for (const n of t.nodes) {
        if (n.done || n.member_id !== m.id) continue;
        if (n.due_date && n.due_date <= warn) {
          const od = n.due_date < today;
          const tag = od ? `已逾期${diff(today, n.due_date)}天` : (n.due_date === today ? '今天截止' : '明天截止');
          listedNodeIds.add(n.id);
          entries.push({ type: 'node', cat: t.category || '任务', task: t.title, node: n.name, tag, overdue: od });
        }
      }
      // F1：主办人任务整体「今天/明天截止」也进提醒（原先只在已逾期时提醒）
      if (t.owners.includes(m.id) && t.due_date && t.due_date <= warn) {
        const od = t.due_date < today;
        const tag = od ? `整体已逾期${diff(today, t.due_date)}天` : (t.due_date === today ? '整体今天截止' : '整体明天截止');
        entries.push({ type: 'task', cat: t.category || '任务', task: t.title, tag, overdue: od });
      }
    }
    // 新分派/改派未完成节点并入每日提醒（按节点 id 与临期/逾期项去重；历史 assigned_at=NULL 的存量节点不算新派）
    const visForAssign = filterFor(mine, { role: m.role, m: m.id });
    const assignSeen = (mine.assignCursors || {})[m.id] || 0;
    const assignUnseenNodes = computeAssignUnseen(visForAssign, m.id, assignSeen).nodesByTask;
    for (const [tid, ns] of Object.entries(assignUnseenNodes)) {
      const t = mine.tasks.find(x => +x.id === +tid);
      if (!t) continue;
      for (const n of ns) {
        if (listedNodeIds.has(n.id)) continue;
        listedNodeIds.add(n.id);
        entries.push({ type: 'node', cat: t.category || '任务', task: t.title, node: n.name, tag: '新分派待处理', overdue: false });
      }
    }
    // 未读沟通并入每日提醒：复用 assemble 已取的评论元数据与 settings 游标，不新增逐人查询、不发单独邮件
    const visTasks = filterFor(mine, { role: m.role, m: m.id });
    const unreadMap = computeUnreadComments(visTasks, mine.cmtMeta || [], (mine.cmtCursors || {})[m.id] || {}, m.id).unread;
    for (const [tid, u] of Object.entries(unreadMap)) {
      const t = mine.tasks.find(x => +x.id === +tid);
      if (!t) continue;
      entries.push({ type: 'comment', cat: t.category || '任务', task: t.title, count: u.count, author: u.last_author || '同事', tag: `${u.count} 条未读沟通` });
    }
    if (m.role === 'boss') {
      const kindLabels = [['complete', '完结申请待审批'], ['publish', '发布申请待审批'], ['delete', '删除申请待审批'], ['reopen', '重开申请待审批']];
      for (const [kind, label] of kindLabels) {
        const stale = allAppr.filter(a => a.status === 'pending' && a.kind === kind && a.created_at && Date.parse(a.created_at) < staleBefore);
        if (stale.length) entries.push({ type: 'approval', cat: '审批', task: label, kind, count: stale.length, titles: stale.slice(0, 8).map(a => a.title || ('#' + a.task_id)), tag: '已超24小时', overdue: true });
      }
      // F2：逾期 ≥3 天的任务/节点汇总成一条，抄送负责人（独立类型，避免污染 24h 审批文案）
      const escList = [];
      for (const t of mine.tasks) {
        if (t.status === 'done' || closingIds.has(+t.id) || !t.due_date) continue;
        if (diff(today, t.due_date) >= 3) escList.push(t.title);
        for (const n of t.nodes) { if (!n.done && n.due_date && diff(today, n.due_date) >= 3) escList.push(t.title + '「' + n.name + '」'); }
      }
      if (escList.length) entries.push({ type: 'escalate', cat: '逾期升级', task: '逾期超过 3 天', count: escList.length, titles: escList.slice(0, 8), tag: '已超3天', overdue: true });
    }
    // F3：16:30 增量提醒只保留「新分派待处理」与未读沟通（默认不传 opts 时行为不变）
    if (opts && Array.isArray(opts.onlyKinds)) {
      const keep = new Set(opts.onlyKinds);
      const filtered = entries.filter(e => (e.type === 'comment' && keep.has('comment')) || (e.type === 'node' && e.tag === '新分派待处理' && keep.has('assign')));
      entries.length = 0; entries.push(...filtered);
    }
    if (entries.length) {
      const plain = entries.map(e => e.type === 'node'
        ? `· [${e.cat}] ${e.task}\n      「${e.node}」 — ${e.tag}`
        : e.type === 'approval'
          ? `· [${e.cat}] ${e.count} 项${e.task}已超过 24 小时：${e.titles.join('、')}`
          : e.type === 'escalate'
            ? `· [${e.cat}] ${e.count} 项${e.task}：${e.titles.join('、')}`
            : e.type === 'comment'
            ? `· [未读沟通] ${e.task} — 有 ${e.count} 条新意见（最新：${e.author}），打开工作台查看`
            : `· [${e.cat}] ${e.task} — ${e.tag}（你负责）`).join('\n\n');
      items.push({
        member_id: m.id, name: m.name, email: m.email, wechat_notify: !!m.wechat_notify, entries,
        content: `【行政后勤工作台】${m.name}，${today}。以下 ${entries.length} 项需要你跟进：\n\n${plain}\n\n────────────\n打开工作台查看：${SITE_URL}\n（对应事项处理或查看后，次日不再提醒；当天不重复发送）`
      });
    }
  }
  return { today, items };
}
async function pendingForSend(channel) {
  const ch = channel || 'email';
  // F3：extra=16:30 增量（只发新分派与未读沟通）；默认 email=08:30 全量
  const { today, items } = await computeReminders(null, ch === 'extra' ? { onlyKinds: ['assign', 'comment'] } : undefined);
  const sent = await getRows('reminders', `run_date=eq.${today}&channel=eq.${ch}&status=eq.sent&select=member_id`);
  const set = new Set(sent.map(r => String(r.member_id)));
  const isReal = e => !!e && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(e) && !/@example\.com$/i.test(e);
  // excluded：今日有待提醒条目、但没进入发送清单的人及原因（供发信器/负责人排查“今天为什么 0 封”）。
  const excluded = [];
  for (const i of items) {
    if (!isReal(i.email)) excluded.push({ member_id: i.member_id, name: i.name, reason: i.email ? '邮箱格式无效或为示例地址' : '未填写邮箱' });
    else if (set.has(String(i.member_id))) excluded.push({ member_id: i.member_id, name: i.name, reason: '今日已发送并确认' });
  }
  // F6：最近一次成功发信（供诊断面板判断“今天是不是漏发了”）；不新增端点、不补发
  let lastSent = null;
  try {
    const sr = await getRows('reminders', `channel=eq.${ch}&status=eq.sent&order=run_date.desc,created_at.desc&limit=1&select=run_date,created_at,member_id`);
    lastSent = sr && sr.length ? { run_date: sr[0].run_date, created_at: sr[0].created_at, member_id: sr[0].member_id } : null;
  } catch (e) { lastSent = null; }
  return { today, items: items.filter(i => isReal(i.email) && !set.has(String(i.member_id))), excluded, last_sent: lastSent };
}

// ---- 静态 ----
function baseHeaders(extra = {}) {
  return Object.assign({
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
  }, extra);
}
const STATIC_FILES = new Map([['/', 'index.html'], ['/index.html', 'index.html']]);
// 品牌胶囊的本机运行时配置（不入库）：存在时由服务端按需提供，缺失时保持平台默认胶囊。
function serveCapsuleConfig(res) {
  const fp = path.join(__dirname, 'capsule-config.json');
  fs.readFile(fp, (e, buf) => {
    if (e) return json(res, 200, {});
    try { return json(res, 200, JSON.parse(buf.toString('utf8'))); }
    catch { return json(res, 200, {}); }
  });
}
function serveStatic(res, urlPath) {
  const file = STATIC_FILES.get(urlPath);
  if (!file) { res.writeHead(404, baseHeaders({ 'Content-Type': 'text/plain; charset=utf-8' })); return res.end('not found'); }
  const fp = path.join(__dirname, file);
  fs.readFile(fp, (e, buf) => {
    if (e) { res.writeHead(404, baseHeaders({ 'Content-Type': 'text/plain; charset=utf-8' })); return res.end('not found'); }
    res.writeHead(200, baseHeaders({ 'Content-Type': 'text/html; charset=utf-8' })); res.end(buf);
  });
}
function readBody(req) { return new Promise(r => { let s = ''; req.on('data', c => s += c); req.on('end', () => { try { r(JSON.parse(s || '{}')); } catch { r({}); } }); }); }
function json(res, c, o) { res.writeHead(c, baseHeaders({ 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' })); res.end(JSON.stringify(o)); }

// 防双击/超时重试(内存, 单实例): 同一操作只产生一次副作用。
// 优先使用客户端 Idempotency-Key(10 分钟); 没有时对同用户同接口同 payload 的 3 秒内重试去重。
const IDEM = new Map();
function idemKey(req, v, p, b) {
  const hdr = String(req.headers['idempotency-key'] || '').trim();
  if (hdr) return `h:${v.m}:${p}:${hdr.slice(0, 200)}`;
  const digest = crypto.createHash('sha256').update(JSON.stringify(b)).digest('hex').slice(0, 32);
  return `c:${v.m}:${p}:${digest}`;
}
async function once(key, ttlMs, fn) {
  const now = Date.now();
  for (const [k, rec] of IDEM) if (rec.exp <= now) IDEM.delete(k);
  const hit = IDEM.get(key);
  if (hit) return await hit.promise;
  const rec = { exp: now + ttlMs, promise: null };
  rec.promise = (async () => fn())();
  IDEM.set(key, rec);
  try { return await rec.promise; } catch (e) { if (IDEM.get(key) === rec) IDEM.delete(key); throw e; }
}
function idemTtl(req) { return req.headers['idempotency-key'] ? 10 * 60 * 1000 : 3000; }

const server = http.createServer(async (req, res) => {
  try {
    const u = new URL(req.url, 'http://x');
    if (u.pathname === '/capsule-config.json') return serveCapsuleConfig(res);
    if (!u.pathname.startsWith('/api/')) return serveStatic(res, u.pathname);
    if (!SB_URL || !SB_KEY) return json(res, 503, { error: '数据库运行时配置尚未就绪' });
    const p = u.pathname;

    // 登录: 公开
    if (req.method === 'POST' && p === '/api/login') {
      const b = await readBody(req);
      const ip = (req.headers['x-forwarded-for'] || (req.socket && req.socket.remoteAddress) || '?').split(',')[0].trim();
      const rkey = ip + '|' + (b.name || '');
      if (isThrottled(rkey)) return json(res, 429, { error: '尝试过于频繁，请 1 分钟后再试' });
      const ms = await getRows('members', `name=eq.${encodeURIComponent(b.name || '')}&active=eq.true`);
      const m = ms[0];
      if (!m || !b.code) { bumpFail(rkey); return json(res, 401, { error: '姓名或口令不正确' }); }
      let ok = false, migrate = false;
      let pwdHash = m.code_hash || '';
      if (m.code_hash) ok = verifyPwd(b.code, m.code_hash);
      else if (m.code != null && String(b.code) === String(m.code)) { ok = true; migrate = true; }
      if (!ok) { bumpFail(rkey); return json(res, 401, { error: '姓名或口令不正确' }); }
      rateClear(rkey);
      if (migrate) { pwdHash = hashPwd(b.code); await patch('members', `id=eq.${m.id}`, { code_hash: pwdHash, code: null }); }
      const token = await signToken({ m: m.id, role: m.role, n: m.name, e: Date.now() + TOKEN_TTL, cv: await credentialVersion(pwdHash) });
      return json(res, 200, { token, user: { id: m.id, name: m.name, role: m.role } });
    }

    // 退出: 调用即吊销当前令牌(即使已失效/重复调用也返回成功)。
    if (req.method === 'POST' && p === '/api/logout') {
      const token = readToken(req);
      if (token) {
        try { const pld = await verifyToken(token); if (pld) await revokeToken(token, pld.e); } catch (e) { console.error('[logout]', e && e.message || e); }
      }
      return json(res, 200, { ok: true });
    }

    const v = await viewer(req);
    if (!v) return json(res, 401, { error: '未登录' });
    const isBoss = v.role === 'boss';

    // 编辑软锁：负责人或任务主办人可进入完整任务编辑；其他人仍只读。
    if (req.method === 'POST' && p === '/api/task/lock') {
      const b = await readBody(req); const id = +b.task_id;
      if (!id) return json(res, 400, { error: '缺少任务 id' });
      const acc = await taskAccess(v, id);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      if (!(await canEditTask(v, id))) return json(res, 403, { error: '仅负责人或任务主办人可编辑任务' });
      const got = await acquireTaskLock(v, id);
      if (!got.ok) return json(res, 423, { error: '该任务正在被 ' + ((got.lock && got.lock.holder_name) || '其他成员') + ' 编辑，请稍后再试', code: 'LOCKED', lock: lockSummary(got.lock) });
      return json(res, 200, { ok: true, token: got.lock.token, lock: lockSummary(got.lock), expires_at: +got.lock.expires_at });
    }
    if (req.method === 'POST' && p === '/api/task/lock/heartbeat') {
      const b = await readBody(req); const id = +b.task_id; const token = String(b.token || '');
      if (!id || !token) return json(res, 400, { error: '缺少任务 id 或锁 token' });
      if (!(await canEditTask(v, id))) return json(res, 403, { error: '仅负责人或任务主办人可编辑任务' });
      const got = await heartbeatTaskLock(v, id, token);
      if (!got.ok) return json(res, 409, { error: '编辑权已失效（超时或已被负责人释放），请关闭后重新打开任务', code: 'LOCK_LOST' });
      return json(res, 200, { ok: true, lock: lockSummary(got.lock), expires_at: +got.lock.expires_at });
    }
    if (req.method === 'POST' && p === '/api/task/lock/release') {
      const b = await readBody(req); const id = +b.task_id; const token = String(b.token || '');
      if (!id || !token) return json(res, 400, { error: '缺少任务 id 或锁 token' });
      if (!(await canEditTask(v, id))) return json(res, 403, { error: '仅负责人或任务主办人可编辑任务' });
      await releaseTaskLock(id, token);
      return json(res, 200, { ok: true });
    }
    if (req.method === 'POST' && p === '/api/task/lock/force') {
      if (!isBoss) return json(res, 403, { error: '仅负责人可释放编辑锁' });
      const b = await readBody(req); const id = +b.task_id;
      if (!id) return json(res, 400, { error: '缺少任务 id' });
      const acc = await taskAccess(v, id);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      const active = await readTaskLock(id);
      if (active) {
        await releaseTaskLock(id, active.token);
        await logActivity(id, +v.m, v.n, '强制释放编辑锁（原编辑人：' + (active.holder_name || '未知') + '）');
      }
      return json(res, 200, { ok: true, released: lockSummary(active) });
    }

    if (req.method === 'GET' && p === '/api/bootstrap') return json(res, 200, await bootstrapFor(v));
    if (req.method === 'POST' && p === '/api/me/update') {
      const b = await readBody(req);
      const upd = {};
      if (typeof b.email === 'string') {
        const e = b.email.trim();
        if (e && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(e)) return json(res, 400, { error: '邮箱格式不正确' });
        upd.email = e || null;
      }
      if (typeof b.code === 'string' && b.code.trim()) { upd.code_hash = hashPwd(b.code.trim()); upd.code = null; }
      if (!Object.keys(upd).length) return json(res, 400, { error: '无更新内容' });
      await patch('members', `id=eq.${+v.m}`, upd); // 只能改自己
      return json(res, 200, { ok: true });
    }
    if (req.method === 'GET' && p === '/api/reminders/preview') return json(res, 200, await computeReminders(v));
    // F5：上周工作周报（仅负责人；复用 assemble 的内存数据，不新增数据库查询）
    if (req.method === 'GET' && p === '/api/report/weekly') {
      if (!isBoss) return json(res, 403, { error: '仅负责人可看周报' });
      const mine = await assemble();
      const today = bjDate();
      const wd = new Date(today + 'T00:00:00Z').getUTCDay();          // 0=周日
      const backToMon = (wd + 6) % 7;                                   // 距本周一的天数
      const thisMon = addDays(today, -backToMon);
      const from = addDays(thisMon, -7), to = addDays(thisMon, -1);
      const nextMon = thisMon, nextSun = addDays(thisMon, 6);
      const dayOf = ts => (ts ? String(ts).slice(0, 10) : '');
      const done = mine.tasks.filter(t => t.status === 'done' && dayOf(t.completed_at) >= from && dayOf(t.completed_at) <= to)
        .map(t => ({ title: t.title, completed_at: t.completed_at }));
      const open = mine.tasks.filter(t => t.status !== 'done');
      const overdue = open.filter(t => t.due_date && t.due_date < today).map(t => ({ title: t.title, due_date: t.due_date }));
      const dueNext = open.filter(t => t.due_date && t.due_date >= nextMon && t.due_date <= nextSun).map(t => ({ title: t.title, due_date: t.due_date }));
      return json(res, 200, { from, to, done, overdue, due_next_week: dueNext, counts: { done: done.length, overdue: overdue.length, due_next_week: dueNext.length } });
    }
    if (req.method === 'GET' && p === '/api/pending') { if (!isBoss) return json(res, 403, { error: '仅负责人可取全量待发送' });
      // F3：?channel=email|extra（默认 email）；非法值直接 400，避免写坏幂等键
      const chRaw = new URL(req.url, 'http://x').searchParams.get('channel');
      const ch = chRaw === null || chRaw === '' ? 'email' : chRaw;
      if (!['email', 'extra'].includes(ch)) return json(res, 400, { error: 'channel 非法' });
      return json(res, 200, await pendingForSend(ch)); }
    if (req.method === 'POST' && p === '/api/confirm') { if (!isBoss) return json(res, 403, { error: '仅负责人' }); const b = await readBody(req); const run_date = bjDate(); await post('reminders', [{ member_id: b.member_id, run_date, channel: b.channel || 'email', status: b.status || 'sent' }], { prefer: 'resolution=merge-duplicates' }); return json(res, 200, { ok: true }); }
    if (req.method === 'POST' && p === '/api/confirm/reset') {
      if (!isBoss) return json(res, 403, { error: '仅负责人可重置' });
      const run_date = bjDate();
      await del('reminders', `run_date=eq.${run_date}&channel=eq.email`);
      return json(res, 200, { ok: true, run_date });
    }
    if (req.method === 'POST' && p === '/api/node/toggle') {
      const b = await readBody(req);
      const nds = await getRows('nodes', `id=eq.${b.id}`);
      if (!nds[0]) return json(res, 404, { error: '节点不存在' });
      if (!isBoss && nds[0].member_id !== +v.m) return json(res, 403, { error: '只能操作自己的节点' });
      // P1-1：重开已完结任务里的节点，非负责人须负责人审批，不得单方面把任务退回。
      if (b.done === false && !isBoss) {
        const tr = (await getRows('tasks', `id=eq.${+nds[0].task_id}&select=id,title,status`))[0];
        if (tr && tr.status === 'done' && !(await isTaskOwner(v, tr.id))) {
          const dup = (await getApprovals()).find(a => a.kind === 'reopen' && a.status === 'pending' && +a.task_id === +tr.id && +a.requester_id === +v.m);
          if (dup) return json(res, 200, { ok: true, pending: true, kind: 'reopen', approval_id: dup.id, dup: true });
          const a = await createTaskApproval(v, 'reopen', tr, null, { node_id: +nds[0].id, node_name: nds[0].name, status: 'doing' });
          await logActivity(tr.id, +v.m, v.n, '申请重开已完结任务（节点：' + nds[0].name + '），待负责人审批');
          return json(res, 200, { ok: true, pending: true, kind: 'reopen', approval_id: a.id });
        }
      }
      const lk = await beginTaskWrite(v, nds[0].task_id, b.lock_token);
      if (lk.error) return json(res, lk.error.status, lk.error.body);
      try {
        // 本人/负责人手动勾选或重开节点：清除“负责人代完结”标记，避免误标来源
        const upd = (await patch('nodes', `id=eq.${b.id}`, { done: !!b.done, done_at: b.done ? new Date().toISOString() : null, closed_via: null }))[0];
        logActivity(nds[0].task_id, +v.m, v.n, (b.done ? '完成节点：' : '重开节点：') + nds[0].name);
        const sync = await syncTaskAfterNodeToggle(v, nds[0].task_id, !!b.done);
        return json(res, 200, { ...upd, task_status: sync.status, pending: !!sync.pending, approval_id: sync.approval_id || null, kind: sync.kind || null });
      } finally {
        if (!lk.external) await lk.release();
      }
    }
    if (req.method === 'POST' && p === '/api/member/add') { if (!isBoss) return json(res, 403, { error: '仅负责人可加人' }); const b = await readBody(req); if (!b.name) return json(res, 400, { error: 'name required' }); const code = b.code || ('CODE' + Math.floor(Math.random() * 1e6));
    // F8：微信通道暂未启用，字段保留但强制写 false，避免前端旧值或手工调用写入脏数据
    const m = (await post('members', [{ name: b.name, email: b.email || null, category: b.category || null, color: b.color || '#4f7cff', role: b.role || 'member', wechat_notify: false, code: null, code_hash: hashPwd(code) }], { prefer: 'return=representation' }))[0]; if (!m || !m.id) return json(res, 500, { error: '成员创建失败' }); return json(res, 200, { ...m, code }); }
    if (req.method === 'POST' && p === '/api/task/add') {
      // 人人可发起：只涉本人直接发布；涉及他人转负责人审批；负责人始终直接发布。
      const b = await readBody(req);
      if (!b.title || !String(b.title).trim()) return json(res, 400, { error: '请填写任务标题' });
      if (b.priority && !PRIORITIES.includes(b.priority)) return json(res, 400, { error: '优先级只能是高/中/低' });
      const result = await once(idemKey(req, v, p, b), idemTtl(req), async () => {
        const d = buildDraft(b, v);
        if (isBoss || !draftInvolvesOthers(d, +v.m)) return { ok: true, task_id: await persistDraft(v, d) };
        const a = await createTaskApproval(v, 'publish', null, d);
        return { ok: true, pending: true, approval_id: a.id };
      });
      return json(res, 200, result);
    }
    if (req.method === 'POST' && p === '/api/task/delete') {
      // 本人 solo 任务可直接删；涉他人或他人主办 → 主办人提交删除申请，负责人审批。
      const b = await readBody(req); const id = +b.id; if (!id) return json(res, 400, { error: '缺少 id' });
      const acc = await taskAccess(v, id);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      if (!isBoss) {
        const mine = await assemble();
        const t = mine.tasks.find(x => +x.id === id);
        if (!t) return json(res, 404, { error: '任务不存在' });
        if (!taskSolo(t, +v.m)) {
          if (!(t.owners || []).includes(+v.m)) return json(res, 403, { error: '只有主办人或负责人可删除任务' });
          const dup = (await getApprovals()).find(a => a.kind === 'delete' && a.status === 'pending' && +a.task_id === id && +a.requester_id === +v.m);
          if (dup) return json(res, 200, { ok: true, pending: true, approval_id: dup.id, dup: true });
          const a = await createTaskApproval(v, 'delete', t);
          return json(res, 200, { ok: true, pending: true, approval_id: a.id });
        }
      }
      const lk = await beginTaskWrite(v, id, b.lock_token);
      if (lk.error) return json(res, lk.error.status, lk.error.body);
      try {
        await purgeTask(id);
        return json(res, 200, { ok: true });
      } finally {
        if (!lk.external) await lk.release();
      }
    }
    if (req.method === 'POST' && p === '/api/task/update') {
      const b = await readBody(req); const id = +b.id; if (!id) return json(res, 400, { error: '缺少任务 id' });
      const acc = await taskAccess(v, id);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      if (!(await canEditTask(v, id))) return json(res, 403, { error: '仅负责人或任务主办人可编辑任务' });
      if (!isBoss) {
        const deny = await memberRelationGuard(v, id, b);
        if (deny) return json(res, 403, { error: deny });
      }
      if (b.priority && !PRIORITIES.includes(b.priority)) return json(res, 400, { error: '优先级只能是高/中/低' });
      const lk = await beginTaskWrite(v, id, b.lock_token);
      if (lk.error) return json(res, lk.error.status, lk.error.body);
      let saved = false;
      try {
      const curTask = (await getRows('tasks', `id=eq.${id}&select=id,status,completed_at`))[0] || {};
      const upd = {};
      if (typeof b.title === 'string' && b.title.trim()) upd.title = b.title.trim();
      if (b.category != null) upd.category = b.category;
      if (b.priority) upd.priority = b.priority;
      if ('due_date' in b) upd.due_date = b.due_date || null;
      // 状态：负责人可任意修改；主办人可推进到待开始/进行中/待验收，也可把已完成退回重开；
      // 直接改为「已完成」时若任务仍涉及他人，须走完结审批（不能借编辑表单绕过）。
      let deferDone = false;
      if (b.status) {
        if (isBoss) upd.status = b.status;
        else if (b.status === 'done') {
          if (curTask.status !== 'done') deferDone = true;
        } else upd.status = b.status;
      }
      if (upd.status === 'done' && curTask.status !== 'done') upd.completed_at = new Date().toISOString();
      if (upd.status && upd.status !== 'done' && curTask.status === 'done') upd.completed_at = null;
      if (typeof b.description === 'string') upd.description = b.description.trim() || null;
      if (Array.isArray(b.links)) upd.links = b.links.map(x => ({ name: String((x && x.name) || '').slice(0, 80), url: String((x && x.url) || '').trim().slice(0, 500) })).filter(x => x.url && /^https?:\/\//i.test(x.url));
      if (Object.keys(upd).length) await patch('tasks', `id=eq.${id}`, upd);
      if (upd.status === 'done') await closePendingComplete(id, 'approved', isBoss ? '负责人直接编辑完结' : '主办人直接编辑完结', v.n || '');
      if (Array.isArray(b.owners) || Array.isArray(b.collaborators)) {
        const owners = Array.isArray(b.owners)
          ? b.owners.map(Number).filter(Boolean)
          : (await getRows('task_members', `task_id=eq.${id}&is_owner=eq.true&select=member_id`)).map(x => +x.member_id);
        const curCollab = Array.isArray(b.collaborators)
          ? b.collaborators.map(Number).filter(Boolean)
          : (await getRows('task_members', `task_id=eq.${id}&is_owner=eq.false&select=member_id`)).map(x => +x.member_id);
        const collab = curCollab.filter(x => !owners.includes(x));
        await del('task_members', `task_id=eq.${id}`);
        const rows = [...owners.map(m => ({ task_id: id, member_id: m, is_owner: true })), ...collab.map(m => ({ task_id: id, member_id: m, is_owner: false }))];
        if (rows.length) await post('task_members', rows, { prefer: 'resolution=merge-duplicates' });
        if (!b.ttype) await patch('tasks', `id=eq.${id}`, { ttype: owners.length + collab.length > 1 ? 'collab' : 'independent' });
        else await patch('tasks', `id=eq.${id}`, { ttype: b.ttype });
      }
      if (Array.isArray(b.nodes)) {
        const nowIso = new Date().toISOString();
        const oldNodes = await getRows('nodes', `task_id=eq.${id}&select=id,member_id`);
        const oldMemById = {};
        for (const on of oldNodes) oldMemById[+on.id] = on.member_id == null ? null : +on.member_id;
        for (const nid of (b.node_delete || []).map(Number).filter(Boolean)) await del('nodes', `id=eq.${nid}`);
        for (const n of b.nodes) {
          if (!n || !String(n.name || '').trim()) continue;
          if (n.id) {
            const nextM = n.member_id ? +n.member_id : null;
            const nPatch = { name: n.name.trim(), member_id: n.member_id || null, due_date: n.due_date || null, done: !!n.done };
            if (!n.done) nPatch.closed_via = null; // 编辑中取消勾选时同步清标记；保持勾选则不动原标记
            // 仅新出现或换执行人时推进分派时间；只改名称/截止日期不重新骚扰执行人
            if (!Object.prototype.hasOwnProperty.call(oldMemById, +n.id) || oldMemById[+n.id] !== nextM) {
              if (nextM) { nPatch.assigned_at = nowIso; nPatch.assigned_by = +v.m; }
            }
            await patch('nodes', `id=eq.${+n.id}`, nPatch);
          }
          else await post('nodes', [{ task_id: id, name: n.name.trim(), member_id: n.member_id || null, due_date: n.due_date || null, done: false, assigned_at: nowIso, assigned_by: +v.m }]);
        }
      }
      let pending = null;
      if (deferDone) {
        const mine = await assemble();
        const t = mine.tasks.find(x => +x.id === id);
        if (t && taskSolo(t, +v.m)) {
          await patch('tasks', `id=eq.${id}`, { status: 'done', completed_at: new Date().toISOString() });
          await closePendingComplete(id, 'approved', '任务已由主办人直接完结', v.n || '');
          logActivity(id, +v.m, v.n, '编辑任务并完结');
        } else if (t) {
          const dup = (await getApprovals()).find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === id);
          if (dup) pending = { kind: 'complete', approval_id: dup.id, dup: true };
          else {
            const a = await createTaskApproval(v, 'complete', t);
            pending = { kind: 'complete', approval_id: a.id };
          }
          logActivity(id, +v.m, v.n, '编辑任务；提交完结申请（待负责人审批）');
        } else {
          logActivity(id, +v.m, v.n, '编辑任务');
        }
      } else {
        logActivity(id, +v.m, v.n, '编辑任务');
      }
      saved = true;
      return json(res, 200, Object.assign({ ok: true }, pending ? { pending: true, kind: pending.kind, approval_id: pending.approval_id, dup: !!pending.dup } : {}));
      } finally {
        if (saved || !lk.external) await lk.release();
      }
    }
    if (req.method === 'POST' && p === '/api/member/update') {
      if (!isBoss) return json(res, 403, { error: '仅负责人可管理成员' });
      const b = await readBody(req); const id = +b.member_id; if (!id) return json(res, 400, { error: '缺少成员 id' });
      const target = (await getRows('members', `id=eq.${id}&select=id,role,active`))[0];
      if (!target) return json(res, 404, { error: '成员不存在' });
      const upd = {};
      if (b.email != null) { const e = String(b.email).trim(); if (e && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(e)) return json(res, 400, { error: '邮箱格式不正确' }); upd.email = e || null; }
      if (b.code && String(b.code).trim()) { upd.code_hash = hashPwd(String(b.code).trim()); upd.code = null; }
      if (b.category != null) upd.category = b.category;
      if (b.role === 'boss' || b.role === 'member') { if (id === +v.m && b.role === 'member') return json(res, 400, { error: '不能降低自己的角色' }); upd.role = b.role; }
      if (typeof b.active === 'boolean') upd.active = b.active;
      if (!Object.keys(upd).length) return json(res, 400, { error: '无更新内容' });
      const removesBoss = target.role === 'boss' && target.active !== false
        && ((upd.role && upd.role !== 'boss') || upd.active === false);
      if (removesBoss) {
        const bosses = await getRows('members', 'role=eq.boss&active=eq.true&select=id');
        if (bosses.filter(x => +x.id !== id).length === 0) return json(res, 400, { error: '至少保留一名启用的负责人' });
      }
      await patch('members', `id=eq.${id}`, upd);
      return json(res, 200, { ok: true });
    }
    if (req.method === 'POST' && p === '/api/task/pin') {
      if (!isBoss) return json(res, 403, { error: '仅负责人可置顶任务' });
      const b = await readBody(req); const id = +b.id; if (!id) return json(res, 400, { error: '缺少任务 id' });
      const acc = await taskAccess(v, id);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      const lk = await beginTaskWrite(v, id, b.lock_token);
      if (lk.error) return json(res, lk.error.status, lk.error.body);
      try {
        await patch('tasks', `id=eq.${id}`, { pinned: !!b.pinned });
        logActivity(id, +v.m, v.n, b.pinned ? '置顶任务' : '取消置顶');
        return json(res, 200, { ok: true, pinned: !!b.pinned });
      } finally {
        if (!lk.external) await lk.release();
      }
    }
    if (req.method === 'GET' && p === '/api/comments/unread') {
      // 轻量轮询接口：同步未读沟通计数、评论总数与审批结果未读数（不拉评论正文）
      const [mine, apprSeen, allAppr, assignSeen] = await Promise.all([assemble(), readApprSeenState(+v.m), getApprovals(), readAssignSeenState(+v.m)]);
      const vis = filterFor(mine, v);
      const r = await getUnreadCommentsFor(v, vis);
      r.appr_result_unread = apprSeen.exists
        ? allAppr.filter(a => +a.requester_id === +v.m && (a.status === 'approved' || a.status === 'rejected') && a.resolved_at && (Date.parse(a.resolved_at) || 0) > apprSeen.ts).length
        : 0;
      r.assign_unread = assignSeen.exists ? computeAssignUnseen(vis, +v.m, assignSeen.ts).unread : {};
      return json(res, 200, r);
    }
    if (req.method === 'POST' && p === '/api/comment/read') {
      const b = await readBody(req); const tid = +b.task_id;
      if (!Number.isInteger(tid) || tid <= 0) return json(res, 400, { error: '缺少有效 task_id' });
      const seenAt = Number(b.seen_at);
      if (!Number.isFinite(seenAt) || seenAt <= 0) return json(res, 400, { error: '缺少有效 seen_at' });
      const acc = await taskAccess(v, tid);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      const r = await advanceCmtCursor(v.m, tid, seenAt);
      if (!r.ok) return json(res, 409, { error: '已读标记并发冲突，请稍后刷新' });
      return json(res, 200, { ok: true });
    }
    if (req.method === 'POST' && p === '/api/comment/read-all') {
      // 全部标为已读：前端传各未读事项「当前展示的最新评论时间」，批量单次 CAS 合并，越权任务直接忽略
      const b = await readBody(req);
      if (!Array.isArray(b.items) || b.items.length > 100) return json(res, 400, { error: 'items 必须为不超过 100 项的数组' });
      const mine = await assemble();
      const allowed = new Set(filterFor(mine, v).map(t => +t.id));
      const updates = {};
      for (const it of b.items) {
        const tid = +(it && it.task_id), ts = Number(it && it.seen_at);
        if (allowed.has(tid) && Number.isFinite(ts) && ts > 0) updates[String(tid)] = ts;
      }
      const r = await advanceCmtCursors(v.m, updates);
      if (!r.ok) return json(res, 409, { error: '并发冲突，请稍后刷新' });
      return json(res, 200, { ok: true, updated: Object.keys(updates).length });
    }
    if (req.method === 'POST' && p === '/api/node-assign/read') {
      const b = await readBody(req); const tid = +b.task_id;
      if (!Number.isInteger(tid) || tid <= 0) return json(res, 400, { error: '缺少有效 task_id' });
      const seenAt = Number(b.seen_at);
      if (!Number.isFinite(seenAt) || seenAt <= 0) return json(res, 400, { error: '缺少有效 seen_at' });
      const acc = await taskAccess(v, tid);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      const r = await advanceAssignCursor(+v.m, seenAt);
      if (!r.ok) return json(res, 409, { error: '并发冲突，请稍后刷新' });
      return json(res, 200, { ok: true });
    }
    if (req.method === 'POST' && p === '/api/approvals/mark-seen') {
      // 审批结果红点标已读：monotonic 游标 + CAS，防并发回退
      const b = await readBody(req); const seenAt = Number(b.seen_at);
      if (!Number.isFinite(seenAt) || seenAt <= 0) return json(res, 400, { error: '缺少有效 seen_at' });
      const r = await advanceApprSeenCursor(+v.m, seenAt);
      if (!r.ok) return json(res, 409, { error: '并发冲突，请稍后刷新' });
      return json(res, 200, { ok: true });
    }
    if (req.method === 'GET' && p === '/api/comments') {
      const tid = +u.searchParams.get('task_id'); if (!tid) return json(res, 400, { error: '缺少 task_id' });
      const acc = await taskAccess(v, tid);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      const rows = await getRows('comments', `task_id=eq.${tid}&order=created_at.asc&select=*`);
      return json(res, 200, rows);
    }
    if (req.method === 'POST' && p === '/api/comment') {
      const b = await readBody(req); const tid = +b.task_id; const body = String(b.body || '').trim();
      if (!tid || !body) return json(res, 400, { error: '请填写内容' });
      const acc = await taskAccess(v, tid);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      const row = await once(idemKey(req, v, p, b), idemTtl(req), async () => {
        const ms = await getRows('members', `id=eq.${+v.m}&select=name`);
        const author = (ms[0] && ms[0].name) || '';
        const created = (await post('comments', [{ task_id: tid, member_id: +v.m, author, body: body.slice(0, 2000) }], { prefer: 'return=representation' }))[0];
        // 发评论的人自然已读过当前内容：把自己的已读游标推进到刚发出的这条评论时间
        try { await advanceCmtCursor(v.m, tid, Date.parse(created && created.created_at) || Date.now()); } catch (_) {}
        await logActivity(tid, +v.m, v.n, '新增沟通记录');
        return created;
      });
      return json(res, 200, row);
    }
    if (req.method === 'POST' && p === '/api/comment/delete') {
      const b = await readBody(req); const cid = +b.id; if (!cid) return json(res, 400, { error: '缺少 id' });
      const rows = await getRows('comments', `id=eq.${cid}&select=member_id`);
      if (!rows[0]) return json(res, 404, { error: '评论不存在' });
      if (!isBoss && rows[0].member_id !== +v.m) return json(res, 403, { error: '只能删除自己的评论' });
      await del('comments', `id=eq.${cid}`);
      return json(res, 200, { ok: true });
    }
    if (req.method === 'POST' && p === '/api/task/priority') {
      const b = await readBody(req); const id = +b.id; const pr = b.priority;
      if (!id || !PRIORITIES.includes(pr)) return json(res, 400, { error: '参数不正确：优先级只能是高/中/低' });
      const acc = await taskAccess(v, id);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      if (!(await canSetPriority(v, id))) return json(res, 403, { error: '只有主办人或负责人可以调整优先级' });
      const lk = await beginTaskWrite(v, id, b.lock_token);
      if (lk.error) return json(res, lk.error.status, lk.error.body);
      try {
        await patch('tasks', `id=eq.${id}`, { priority: pr });
        logActivity(id, +v.m, v.n, '调整优先级为「' + pr + '」');
        return json(res, 200, { ok: true, priority: pr });
      } finally {
        if (!lk.external) await lk.release();
      }
    }
    if (req.method === 'POST' && p === '/api/task/status') {
      const b = await readBody(req); const id = +b.id; const st = b.status;
      if (!id || !['todo', 'doing', 'review', 'done'].includes(st)) return json(res, 400, { error: '参数不正确' });
      const acc = await taskAccess(v, id);
      if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      const cur = (await getRows('tasks', `id=eq.${id}&select=id,title,status,completed_at`))[0];
      if (!cur) return json(res, 404, { error: '任务不存在' });
      if (cur.status === 'done' && st === 'done') return json(res, 200, { ok: true, status: 'done' });
      // P1-1：已完结任务退回（重开），非负责人须负责人审批。
      if (cur.status === 'done' && st !== 'done' && !isBoss && !(await isTaskOwner(v, id))) {
        const dup = (await getApprovals()).find(a => a.kind === 'reopen' && a.status === 'pending' && +a.task_id === id && +a.requester_id === +v.m);
        if (dup) return json(res, 200, { ok: true, pending: true, kind: 'reopen', approval_id: dup.id, dup: true });
        const a = await createTaskApproval(v, 'reopen', cur, null, { status: st });
        await logActivity(id, +v.m, v.n, '申请重开已完结任务（目标状态：' + st + '），待负责人审批');
        return json(res, 200, { ok: true, pending: true, kind: 'reopen', approval_id: a.id });
      }
      // 完结他人协作中的任务须负责人审批；本人 solo 或负责人可直接完结。推进中状态(待开始/进行中/待验收)不受限。
      if (st === 'done' && !isBoss) {
        const mine = await assemble();
        const t = mine.tasks.find(x => +x.id === id);
        if (!t) return json(res, 404, { error: '任务不存在' });
        if (!taskSolo(t, +v.m)) {
          if (!(t.owners || []).includes(+v.m)) return json(res, 403, { error: '只有主办人或负责人可完结任务' });
          const dup = (await getApprovals()).find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === id);
          if (dup) return json(res, 200, { ok: true, pending: true, approval_id: dup.id, dup: true });
          const a = await createTaskApproval(v, 'complete', t);
          return json(res, 200, { ok: true, pending: true, approval_id: a.id });
        }
      }
      const lk = await beginTaskWrite(v, id, b.lock_token);
      if (lk.error) return json(res, lk.error.status, lk.error.body);
      try {
        const fresh = (await getRows('tasks', `id=eq.${id}&select=id,status,completed_at`))[0] || cur;
        const upd = { status: st };
        if (st === 'done' && fresh.status !== 'done') upd.completed_at = new Date().toISOString();
        if (st !== 'done' && fresh.status === 'done') upd.completed_at = null;
        await patch('tasks', `id=eq.${id}`, upd);
        logActivity(id, +v.m, v.n, '状态改为「' + st + '」');
        if (st === 'done') await closePendingComplete(id, 'approved', '任务已直接完结', v.n || '');
        return json(res, 200, { ok: true, status: st });
      } finally {
        if (!lk.external) await lk.release();
      }
    }
    if (req.method === 'POST' && p === '/api/task/forceClose') {
      // 负责人直接完结：把剩余未勾选节点视为完成并归档（仅负责人）。
      if (!isBoss) return json(res, 403, { error: '仅负责人可直接完结' });
      const b = await readBody(req); const id = +b.id; if (!id) return json(res, 400, { error: '缺少任务 id' });
      const cur = (await getRows('tasks', `id=eq.${id}&select=id,title,status`))[0];
      if (!cur) return json(res, 404, { error: '任务不存在' });
      if (cur.status === 'done') return json(res, 200, { ok: true, status: 'done', closed_nodes: 0 });
      const lk = await beginTaskWrite(v, id, b.lock_token);
      if (lk.error) return json(res, lk.error.status, lk.error.body);
      try {
        const nodes = await getRows('nodes', `task_id=eq.${id}`);
        const undone = nodes.filter(n => !n.done);
        for (const n of undone) await patch('nodes', `id=eq.${n.id}`, { done: true, done_at: new Date().toISOString(), closed_via: 'boss_force' });
        await patch('tasks', `id=eq.${id}`, { status: 'done', completed_at: new Date().toISOString() });
        await logActivity(id, +v.m, v.n, undone.length ? '负责人直接完结：' + undone.length + ' 个未勾选节点视为完成' : '负责人直接完结任务');
        await closePendingComplete(id, 'approved', '负责人直接完结', v.n || '');
        return json(res, 200, { ok: true, status: 'done', closed_nodes: undone.length });
      } finally {
        if (!lk.external) await lk.release();
      }
    }
    if (req.method === 'GET' && p === '/api/approvals') {
      const all = await getApprovals();
      const scope = isBoss ? all : all.filter(a => +a.requester_id === +v.m);
      scope.sort((x, y) => ((x.status === 'pending' ? 0 : 1) - (y.status === 'pending' ? 0 : 1)) || String(y.created_at).localeCompare(String(x.created_at)));
      return json(res, 200, scope.slice(0, 100).map(a => apprPublic(a, isBoss)));
    }
    if (req.method === 'POST' && p === '/api/approval/resolve') {
      if (!isBoss) return json(res, 403, { error: '仅负责人可审核' });
      const b = await readBody(req);
      const rec = await findAppr(String(b.id || ''));
      if (!rec || !rec.data) return json(res, 404, { error: '申请不存在' });
      const a = rec.data;
      if (a.status !== 'pending') return json(res, 409, { error: '该申请已处理，请刷新查看最新状态' });
      const stamp = { status: '', note: String(b.note || '').slice(0, 300) || null, resolved_at: new Date().toISOString(), resolved_by: v.n || '' };
      if (b.action === 'reject') {
        stamp.status = 'rejected';
        const done = await casAppr(rec, { ...a, ...stamp });
        if (!done) return json(res, 409, { error: '该申请已被处理，请刷新' });
        return json(res, 200, { ok: true, status: 'rejected' });
      }
      if (b.action !== 'approve') return json(res, 400, { error: 'action 只能是 approve/reject' });
      if (a.kind === 'publish') {
        const d = a.payload;
        if (!d || !d.title) return json(res, 409, { error: '申请内容缺失，请驳回后让申请人重新提交' });
        const task_id = await persistDraft({ m: a.requester_id, n: a.requester_name }, d, '发起任务：' + d.title + '（审核人：' + (v.n || '负责人') + '）');
        stamp.status = 'approved';
        stamp.task_id = task_id;
        const done = await casAppr(rec, { ...a, ...stamp });
        if (!done) return json(res, 409, { error: '该申请已被处理，请刷新' });
        return json(res, 200, { ok: true, status: 'approved', task_id });
      }
      const tid = +a.task_id;
      const exists = tid ? await getRows('tasks', `id=eq.${tid}&select=id`) : [];
      if (!exists.length) {
        stamp.status = 'rejected'; stamp.note = '关联任务已不存在';
        await casAppr(rec, { ...a, ...stamp });
        return json(res, 409, { error: '关联任务已不存在，申请已关闭' });
      }
      if (a.kind === 'delete') {
        await purgeTask(tid);
        stamp.status = 'approved';
        await casAppr(rec, { ...a, ...stamp }); // 记录可能随任务清理，忽略失败
        return json(res, 200, { ok: true, status: 'approved' });
      }
      if (a.kind === 'complete') {
        const lk = await beginTaskWrite(v, tid, b.lock_token);
        if (lk.error) return json(res, lk.error.status, lk.error.body);
        try {
          const freshRec = await findAppr(a.id);
          if (!freshRec || !freshRec.data || freshRec.data.status !== 'pending') return json(res, 409, { error: '该申请已处理，请刷新' });
          const freshTask = (await getRows('tasks', `id=eq.${tid}&select=id,status,completed_at`))[0];
          if (!freshTask) { stamp.status = 'rejected'; stamp.note = '关联任务已不存在'; await casAppr(rec, { ...a, ...stamp }); return json(res, 409, { error: '关联任务已不存在，申请已关闭' }); }
          if (freshTask.status === 'done') {
            stamp.status = 'approved'; stamp.note = stamp.note || '任务已完成';
            const done = await casAppr(rec, { ...a, ...stamp });
            if (!done) return json(res, 409, { error: '该申请已被处理，请刷新' });
            return json(res, 200, { ok: true, status: 'approved', task_status: 'done' });
          }
          // P1-2：写锁内复核全部节点是否仍为已完成，防止审批期间节点被重开导致误归档。
          const nds = await getRows('nodes', `task_id=eq.${tid}&order=id.asc`);
          if (!nds.every(n => !!n.done)) {
            stamp.status = 'invalid'; stamp.note = '节点未全部完成，申请失效';
            await casAppr(rec, { ...a, ...stamp });
            return json(res, 409, { error: '节点尚未全部完成，完结申请已失效，请刷新后重试', code: 'NODES_NOT_DONE' });
          }
          await patch('tasks', `id=eq.${tid}`, { status: 'done', completed_at: freshTask.completed_at || new Date().toISOString() });
          await logActivity(tid, +v.m, v.n, '完结申请获批，任务完结（申请人：' + (a.requester_name || '') + '）');
          stamp.status = 'approved';
          const done = await casAppr(rec, { ...a, ...stamp });
          if (!done) return json(res, 409, { error: '该申请已被处理，请刷新' });
          return json(res, 200, { ok: true, status: 'approved', task_status: 'done' });
        } finally {
          if (!lk.external) await lk.release();
        }
      }
      if (a.kind === 'reopen') {
        const lk = await beginTaskWrite(v, tid, b.lock_token);
        if (lk.error) return json(res, lk.error.status, lk.error.body);
        try {
          const freshRec = await findAppr(a.id);
          if (!freshRec || !freshRec.data || freshRec.data.status !== 'pending') return json(res, 409, { error: '该申请已处理，请刷新' });
          const freshTask = (await getRows('tasks', `id=eq.${tid}&select=id,status,completed_at`))[0];
          if (!freshTask) { stamp.status = 'rejected'; stamp.note = '关联任务已不存在'; await casAppr(rec, { ...a, ...stamp }); return json(res, 409, { error: '关联任务已不存在，申请已关闭' }); }
          const pl = a.payload || {};
          if (freshTask.status !== 'done') {
            stamp.status = 'approved'; stamp.note = stamp.note || '任务当前无需重开';
            const done = await casAppr(rec, { ...a, ...stamp });
            if (!done) return json(res, 409, { error: '该申请已被处理，请刷新' });
            return json(res, 200, { ok: true, status: 'approved', task_status: freshTask.status });
          }
          let target = 'doing';
          if (pl.node_id) {
            const nd = (await getRows('nodes', `id=eq.${+pl.node_id}&task_id=eq.${tid}`))[0];
            if (!nd) { stamp.status = 'rejected'; stamp.note = '关联节点已不存在'; await casAppr(rec, { ...a, ...stamp }); return json(res, 409, { error: '关联节点已不存在，重开申请已关闭' }); }
            await patch('nodes', `id=eq.${+pl.node_id}`, { done: false, done_at: null, closed_via: null });
            target = 'doing';
            await logActivity(tid, +v.m, v.n, '重开申请获批：节点「' + (nd.name || '') + '」已重开，任务退回进行中（申请人：' + (a.requester_name || '') + '）');
          } else {
            target = ['todo', 'doing', 'review'].includes(pl.status) ? pl.status : 'doing';
            await logActivity(tid, +v.m, v.n, '重开申请获批：任务退回「' + target + '」（申请人：' + (a.requester_name || '') + '）');
          }
          await patch('tasks', `id=eq.${tid}`, { status: target, completed_at: null });
          stamp.status = 'approved';
          const done = await casAppr(rec, { ...a, ...stamp });
          if (!done) return json(res, 409, { error: '该申请已被处理，请刷新' });
          return json(res, 200, { ok: true, status: 'approved', task_status: target });
        } finally {
          if (!lk.external) await lk.release();
        }
      }
      return json(res, 400, { error: '未知申请类型' });
    }
    if (req.method === 'POST' && p === '/api/approval/withdraw') {
      const b = await readBody(req);
      const rec = await findAppr(String(b.id || ''));
      if (!rec || !rec.data) return json(res, 404, { error: '申请不存在' });
      const a = rec.data;
      if (!isBoss && +a.requester_id !== +v.m) return json(res, 403, { error: '只能撤回本人提交的申请' });
      if (a.status !== 'pending') return json(res, 409, { error: '该申请已处理，无法撤回' });
      const done = await casAppr(rec, { ...a, status: 'withdrawn', resolved_at: new Date().toISOString(), resolved_by: v.n || '' });
      if (!done) return json(res, 409, { error: '该申请已被处理，请刷新' });
      return json(res, 200, { ok: true, status: 'withdrawn' });
    }
    if (req.method === 'GET' && p === '/api/activity') {
      const tid = +u.searchParams.get('task_id');
      if (tid) {
        const acc = await taskAccess(v, tid);
        if (acc !== 200) return json(res, acc, { error: accessError(acc) });
      }
      let rows;
      if (!tid && v.role !== 'boss') {
        const [tm, nd] = await Promise.all([
          getRows('task_members', `member_id=eq.${+v.m}&select=task_id`),
          getRows('nodes', `member_id=eq.${+v.m}&select=task_id`),
        ]);
        const ids = [...new Set([...tm, ...nd].map(r => +r.task_id).filter(Boolean))];
        if (!ids.length) return json(res, 200, []);
        rows = await getRows('wflog', `task_id=in.(${ids.join(',')})&order=created_at.desc&limit=80`);
      } else if (tid) {
        rows = await getRows('wflog', `task_id=eq.${tid}&order=created_at.desc&limit=50`);
      } else {
        rows = await getRows('wflog', 'order=created_at.desc&limit=80');
      }
      // 历史上删除任务时写下的孤儿动态不再展示; 新删除流程也不再产生。
      const logTaskIds = [...new Set(rows.map(r => r.task_id).filter(Boolean))];
      if (!logTaskIds.length) return json(res, 200, []);
      const existing = await getRows('tasks', `id=in.(${logTaskIds.join(',')})&select=id`);
      const alive = new Set(existing.map(r => +r.id));
      return json(res, 200, rows.filter(r => r.task_id && alive.has(+r.task_id)));
    }
    return json(res, 404, { error: 'no route' });
  } catch (e) { return json(res, 500, { error: String(e && e.message || e) }); }
});
hydrateRevocations().catch(() => {}).finally(() => {
  server.listen(PORT, HOST, () => console.log(`workbench on ${HOST}:${PORT}`));
});
