#!/usr/bin/env node
'use strict';
/*
 * Post-release live smoke for V34. Uses the existing owner account from the
 * ignored local sender config. Creates one ZZZ QA member with a random code,
 * exercises new session/permission controls, then deletes that member via
 * the project's page-bound PostgREST credentials. No real member is modified.
 * Secrets/tokens are never written to the evidence file.
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const ROOT = path.resolve(__dirname, '..');
const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'sender/reminder_config.json'), 'utf8'));
const meta = JSON.parse(fs.readFileSync(path.join(ROOT, 'qa/backup/post-V34-20261223-1145/page-api-state.json'), 'utf8'));
const BASE = cfg.site.replace(/\/$/, '');
const DB = meta.database.supabase_url.replace(/\/$/, '');
const ANON = meta.database.anon_key;
const STAMP = new Date().toISOString().replace(/[-:.TZ]/g, '').slice(0, 14);
const TEMP_NAME = 'ZZZ_QA_V34_' + STAMP;
const results = [];
const metadata = { startedAt: new Date().toISOString(), base: BASE, tempName: TEMP_NAME };

function rec(id, name, pass, expected, actual) {
  results.push({ id, name, pass: !!pass, expected, actual: String(actual).slice(0, 500) });
  console.log((pass ? 'PASS ' : 'FAIL ') + id + ' ' + name + ' | ' + String(actual).slice(0, 160));
}

async function call(method, p, opts = {}) {
  const { token, body, headers = {}, base = BASE, raw = false } = opts;
  const h = { 'Cache-Control': 'no-cache', 'User-Agent': 'workbench-release-smoke/1.0', ...headers };
  if (token) h.Authorization = 'Bearer ' + token;
  let data;
  if (body !== undefined) {
    h['Content-Type'] = 'application/json';
    data = JSON.stringify(body);
  }
  let r;
  try {
    r = await fetch(base + p, { method, headers: h, body: data, signal: AbortSignal.timeout(25000) });
  } catch (e) {
    return { status: -1, text: String(e && e.message || e), json: null, headers: new Headers() };
  }
  let text = '';
  if (!raw) {
    try { text = await r.text(); } catch (e) { text = String(e && e.message || e); }
  } else {
    await r.arrayBuffer().catch(() => {});
  }
  let json = null;
  if (!raw) { try { json = JSON.parse(text); } catch (_) {} }
  return { status: r.status, json, text, headers: r.headers };
}

async function login(name, code) {
  return call('POST', '/api/login', { body: { name, code } });
}

(async () => {
  let tempId = null;
  let bossToken = null;
  let before = null;
  try {
    const root = await call('GET', '/', { raw: false });
    metadata.rootBytes = Buffer.byteLength(root.text || '');
    rec('LIVE-01', 'public homepage loads with v25 badge', root.status === 200 && /id="ver">v25</.test(root.text), 'HTTP 200 and badge v25', `HTTP ${root.status}, bytes ${metadata.rootBytes}`);
    const h = root.headers;
    const sec = {
      frameAncestors: (h.get('content-security-policy') || '').includes('frame-ancestors'),
      nosniff: (h.get('x-content-type-options') || '') === 'nosniff',
      referrer: (h.get('referrer-policy') || '') === 'no-referrer',
      cache: (h.get('cache-control') || '').includes('no-cache'),
    };
    metadata.securityHeaders = sec;
    rec('LIVE-02', 'security headers present', Object.values(sec).every(Boolean), 'CSP frame-ancestors + nosniff + no-referrer + private no-cache', JSON.stringify(sec));

    for (const [id, p] of [['LIVE-03', '/server.js'], ['LIVE-04', '/package.json'], ['LIVE-05', '/.env'], ['LIVE-06', '/reminder_config.json']]) {
      const r = await call('GET', p, { raw: false });
      rec(id, 'source/secret path not served: ' + p, [403, 404].includes(r.status), '403/404', `HTTP ${r.status}, body bytes ${Buffer.byteLength(r.text || '')}`);
    }

    const noauth = await call('GET', '/api/bootstrap');
    rec('LIVE-07', 'unauthenticated API is denied', noauth.status === 401, 'HTTP 401', `HTTP ${noauth.status}`);

    const bad = await login('ZZZ_NoSuchUser_' + STAMP, 'not-a-real-code');
    rec('LIVE-08', 'wrong credentials rejected', bad.status === 401, 'HTTP 401', `HTTP ${bad.status}`);

    const bl = await login(cfg.boss_name, cfg.boss_code);
    bossToken = bl.json && bl.json.token;
    rec('LIVE-09', 'owner login works', bl.status === 200 && !!bossToken && bl.json.user && bl.json.user.role === 'boss', 'owner token + role=boss', `HTTP ${bl.status}, role ${bl.json && bl.json.user && bl.json.user.role}`);

    const boot = await call('GET', '/api/bootstrap', { token: bossToken });
    if (boot.status === 200 && boot.json) {
      before = {
        activeMembers: boot.json.members.filter(m => m.active !== false).length,
        allMembers: boot.json.members.length,
        tasks: boot.json.tasks.length,
        today: boot.json.today,
      };
    }
    rec('LIVE-10', 'owner bootstrap loads real data', boot.status === 200 && boot.json && boot.json.isBoss === true && before && before.tasks > 0, 'HTTP 200, isBoss=true, tasks>0', JSON.stringify(before));

    const bl2 = await login(cfg.boss_name, cfg.boss_code);
    const boToken = bl2.json && bl2.json.token;
    const lo = await call('POST', '/api/logout', { token: boToken, body: {} });
    const afterLo = await call('GET', '/api/bootstrap', { token: boToken });
    rec('LIVE-11', 'logout revokes that token immediately', lo.status === 200 && afterLo.status === 401, 'logout 200 then bootstrap 401', `logout ${lo.status}, old token bootstrap ${afterLo.status}`);

    if (!bossToken || !before) throw new Error('owner login/bootstrap failed; refusing write-path test');
    const code1 = 'Qa1-' + crypto.randomBytes(9).toString('base64url');
    const code2 = 'Qa2-' + crypto.randomBytes(9).toString('base64url');
    const added = await call('POST', '/api/member/add', { token: bossToken, body: { name: TEMP_NAME, code: code1, role: 'member', category: 'QA' } });
    tempId = added.json && added.json.id;
    rec('LIVE-12', 'owner can create isolated QA member', added.status === 200 && Number.isInteger(tempId), 'HTTP 200 + id', `HTTP ${added.status}, id ${tempId}`);
    if (!tempId) throw new Error('QA member creation failed; no write path to test');

    const tl1 = await login(TEMP_NAME, code1);
    const t1 = tl1.json && tl1.json.token;
    rec('LIVE-13', 'new member can login', tl1.status === 200 && !!t1 && tl1.json.user.role === 'member', 'HTTP 200 member token', `HTTP ${tl1.status}`);
    const tlo = await call('POST', '/api/logout', { token: t1, body: {} });
    const t1gone = await call('GET', '/api/bootstrap', { token: t1 });
    rec('LIVE-14', 'member logout revokes member token', tlo.status === 200 && t1gone.status === 401, '200 then 401', `logout ${tlo.status}, bootstrap ${t1gone.status}`);

    const tl2 = await login(TEMP_NAME, code1);
    const t2 = tl2.json && tl2.json.token;
    const tboot = await call('GET', '/api/bootstrap', { token: t2 });
    const tb = tboot.json || {};
    const otherEmailsHidden = Array.isArray(tb.members) && tb.members.every(m => m.id === tempId || !Object.prototype.hasOwnProperty.call(m, 'email'));
    rec('LIVE-15', 'member bootstrap hides other emails and unrelated tasks', tboot.status === 200 && tb.isBoss === false && tb.tasks && tb.tasks.length === 0 && otherEmailsHidden, '200, isBoss=false, tasks=0, other emails absent', `HTTP ${tboot.status}, tasks ${tb.tasks && tb.tasks.length}, otherEmailsHidden ${otherEmailsHidden}`);

    const tbTasks = Array.isArray(tb.tasks) ? tb.tasks : (before.tasks > 0 ? [] : []);
    // Use owner bootstrap to pick an existing task unrelated to the fresh temp member.
    const targetTaskId = boot.json.tasks[0] && boot.json.tasks[0].id;
    const comments = await call('GET', '/api/comments?task_id=' + targetTaskId, { token: t2 });
    rec('LIVE-16', 'unrelated member cannot read task comments', comments.status === 403, 'HTTP 403', `HTTP ${comments.status}`);
    const actTask = await call('GET', '/api/activity?task_id=' + targetTaskId, { token: t2 });
    rec('LIVE-17', 'unrelated member cannot read task activity', actTask.status === 403, 'HTTP 403', `HTTP ${actTask.status}`);
    const postComment = await call('POST', '/api/comment', { token: t2, body: { task_id: targetTaskId, body: 'should be rejected' } });
    rec('LIVE-18', 'unrelated member cannot write comment', postComment.status === 403, 'HTTP 403', `HTTP ${postComment.status}`);
    const ghost = await call('GET', '/api/comments?task_id=999999999', { token: t2 });
    rec('LIVE-19', 'missing task gives 404, not orphan data', ghost.status === 404, 'HTTP 404', `HTTP ${ghost.status}`);
    const pending = await call('GET', '/api/pending', { token: t2 });
    rec('LIVE-20', 'member cannot fetch all pending recipients', pending.status === 403, 'HTTP 403', `HTTP ${pending.status}`);
    const gact = await call('GET', '/api/activity', { token: t2 });
    rec('LIVE-21', 'member global activity is empty without participations', gact.status === 200 && Array.isArray(gact.json) && gact.json.length === 0, 'HTTP 200 + []', `HTTP ${gact.status}, rows ${Array.isArray(gact.json) ? gact.json.length : 'n/a'}`);

    const chg = await call('POST', '/api/member/update', { token: bossToken, body: { member_id: tempId, code: code2 } });
    const oldTok = await call('GET', '/api/bootstrap', { token: t2 });
    const oldLogin = await login(TEMP_NAME, code1);
    const newLogin = await login(TEMP_NAME, code2);
    const t3 = newLogin.json && newLogin.json.token;
    rec('LIVE-22', 'password change invalidates old token and old code', chg.status === 200 && oldTok.status === 401 && oldLogin.status === 401 && newLogin.status === 200 && !!t3, 'update 200; old token 401; old code 401; new code 200', `update ${chg.status}, oldToken ${oldTok.status}, oldCode ${oldLogin.status}, newCode ${newLogin.status}`);

    const dis = await call('POST', '/api/member/update', { token: bossToken, body: { member_id: tempId, active: false } });
    const disabled = await call('GET', '/api/bootstrap', { token: t3 });
    rec('LIVE-23', 'deactivation invalidates active token', dis.status === 200 && disabled.status === 401, 'update 200; token 401', `update ${dis.status}, token ${disabled.status}`);

    const lastBoss = await call('POST', '/api/member/update', { token: bossToken, body: { member_id: 1, role: 'member' } });
    rec('LIVE-24', 'last active owner cannot demote themselves', lastBoss.status === 400, 'HTTP 400', `HTTP ${lastBoss.status}`);
  } catch (e) {
    rec('LIVE-ERROR', 'unexpected smoke error', false, 'no exception', (e && e.stack || e).slice(0, 500));
  } finally {
    metadata.cleanup = { attempted: false };
    if (tempId) {
      metadata.cleanup.attempted = true;
      const delr = await call('DELETE', '/rest/v1/members?id=eq.' + tempId, { base: DB, headers: { apikey: ANON, Authorization: 'Bearer ' + ANON, Prefer: 'return=minimal' }, raw: true });
      metadata.cleanup.deleteStatus = delr.status;
      if (![200, 204].includes(delr.status)) {
        const patched = await call('PATCH', '/rest/v1/members?id=eq.' + tempId, { base: DB, token: ANON, headers: { apikey: ANON, Prefer: 'return=minimal' }, body: { active: false } });
        metadata.cleanup.fallbackDeactivateStatus = patched.status;
      }
      if (bossToken) {
        const chk = await call('GET', '/api/bootstrap', { token: bossToken });
        const present = chk.status === 200 && chk.json && chk.json.members.some(m => m.id === tempId);
        metadata.cleanup.memberStillPresent = !!present;
        const after = chk.status === 200 && chk.json ? { activeMembers: chk.json.members.filter(m => m.active !== false).length, allMembers: chk.json.members.length, tasks: chk.json.tasks.length } : null;
        metadata.afterCleanup = after;
        metadata.before = before;
        const same = !!before && !!after && before.activeMembers === after.activeMembers && before.tasks === after.tasks && !present;
        rec('LIVE-25', 'QA member removed and production counts restored', same, 'temp absent, activeMembers/tasks equal pre-test', JSON.stringify({ cleanup: metadata.cleanup, before, after }));
      }
    }
    if (bossToken) { try { await call('POST', '/api/logout', { token: bossToken, body: {} }); } catch (_) {} }
    metadata.finishedAt = new Date().toISOString();
    const passed = results.filter(r => r.pass).length;
    const failed = results.filter(r => !r.pass).length;
    const out = { ...metadata, passed, failed, total: results.length, results };
    const file = path.join(ROOT, 'qa/artifacts/live_smoke_v34.json');
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify(out, null, 2) + '\n', 'utf8');
    console.log(`SUMMARY ${passed}/${results.length} passed, ${failed} failed; evidence ${path.relative(ROOT, file)}`);
    if (failed) process.exitCode = 1;
  }
})();
