'use strict';

// 本地 mock PostgREST + 真实 app/server.js 的回归检查。
// 不连接线上数据库，不读取真实凭据，不触碰生产数据。
const http = require('http');
const net = require('net');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { spawn } = require('child_process');

const ROOT = path.resolve(__dirname, '..', '..');
const ART = path.join(ROOT, 'qa', 'artifacts');
const OUT = path.join(ART, 'regression_server.json');

function hashPwd(pw) {
  const salt = crypto.randomBytes(16).toString('hex');
  return salt + ':' + crypto.scryptSync(String(pw), salt, 32).toString('hex');
}
function bjDate() { return new Date(Date.now() + 8 * 3600 * 1000).toISOString().slice(0, 10); }
function addDays(s, n) { const d = new Date(s + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); }
const TODAY = bjDate();
const TOMORROW = addDays(TODAY, 1);

function member(id, name, role, code, email) {
  return { id, name, role, active: true, email, category: '行政', color: '#4f7cff', wechat_notify: false,
    code: null, code_hash: hashPwd(code), created_at: '2026-12-01T00:00:00.000Z' };
}

let db;
let seq;
function resetDb() {
  db = {
    settings: [{ key: 'app_secret', value: 'local-test-secret-955de40d69baa29c' }],
    members: [
      member(1, '负责人', 'boss', 'boss-code', 'boss@test.local'),
      member(2, '张三', 'member', 'zhangsan-code', 'zhangsan@test.local'),
      member(3, '李四', 'member', 'lisi-code', 'lisi@example.com'),
      member(4, '王五', 'member', 'wangwu-code', 'wangwu@test.local'),
      member(5, '赵六', 'member', 'zhaoliu-code', 'zhaoliu@test.local'),
    ],
    tasks: [
      { id: 1, title: '任务一', category: '行政', ttype: 'independent', status: 'doing', priority: '高', due_date: null, description: null, links: [], pinned: false, created_at: '2026-12-01T00:00:01.000Z' },
      { id: 2, title: '任务二', category: '行政', ttype: 'independent', status: 'doing', priority: '中', due_date: null, description: null, links: [], pinned: false, created_at: '2026-12-01T00:00:02.000Z' },
      { id: 3, title: '协作任务三', category: '行政', ttype: 'collab', status: 'todo', priority: '中', due_date: null, description: null, links: [], pinned: false, created_at: '2026-12-01T00:00:03.000Z' },
      { id: 4, title: '任务四', category: '行政', ttype: 'independent', status: 'todo', priority: '低', due_date: null, description: null, links: [], pinned: false, created_at: '2026-12-01T00:00:04.000Z' },
    ],
    task_members: [
      { task_id: 1, member_id: 2, is_owner: true },
      { task_id: 2, member_id: 3, is_owner: true },
      { task_id: 3, member_id: 2, is_owner: true },
      { task_id: 3, member_id: 3, is_owner: false },
      { task_id: 4, member_id: 2, is_owner: true },
    ],
    nodes: [
      { id: 1, task_id: 1, name: '节点一', member_id: 2, due_date: TODAY, done: false, done_at: null },
      { id: 2, task_id: 2, name: '节点二', member_id: 3, due_date: TODAY, done: false, done_at: null },
      { id: 3, task_id: 3, name: '节点三', member_id: 3, due_date: TOMORROW, done: false, done_at: null },
      { id: 4, task_id: 4, name: '节点四', member_id: 2, due_date: null, done: false, done_at: null },
    ],
    comments: [
      { id: 1, task_id: 1, member_id: 2, author: '张三', body: '评论一', created_at: '2026-12-01T00:01:00.000Z' },
      { id: 2, task_id: 2, member_id: 3, author: '李四', body: '评论二', created_at: '2026-12-01T00:02:00.000Z' },
    ],
    wflog: [1, 2, 3, 4].map((taskId, i) => ({
      id: i + 1, task_id: taskId, member_id: 1, actor: '负责人', action: '种子动态' + taskId,
      created_at: new Date(Date.UTC(2026, 11, 1, 0, 10, i)).toISOString(),
    })),
    reminders: [],
  };
  seq = { members: 10, tasks: 20, nodes: 50, comments: 100, wflog: 1000, reminders: 1 };
}

function applyFilters(rows, params) {
  const tests = [];
  for (const [key, raw] of params) {
    if (['select', 'order', 'limit', 'offset', 'on_conflict', 'columns'].includes(key)) continue;
    if (raw.startsWith('eq.')) {
      const want = raw.slice(3);
      tests.push(r => String(r[key]) === want);
    } else if (raw.startsWith('neq.')) {
      const want = raw.slice(4);
      tests.push(r => String(r[key]) !== want);
    } else if (raw.startsWith('in.(') && raw.endsWith(')')) {
      const vals = raw.slice(4, -1).split(',').map(s => s.replace(/^"|"$/g, ''));
      tests.push(r => vals.includes(String(r[key])));
    } else if (raw.startsWith('like.')) {
      const pat = raw.slice(5);
      const re = new RegExp('^' + pat.split(/([*?])/).map(s => (s === '*' ? '.*' : s === '?' ? '.' : s.replace(/[.*+^${}()|[\]\\]/g, '\\$&'))).join('') + '$');
      tests.push(r => re.test(String(r[key] == null ? '' : r[key])));
    } else {
      throw new Error('mock unsupported filter: ' + key + '=' + raw);
    }
  }
  return rows.filter(r => tests.every(t => t(r)));
}

function applyOrderLimit(rows, params) {
  let out = rows;
  const order = params.get('order');
  if (order) {
    // 支持 PostgREST 的多列排序：run_date.desc,created_at.desc（此前只取第一列，与线上行为不一致）
    const keys = order.split(',').map(s => s.trim()).filter(Boolean).map(s => {
      const parts = s.split('.');
      return { field: parts[0], dir: (parts[1] || 'asc').toLowerCase().startsWith('desc') ? 'desc' : 'asc' };
    });
    out = [...out].sort((a, b) => {
      for (const k of keys) {
        const x = a[k.field], y = b[k.field];
        if (x == null && y == null) continue;
        if (x == null) return 1;
        if (y == null) return -1;
        const c = (typeof x === 'number' && typeof y === 'number')
          ? (x === y ? 0 : (k.dir === 'desc' ? y - x : x - y))
          : (String(x) === String(y) ? 0 : (k.dir === 'desc' ? (String(x) < String(y) ? 1 : -1) : (String(x) < String(y) ? -1 : 1)));
        if (c) return c;
      }
      return 0;
    });
  }
  const limit = params.get('limit');
  if (limit != null) out = out.slice(0, Number(limit));
  return out;
}

const DEMO_SCHEMA = [
  'id', 'name', 'email', 'role', 'active', 'color', 'category', 'wechat_notify', 'code', 'code_hash', 'created_at',
  'task_id', 'member_id', 'title', 'ttype', 'status', 'priority', 'due_date', 'description', 'links', 'pinned',
  'is_owner', 'done', 'done_at', 'author', 'body', 'actor', 'action', 'run_date', 'channel', 'key', 'value',
];

function tableExists(name) { return Object.prototype.hasOwnProperty.call(db, name); }
function mergeBy(table, row, keys) {
  const old = db[table].find(r => keys.every(k => String(r[k]) === String(row[k])));
  if (old) Object.assign(old, row);
  else db[table].push(row);
}

function mockHandler(req, res) {
  try {
    const u = new URL(req.url, 'http://mock');
    const m = u.pathname.match(/^\/rest\/v1\/([^/]+)\/?$/);
    if (!m) { res.writeHead(404); return res.end('no table'); }
    const table = decodeURIComponent(m[1]);
    if (!tableExists(table)) { res.writeHead(404); return res.end('unknown table'); }
    const method = req.method;
    const params = u.searchParams;

    if (method === 'GET') {
      let rows = applyFilters(db[table], params);
      rows = applyOrderLimit(rows, params);
      res.writeHead(200, { 'Content-Type': 'application/json' });
      return res.end(JSON.stringify(rows));
    }

    let raw = '';
    req.on('data', c => raw += c);
    req.on('end', () => {
      try {
        const prefer = String(req.headers.prefer || '');
        if (method === 'POST') {
          const input = JSON.parse(raw || '[]');
          const rows = Array.isArray(input) ? input : [input];
          const out = [];
          for (const src of rows) {
            const row = { ...src };
            if (table === 'members') {
              if (!row.id) row.id = seq.members++;
              if (row.active === undefined) row.active = true;
              if (!row.role) row.role = 'member';
              if (row.code !== undefined && row.code === undefined) row.code = null;
            } else if (table === 'tasks') {
              if (!row.id) row.id = seq.tasks++;
              if (row.pinned === undefined) row.pinned = false;
              if (!Array.isArray(row.links)) row.links = [];
              row.created_at = row.created_at || new Date().toISOString();
            } else if (table === 'nodes') {
              if (!row.id) row.id = seq.nodes++;
              if (row.done === undefined) row.done = false;
              if (row.done_at === undefined) row.done_at = null;
            } else if (table === 'comments') {
              if (!row.id) row.id = seq.comments++;
              row.created_at = row.created_at || new Date().toISOString();
            } else if (table === 'wflog') {
              if (!row.id) row.id = seq.wflog++;
              row.created_at = row.created_at || new Date().toISOString();
            } else if (table === 'reminders') {
              if (!row.id) row.id = seq.reminders++;
              mergeBy('reminders', row, ['member_id', 'run_date', 'channel']);
              out.push(db.reminders.find(r => r.id === row.id) || row);
              continue;
            } else if (table === 'task_members') {
              mergeBy('task_members', row, ['task_id', 'member_id']);
              out.push(row);
              continue;
            }
            db[table].push(row);
            out.push(row);
          }
          res.writeHead(201, { 'Content-Type': 'application/json' });
          return res.end(prefer.includes('return=representation') ? JSON.stringify(out) : '');
        }

        if (method === 'PATCH') {
          const body = JSON.parse(raw || '{}');
          const rows = applyFilters(db[table], params);
          for (const r of rows) Object.assign(r, body);
          res.writeHead(200, { 'Content-Type': 'application/json' });
          return res.end(JSON.stringify(rows));
        }

        if (method === 'DELETE') {
          const targets = new Set(applyFilters(db[table], params));
          db[table] = db[table].filter(r => !targets.has(r));
          res.writeHead(204);
          return res.end();
        }

        res.writeHead(405);
        res.end('method not allowed');
      } catch (e) {
        res.writeHead(500, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ message: e.message }));
      }
    });
  } catch (e) {
    res.writeHead(500, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ message: e.message }));
  }
}

function listen(server, port) {
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', () => resolve(server.address().port));
  });
}
function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }
function eq(actual, expected, msg) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(`${msg}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`);
  }
}
function ok(cond, msg) { if (!cond) throw new Error(msg); }

async function main() {
  fs.mkdirSync(ART, { recursive: true });
  resetDb();
  const mock = http.createServer(mockHandler);
  const mockPort = await listen(mock, 0);

  // 取一个空闲端口给被测 server.js。直接监听 0 后立刻关闭可能有极小竞态，这里足够本地回归使用。
  const probe = net.createServer();
  const appPort = await listen(probe, 0);
  await new Promise(r => probe.close(r));
  const base = `http://127.0.0.1:${appPort}`;

  const child = spawn(process.execPath, [path.join(ROOT, 'app', 'server.js')], {
    cwd: ROOT,
    env: Object.assign({}, process.env, {
      PORT: String(appPort), HOST: '127.0.0.1',
      SUPABASE_URL: `http://127.0.0.1:${mockPort}`,
      SUPABASE_ANON_KEY: 'local-anon-key',
      PUBLIC_URL: 'https://test.local',
    }),
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let logs = '';
  child.stdout.on('data', d => logs += String(d));
  child.stderr.on('data', d => logs += String(d));

  let started = false;
  for (let i = 0; i < 100; i++) {
    if (child.exitCode != null) throw new Error('server exited early: ' + logs);
    try {
      const r = await fetch(base + '/index.html');
      if (r.ok) { started = true; break; }
    } catch (_) { /* 等待启动 */ }
    await sleep(100);
  }
  if (!started) throw new Error('server did not start: ' + logs);

  async function api(method, urlPath, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (opts.token) headers.Authorization = 'Bearer ' + opts.token;
    if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
    const r = await fetch(base + urlPath, {
      method, headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
    const text = await r.text();
    let data;
    try { data = JSON.parse(text); } catch (_) { data = text; }
    return { status: r.status, data, text, headers: r.headers };
  }
  async function login(name, code) {
    const r = await api('POST', '/api/login', { body: { name, code } });
    return { r, token: r.data && r.data.token };
  }
  async function token(name, code) {
    const x = await login(name, code);
    if (x.r.status !== 200 || !x.token) throw new Error(`login failed for ${name}: ${x.r.status} ${x.r.text}`);
    return x.token;
  }

  const results = [];
  let ctx = {};
  async function test(id, name, fn) {
    try {
      const detail = await fn();
      results.push({ id, name, status: 'PASS', detail: detail || '' });
      console.log(`[PASS] ${id} ${name}${detail ? ' · ' + detail : ''}`);
    } catch (e) {
      results.push({ id, name, status: 'FAIL', detail: e && e.message || String(e) });
      console.error(`[FAIL] ${id} ${name} · ${e && e.message || e}`);
    }
  }

  try {
    await test('SRV-01', '静态白名单、禁止源码暴露、基础安全响应头、未登录拒绝', async () => {
      const home = await api('GET', '/');
      eq(home.status, 200, 'GET /');
      ok(home.text.includes('<!DOCTYPE html') || home.text.includes('<html'), '首页应返回 HTML');
      eq(home.headers.get('x-content-type-options'), 'nosniff', 'nosniff');
      eq(home.headers.get('referrer-policy'), 'no-referrer', 'referrer-policy');
      eq(home.headers.get('permissions-policy'), 'camera=(), microphone=(), geolocation=()', 'permissions-policy');
      for (const p of ['/server.js', '/sender/send_daily.py', '/../server.js', '/app/server.js', '/qa/prelaunch-report.md', '/README.md']) {
        const r = await api('GET', p);
        eq(r.status, 404, p + ' 应 404');
      }
      const noauth = await api('GET', '/api/bootstrap');
      eq(noauth.status, 401, '未登录 bootstrap');
      eq(noauth.headers.get('cache-control'), 'no-store', 'API no-store');
      return '静态只开放首页；源码/报告/配置 404；未登录 API 401';
    });

    await test('SRV-02', '登录成功/失败、多用户 bootstrap 任务隔离与成员邮箱脱敏', async () => {
      const bad = await login('张三', 'wrong-code');
      eq(bad.r.status, 401, '错误口令');
      const boss = await token('负责人', 'boss-code');
      const zhang = await token('张三', 'zhangsan-code');
      const li = await token('李四', 'lisi-code');
      ctx.boss = boss; ctx.zhang = zhang; ctx.li = li;
      const b = await api('GET', '/api/bootstrap', { token: boss });
      eq(b.status, 200, 'boss bootstrap');
      ok(b.data.isBoss === true, 'boss isBoss');
      eq(b.data.tasks.length, 4, 'boss 看全部任务');
      eq(b.data.members.find(m => m.id === 3).email, 'lisi@example.com', 'boss 可见成员邮箱');
      const z = await api('GET', '/api/bootstrap', { token: zhang });
      eq(z.status, 200, '张三 bootstrap');
      eq(z.data.isBoss, false, '张三 isBoss');
      eq(z.data.tasks.map(t => t.id).sort((a, b) => a - b), [1, 3, 4], '张三任务集合');
      eq(z.data.members.find(m => m.id === 2).email, 'zhangsan@test.local', '张三可见自己邮箱');
      eq(z.data.members.find(m => m.id === 3).email, undefined, '张三不可见李四邮箱');
      eq(z.data.members.find(m => m.id === 3).name, '李四', '成员姓名仍可见');
      const l = await api('GET', '/api/bootstrap', { token: li });
      eq(l.status, 200, '李四 bootstrap');
      eq(l.data.tasks.map(t => t.id).sort((a, b) => a - b), [2, 3], '李四任务集合');
      eq(l.data.members.find(m => m.id === 2).email, undefined, '李四不可见张三邮箱');
      return '张三 [1,3,4] / 李四 [2,3] / 负责人全部；其他成员邮箱不泄露';
    });

    await test('SRV-03', '评论读取按任务级参与关系授权（含节点成员、不存在任务）', async () => {
      eq((await api('GET', '/api/comments?task_id=2', { token: ctx.zhang })).status, 403, '张三读李四任务评论');
      eq((await api('GET', '/api/comments?task_id=1', { token: ctx.zhang })).status, 200, '张三读自己任务评论');
      const c3 = await api('GET', '/api/comments?task_id=3', { token: ctx.zhang });
      eq(c3.status, 200, '张三读协作任务评论');
      ok(Array.isArray(c3.data), '评论列表应是数组');
      eq((await api('GET', '/api/comments?task_id=3', { token: ctx.li })).status, 200, '李四以节点成员身份读任务3评论');
      eq((await api('GET', '/api/comments?task_id=999', { token: ctx.li })).status, 404, '不存在任务评论');
      eq((await api('GET', '/api/comments', { token: ctx.li })).status, 400, '缺 task_id');
      return '跨任务 403；任务 999 返回 404；协作/节点参与可读';
    });

    await test('SRV-04', '评论写入授权、不存在任务拒绝、正文校验与 2000 字截断', async () => {
      eq((await api('POST', '/api/comment', { token: ctx.zhang, body: { task_id: 2, body: '越权' } })).status, 403, '张三往任务2写评论');
      eq((await api('POST', '/api/comment', { token: ctx.zhang, body: { task_id: 999, body: '幽灵' } })).status, 404, '往不存在任务写评论');
      eq((await api('POST', '/api/comment', { token: ctx.zhang, body: { task_id: 1, body: '   ' } })).status, 400, '空白正文');
      const r1 = await api('POST', '/api/comment', { token: ctx.zhang, body: { task_id: 3, body: '张三在协作任务留言' } });
      eq(r1.status, 200, '张三协作任务留言');
      ok(r1.data.id > 0 && r1.data.author === '张三', '留言返回 id/author');
      ctx.zhangCommentId = r1.data.id;
      const r2 = await api('POST', '/api/comment', { token: ctx.li, body: { task_id: 3, body: '李四节点参与留言' } });
      eq(r2.status, 200, '李四留言');
      eq(r2.data.author, '李四', '作者取数据库姓名');
      ctx.liCommentId = r2.data.id;
      const long = await api('POST', '/api/comment', { token: ctx.zhang, body: { task_id: 1, body: 'A'.repeat(2100) } });
      eq(long.status, 200, '超长正文可写入');
      eq(long.data.body.length, 2000, '正文截断 2000');
      ok(!db.comments.some(c => c.task_id === 2 && c.body === '越权'), '越权评论未落库');
      return '跨任务/幽灵任务拒绝；协作/节点成员可写；2100→2000';
    });

    await test('SRV-05', '动态按任务授权：成员只看参与任务动态，跨任务查询 403，负责人全量', async () => {
      const z = await api('GET', '/api/activity', { token: ctx.zhang });
      eq(z.status, 200, '张三全量动态');
      const zids = [...new Set(z.data.map(x => x.task_id))].sort((a, b) => a - b);
      eq(zids, [1, 3, 4], '张三动态任务集合');
      const l = await api('GET', '/api/activity', { token: ctx.li });
      eq(l.status, 200, '李四全量动态');
      eq([...new Set(l.data.map(x => x.task_id))].sort((a, b) => a - b), [2, 3], '李四动态任务集合');
      eq((await api('GET', '/api/activity?task_id=2', { token: ctx.zhang })).status, 403, '张三读任务2动态');
      eq((await api('GET', '/api/activity?task_id=2', { token: ctx.boss })).status, 200, '负责人读任务2动态');
      eq((await api('GET', '/api/activity?task_id=999', { token: ctx.boss })).status, 404, '不存在任务动态');
      const all = await api('GET', '/api/activity', { token: ctx.boss });
      eq([...new Set(all.data.map(x => x.task_id))].sort((a, b) => a - b), [1, 2, 3, 4], '负责人动态任务集合');
      return '张三动态 [1,3,4]、李四 [2,3]；跨任务查询 403；孤儿不存在 404';
    });

    await test('SRV-06', '评论删除仅本人或负责人，且不能删除不存在评论', async () => {
      eq((await api('POST', '/api/comment/delete', { token: ctx.zhang, body: { id: 2 } })).status, 403, '张三删李四种子评论');
      eq((await api('POST', '/api/comment/delete', { token: ctx.li, body: { id: ctx.zhangCommentId } })).status, 403, '李四删张三评论');
      eq((await api('POST', '/api/comment/delete', { token: ctx.zhang, body: { id: ctx.liCommentId } })).status, 403, '张三删李四协作评论');
      eq((await api('POST', '/api/comment/delete', { token: ctx.zhang, body: { id: ctx.zhangCommentId } })).status, 200, '张三删自己评论');
      eq((await api('POST', '/api/comment/delete', { token: ctx.zhang, body: {} })).status, 400, '缺评论 id');
      eq((await api('POST', '/api/comment/delete', { token: ctx.zhang, body: { id: 99999 } })).status, 404, '不存在评论');
      eq((await api('POST', '/api/comment/delete', { token: ctx.boss, body: { id: 2 } })).status, 200, '负责人删除任意评论');
      return '非本人 403；本人/负责人 200；400/404 边界正确';
    });

    await test('SRV-07', '节点勾选仅本人或负责人；成员不能勾选他人节点', async () => {
      eq((await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: 2, done: true } })).status, 403, '张三勾李四节点');
      eq(db.nodes.find(n => n.id === 2).done, false, '李四节点未被改动');
      const r1 = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: 1, done: true } });
      eq(r1.status, 200, '张三勾自己节点');
      eq(r1.data.done, true, '节点已完成');
      const r2 = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: 1, done: false } });
      eq(r2.status, 200, '张三重开自己节点');
      eq(r2.data.done, false, '节点已重开');
      const r3 = await api('POST', '/api/node/toggle', { token: ctx.boss, body: { id: 2, done: true } });
      eq(r3.status, 200, '负责人勾李四节点');
      await api('POST', '/api/node/toggle', { token: ctx.boss, body: { id: 2, done: false } });
      eq(db.nodes.find(n => n.id === 2).done, false, '测试后恢复');
      return '跨成员 403 且未改动；本人/负责人成功，测试结束恢复';
    });

    await test('SRV-08', '提醒预览按本人隔离；待发送仅负责人且排除 example.com；确认/重置生效', async () => {
      const z = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      eq(z.status, 200, '张三预览');
      eq(z.data.items.map(i => i.member_id), [2], '张三只收到自己的提醒');
      ok(z.data.items[0].entries.some(e => e.type === 'node' && e.node === '节点一' && e.tag === '今天截止'), '张三应看到节点一今天截止');
      const l = await api('GET', '/api/reminders/preview', { token: ctx.li });
      eq(l.status, 200, '李四预览');
      eq(l.data.items.map(i => i.member_id), [3], '李四只收到自己的提醒');
      eq((await api('GET', '/api/pending', { token: ctx.zhang })).status, 403, '普通成员取待发送');
      eq((await api('POST', '/api/confirm', { token: ctx.zhang, body: { member_id: 2 } })).status, 403, '普通成员确认');
      const p0 = await api('GET', '/api/pending', { token: ctx.boss });
      eq(p0.status, 200, '负责人待发送');
      eq(p0.data.today, TODAY, '今天日期（北京时间）');
      // 张三(id 2)因今天截止节点入列；负责人(id 1)因任务二有李四的新未读评论入列；李四(@example.com)被排除
      eq(p0.data.items.map(i => i.member_id), [1, 2], '待发送含节点临期与未读沟通成员、排除 lisi@example.com');
      const bossIt = p0.data.items.find(i => i.member_id === 1);
      ok(bossIt.entries.some(e => e.type === 'comment' && e.count >= 1), '负责人条目含未读沟通提醒项');
      for (const mid of [1, 2]) {
        const c = await api('POST', '/api/confirm', { token: ctx.boss, body: { member_id: mid, channel: 'email' } });
        eq(c.status, 200, '负责人确认已发 ' + mid);
      }
      eq((await api('GET', '/api/pending', { token: ctx.boss })).data.items.length, 0, '确认后待发送为空');
      const reset = await api('POST', '/api/confirm/reset', { token: ctx.boss });
      eq(reset.status, 200, '重置今日确认');
      eq((await api('GET', '/api/pending', { token: ctx.boss })).data.items.map(i => i.member_id), [1, 2], '重置后恢复待发送');
      return '张三/李四各自隔离；未读沟通并入待发送；@example.com 被过滤；确认 → 清空 → 重置恢复';
    });

    await test('SRV-09', '成员发起：仅涉本人直接发布；涉他人转审批不落库；主办人可编辑本人任务，管理/置顶/编辑他人任务 403', async () => {
      eq((await api('POST', '/api/member/update', { token: ctx.zhang, body: { member_id: 2, email: 'x@test.local' } })).status, 403, '成员改成员');
      eq((await api('POST', '/api/member/add', { token: ctx.zhang, body: { name: '越权同事' } })).status, 403, '成员加人');
      const ownEdit = await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: 1, title: '任务一' } });
      eq(ownEdit.status, 200, '主办人可编辑自己主办的任务');
      eq((await api('POST', '/api/task/update', { token: ctx.li, body: { id: 3, title: '协作人篡改' } })).status, 403, '协作人不能编辑非本人主办的任务');
      const ownLock = await api('POST', '/api/task/lock', { token: ctx.zhang, body: { task_id: 1 } });
      eq(ownLock.status, 200, '主办人可获取自己主办任务的编辑锁');
      if (ownLock.data && ownLock.data.token) await api('POST', '/api/task/lock/release', { token: ctx.zhang, body: { task_id: 1, token: ownLock.data.token } });
      eq((await api('POST', '/api/task/lock', { token: ctx.li, body: { task_id: 3 } })).status, 403, '协作人不能获取非本人主办任务的编辑锁');
      eq((await api('POST', '/api/task/pin', { token: ctx.zhang, body: { id: 1, pinned: true } })).status, 403, '成员置顶');
      // 1) 只涉本人 → 直接发布
      const solo = await api('POST', '/api/task/add', { token: ctx.zhang, headers: { 'Idempotency-Key': 'qa-solo-add-1' }, body: { title: '张三自助任务', owners: [2], nodes: [{ name: '自己的节点', member_id: 2 }] } });
      eq(solo.status, 200, '成员发起本人任务');
      ok(solo.data.task_id > 0 && !solo.data.pending, '本人任务直接发布并返回 task_id');
      ctx.zhangSolo = solo.data.task_id;
      // 2) 涉及他人 → 转审批，不直接落库
      const col = await api('POST', '/api/task/add', { token: ctx.zhang, headers: { 'Idempotency-Key': 'qa-appr-add-1' }, body: { title: '张三协作请求', owners: [2], collaborators: [3], nodes: [{ name: '需李四做的节点', member_id: 3 }] } });
      eq(col.status, 200, '涉及他人可提交');
      eq(col.data.pending, true, '涉他人转负责人审批');
      ok(col.data.approval_id, '返回 approval_id');
      ctx.zhangPublishAppr = col.data.approval_id;
      ok(!db.tasks.some(t => t.title === '张三协作请求'), '涉他人任务未直接落库');
      // 3) 状态推进：无关任务仍 403；自己参与的非完结推进允许
      eq((await api('POST', '/api/task/status', { token: ctx.zhang, body: { id: 2, status: 'done' } })).status, 403, '成员改无关任务2状态');
      eq((await api('POST', '/api/task/status', { token: ctx.zhang, body: { id: 1, status: 'review' } })).status, 200, '成员推进自己参与的任务1状态');
      eq(db.tasks.find(t => t.id === 1).status, 'review', '任务1状态已推进');
      eq((await api('POST', '/api/task/status', { token: ctx.zhang, body: { id: 1, status: 'doing' } })).status, 200, '任务1状态恢复');
      // 4) 任务1为协作任务(节点在张三、主办张三)——完结他人可见？任务1 solo 判定：owners=[2] 且节点均为 2 → solo → 直接 done 允许，但保留任务1给后续用例，跳过。
      // 5) 本人 solo 任务：可直接完结、直接删除
      eq((await api('POST', '/api/task/status', { token: ctx.zhang, body: { id: ctx.zhangSolo, status: 'done' } })).status, 200, '本人任务可直接完结');
      eq(db.tasks.find(t => t.id === ctx.zhangSolo).status, 'done', 'solo 任务已 done');
      const delSolo = await api('POST', '/api/task/delete', { token: ctx.zhang, body: { id: ctx.zhangSolo } });
      eq(delSolo.status, 200, '本人任务可删除');
      eq(delSolo.data.pending, undefined, 'solo 删除未转审批');
      eq(db.tasks.some(t => t.id === ctx.zhangSolo), false, 'solo 任务已删除');
      // 6) 涉他人任务的删除：主办人提交 → 转审批
      const delCol = await api('POST', '/api/task/delete', { token: ctx.zhang, body: { id: 3 } });
      eq(delCol.status, 200, '主办人可对协作任务提交删除');
      eq(delCol.data.pending, true, '协作任务删除转审批');
      ok(delCol.data.approval_id, '返回删除申请 id');
      ctx.zhangDeleteAppr = delCol.data.approval_id;
      ok(db.tasks.some(t => t.id === 3), '协作任务未被直接删除');
      // 7) 协作任务完结（非 solo）：主办人 → 转审批
      const finCol = await api('POST', '/api/task/status', { token: ctx.zhang, body: { id: 3, status: 'done' } });
      eq(finCol.status, 200, '主办人可提交协作任务完结');
      eq(finCol.data.pending, true, '协作任务完结转审批');
      ctx.zhangCompleteAppr = finCol.data.approval_id;
      eq(db.tasks.find(t => t.id === 3).status, 'todo', '任务3状态未被越权修改');
      ok(db.tasks.some(t => t.id === 1 && t.title === '任务一'), '任务一未被篡改');
      return 'solo 直接发布/完结/删除；涉他人转审批且不落库；管理写接口 403';
    });

    await test('SRV-10', '最后一个负责人保护：不能自降角色或停用自己', async () => {
      const r1 = await api('POST', '/api/member/update', { token: ctx.boss, body: { member_id: 1, role: 'member' } });
      eq(r1.status, 400, '负责人自降');
      ok(String(r1.data.error).includes('不能降低自己的角色'), '自降错误提示');
      const r2 = await api('POST', '/api/member/update', { token: ctx.boss, body: { member_id: 1, active: false } });
      eq(r2.status, 400, '负责人停用自己');
      ok(String(r2.data.error).includes('至少保留一名启用的负责人'), '最后负责人提示');
      const r3 = await api('POST', '/api/member/update', { token: ctx.boss, body: { member_id: 2, email: 'not-an-email' } });
      eq(r3.status, 400, '非法邮箱');
      eq((await api('POST', '/api/member/update', { token: ctx.boss, body: { member_id: 2 } })).status, 400, '无更新内容');
      eq(db.members.find(m => m.id === 1).role, 'boss', '负责人角色保持');
      eq(db.members.find(m => m.id === 1).active, true, '负责人仍启用');
      return '自降/停用被拒且角色未变；非法邮箱/空更新 400';
    });

    await test('SRV-11', '登出吊销旧令牌；改口令后旧令牌与旧口令立即失效、新口令可登录', async () => {
      const t1 = await token('赵六', 'zhaoliu-code');
      eq((await api('GET', '/api/bootstrap', { token: t1 })).status, 200, '登出前可用');
      eq((await api('POST', '/api/logout', { token: t1 })).status, 200, '登出');
      eq((await api('GET', '/api/bootstrap', { token: t1 })).status, 401, '登出后旧令牌失效');
      const t2 = await token('赵六', 'zhaoliu-code');
      eq((await api('POST', '/api/me/update', { token: t2, body: { code: 'zhaoliu-new' } })).status, 200, '修改自己口令');
      eq((await api('GET', '/api/bootstrap', { token: t2 })).status, 401, '改口令后旧令牌失效');
      eq((await login('赵六', 'zhaoliu-code')).r.status, 401, '旧口令不能登录');
      const t3 = await token('赵六', 'zhaoliu-new');
      eq((await api('GET', '/api/bootstrap', { token: t3 })).status, 200, '新口令登录');
      ctx.zhaoliu = t3;
      return 'logout 旧令牌 401；改口令旧令牌/旧口令 401；新口令成功';
    });

    await test('SRV-12', '角色变更实时生效；停用成员旧令牌 401、无法登录，恢复后可登录', async () => {
      const w = await token('王五', 'wangwu-code');
      eq((await api('GET', '/api/bootstrap', { token: w })).data.isBoss, false, '王五初始成员');
      eq((await api('GET', '/api/comments?task_id=2', { token: w })).status, 403, '成员读任务2评论被拒');
      eq((await api('POST', '/api/member/update', { token: ctx.boss, body: { member_id: 4, role: 'boss' } })).status, 200, '提升王五');
      eq((await api('GET', '/api/bootstrap', { token: w })).data.isBoss, true, '旧令牌立即获得负责人身份');
      eq((await api('GET', '/api/comments?task_id=2', { token: w })).status, 200, '负责人可读任务2评论');
      eq((await api('POST', '/api/member/update', { token: ctx.boss, body: { member_id: 4, role: 'member' } })).status, 200, '恢复王五成员');
      eq((await api('GET', '/api/bootstrap', { token: w })).data.isBoss, false, '旧令牌立即失去负责人身份');
      eq((await api('GET', '/api/comments?task_id=2', { token: w })).status, 403, '降回成员后不能读任务2评论');
      const z = ctx.zhaoliu;
      eq((await api('POST', '/api/member/update', { token: ctx.boss, body: { member_id: 5, active: false } })).status, 200, '停用赵六');
      eq((await api('GET', '/api/bootstrap', { token: z })).status, 401, '停用后旧令牌 401');
      eq((await login('赵六', 'zhaoliu-new')).r.status, 401, '停用后登录 401');
      eq((await api('POST', '/api/member/update', { token: ctx.boss, body: { member_id: 5, active: true } })).status, 200, '恢复赵六');
      eq((await login('赵六', 'zhaoliu-new')).r.status, 200, '恢复后可以登录');
      return '王五升降角色即时生效；赵六停用即时失效、恢复后可登录';
    });

    await test('SRV-13', '加人返回一次性口令、新成员可登录，缺少姓名 400', async () => {
      const r = await api('POST', '/api/member/add', { token: ctx.boss, body: { name: '新同事', email: 'new@test.local', category: '行政' } });
      eq(r.status, 200, '加人');
      ok(typeof r.data.code === 'string' && r.data.code.length > 0, '返回初始口令');
      ok(r.data.id > 5, '返回新成员 id');
      ok(db.members.find(m => m.id === r.data.id).code_hash && !db.members.find(m => m.id === r.data.id).code, '只存哈希不存明文');
      eq((await api('POST', '/api/member/add', { token: ctx.boss, body: { email: 'x@test.local' } })).status, 400, '缺姓名');
      const t = await token('新同事', r.data.code);
      const b = await api('GET', '/api/bootstrap', { token: t });
      eq(b.status, 200, '新成员 bootstrap');
      eq(b.data.isBoss, false, '新成员非负责人');
      ctx.newMemberId = r.data.id;
      return '新成员 id=' + r.data.id + ' 登录成功；数据库保存哈希';
    });

    await test('SRV-14', '任务创建并发/重复提交幂等；过滤非 http(s) 链接；节点与协作人正确生成', async () => {
      const body = {
        title: '幂等任务-A1', category: '行政', priority: '高', due_date: '2026-12-31', status: 'todo',
        owners: [2], collaborators: [2, 3],
        nodes: [{ name: '子节点一' }, { name: '子节点二', member_id: 3 }],
        links: [{ name: '坏链接', url: 'javascript:alert(1)' }, { name: '好链接', url: 'https://example.com/a' }],
      };
      const hdr = { 'Idempotency-Key': 'qa-task-key-1' };
      const [a, b] = await Promise.all([
        api('POST', '/api/task/add', { token: ctx.boss, headers: hdr, body }),
        api('POST', '/api/task/add', { token: ctx.boss, headers: hdr, body }),
      ]);
      eq(a.status, 200, '第一次创建');
      eq(b.status, 200, '重复创建');
      ok(a.data.task_id > 0, '返回任务 id');
      eq(a.data.task_id, b.data.task_id, '并发同 key 返回同一任务');
      eq(db.tasks.filter(t => t.title === body.title).length, 1, '只创建一次任务');
      const id = a.data.task_id;
      const t = db.tasks.find(x => x.id === id);
      eq(t.ttype, 'collab', '多人自动协作类型');
      eq(db.task_members.filter(x => x.task_id === id && x.is_owner).map(x => x.member_id), [2], '负责人');
      eq(db.task_members.filter(x => x.task_id === id && !x.is_owner).map(x => x.member_id), [3], '协作人');
      const ns = db.nodes.filter(n => n.task_id === id);
      eq(ns.length, 2, '两个子节点');
      eq(ns.map(n => n.member_id).sort((a, b) => a - b), [2, 3], '节点默认负责人与指定成员');
      eq(t.links.length, 1, '危险链接被过滤');
      eq(t.links[0].url, 'https://example.com/a', '保留 https 链接');
      eq((await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '   ' } })).status, 400, '空白标题');
      const body2 = { title: '幂等任务-B2', owners: [2], nodes: [] };
      const c = await api('POST', '/api/task/add', { token: ctx.boss, body: body2 });
      const d = await api('POST', '/api/task/add', { token: ctx.boss, body: body2 });
      eq(c.status, 200, '无 header 第一次');
      eq(d.status, 200, '无 header 第二次');
      eq(c.data.task_id, d.data.task_id, '3 秒窗口同 payload 去重');
      eq(db.tasks.filter(t => t.title === body2.title).length, 1, '无 header 也只创建一次');
      ctx.idemTaskId = id;
      return '同 key 并发只建 1 个任务、同 payload 3 秒内去重；链接白名单生效';
    });

    await test('SRV-15', '评论重复提交幂等（并发同 key 只落一条）', async () => {
      const body = { task_id: 1, body: '幂等评论' };
      const before = db.comments.filter(c => c.task_id === 1 && c.body === '幂等评论').length;
      const hdr = { 'Idempotency-Key': 'qa-comment-key-1' };
      const [a, b] = await Promise.all([
        api('POST', '/api/comment', { token: ctx.zhang, headers: hdr, body }),
        api('POST', '/api/comment', { token: ctx.zhang, headers: hdr, body }),
      ]);
      eq(a.status, 200, '第一次评论');
      eq(b.status, 200, '重复评论');
      eq(a.data.id, b.data.id, '同一评论 id');
      eq(db.comments.filter(c => c.task_id === 1 && c.body === '幂等评论').length, before + 1, '只新增一条');
      eq(a.data.author, '张三', '作者正确');
      return '并发双请求只新增一条评论';
    });

    await test('SRV-16', '任务编辑（负责人）：标题去首尾空格、优先级更新；协作人/非主办成员仍被拒', async () => {
      const r = await api('POST', '/api/task/update', { token: ctx.boss, body: { id: 4, title: '  任务四-已编辑  ', priority: '高' } });
      eq(r.status, 200, '负责人编辑任务四');
      const denied = await api('POST', '/api/task/update', { token: ctx.li, body: { id: 4, title: '越权编辑' } });
      eq(denied.status, 403, '非主办成员编辑任务四被拒');
      const b = await api('GET', '/api/bootstrap', { token: ctx.boss });
      const t = b.data.tasks.find(x => x.id === 4);
      eq(t.title, '任务四-已编辑', '标题 trim');
      eq(t.priority, '高', '优先级更新');
      eq(db.tasks.find(x => x.id === 4).priority, '高', '已持久化');
      return '标题 trim、优先级持久化';
    });

    await test('SRV-19', '主办/协作拆分：owners 只含主办，协作人独立返回；优先级仅主办人或负责人可改', async () => {
      const b = await api('GET', '/api/bootstrap', { token: ctx.boss });
      const t3 = b.data.tasks.find(t => t.id === 3);
      eq(t3.owners, [2], '任务三 owners 只含主办张三');
      eq(t3.collaborators, [3], '任务三 collaborators 含李四');
      const l = await api('GET', '/api/bootstrap', { token: ctx.li });
      ok(l.data.tasks.some(t => t.id === 3), '协作人李四可见任务三');
      const liPri = await api('POST', '/api/task/priority', { token: ctx.li, body: { id: 3, priority: '高' } });
      eq(liPri.status, 403, '协作人不能改优先级');
      eq(db.tasks.find(t => t.id === 3).priority, '中', '越权后优先级未变');
      const zPri = await api('POST', '/api/task/priority', { token: ctx.zhang, body: { id: 3, priority: '高' } });
      eq(zPri.status, 200, '主办张三可改优先级');
      eq(db.tasks.find(t => t.id === 3).priority, '高', '优先级已写入');
      const bad = await api('POST', '/api/task/priority', { token: ctx.boss, body: { id: 3, priority: '紧急' } });
      eq(bad.status, 400, '非法优先级被拒');
      eq(db.tasks.find(t => t.id === 3).priority, '高', '非法值未落库');
      const bossPri = await api('POST', '/api/task/priority', { token: ctx.boss, body: { id: 3, priority: '低' } });
      eq(bossPri.status, 200, '负责人可改优先级');
      const restore = await api('POST', '/api/task/priority', { token: ctx.boss, body: { id: 3, priority: '中' } });
      eq(restore.status, 200, '恢复任务三优先级');
      return '任务三 owners=[2] / collaborators=[3]；协作人 403、主办人 200、非法值 400';
    });

    await test('SRV-20', '任务编辑软锁：冲突提示、心跳、令牌 fencing、强释与过期', async () => {
      const w = db.members.find(m => m.id === 4); const oldRole = w.role; w.role = 'boss';
      try {
        const wang = await token('王五', 'wangwu-code');
        const a = await api('POST', '/api/task/lock', { token: ctx.boss, body: { task_id: 1 } });
        eq(a.status, 200, '负责人获取任务一编辑锁');
        ok(a.data.token && typeof a.data.expires_at === 'number' && a.data.expires_at > Date.now(), '锁返回 token 与未来时间');
        const conflict = await api('POST', '/api/task/lock', { token: wang, body: { task_id: 1 } });
        eq(conflict.status, 423, '另一位负责人抢锁被拒');
        eq(conflict.data.code, 'LOCKED', '冲突 code');
        eq(conflict.data.lock.holder_name, '负责人', '冲突提示当前编辑人');
        const hb = await api('POST', '/api/task/lock/heartbeat', { token: ctx.boss, body: { task_id: 1, token: a.data.token } });
        eq(hb.status, 200, '心跳成功');
        ok(hb.data.expires_at >= a.data.expires_at, '心跳不缩短过期时间');
        const bad = await api('POST', '/api/task/update', { token: ctx.boss, body: { id: 1, title: '任务一-锁编辑', priority: '高', lock_token: 'bad-token' } });
        eq(bad.status, 409, '错误令牌不能编辑');
        eq(bad.data.code, 'LOCK_LOST', '错误令牌 code');
        const upd = await api('POST', '/api/task/update', { token: ctx.boss, body: { id: 1, title: '任务一-锁编辑', priority: '高', lock_token: a.data.token } });
        eq(upd.status, 200, '持有令牌可编辑');
        const wl = await api('POST', '/api/task/lock', { token: wang, body: { task_id: 1 } });
        eq(wl.status, 200, '编辑成功后锁已释放，可被他人获取');
        const tokenB = wl.data.token;
        const blocked = await api('POST', '/api/task/status', { token: ctx.zhang, body: { id: 1, status: 'review' } });
        eq(blocked.status, 423, '有人编辑时成员推进状态被锁拒绝');
        const force = await api('POST', '/api/task/lock/force', { token: ctx.boss, body: { task_id: 1 } });
        eq(force.status, 200, '负责人可强释');
        ok(force.data.released && force.data.released.holder_name === '王五', '强释返回原编辑人');
        const stale = await api('POST', '/api/task/update', { token: wang, body: { id: 1, title: '任务一-旧锁', priority: '高', lock_token: tokenB } });
        eq(stale.status, 409, '被强释后的旧令牌失效');
        eq(stale.data.code, 'LOCK_LOST', '旧令牌 code');
        ok(!db.tasks.some(t => t.title === '任务一-旧锁'), '旧令牌未写入');
        const c = await api('POST', '/api/task/lock', { token: ctx.boss, body: { task_id: 1 } });
        eq(c.status, 200, '强释后可重新获取');
        const restore = await api('POST', '/api/task/update', { token: ctx.boss, body: { id: 1, title: '任务一', priority: '高', lock_token: c.data.token } });
        eq(restore.status, 200, '恢复任务一标题');
        const d = await api('POST', '/api/task/lock', { token: ctx.boss, body: { task_id: 4 } });
        eq(d.status, 200, '获取任务四锁');
        const lockRow = db.settings.find(s => s.key === 'task_lock:4');
        ok(lockRow, '锁写入 settings');
        const lv = JSON.parse(lockRow.value); lv.expires_at = Date.now() - 1000; lockRow.value = JSON.stringify(lv);
        const e = await api('POST', '/api/task/lock', { token: wang, body: { task_id: 4 } });
        eq(e.status, 200, '过期锁可被他人接管');
        const stale2 = await api('POST', '/api/task/update', { token: ctx.boss, body: { id: 4, title: '任务四-已编辑', priority: '高', lock_token: d.data.token } });
        eq(stale2.status, 409, '过期旧令牌不能编辑');
        await api('POST', '/api/task/lock/release', { token: wang, body: { task_id: 4, token: e.data.token } });
        return '冲突 423、心跳 200、错误/被强释/过期令牌 409、旧令牌未落库';
      } finally {
        w.role = oldRole;
        await api('POST', '/api/task/lock/force', { token: ctx.boss, body: { task_id: 1 } });
        await api('POST', '/api/task/lock/force', { token: ctx.boss, body: { task_id: 4 } });
      }
    });

    await test('SRV-17', '删除任务会清理节点/协作/评论/动态，删除后查询 404 且不留孤儿动态', async () => {
      const add = await api('POST', '/api/task/add', {
        token: ctx.boss, headers: { 'Idempotency-Key': 'qa-delete-task-key' },
        body: { title: '待删除任务-C3', owners: [2], nodes: [{ name: '清理节点' }] },
      });
      eq(add.status, 200, '创建待删除任务');
      const id = add.data.task_id;
      const c = await api('POST', '/api/comment', { token: ctx.zhang, headers: { 'Idempotency-Key': 'qa-delete-comment-key' }, body: { task_id: id, body: '删除前评论' } });
      eq(c.status, 200, '给待删除任务加评论');
      const a1 = await api('GET', '/api/activity?task_id=' + id, { token: ctx.boss });
      eq(a1.status, 200, '删除前任务动态');
      ok(a1.data.length >= 2, '应有发起与评论动态');
      const d = await api('POST', '/api/task/delete', { token: ctx.boss, body: { id } });
      eq(d.status, 200, '数量删除任务');
      eq(db.tasks.some(t => t.id === id), false, '任务已删');
      eq(db.nodes.some(n => n.task_id === id), false, '节点已删');
      eq(db.task_members.some(t => t.task_id === id), false, '协作关系已删');
      eq(db.comments.some(c => c.task_id === id), false, '评论已删');
      eq(db.wflog.some(l => l.task_id === id), false, '动态已删');
      eq((await api('GET', '/api/comments?task_id=' + id, { token: ctx.boss })).status, 404, '删后评论 404');
      eq((await api('GET', '/api/activity?task_id=' + id, { token: ctx.boss })).status, 404, '删后动态 404');
      const all = await api('GET', '/api/activity', { token: ctx.boss });
      ok(all.data.every(x => db.tasks.some(t => t.id === x.task_id)), '全量动态无孤儿');
      return '5 张表清理完毕；查询 404；全局动态无孤儿';
    });

    await test('SRV-18', '登录失败节流：同一 IP+姓名 60 秒内第 14 次起 429', async () => {
      const statuses = [];
      for (let i = 0; i < 14; i++) {
        const r = await login('不存在的限流用户', 'wrong');
        statuses.push(r.r.status);
      }
      eq(statuses.slice(0, 13).every(x => x === 401), true, '前 13 次仍 401');
      eq(statuses[13], 429, '第 14 次 429');
      return '前 13 次 401，第 14 次 429';
    });

    await test('SRV-21', '审批闭环：越权拒绝、驳回/批准/撤回、批准后落库与级联清理', async () => {
      // 可见性与越权
      const liApps = await api('GET', '/api/approvals', { token: ctx.li });
      eq(liApps.status, 200, '成员可查自己的申请');
      ok(!liApps.data.some(a => a.id === ctx.zhangPublishAppr), '成员看不到他人申请');
      eq((await api('POST', '/api/approval/resolve', { token: ctx.li, body: { id: ctx.zhangPublishAppr, action: 'approve' } })).status, 403, '成员不能审核');
      eq((await api('POST', '/api/approval/withdraw', { token: ctx.li, body: { id: ctx.zhangDeleteAppr } })).status, 403, '成员不能撤回他人申请');
      // 无关成员删除任务403；协作人(非主办)提交删除也 403
      eq((await api('POST', '/api/task/delete', { token: ctx.li, body: { id: 1 } })).status, 403, '无关成员删张三任务403');
      eq((await api('POST', '/api/task/delete', { token: ctx.li, body: { id: 3 } })).status, 403, '协作人非主办删任务403');
      // 负责人 bootstrap 带待审批
      const b = await api('GET', '/api/bootstrap', { token: ctx.boss });
      const pendIds = b.data.approvals.map(a => a.id);
      ok(pendIds.includes(ctx.zhangPublishAppr) && pendIds.includes(ctx.zhangDeleteAppr) && pendIds.includes(ctx.zhangCompleteAppr), '负责人看到三条待审批');
      // 驳回发布：不落库
      const rej = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: ctx.zhangPublishAppr, action: 'reject', note: '范围太宽' } });
      eq(rej.status, 200, '驳回成功');
      eq(rej.data.status, 'rejected', '状态 rejected');
      ok(!db.tasks.some(t => t.title === '张三协作请求'), '被驳回的发布未落库');
      // 批准完结：任务3的节点尚未全部完成 → 申请失效，任务不得误归档（P1-2）
      const fc = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: ctx.zhangCompleteAppr, action: 'approve' } });
      eq(fc.status, 409, '节点未全部完成时批准完结被拒');
      eq(fc.data.code, 'NODES_NOT_DONE', '返回 NODES_NOT_DONE');
      eq(db.tasks.find(t => t.id === 3).status !== 'done', true, '任务3未被误归档');
      const inv = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.id === ctx.zhangCompleteAppr);
      eq(inv && inv.status, 'invalid', '完结申请置为已失效');
      eq((await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: ctx.zhangCompleteAppr, action: 'approve' } })).status, 409, '已处理申请防重复');
      // 撤回后不可批准
      const nw = await api('POST', '/api/task/add', { token: ctx.zhang, headers: { 'Idempotency-Key': 'qa-appr-add-2' }, body: { title: '张三撤回测试', owners: [2], collaborators: [4] } });
      eq(nw.data.pending, true, '再次提交转审批');
      eq((await api('POST', '/api/approval/withdraw', { token: ctx.zhang, body: { id: nw.data.approval_id } })).status, 200, '申请人可撤回');
      eq((await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: nw.data.approval_id, action: 'approve' } })).status, 409, '撤回后不可批准');
      // 批准删除：级联清理
      const dl = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: ctx.zhangDeleteAppr, action: 'approve' } });
      eq(dl.status, 200, '批准删除成功');
      ok(!db.tasks.some(t => t.id === 3), '任务3已删除');
      ok(!db.nodes.some(n => n.task_id === 3), '节点已清理');
      ok(!db.task_members.some(x => x.task_id === 3), '参与人已清理');
      ok(!db.comments.some(c => c.task_id === 3), '评论已清理');
      ok(!db.wflog.some(l => l.task_id === 3), '动态已清理');
      // 批准发布：真实落库且归属申请人
      const pk = await api('POST', '/api/task/add', { token: ctx.zhang, headers: { 'Idempotency-Key': 'qa-appr-add-3' }, body: { title: '张三协作请求-批准版', owners: [2], collaborators: [3, 4], nodes: [{ name: '李四节点', member_id: 3 }, { name: '王五节点', member_id: 4 }] } });
      eq(pk.data.pending, true, '发布申请已建');
      const ap = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: pk.data.approval_id, action: 'approve' } });
      eq(ap.status, 200, '批准发布成功');
      ok(ap.data.task_id > 0, '批准返回真实任务 id');
      const nt = db.tasks.find(t => t.id === ap.data.task_id);
      ok(nt && nt.ttype === 'collab' && nt.status === 'todo', '任务落库且为协作类型');
      eq(db.task_members.filter(x => x.task_id === ap.data.task_id && x.is_owner).map(x => x.member_id), [2], '主办人正确');
      eq(db.task_members.filter(x => x.task_id === ap.data.task_id && !x.is_owner).map(x => x.member_id).sort((a, c) => a - c), [3, 4], '协作人正确');
      eq(db.nodes.filter(n => n.task_id === ap.data.task_id).length, 2, '节点已创建');
      const wf = db.wflog.filter(l => l.task_id === ap.data.task_id && String(l.action).indexOf('发起任务') === 0);
      ok(wf.length === 1 && wf[0].actor === '张三' && String(wf[0].action).includes('审核人'), '动态归属申请人并注明审核人');
      return '驳回不落库；节点未完成时完结申请失效；批准删除/发布生效；撤回防重；级联清理完整';
    });

    await test('SRV-22', '节点驱动状态：勾完自动完结/转审批，重开自动退回，完结审核中不再算逾期提醒', async () => {
      // 1) 单人任务4（todo，主办张三，节点张三）勾完 → 自动 done；重开 → 退回 doing
      const t4n = db.nodes.find(n => n.task_id === 4);
      let r = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: t4n.id, done: true } });
      eq(r.status, 200, '张三勾任务4节点');
      eq(r.data.task_status, 'done', '接口返回任务自动完结');
      eq(db.tasks.find(t => t.id === 4).status, 'done', '任务4自动 done');
      r = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: t4n.id, done: false } });
      eq(r.data.task_status, 'doing', '重开节点任务退回进行中');
      eq(db.tasks.find(t => t.id === 4).status, 'doing', '任务4 doing');
      // 2) 协作任务：主办张三 + 协作李四，两节点均逾期
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '节点联动测试', owners: [2], collaborators: [3], due_date: addDays(TODAY, -3), nodes: [{ name: '联动节点甲', member_id: 2, due_date: addDays(TODAY, -3) }, { name: '联动节点乙', member_id: 3, due_date: addDays(TODAY, -3) }] } });
      eq(add.status, 200, '负责人建协作任务');
      const nid = add.data.task_id; ok(nid > 0, '返回任务 id');
      const nds = db.nodes.filter(n => n.task_id === nid);
      eq(nds.length, 2, '两节点已建');
      let g = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: nds.find(n => n.member_id === 2).id, done: true } });
      eq(g.data.task_status, 'doing', '部分完成自动转进行中');
      // 李四勾最后一个节点 → 涉他人，自动提交完结审批（申请人是勾选人李四），任务保持 doing，bootstrap 带 closing
      g = await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nds.find(n => n.member_id === 3).id, done: true } });
      eq(g.status, 200, '李四勾自己节点');
      eq(g.data.pending, true, '自动提交完结申请');
      eq(db.tasks.find(t => t.id === nid).status, 'doing', '审批前任务仍 doing');
      const b1 = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(b1.data.tasks.find(t => t.id === nid).closing, true, '任务标记 closing');
      const appr = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === nid);
      ok(appr && +appr.requester_id === 3, '待审完结申请归属勾选人李四');
      const rem = await api('GET', '/api/reminders/preview', { token: ctx.boss });
      const hasEntry = rem.data.items.some(i => (i.entries || []).some(e => String(e.node || '').includes('联动节点') || String(e.title || '').includes('节点联动测试')));
      eq(hasEntry, false, '完结审核中的任务不再进入逾期提醒');
      // 李四取消勾选 → 自动撤回 pending 完结申请
      g = await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nds.find(n => n.member_id === 3).id, done: false } });
      eq(g.status, 200, '李四取消勾选');
      const appr2 = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.id === appr.id);
      ok(!appr2 || appr2.status === 'withdrawn', '取消勾选撤回待审完结申请');
      // 李四再勾上 → 重新生成 pending（旧申请已撤回，不复用）
      g = await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nds.find(n => n.member_id === 3).id, done: true } });
      eq(g.data.pending, true, '再次勾选重新提交完结申请');
      const appr3 = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === nid);
      ok(appr3 && appr3.id !== appr.id, '新申请生效');
      const res = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: appr3.id, action: 'approve' } });
      eq(res.status, 200, '负责人批准完结');
      eq(db.tasks.find(t => t.id === nid).status, 'done', '批准后任务 done');
      const b2 = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(b2.data.tasks.find(t => t.id === nid).closing, false, '批准后 closing 清除');
      // 重开节点：协作人（非任务负责人）在任务已完成后取消勾选 → 转重开申请，任务保持 done
      g = await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nds.find(n => n.member_id === 3).id, done: false } });
      eq(g.status, 200, '李四申请重开节点');
      eq(g.data.pending, true, '重开转审批');
      eq(g.data.kind, 'reopen', '返回 reopen');
      eq(db.tasks.find(t => t.id === nid).status, 'done', '审批前任务仍 done');
      const nodeB = nds.find(n => n.member_id === 3);
      eq(db.nodes.find(n => n.id === nodeB.id).done, true, '审批前节点仍完成');
      const b3 = await api('GET', '/api/approvals', { token: ctx.boss });
      const ra = b3.data.find(a => a.kind === 'reopen' && a.status === 'pending' && +a.task_id === nid);
      ok(ra && ra.summary && ra.summary.node_name === '联动节点乙', '重开申请带节点摘要');
      // 重复申请去重
      const dup = await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nodeB.id, done: false } });
      eq(dup.data.dup, true, '重复重开申请去重');
      eq(dup.data.approval_id, ra.id, '去重返回同一申请');
      // 驳回重开：任务保持 done、节点保持完成
      let rj = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: ra.id, action: 'reject', note: '暂不重开' } });
      eq(rj.status, 200, '驳回重开申请');
      eq(db.tasks.find(t => t.id === nid).status, 'done', '驳回后任务仍 done');
      eq(db.nodes.find(n => n.id === nodeB.id).done, true, '驳回后节点仍完成');
      // 再次申请并批准：节点重开、任务退回 doing、completed_at 清空
      g = await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nodeB.id, done: false } });
      eq(g.data.pending, true, '再次提交重开申请');
      const ra2 = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.kind === 'reopen' && a.status === 'pending' && +a.task_id === nid);
      ok(ra2 && ra2.id !== ra.id, '新重开申请生效');
      const rr = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: ra2.id, action: 'approve' } });
      eq(rr.status, 200, '批准重开');
      eq(db.tasks.find(t => t.id === nid).status, 'doing', '重开后任务 doing');
      eq(db.tasks.find(t => t.id === nid).completed_at, null, '重开后 completed_at 清空');
      eq(db.nodes.find(n => n.id === nodeB.id).done, false, '节点已重开');
      const dl = await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: nid } });
      eq(dl.status, 200, '清理测试任务');
      return '单人自动完结/退回；协作自动转完结审批并撤回/重提；closing 标记与提醒排除正确；协作人重开须审批且驳回/批准行为正确';
    });

    await test('SRV-23', '负责人直接完结关闭待审完结申请；任务负责人可直接重开节点；completed_at 随状态写入/清空', async () => {
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '负责人直完结测试', owners: [2], collaborators: [3], nodes: [{ name: '直完结节点甲', member_id: 2 }, { name: '直完结节点乙', member_id: 3 }] } });
      eq(add.status, 200, '负责人建协作任务');
      const nid = add.data.task_id;
      const nds = db.nodes.filter(n => n.task_id === nid);
      let g = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: nds.find(n => n.member_id === 2).id, done: true } });
      eq(g.data.task_status, 'doing', '部分完成转进行中');
      g = await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nds.find(n => n.member_id === 3).id, done: true } });
      eq(g.data.pending, true, '协作人勾完最后节点转完结审批');
      const appr = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === nid);
      ok(appr, '待审完结申请存在');
      // P1-3：负责人直接置为已完成 → 待审完结申请自动关闭为 approved
      const direct = await api('POST', '/api/task/status', { token: ctx.boss, body: { id: nid, status: 'done' } });
      eq(direct.status, 200, '负责人直接完结');
      const td = db.tasks.find(t => t.id === nid);
      eq(td.status, 'done', '任务 done');
      ok(td.completed_at, '直接完结写入 completed_at');
      const ap = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.id === appr.id);
      eq(ap && ap.status, 'approved', '待审完结申请自动关闭为 approved');
      // 幂等：再次置 done 不报错、不覆盖完成时间
      const firstCompleted = td.completed_at;
      const again = await api('POST', '/api/task/status', { token: ctx.boss, body: { id: nid, status: 'done' } });
      eq(again.status, 200, '重复置 done 幂等');
      eq(db.tasks.find(t => t.id === nid).completed_at, firstCompleted, 'completed_at 不被覆盖');
      // P1-1：任务负责人（非 boss）可直接重开自己负责的已完成任务节点
      const own = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: nds.find(n => n.member_id === 2).id, done: false } });
      eq(own.status, 200, '任务负责人直接重开节点');
      eq(own.data.pending, false, '负责人重开不转审批');
      eq(db.tasks.find(t => t.id === nid).status, 'doing', '负责人重开后任务退回 doing');
      eq(db.tasks.find(t => t.id === nid).completed_at, null, '负责人重开后 completed_at 清空');
      // 再勾回：非 boss 负责人 + 协作任务 → 转完结审批；批准后 done 且写入完成时间
      g = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: nds.find(n => n.member_id === 2).id, done: true } });
      eq(g.data.pending, true, '再勾回转完结审批');
      const appr2 = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === nid);
      ok(appr2 && appr2.id !== appr.id, '生成新完结申请');
      const ok2 = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: appr2.id, action: 'approve' } });
      eq(ok2.status, 200, '批准完结');
      const td2 = db.tasks.find(t => t.id === nid);
      eq(td2.status, 'done', '批准后 done');
      ok(td2.completed_at, '批准完结写入 completed_at');
      const dl = await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: nid } });
      eq(dl.status, 200, '清理测试任务');
      return '负责人直接完结关闭待审申请；负责人可直接重开节点；completed_at 写入/清空正确';
    });

    await test('SRV-24', '节点未全部完成时完结审批失效（P1-2）：直接勾选场景与 status 场景一致', async () => {
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '完结失效守卫测试', owners: [2], collaborators: [3], nodes: [{ name: '守卫节点甲', member_id: 2 }, { name: '守卫节点乙', member_id: 3 }] } });
      const nid = add.data.task_id;
      const nds = db.nodes.filter(n => n.task_id === nid);
      await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nds.find(n => n.member_id === 3).id, done: true } });
      // 主办人张三通过 status 申请完结（节点甲未完成）→ 生成 pending complete
      const req = await api('POST', '/api/task/status', { token: ctx.zhang, body: { id: nid, status: 'done' } });
      eq(req.status, 200, '主办人申请完结');
      eq(req.data.pending, true, '转完结审批');
      const appr = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === nid);
      ok(appr, '待审完结申请存在');
      const bad = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: appr.id, action: 'approve' } });
      eq(bad.status, 409, '节点未完成批准被拒');
      eq(bad.data.code, 'NODES_NOT_DONE', 'code NODES_NOT_DONE');
      eq(db.tasks.find(t => t.id === nid).status, 'doing', '任务状态未变（未被误完结）');
      const ap = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.id === appr.id);
      eq(ap && ap.status, 'invalid', '申请失效');
      eq((await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: appr.id, action: 'approve' } })).status, 409, '失效申请不可再批');
      // 节点补齐后重新申请 → 批准成功
      await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: nds.find(n => n.member_id === 2).id, done: true } });
      const req2 = await api('POST', '/api/task/status', { token: ctx.zhang, body: { id: nid, status: 'done' } });
      eq(req2.data.pending, true, '节点补齐后重新申请');
      const appr2 = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === nid);
      ok(appr2 && appr2.id !== appr.id, '生成新申请');
      const good = await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: appr2.id, action: 'approve' } });
      eq(good.status, 200, '节点补齐后批准成功');
      eq(db.tasks.find(t => t.id === nid).status, 'done', '任务 done');
      eq((await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: nid } })).status, 200, '清理测试任务');
      return '节点未完成时审批 409+invalid；补齐节点后新申请可批准';
    });

    await test('SRV-25', '超 24 小时待审完结申请进入负责人提醒（P2-3）', async () => {
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '久悬完结审批测试', owners: [2], collaborators: [3], nodes: [{ name: '久悬节点甲', member_id: 2 }, { name: '久悬节点乙', member_id: 3 }] } });
      const nid = add.data.task_id;
      const nds = db.nodes.filter(n => n.task_id === nid);
      await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: nds.find(n => n.member_id === 2).id, done: true } });
      await api('POST', '/api/node/toggle', { token: ctx.li, body: { id: nds.find(n => n.member_id === 3).id, done: true } });
      const appr = (await api('GET', '/api/approvals', { token: ctx.boss })).data.find(a => a.kind === 'complete' && a.status === 'pending' && +a.task_id === nid);
      ok(appr, '待审完结申请存在');
      // 刚创建的申请不应触发超时提醒
      const fresh = await api('GET', '/api/reminders/preview', { token: ctx.boss });
      eq((fresh.data.items.find(i => i.member_id === 1)?.entries || []).some(e => e.type === 'approval'), false, '刚创建不触发超时提醒');
      // 把申请 created_at 改到 25 小时前
      const row = db.settings.find(r => r.key === 'approval:' + appr.id);
      ok(row, '找到申请存储行');
      const rec = JSON.parse(row.value);
      rec.created_at = new Date(Date.now() - 25 * 3600 * 1000).toISOString();
      row.value = JSON.stringify(rec);
      const bossRem = await api('GET', '/api/reminders/preview', { token: ctx.boss });
      const be = (bossRem.data.items.find(i => i.member_id === 1)?.entries || []).find(e => e.type === 'approval');
      ok(be, '负责人提醒出现审批条目');
      eq(be.count, 1, '审批条目计数');
      eq(be.overdue, true, '审批条目标记 overdue');
      ok(be.titles && be.titles.includes('久悬完结审批测试'), '条目含待审任务标题');
      const content = bossRem.data.items.find(i => i.member_id === 1).content;
      ok(content.includes('完结申请待审批已超过 24 小时') && content.includes('久悬完结审批测试'), '提醒正文包含超时审批');
      const memRem = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      eq((memRem.data.items.find(i => i.member_id === 2)?.entries || []).some(e => e.type === 'approval'), false, '普通成员不收审批提醒');
      eq((await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: appr.id, action: 'reject' } })).status, 200, '驳回清理');
      eq((await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: nid } })).status, 200, '清理测试任务');
      return '超 24h 待审完结申请进入负责人提醒（含标题/计数/正文）；成员不收；新申请不触发';
    });

    await test('SRV-27', '负责人直接完结接口 forceClose：权限、剩余节点置完成、completed_at 与幂等', async () => {
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: 'forceClose权限测试', owners: [2], collaborators: [3], nodes: [{ name: '负责人节点甲', member_id: 2 }, { name: '他人节点乙', member_id: 3 }] } });
      eq(add.status, 200, '建协作任务');
      const nid = add.data.task_id;
      const nds = db.nodes.filter(n => n.task_id === nid);
      const nA = nds.find(n => n.member_id === 2), nB = nds.find(n => n.member_id === 3);
      // 无令牌 401、普通成员（含主办人）403 且不产生副作用
      const st0 = db.tasks.find(t => t.id === nid).status;
      eq((await api('POST', '/api/task/forceClose', { body: { id: nid } })).status, 401, '未登录 401');
      eq((await api('POST', '/api/task/forceClose', { token: ctx.zhang, body: { id: nid } })).status, 403, '普通成员 403');
      eq((await api('POST', '/api/task/forceClose', { token: ctx.li, body: { id: nid } })).status, 403, '协作人 403');
      eq(db.tasks.find(t => t.id === nid).status, st0, '越权调用后状态未变');
      // 参数校验
      eq((await api('POST', '/api/task/forceClose', { token: ctx.boss, body: {} })).status, 400, '缺 id 400');
      eq((await api('POST', '/api/task/forceClose', { token: ctx.boss, body: { id: 999999 } })).status, 404, '不存在任务 404');
      // 负责人先勾掉自己节点甲（不直接归档，因为乙未完成），再 forceClose
      const g = await api('POST', '/api/node/toggle', { token: ctx.boss, body: { id: nA.id, done: true } });
      eq(g.data.task_status, 'doing', '甲勾完但乙未勾，任务不归档');
      const doneAtA = db.nodes.find(n => n.id === nA.id).done_at;
      const fc = await api('POST', '/api/task/forceClose', { token: ctx.boss, body: { id: nid } });
      eq(fc.status, 200, '负责人 forceClose 200');
      eq(fc.data.closed_nodes, 1, '仅把 1 个剩余未勾节点置完成');
      eq(db.tasks.find(t => t.id === nid).status, 'done', '任务状态 done');
      ok(db.tasks.find(t => t.id === nid).completed_at, '写入 completed_at');
      ok(db.nodes.every(n => n.task_id !== nid || n.done), '全部节点置完成');
      eq(db.nodes.find(n => n.id === nA.id).done_at, doneAtA, '已勾节点的原完成时间不被覆盖');
      const act = await api('GET', '/api/activity?task_id=' + nid, { token: ctx.boss });
      ok(act.data.some(a => String(a.action || '').includes('负责人直接完结')), '动态记录负责人直接完结');
      // 幂等：已完成任务再次调用不报错、不改 completed_at
      const firstAt = db.tasks.find(t => t.id === nid).completed_at;
      const fc2 = await api('POST', '/api/task/forceClose', { token: ctx.boss, body: { id: nid } });
      eq(fc2.status, 200, '重复调用 200');
      eq(fc2.data.closed_nodes, 0, '重复调用 closed_nodes=0');
      eq(db.tasks.find(t => t.id === nid).completed_at, firstAt, 'completed_at 不变');
      return '401/403/400/404 正确；越权无副作用；剩余 1 节点置完成且原完成时间保留；幂等成立';
    });

    await test('SRV-28', '沟通未读红点：参与人隔离、本人豁免、单调已读游标与并发 CAS 收敛', async () => {
      // 鉴权与参数校验
      eq((await api('GET', '/api/comments/unread', {})).status, 401, '未登录 unread 401');
      eq((await api('POST', '/api/comment/read', { body: { task_id: 1, seen_at: Date.now() } })).status, 401, '未登录 read 401');
      eq((await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: 1 } })).status, 400, '缺 seen_at 400');
      eq((await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: 'abc', seen_at: Date.now() } })).status, 400, '非法 task_id 400');
      // 建两个任务：T1 张三(2)主办+李四(3)节点；T2 李四(3)独立（张三不可见）
      const a1 = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '未读红点T1', owners: [2], nodes: [{ name: '张三节点', member_id: 2 }, { name: '李四节点', member_id: 3 }] } });
      const a2 = await api('POST', '/api/task/add', { token: ctx.li, body: { title: '未读红点T2', owners: [3], nodes: [{ name: '李四独立节点', member_id: 3 }] } });
      const t1 = a1.data.task_id, t2 = a2.data.task_id;
      ok(t1 && t2, '测试任务创建成功');
      eq((await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: t2, seen_at: Date.now() } })).status, 403, '张三标记无权任务 T2 403');
      eq((await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: 999999, seen_at: Date.now() } })).status, 404, '不存在任务 read 404');

      // 初始 T1 无评论时张三无红点；李四在 T1 写一条后：张三与负责人(非作者)有未读，作者本人无未读
      let bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq((bz.data.unread_comments || {})[t1], undefined, '无评论时无红点');
      await sleep(15);
      await api('POST', '/api/comment', { token: ctx.li, body: { task_id: t1, body: '张三点一下进度' } });
      await api('POST', '/api/comment', { token: ctx.li, body: { task_id: t2, body: '仅李四自己的事项' } });
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      ok(bz.data.unread_comments[t1] && bz.data.unread_comments[t1].count === 1 && bz.data.unread_comments[t1].last_author === '李四', '张三点看到 T1 1 条未读及作者');
      eq(bz.data.unread_comments[t2], undefined, '张三点不可见 T2 红点不泄露');
      let bb = await api('GET', '/api/bootstrap', { token: ctx.boss });
      eq(bb.data.unread_comments[t1].count, 1, '负责人同样能看到他人新评论红点');
      let bl = await api('GET', '/api/bootstrap', { token: ctx.li });
      eq(bl.data.unread_comments[t1], undefined, '作者本人不因自己的评论亮红点');
      // 轻量轮询接口与 bootstrap 一致且不泄露 T2
      const un = await api('GET', '/api/comments/unread', { token: ctx.zhang });
      eq(un.status, 200, 'unread 轮询接口 200');
      ok(un.data.unread[t1] && !un.data.unread[t2], 'unread 接口只含可见任务未读');

      // 已读推进：以界面渲染出的第一条评论时间作为 seen_at
      const rows1 = await api('GET', '/api/comments?task_id=' + t1, { token: ctx.zhang });
      const ts1 = Date.parse(rows1.data[0].created_at);
      const r1 = await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: t1, seen_at: ts1 } });
      eq(r1.status, 200, '标记已读 200');
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.unread_comments[t1], undefined, '标记后红点消失（服务端持久化）');
      // 另一个设备（同账号另一 token 或重新登录）也读到已读状态
      const relog = await api('POST', '/api/login', { body: { name: '张三', code: 'zhangsan-code' } });
      const bz2 = await api('GET', '/api/bootstrap', { token: relog.data.token });
      eq(bz2.data.unread_comments[t1], undefined, '重新登录/换端后已读状态仍在');

      // 竞态保护：服务端返回列表后新到一条评论，旧 seen_at 的迟到已读请求不得把它误标已读
      await sleep(15);
      await api('POST', '/api/comment', { token: ctx.li, body: { task_id: t1, body: '第二条新意见' } });
      // 客户端带着上一轮的旧 seen_at 迟到上报
      await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: t1, seen_at: ts1 } });
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      ok(bz.data.unread_comments[t1] && bz.data.unread_comments[t1].count === 1, '旧 seen_at 不会误标新评论已读');
      // 未来时间戳被服务端截断为当前时间，且游标单调不回退
      await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: t1, seen_at: Date.now() + 3600 * 1000 } });
      await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: t1, seen_at: ts1 } });
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.unread_comments[t1], undefined, '已读游标不回退');

      // 并发多端同时标记不同 seen_at：CAS 重试收敛，最终游标 ≥ 最大值对应的时间，且不产生重复 settings 行
      await sleep(15);
      await api('POST', '/api/comment', { token: ctx.li, body: { task_id: t1, body: '并发前评论' } });
      await sleep(15);
      const cmtNow = await api('GET', '/api/comments?task_id=' + t1, { token: ctx.zhang });
      const lastTs = Date.parse(cmtNow.data[cmtNow.data.length - 1].created_at);
      await Promise.all([0, 1, 2, 3, 4, 5].map(i => api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: t1, seen_at: i % 2 ? lastTs : ts1 } })));
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.unread_comments[t1], undefined, '6 路并发 CAS 写后游标收敛到最新');
      const settingRows = db.settings.filter(r => r.key === 'cmt_read:2');
      eq(settingRows.length, 1, '并发写不产生重复 settings 行');

      // 删除评论后未读数按现存评论重算（不留幽灵计数）
      await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: t1, seen_at: 1 } }); // 不回退（被单调保护）
      return '401/400/403/404 校验通过；参与人可见/作者豁免/换端持久化；旧游标不误标与单调性；并发 CAS 收敛单行';
    });

    await test('SRV-29', '未读沟通并入每日提醒 + 超24小时多类型审批提醒 + 已读后不再进提醒', async () => {
      // 无截止日期任务（单靠节点不会触发任何提醒），李四作为协作人留言
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '李四留话任务', owners: [2], collaborators: [3], due_date: null, nodes: [{ name: '无期限事项A', member_id: 2 }, { name: '李四节点', member_id: 3 }] } });
      const nid = add.data.task_id;
      await api('POST', '/api/comment', { token: ctx.li, body: { task_id: nid, body: '请看一下现场尺寸' } });
      const pv = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      const zItem = pv.data.items.find(i => i.member_id === 2);
      ok(zItem && zItem.entries.some(e => e.type === 'comment' && e.count === 1 && e.task === '李四留话任务' && e.author === '李四'), '无临期节点但有未读沟通→进入张三提醒');
      ok(zItem.content.includes('1 条新意见') && zItem.content.includes('李四'), '文本正文含未读沟通说明');
      // 张三标记已读后，未读沟通不再出现在提醒预览（次日不再提醒）
      await api('POST', '/api/comment/read', { token: ctx.zhang, body: { task_id: nid, seen_at: Date.now() + 5000 } });
      const pv2 = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      eq(((pv2.data.items.find(i => i.member_id === 2) || {}).entries || []).filter(e => e.type === 'comment' && e.task === '李四留话任务').length, 0, '已读后不再进提醒');

      // 超 24h 发布/删除/完结/重开四类申请进入负责人提醒（构造 settings 审批记录聚焦提醒分支，SRV-21/25 已测真实创建流）
      const kinds = ['complete', 'publish', 'delete', 'reopen'];
      for (const k of kinds) {
        const id = 'TEST_' + k;
        db.settings.push({ key: 'approval:' + id, value: JSON.stringify({ id, kind: k, task_id: nid, title: '超时审批_' + k, requester_id: 2, requester_name: '张三', status: 'pending', created_at: new Date(Date.now() - 25 * 3600 * 1000).toISOString() }) });
      }
      const bp = await api('GET', '/api/reminders/preview', { token: ctx.boss });
      const bEntries = (bp.data.items.find(i => i.member_id === 1) || { entries: [] }).entries.filter(e => e.type === 'approval');
      eq(bEntries.map(e => e.kind).sort(), kinds.slice().sort(), '四类超时申请全部进入负责人提醒');
      ok(bp.data.items.find(i => i.member_id === 1).content.includes('发布申请待审批已超过 24 小时'), '正文按类型区分审批名称');
      const zp = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      eq(zp.data.items.some(i => i.entries.some(e => e.type === 'approval')), false, '普通成员不收审批提醒');
      db.settings = db.settings.filter(r => !String(r.key).startsWith('approval:TEST_'));
      await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: nid } });
      return '未读沟通触发提醒且已读后消失；四类超24h审批入负责人提醒且按类型标名；成员不收审批提醒';
    });

    await test('SRV-30', '审批结果红点游标：成员可见我的申请、历史不炸屏、新结果点亮、标已读消除与换端持久', async () => {
      // 成员未登录调 mark-seen 401、缺参数 400
      eq((await api('POST', '/api/approvals/mark-seen', { body: { seen_at: Date.now() } })).status, 401, '未登录 401');
      eq((await api('POST', '/api/approvals/mark-seen', { token: ctx.zhang, body: {} })).status, 400, '缺 seen_at 400');
      // 用一个全新成员验证基线：首次 bootstrap 之前就有 1 小时前已处理的审批记录，首次打开不应点亮历史红点
      const nm = await api('POST', '/api/member/add', { token: ctx.boss, body: { name: '审批红点新成员', code: 'nmx12345' } });
      const newId = nm.data.id;
      db.settings.push({ key: 'approval:HIST_NEW_1', value: JSON.stringify({ id: 'HIST_NEW_1', kind: 'publish', title: '上线前旧申请', requester_id: newId, requester_name: '审批红点新成员', status: 'approved', created_at: new Date(Date.now() - 7200_000).toISOString(), resolved_at: new Date(Date.now() - 3600_000).toISOString(), resolved_by: '负责人' }) });
      const ntok = (await api('POST', '/api/login', { body: { name: '审批红点新成员', code: 'nmx12345' } })).data.token;
      const b0 = await api('GET', '/api/bootstrap', { token: ntok });
      eq(b0.data.appr_result_unread, 0, '首次启用无历史红点轰炸（基线落库）');
      // 新成员提交一个涉他人（含张三/李四）的发布申请
      const req1 = await api('POST', '/api/task/add', { token: ntok, body: { title: '张三申请审批红点验证', owners: [newId], collaborators: [3], nodes: [{ name: '申请节点', member_id: 3 }] } });
      eq(req1.status, 200, '申请提交成功');
      ok(req1.data.pending || req1.data.approval_id, '涉他人发布转待审批');
      // 负责人审批列表能看到；成员 /api/approvals 只含自己的申请
      const memList = await api('GET', '/api/approvals', { token: ntok });
      ok(memList.data.length >= 1 && memList.data.every(a => +a.requester_id === newId), '成员审批列表只含本人申请');
      const target = memList.data.find(a => a.title === '张三申请审批红点验证');
      ok(target, '找到该申请记录');
      // 负责人驳回并写原因 → 张三出现新结果红点
      await sleep(15);
      eq((await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: target.id, action: 'reject', note: '预算不足请先压缩报价' } })).status, 200, '负责人驳回');
      const b1 = await api('GET', '/api/bootstrap', { token: ntok });
      eq(b1.data.appr_result_unread, 1, '驳回后申请人出现 1 条结果未读');
      const un1 = await api('GET', '/api/comments/unread', { token: ntok });
      eq(un1.data.appr_result_unread, 1, '轮询接口同步 appr_result_unread');
      const after = await api('GET', '/api/approvals', { token: ntok });
      const rej = after.data.find(a => a.id === target.id);
      ok(rej && rej.status === 'rejected' && rej.note === '预算不足请先压缩报价' && !!rej.resolved_at, '成员能查到驳回状态/原因/时间');
      // 标已读后红点消除
      const maxRes = Date.parse(rej.resolved_at);
      eq((await api('POST', '/api/approvals/mark-seen', { token: ntok, body: { seen_at: maxRes } })).status, 200, '标已读成功');
      eq((await api('GET', '/api/bootstrap', { token: ntok })).data.appr_result_unread, 0, '标已读后红点消除');
      // 旧游标迟到上报不能回退（单调性）
      await api('POST', '/api/approvals/mark-seen', { token: ntok, body: { seen_at: maxRes - 60000 } });
      await sleep(15);
      const req2 = await api('POST', '/api/task/add', { token: ntok, body: { title: '张三申请第二条', owners: [newId], collaborators: [3], nodes: [{ name: '申请节点2', member_id: 3 }] } });
      ok(req2.data.pending || req2.data.approval_id, '第二条申请进入审批');
      const list2 = await api('GET', '/api/approvals', { token: ntok });
      const t2 = list2.data.find(a => a.title === '张三申请第二条');
      await api('POST', '/api/approval/resolve', { token: ctx.boss, body: { id: t2.id, action: 'approve' } });
      eq((await api('GET', '/api/bootstrap', { token: ntok })).data.appr_result_unread, 1, '旧游标未回退、批准新结果正常点亮');
      return '成员审批列表隔离；驳回原因可查；新结果点亮红点；标已读消除与单调性成立';
    });

    await test('SRV-31', '代完结 closed_via 标记与清除、批量已读接口权限过滤与竞态保护', async () => {
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '代完结标记测试', owners: [2], collaborators: [3], nodes: [{ name: '甲的节点', member_id: 2 }, { name: '乙的节点', member_id: 3 }] } });
      const nid = add.data.task_id;
      const nds = db.nodes.filter(n => n.task_id === nid);
      const nA = nds.find(n => n.member_id === 2), nB = nds.find(n => n.member_id === 3);
      await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: nA.id, done: true } });
      eq(db.nodes.find(n => n.id === nA.id).closed_via || null, null, '本人勾选节点无代完结标记');
      await api('POST', '/api/task/forceClose', { token: ctx.boss, body: { id: nid } });
      eq(db.nodes.find(n => n.id === nA.id).closed_via || null, null, '原本已勾节点未被改成代完结');
      eq(db.nodes.find(n => n.id === nB.id).closed_via, 'boss_force', 'forceClose 剩余节点写入 boss_force 标记');
      // 负责人手动重开再勾回 → closed_via 清为 null
      await api('POST', '/api/node/toggle', { token: ctx.boss, body: { id: nB.id, done: false } });
      eq(db.nodes.find(n => n.id === nB.id).closed_via || null, null, '手动重开清除代完结标记');
      await api('POST', '/api/node/toggle', { token: ctx.boss, body: { id: nB.id, done: true } });
      eq(db.nodes.find(n => n.id === nB.id).closed_via || null, null, '重勾节点为普通完成无代完结标记');

      // 批量已读：构造两个有他人评论的任务（T2 无权可见）→ 只标有权任务，越权项被静默忽略
      const mk = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '批量已读A', owners: [2], collaborators: [3], nodes: [{ name: 'A1', member_id: 2 }] } });
      const tA = mk.data.task_id;
      const mk2 = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '批量已读B_李四私有', owners: [3], nodes: [{ name: 'B1', member_id: 3 }] } });
      const tB = mk2.data.task_id;
      await api('POST', '/api/comment', { token: ctx.li, body: { task_id: tA, body: 'A意见' } });
      await api('POST', '/api/comment', { token: ctx.li, body: { task_id: tB, body: 'B意见' } });
      let bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      ok(bz.data.unread_comments[tA] && bz.data.unread_comments[tA].count >= 1, '张三起初有 tA 未读');
      eq(bz.data.unread_comments[tB], undefined, 'tB 本来对张三不可见');
      // 张三尝试批量已读含 tB 的非法 seen_at 校验 + 超量 101 项返回 400
      eq((await api('POST', '/api/comment/read-all', { token: ctx.zhang, body: { items: 'x' } })).status, 400, '非数组 400');
      eq((await api('POST', '/api/comment/read-all', { token: ctx.zhang, body: { items: new Array(101).fill({ task_id: tA, seen_at: Date.now() }) } })).status, 400, '超 100 项 400');
      eq((await api('POST', '/api/comment/read-all', { body: { items: [] } })).status, 401, '未登录 401');
      const br = await api('POST', '/api/comment/read-all', { token: ctx.zhang, body: { items: [{ task_id: tA, seen_at: Date.now() + 5000 }, { task_id: tB, seen_at: Date.now() + 5000 }] } });
      eq(br.status, 200, '批量已读 200');
      eq(br.data.updated, 1, '只处理 1 个可见任务');
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.unread_comments[tA], undefined, '批量已读后 tA 红点消除');
      // 张三对 tB 的游标没被越权写入（检查张三自己的 cmt_read:2 不含 tB 键；李四自己的游标因发过言自然会推进）
      const zCur = db.settings.find(r => r.key === 'cmt_read:2');
      eq(zCur && JSON.parse(zCur.value)[String(tB)], undefined, '越权项未写入本人游标');
      return '代完结标记写入/保留/清除正确；批量已读权限过滤、参数校验、401 通过';
    });

    await test('SRV-32', '新分派/改派提醒：assigned_at 追踪、本人派己豁免、改名不重复骚扰、邮件去重与已读', async () => {
      // 权限与参数校验
      eq((await api('POST', '/api/node-assign/read', { body: { task_id: 1, seen_at: Date.now() } })).status, 401, '未登录 401');
      eq((await api('POST', '/api/node-assign/read', { token: ctx.zhang, body: { task_id: 1 } })).status, 400, '缺 seen_at 400');
      // 先保证两人已有基线
      await api('GET', '/api/bootstrap', { token: ctx.zhang });
      await api('GET', '/api/bootstrap', { token: ctx.li });

      // 负责人建任务：主办张三(2)、协作李四(3)，初始节点给李四，无截止日期
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '新派提醒任务', owners: [2], collaborators: [3], nodes: [{ name: '李四原始节点', member_id: 3 }] } });
      const tid = add.data.task_id;
      // 李四对自己执行的新节点有提醒；张三没有（还没派给他的节点）
      let bl = await api('GET', '/api/bootstrap', { token: ctx.li });
      ok(bl.data.assign_unread && bl.data.assign_unread[tid] && bl.data.assign_unread[tid].count === 1, '李四有 1 个新派节点提醒');
      let bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.assign_unread[tid], undefined, '张三暂未收到该节点提醒');

      // 负责人通过 task/update 新增一个节点给张三（模拟「编辑任务里加节点」场景）
      const curT = bl.data.tasks.find(t => t.id === tid);
      const nodesPayload = curT.nodes.map(n => ({ id: n.id, name: n.name, member_id: n.member_id, due_date: n.due_date, done: n.done }));
      nodesPayload.push({ id: null, name: '刚加给张三的节点', member_id: 2, due_date: null, done: false });
      eq((await api('POST', '/api/task/update', { token: ctx.boss, body: { id: tid, nodes: nodesPayload } })).status, 200, 'task/update 加节点成功');
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      ok(bz.data.assign_unread[tid] && bz.data.assign_unread[tid].count === 1, '张三出现新加节点的未读提醒');

      // 邮件并入：无临期节点也会因「新分派待处理」进入张三提醒
      const pvZ = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      const zNodes = (pvZ.data.items.find(i => i.member_id === 2) || { entries: [] }).entries.filter(e => e.type === 'node');
      ok(zNodes.some(e => e.tag === '新分派待处理' && e.node === '刚加给张三的节点'), '邮件提醒含新分派待处理节点');

      // 轮询接口同步 assign_unread
      const poll = await api('GET', '/api/comments/unread', { token: ctx.zhang });
      ok(poll.data.assign_unread && poll.data.assign_unread[tid], '轮询接口同步 assign_unread');

      // 只改节点名称/加截止日期不改执行人 → assigned_at 不变（张三标记已读后，再改名称不重复骚扰）
      const lastAt = Date.parse(bz.data.assign_unread[tid].last_at);
      eq((await api('POST', '/api/node-assign/read', { token: ctx.zhang, body: { task_id: tid, seen_at: lastAt } })).status, 200, '标记新派已知悉');
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.assign_unread[tid], undefined, '标记已读后新派红点消除');
      const afterT = (await api('GET', '/api/bootstrap', { token: ctx.boss })).data.tasks.find(t => t.id === tid);
      const aPayload = afterT.nodes.map(n => ({ id: n.id, name: n.name === '刚加给张三的节点' ? '张三新节点(改名的)' : n.name, member_id: n.member_id, due_date: n.due_date, done: n.done }));
      await api('POST', '/api/task/update', { token: ctx.boss, body: { id: tid, nodes: aPayload } });
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.assign_unread[tid], undefined, '只改节点名不重新骚扰执行人');

      // 同一节点既是「今天截止」又是「新改派」：邮件内该节点只出现一次（去重）
      await sleep(15);
      const reT = (await api('GET', '/api/bootstrap', { token: ctx.boss })).data.tasks.find(t => t.id === tid);
      const rePayload = reT.nodes.map(n => ({ id: n.id, name: n.name, member_id: n.name === '李四原始节点' ? 2 : n.member_id, due_date: n.name === '李四原始节点' ? TODAY : n.due_date, done: n.done }));
      await api('POST', '/api/task/update', { token: ctx.boss, body: { id: tid, nodes: rePayload } });
      const pvZ2 = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      const matchDue = pvZ2.data.items.find(i => i.member_id === 2).entries.filter(e => e.type === 'node' && e.node === '李四原始节点');
      eq(matchDue.length, 1, '同时临期与新分派的同一节点在提醒中只出现一次');
      eq(matchDue[0].tag, '今天截止', '优先保留更紧迫的临期标签');
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.assign_unread[tid].count, 1, '改派后新执行人收到改派提醒且按新分派计算');
      // 执行人直接把这个新分派节点勾完 → 因 !done 条件自动不再亮
      const newNodeForZ = bz.data.tasks.find(t => t.id === tid).nodes.find(n => n.name === '李四原始节点' && n.member_id === 2);
      await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: newNodeForZ.id, done: true } });
      bz = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      eq(bz.data.assign_unread[tid], undefined, '节点已被本人完成后不再亮新派提醒');

      // 本人分派给自己的节点不给自己亮红点
      await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '负责人自建自用节点', owners: [1], nodes: [{ name: '自己派给自己的活', member_id: 1 }] } });
      const bb = await api('GET', '/api/bootstrap', { token: ctx.boss });
      eq(Object.values(bb.data.assign_unread).some(u => u && u.count > 0), false, '本人派给自己的节点对自己豁免');
      await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: tid } });
      return '新加/改派触发提醒、本人派己豁免、改名不重复、邮件去重、完成后自动消与接口鉴权全通过';
    });

    await test('SRV-33', '节点截止日期：创建不隐式继承任务日期；显式填写/编辑保存与清空一致', async () => {
      const d5 = addDays(TODAY, 5), d2 = addDays(TODAY, 2), d1 = addDays(TODAY, 1);
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '节点日期保存测试', owners: [2], due_date: d5, nodes: [
        { name: '显式日期节点', member_id: 2, due_date: d2 },
        { name: '未填日期节点', member_id: 2 },
      ] } });
      eq(add.status, 200, '创建成功');
      const tid = add.data.task_id;
      let t = (await api('GET', '/api/bootstrap', { token: ctx.boss })).data.tasks.find(x => x.id === tid);
      ok(t, '任务可查询');
      eq(t.due_date, d5, '任务截止日保存');
      const n1 = t.nodes.find(n => n.name === '显式日期节点'), n2 = t.nodes.find(n => n.name === '未填日期节点');
      eq(n1.due_date, d2, '节点显式日期保存');
      eq(n2.due_date, null, '未填日期的节点不继承任务截止日');
      const payload = t.nodes.map(n => ({ id: n.id, name: n.name, member_id: n.member_id, due_date: n.name === '未填日期节点' ? d1 : null, done: n.done }));
      eq((await api('POST', '/api/task/update', { token: ctx.boss, body: { id: tid, nodes: payload } })).status, 200, '编辑保存成功');
      t = (await api('GET', '/api/bootstrap', { token: ctx.boss })).data.tasks.find(x => x.id === tid);
      eq(t.nodes.find(n => n.name === '未填日期节点').due_date, d1, '编辑补填日期保存');
      eq(t.nodes.find(n => n.name === '显式日期节点').due_date, null, '编辑清空日期不继承任务日期');
      await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: tid } });
      return '新建节点不隐式继承；显式日期/编辑补填与清空均按提交值落库';
    });

    await test('SRV-34', '主办人编辑边界：可改本人主办任务；非主办 403；编辑直接改完结须走审批', async () => {
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '主办人编辑边界测试', owners: [2], collaborators: [3], nodes: [{ name: '李四节点', member_id: 3 }] } });
      eq(add.status, 200, '创建协作任务');
      const tid = add.data.task_id;
      const e1 = await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: tid, title: '主办人改名后的任务', due_date: TODAY } });
      eq(e1.status, 200, '主办人可编辑自己主办任务');
      eq(db.tasks.find(t => t.id === tid).title, '主办人改名后的任务', '标题已更新');
      eq((await api('POST', '/api/task/update', { token: ctx.li, body: { id: tid, title: '协作人越权改名' } })).status, 403, '协作人不能编辑');
      eq((await api('POST', '/api/task/lock', { token: ctx.li, body: { task_id: tid } })).status, 403, '协作人不能取锁');
      const lk = await api('POST', '/api/task/lock', { token: ctx.zhang, body: { task_id: tid } });
      eq(lk.status, 200, '主办人可取得编辑锁');
      const hb = await api('POST', '/api/task/lock/heartbeat', { token: ctx.zhang, body: { task_id: tid, token: lk.data.token } });
      eq(hb.status, 200, '主办人可续期自己编辑锁');
      const fin = await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: tid, title: '主办人改名后的任务', status: 'done', lock_token: lk.data.token } });
      eq(fin.status, 200, '主办人编辑提交完结');
      eq(fin.data.pending, true, '涉及他人时完结转审批');
      eq(fin.data.kind, 'complete', '返回完结审批类型');
      eq(db.tasks.find(t => t.id === tid).status, 'todo', '审批前状态未变');
      const withdraw = await api('POST', '/api/approval/withdraw', { token: ctx.zhang, body: { id: fin.data.approval_id } });
      eq(withdraw.status, 200, '主办人可撤回完结申请');
      const solo = await api('POST', '/api/task/add', { token: ctx.zhang, headers: { 'Idempotency-Key': 'qa-solo-edit-done-1' }, body: { title: '主办人本人任务编辑完结', owners: [2], nodes: [{ name: '自己的节点', member_id: 2 }] } });
      eq(solo.status, 200, '创建本人任务');
      const finSolo = await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: solo.data.task_id, title: '主办人本人任务编辑完结', status: 'done' } });
      eq(finSolo.status, 200, '本人任务编辑完结成功');
      ok(!finSolo.data.pending, '本人任务完结无需审批');
      eq(db.tasks.find(t => t.id === solo.data.task_id).status, 'done', '本人任务已完结');
      await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: tid } });
      await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: solo.data.task_id } });
      return '主办人可编辑/取锁/续期；非主办 403；协作任务编辑完结转审批且不走后门；本人任务直接完结';
    });

    await test('SRV-35', '成员编辑不能改成员关系：删协作/加主办/改派他人节点/删他人节点均 403，改标题与保留原样节点仍 200', async () => {
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: '成员关系越权测试', owners: [2], collaborators: [3], nodes: [{ name: '李四节点', member_id: 3 }, { name: '张三节点', member_id: 2 }] } });
      eq(add.status, 200, '创建协作任务');
      const tid = add.data.task_id;
      const liNode = db.nodes.find(n => +n.task_id === +tid && +n.member_id === 3);
      const zhangNode = db.nodes.find(n => +n.task_id === +tid && +n.member_id === 2);
      ok(!!liNode && !!zhangNode, '两侧节点已建立');
      eq((await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: tid, owners: [2], collaborators: [] } })).status, 403, '主办人不能删协作人（防变成 solo 直接完结）');
      eq((await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: tid, owners: [2, 4] } })).status, 403, '主办人不能加主办');
      eq((await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: tid, nodes: [{ id: liNode.id, name: '李四节点', member_id: 2 }] } })).status, 403, '主办人不能把他人节点改派给自己');
      eq((await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: tid, nodes: [], node_delete: [liNode.id] } })).status, 403, '主办人不能删他人节点');
      eq((await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: tid, nodes: [{ name: '新派给李四', member_id: 3 }] } })).status, 403, '主办人不能把新节点派给他人');
      eq(db.task_members.filter(x => +x.task_id === +tid && x.is_owner === false && +x.member_id === 3).length, 1, '协作关系未被改动');
      eq(+db.nodes.find(n => n.id === liNode.id).member_id, 3, '他人节点执行人未变');
      const keep = await api('POST', '/api/task/update', { token: ctx.zhang, body: { id: tid, title: '成员关系越权测试-已改名', nodes: [{ id: liNode.id, name: '李四节点', member_id: 3 }, { id: zhangNode.id, name: '张三节点改', member_id: 2 }] } });
      eq(keep.status, 200, '原样保留他人节点时允许保存');
      eq(db.tasks.find(t => +t.id === +tid).title, '成员关系越权测试-已改名', '标题已更新');
      eq(+db.nodes.find(n => n.id === liNode.id).member_id, 3, '原样保存后他人节点仍未变');
      // 负责人不受限
      eq((await api('POST', '/api/task/update', { token: ctx.boss, body: { id: tid, owners: [2], collaborators: [] } })).status, 200, '负责人可改成员关系');
      await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: tid } });
      return '成员改成员关系/改派/删他人节点全 403；标题与保留原样节点 200；负责人不受限';
    });

    await test('SRV-26', '登出吊销持久化：token_revoke 写入 settings；重启后的新进程仍拒绝旧令牌（P2-4）', async () => {
      const w = await token('王五', 'wangwu-code');
      eq((await api('GET', '/api/bootstrap', { token: w })).status, 200, '登出前王五令牌可用');
      eq((await api('POST', '/api/logout', { token: w })).status, 200, '王五登出');
      const rows = db.settings.filter(r => String(r.key || '').startsWith('token_revoke:'));
      ok(rows.length >= 1, '吊销记录写入 settings');
      ok(rows.some(r => { try { return JSON.parse(r.value).exp > Date.now(); } catch (e) { return false; } }), '吊销记录带未过期 exp');
      // 新起一个真实 server.js 进程（模拟重启，内存 REVOKED 为空）指向同一 mock 库
      const probe2 = net.createServer();
      const port2 = await listen(probe2, 0);
      await new Promise(r => probe2.close(r));
      const base2 = `http://127.0.0.1:${port2}`;
      const child2 = spawn(process.execPath, [path.join(ROOT, 'app', 'server.js')], {
        cwd: ROOT,
        env: Object.assign({}, process.env, { PORT: String(port2), HOST: '127.0.0.1', SUPABASE_URL: `http://127.0.0.1:${mockPort}`, SUPABASE_ANON_KEY: 'local-anon-key', PUBLIC_URL: 'https://test.local' }),
        stdio: ['ignore', 'pipe', 'pipe'],
      });
      let logs2 = '';
      child2.stdout.on('data', d => logs2 += String(d));
      child2.stderr.on('data', d => logs2 += String(d));
      try {
        let up = false;
        for (let i = 0; i < 100; i++) {
          if (child2.exitCode != null) throw new Error('second server exited early: ' + logs2);
          try { const r = await fetch(base2 + '/index.html'); if (r.ok) { up = true; break; } } catch (_) {}
          await sleep(100);
        }
        if (!up) throw new Error('second server did not start: ' + logs2);
        const rr = await fetch(base2 + '/api/bootstrap', { headers: { Authorization: 'Bearer ' + w } });
        eq(rr.status, 401, '重启后旧令牌仍 401');
        const login2 = await fetch(base2 + '/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: '王五', code: 'wangwu-code' }) });
        eq(login2.status, 200, '重启后正常登录可用');
      } finally {
        child2.kill();
        await sleep(150);
      }
      return '吊销记录持久化到 settings；重启后的新进程仍返回 401';
    });
    await test('SRV-37', 'F1 任务级今天/明天截止进提醒：主办人收到、后天不发、已完成不发、待完结不发、非主办人不收到', async () => {
      const today = bjDate();
      const mk = async (title, due, owners = [2]) => (await api('POST', '/api/task/add', { token: ctx.boss, body: { title, owners, due_date: due } })).data.task_id;
      const tToday = await mk('QA37-今天', today);
      const tTom = await mk('QA37-明天', addDays(today, 1));
      const tPlus2 = await mk('QA37-后天', addDays(today, 2));
      const tOver = await mk('QA37-逾期', addDays(today, -1));
      const tDone = await mk('QA37-已完成', today);
      const dt = db.tasks.find(t => +t.id === +tDone); dt.status = 'done'; dt.completed_at = new Date().toISOString();
      const z = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      eq(z.status, 200, '成员可看自己的提醒预览');
      const zi = (z.data.items || []).find(i => +i.member_id === 2);
      ok(!!zi, '张三有提醒条目');
      const byTitle = t => (zi.entries || []).filter(e => e.type === 'task' && e.task === t).map(e => e.tag);
      eq(byTitle('QA37-今天').join(','), '整体今天截止', '今天截止 → 整体今天截止');
      eq(byTitle('QA37-明天').join(','), '整体明天截止', '明天截止 → 整体明天截止');
      eq(byTitle('QA37-后天').length, 0, '后天截止不发');
      eq(byTitle('QA37-逾期').join(','), '整体已逾期1天', '逾期仍按原口径');
      eq(byTitle('QA37-已完成').length, 0, '已完成不发');
      ok(zi.content.includes('整体今天截止'), '正文含任务级文案');
      // 待完结（有 pending complete 申请）不发：用真实流程——张三勾完自己的唯一节点，任务涉他人 → 自动提交完结申请
      const collab = (await api('POST', '/api/task/add', { token: ctx.boss, body: { title: 'QA37-待完结', owners: [2], collaborators: [3], due_date: today, nodes: [{ name: '张三节点', member_id: 2, due_date: today }] } })).data.task_id;
      const zb = await api('GET', '/api/bootstrap', { token: ctx.zhang });
      const cnode = (zb.data.tasks.find(t => +t.id === +collab) || { nodes: [] }).nodes[0];
      ok(!!cnode, '待完结任务节点已建立');
      const tog = await api('POST', '/api/node/toggle', { token: ctx.zhang, body: { id: cnode.id, done: true } });
      eq(tog.status, 200, '张三勾完节点');
      ok(!!tog.data.pending, '涉他人任务完结转审批：' + JSON.stringify(tog.data));
      const z2 = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      const zi2 = (z2.data.items || []).find(i => +i.member_id === 2);
      ok(!((zi2 && zi2.entries) || []).some(e => e.type === 'task' && e.task === 'QA37-待完结'), '待完结任务不发任务级条目');
      await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: collab } });
      const li = await api('GET', '/api/reminders/preview', { token: ctx.li });
      ok(!((li.data.items || []).some(i => (i.entries || []).some(e => e.type === 'task' && String(e.task).startsWith('QA37-')))), '非主办人（李四）不收到任务级条目');
      for (const id of [tToday, tTom, tPlus2, tOver, tDone]) await api('POST', '/api/task/delete', { token: ctx.boss, body: { id } });
      return '今天/明天截止进提醒并区分文案；后天/已完成/待完结不发；逾期口径不变；非主办人不下发';
    });

    await test('SRV-38', 'F2 逾期≥3天升级条目只发负责人：含逾期3天、不含2天、成员收不到、文案独立不污染24h审批', async () => {
      const today = bjDate();
      const mk = async (title, due) => (await api('POST', '/api/task/add', { token: ctx.boss, body: { title, owners: [2], due_date: due } })).data.task_id;
      const t3 = await mk('QA38-逾期3天', addDays(today, -3));
      const t2 = await mk('QA38-逾期2天', addDays(today, -2));
      const b = await api('GET', '/api/reminders/preview', { token: ctx.boss });
      const bi = (b.data.items || []).find(i => +i.member_id === 1);
      ok(!!bi, '负责人有条目');
      const esc = (bi.entries || []).find(e => e.type === 'escalate');
      ok(!!esc, '负责人收到 escalate 条目：' + JSON.stringify((bi.entries || []).map(e => e.type)));
      ok(esc.tag === '已超3天' && esc.count >= 1, 'tag/count 正确');
      ok(esc.titles.some(x => x.includes('QA38-逾期3天')), '含逾期3天');
      ok(!esc.titles.some(x => x.includes('QA38-逾期2天')), '不含逾期2天');
      ok(bi.content.includes('逾期超过 3 天') && bi.content.includes('项逾期超过 3 天'), '正文文案：N 项逾期超过 3 天');
      const z = await api('GET', '/api/reminders/preview', { token: ctx.zhang });
      ok(!((z.data.items || []).some(i => (i.entries || []).some(e => e.type === 'escalate'))), '成员收不到升级项');
      ok(!((z.data.items || []).some(i => (i.entries || []).some(e => e.type === 'approval'))), '成员收不到审批项');
      for (const id of [t3, t2]) await api('POST', '/api/task/delete', { token: ctx.boss, body: { id } });
      return '负责人含逾期3天/不含2天、成员无升级项、文案独立';
    });

    await test('SRV-39', 'F3 16:30 增量：channel=extra 只含未读沟通与新分派、email 全量不变、非法 channel 400', async () => {
      const today = bjDate();
      const add = await api('POST', '/api/task/add', { token: ctx.boss, body: { title: 'QA39-增量', owners: [2], due_date: today, nodes: [{ name: '节点A', member_id: 2, due_date: today }] } });
      const tid = add.data.task_id;
      await api('POST', '/api/comment', { token: ctx.boss, body: { task_id: tid, body: '请补报价' } });
      const extra = await api('GET', '/api/pending?channel=extra', { token: ctx.boss });
      eq(extra.status, 200, 'extra 可取');
      const ex = (extra.data.items || []).find(i => +i.member_id === 2);
      ok(!!ex, 'extra 含张三');
      ok((ex.entries || []).length >= 1, 'extra 有条目');
      ok((ex.entries || []).every(e => e.type === 'comment' || (e.type === 'node' && e.tag === '新分派待处理')), 'extra 只含未读沟通/新分派：' + JSON.stringify((ex.entries || []).map(e => e.type + ':' + e.tag)));
      ok((ex.entries || []).some(e => e.type === 'comment' && e.task === 'QA39-增量'), '含该未读沟通');
      const email = await api('GET', '/api/pending', { token: ctx.boss });
      eq(email.status, 200, '默认 email 可取');
      ok((email.data.items || []).length >= (extra.data.items || []).length, 'email 条目数不少于 extra');
      eq((await api('GET', '/api/pending?channel=wx', { token: ctx.boss })).status, 400, '非法 channel 400');
      await api('POST', '/api/task/delete', { token: ctx.boss, body: { id: tid } });
      return 'extra 仅未读沟通/新分派；email 全量不少于 extra；非法 channel 400';
    });

    await test('SRV-40', 'F5 周报接口：上周一至上周日口径、本周完成不计、逾期与本周到期分组、非负责人 403', async () => {
      const today = bjDate();
      const wd = new Date(today + 'T00:00:00Z').getUTCDay();
      const thisMon = addDays(today, -((wd + 6) % 7));
      const lastMon = addDays(thisMon, -7), lastSun = addDays(thisMon, -1);
      const mk = async (title, due) => (await api('POST', '/api/task/add', { token: ctx.boss, body: { title, owners: [2], due_date: due } })).data.task_id;
      const tLast = await mk('QA40-上周完成', lastMon);
      const tThis = await mk('QA40-本周完成', today);
      const tOver = await mk('QA40-逾期', addDays(today, -1));
      const tNext = await mk('QA40-本周到期', addDays(thisMon, 3) > today ? addDays(today, 2) : addDays(today, 1));
      const setDone = (id, ts) => { const t = db.tasks.find(x => +x.id === +id); t.status = 'done'; t.completed_at = ts; };
      setDone(tLast, lastMon + 'T10:00:00+08:00');
      setDone(tThis, thisMon + 'T10:00:00+08:00');
      const r = await api('GET', '/api/report/weekly', { token: ctx.boss });
      eq(r.status, 200, '负责人可取周报');
      eq(r.data.from, lastMon, 'from=上周一');
      eq(r.data.to, lastSun, 'to=上周日');
      const titles = k => (r.data[k] || []).map(x => x.title);
      ok(titles('done').includes('QA40-上周完成'), '上周一完成计入');
      ok(!titles('done').includes('QA40-本周完成'), '本周完成不计入');
      ok(titles('overdue').includes('QA40-逾期'), '逾期分组');
      ok(titles('due_next_week').includes('QA40-本周到期'), '本周到期分组');
      eq(r.data.counts.done, titles('done').length, 'counts.done 一致');
      eq((await api('GET', '/api/report/weekly', { token: ctx.zhang })).status, 403, '成员 403');
      for (const id of [tLast, tThis, tOver, tNext]) await api('POST', '/api/task/delete', { token: ctx.boss, body: { id } });
      return `区间 ${lastMon}~${lastSun}；上周完成计入、本周不计；逾期/本周到期分组正确；成员 403`;
    });

    await test('SRV-41', 'F6/F7 诊断口径：last_sent 取最新 sent、无记录为 null；excluded 三种原因与真实邮箱过滤一致', async () => {
      const today = bjDate();
      db.reminders = [];
      let r = await api('GET', '/api/pending', { token: ctx.boss });
      eq(r.status, 200, '取 pending');
      ok(r.data.last_sent === null, '无 sent 记录 → last_sent=null');
      db.reminders.push({ id: 8101, member_id: 1, run_date: addDays(today, -1), channel: 'email', status: 'sent', created_at: addDays(today, -1) + 'T08:31:00+08:00' });
      db.reminders.push({ id: 8102, member_id: 1, run_date: today, channel: 'email', status: 'sent', created_at: today + 'T08:31:30+08:00' });
      db.reminders.push({ id: 8103, member_id: 2, run_date: addDays(today, -3), channel: 'email', status: 'sent', created_at: addDays(today, -3) + 'T08:31:00+08:00' });
      r = await api('GET', '/api/pending', { token: ctx.boss });
      ok(r.data.last_sent && r.data.last_sent.run_date === today, 'last_sent 取最新日期：' + JSON.stringify(r.data.last_sent));
      db.reminders = db.reminders.filter(x => x.run_date !== today);
      r = await api('GET', '/api/pending', { token: ctx.boss });
      ok(r.data.last_sent && r.data.last_sent.run_date === addDays(today, -1), '删掉今天记录后取昨天');
      // excluded：李四=示例邮箱、赵六=未填邮箱，均应有待办条目但被跳过
      const mk = async (title, owner) => (await api('POST', '/api/task/add', { token: ctx.boss, body: { title, owners: [owner], due_date: today, nodes: [{ name: 'n', member_id: owner, due_date: today }] } })).data.task_id;
      const tLi = await mk('QA41-示例邮箱', 3);
      const tZhao = await mk('QA41-无邮箱', 5);
      db.members.find(m => +m.id === 5).email = null;
      db.reminders = db.reminders.filter(x => x.status !== 'sent' || x.member_id !== 2);
      r = await api('GET', '/api/pending', { token: ctx.boss });
      const ex = r.data.excluded || [];
      const exLi = ex.find(x => +x.member_id === 3), exZhao = ex.find(x => +x.member_id === 5);
      ok(exLi && exLi.reason === '邮箱格式无效或为示例地址', '示例邮箱原因：' + JSON.stringify(exLi));
      ok(exZhao && exZhao.reason === '未填写邮箱', '未填邮箱原因：' + JSON.stringify(exZhao));
      // 今日已发 → 第三种原因
      db.reminders.push({ id: 8110, member_id: 4, run_date: today, channel: 'email', status: 'sent', created_at: today + 'T08:31:00+08:00' });
      const tWang = await mk('QA41-已发', 4);
      r = await api('GET', '/api/pending', { token: ctx.boss });
      const exW = (r.data.excluded || []).find(x => +x.member_id === 4);
      ok(exW && exW.reason === '今日已发送并确认', '已发原因：' + JSON.stringify(exW));
      for (const id of [tLi, tZhao, tWang]) await api('POST', '/api/task/delete', { token: ctx.boss, body: { id } });
      db.reminders = [];
      return 'last_sent 最新优先/可为 null；excluded 三种原因与真实邮箱过滤一致';
    });

    await test('SRV-42', 'F8 微信通道禁用：/api/member/add 忽略传入 wechat_notify，一律入库 false', async () => {
      const r = await api('POST', '/api/member/add', { token: ctx.boss, body: { name: 'QA42-微信关闭', email: 'qa42@test.local', wechat_notify: true } });
      eq(r.status, 200, '加人成功');
      eq(r.data.wechat_notify, false, '响应里 wechat_notify=false');
      const row = db.members.find(m => m.name === 'QA42-微信关闭');
      ok(!!row && row.wechat_notify === false, '数据库里同样为 false');
      const boot = await api('GET', '/api/bootstrap', { token: ctx.boss });
      eq((boot.data.members.find(m => m.name === 'QA42-微信关闭') || {}).wechat_notify, false, 'bootstrap 读回仍为 false');
      db.members = db.members.filter(m => m.name !== 'QA42-微信关闭');
      return '传 true 也入库 false（字段保留、通道禁用），读回一致';
    });
  } finally {
    await new Promise(resolve => mock.close(() => resolve()));
  }

  const pass = results.filter(r => r.status === 'PASS').length;
  const fail = results.length - pass;
  fs.writeFileSync(OUT, JSON.stringify({
    ranAt: new Date().toISOString(), node: process.version,
    base: 'local mock PostgREST + real app/server.js', total: results.length, pass, fail, results,
  }, null, 2), 'utf8');
  console.log(`\nSUMMARY: ${pass}/${results.length} PASS; FAIL=${fail}`);
  console.log(`artifact: ${path.relative(ROOT, OUT)}`);
  if (fail) process.exitCode = 1;
}

module.exports = { resetDb, mockHandler, listen, db };

if (require.main === module) {
  main().catch(e => {
    console.error(e && e.stack || e);
    process.exitCode = 1;
  });
}
