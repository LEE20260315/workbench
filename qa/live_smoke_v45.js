#!/usr/bin/env node
'use strict';
/*
 * Post-release live smoke for V45 (page V1.3). Read-only except for ONE temporary
 * solo task owned by the boss (created and deleted by this script). Secrets and
 * tokens are never written to the evidence file.
 * Checks: version badge, source/secret paths, auth gate, boss bootstrap with
 * completed_at field, node toggle -> auto done + completed_at set, boss reopen
 * -> doing + completed_at cleared, approvals endpoint, cleanup, logout revoke.
 */
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'sender/reminder_config.json'), 'utf8'));
const BASE = cfg.site.replace(/\/$/, '');
const STAMP = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(0, 14);
const TEMP_TITLE = 'ZZZ_QA_V45_' + STAMP;
const checks = [];
const meta = { startedAt: new Date().toISOString(), base: BASE, tempTitle: TEMP_TITLE };

function rec(name, pass, detail) {
  checks.push({ name, pass: !!pass, detail: String(detail).slice(0, 500) });
  console.log((pass ? 'PASS ' : 'FAIL ') + name + ' | ' + String(detail).slice(0, 160));
}

async function call(method, p, opts = {}) {
  const { token, body, headers = {} } = opts;
  const h = { 'Cache-Control': 'no-cache', 'User-Agent': 'workbench-release-smoke/1.0', ...headers };
  if (token) h.Authorization = 'Bearer ' + token;
  let data;
  if (body !== undefined) { h['Content-Type'] = 'application/json'; data = JSON.stringify(body); }
  try {
    const r = await fetch(BASE + p, { method, headers: h, body: data, signal: AbortSignal.timeout(25000) });
    let text = '';
    try { text = await r.text(); } catch (_) {}
    let json = null;
    try { json = JSON.parse(text); } catch (_) {}
    return { status: r.status, json, text };
  } catch (e) {
    return { status: -1, json: null, text: String(e && e.message || e) };
  }
}

(async () => {
  let token = null;
  let tempId = null;
  let bossId = null;
  try {
    const root = await call('GET', '/');
    rec('根页 200', root.status === 200, root.status);
    rec('角标 V1.3', root.text.includes('V1.3 (2026-12-24)'), (root.text.match(/APP_VERSION='([^']+)'/) || [])[1] || 'not found');

    for (const p of ['/server.js', '/package.json', '/.env', '/reminder_config.json']) {
      const r = await call('GET', p);
      rec(p + ' 不对外暴露', [403, 404].includes(r.status), r.status);
    }

    const na = await call('GET', '/api/bootstrap');
    rec('未登录 401', na.status === 401, na.status);

    const bad = await call('POST', '/api/login', { body: { name: 'ZZZ_NoSuchUser_' + STAMP, code: 'nope' } });
    rec('错误口令被拒', bad.status === 401, bad.status);

    const bl = await call('POST', '/api/login', { body: { name: cfg.boss_name, code: cfg.boss_code } });
    token = bl.json && bl.json.token;
    rec('负责人登录', bl.status === 200 && !!token, bl.status);

    const boot = await call('GET', '/api/bootstrap', { token });
    const tasks = (boot.json && boot.json.tasks) || [];
    bossId = boot.json && boot.json.me;
    rec('bootstrap 200', boot.status === 200 && !!boot.json, boot.status);
    rec('bootstrap 含 tasks 且字段含 completed_at', boot.status === 200 && tasks.length > 0 && tasks.every(t => Object.prototype.hasOwnProperty.call(t, 'completed_at')), 'tasks=' + tasks.length + ' allHaveCompletedAt=' + (tasks.length > 0 && tasks.every(t => Object.prototype.hasOwnProperty.call(t, 'completed_at'))));
    rec('负责人身份与 id', !!boot.json && boot.json.isBoss === true && Number.isInteger(bossId), 'isBoss=' + (boot.json && boot.json.isBoss) + ' me=' + bossId);

    const ap = await call('GET', '/api/approvals', { token });
    rec('/api/approvals 200', ap.status === 200, ap.status);

    const added = await call('POST', '/api/task/add', { token, headers: { 'Idempotency-Key': 'qa-v45-' + STAMP }, body: { title: TEMP_TITLE, owners: [bossId], nodes: [{ name: '冒烟节点', member_id: bossId }] } });
    tempId = added.json && added.json.task_id;
    rec('负责人建 solo 临时任务', added.status === 200 && !!added.json && added.json.ok === true && Number.isInteger(tempId), JSON.stringify(added.json).slice(0, 120));
    if (!tempId) throw new Error('temp task not created; refusing write-path checks');

    let b2 = await call('GET', '/api/bootstrap', { token });
    let t2 = b2.json.tasks.find(t => +t.id === +tempId);
    const nodes = (t2 && t2.nodes) || [];
    rec('新任务节点已生成', !!t2 && nodes.length === 1 && nodes[0].name === '冒烟节点', nodes.map(n => n.name).join(','));
    rec('新任务初始 todo 且 completed_at 为空', !!t2 && t2.status === 'todo' && t2.completed_at === null, 'status=' + (t2 && t2.status) + ' completed_at=' + (t2 && t2.completed_at));

    const tog = await call('POST', '/api/node/toggle', { token, body: { id: nodes[0].id, done: true } });
    rec('勾完节点自动完结', tog.status === 200 && tog.json && tog.json.task_status === 'done', 'status=' + tog.status + ' task_status=' + (tog.json && tog.json.task_status));

    b2 = await call('GET', '/api/bootstrap', { token });
    t2 = b2.json.tasks.find(t => +t.id === +tempId);
    rec('任务 done 且 completed_at 已写入', !!t2 && t2.status === 'done' && !!t2.completed_at, 'status=' + (t2 && t2.status) + ' completed_at=' + (t2 && t2.completed_at));

    const reo = await call('POST', '/api/node/toggle', { token, body: { id: nodes[0].id, done: false } });
    rec('负责人重开节点直接生效', reo.status === 200 && reo.json && reo.json.task_status === 'doing', 'status=' + reo.status + ' task_status=' + (reo.json && reo.json.task_status));

    b2 = await call('GET', '/api/bootstrap', { token });
    t2 = b2.json.tasks.find(t => +t.id === +tempId);
    rec('重开后 doing 且 completed_at 清空', !!t2 && t2.status === 'doing' && t2.completed_at === null, 'status=' + (t2 && t2.status) + ' completed_at=' + (t2 && t2.completed_at));

    const del = await call('POST', '/api/task/delete', { token, body: { id: tempId } });
    rec('删除冒烟任务', del.status === 200, del.status);
    tempId = null;

    b2 = await call('GET', '/api/bootstrap', { token });
    rec('冒烟任务已清理', !b2.json.tasks.some(t => t.title === TEMP_TITLE), 'still=' + b2.json.tasks.some(t => t.title === TEMP_TITLE));
    meta.finalCounts = { tasks: b2.json.tasks.length, members: b2.json.members.length };

    const lo = await call('POST', '/api/logout', { token, body: {} });
    rec('logout 200', lo.status === 200, lo.status);
    const gone = await call('GET', '/api/bootstrap', { token });
    rec('登出后旧令牌 401', gone.status === 401, gone.status);
  } catch (e) {
    rec('unexpected error', false, (e && e.stack || e).slice(0, 500));
  } finally {
    if (tempId && token) {
      try {
        const del = await call('POST', '/api/task/delete', { token, body: { id: tempId } });
        meta.cleanup = { attempted: true, status: del.status };
      } catch (e) { meta.cleanup = { attempted: true, error: String(e && e.message || e) }; }
    }
    meta.finishedAt = new Date().toISOString();
    const passed = checks.filter(c => c.pass).length;
    const failed = checks.filter(c => !c.pass).length;
    const out = { ...meta, passed, failed, total: checks.length, checks };
    const file = path.join(ROOT, 'qa/release/V45/smoke-result.json');
    fs.writeFileSync(file, JSON.stringify(out, null, 2) + '\n', 'utf8');
    console.log(`SUMMARY ${passed}/${checks.length} passed, ${failed} failed; evidence ${path.relative(ROOT, file)}`);
    if (failed) process.exitCode = 1;
  }
})();
