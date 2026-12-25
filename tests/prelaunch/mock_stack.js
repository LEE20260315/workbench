#!/usr/bin/env node
'use strict';
// 本地浏览器回归用：内存 PostgREST mock + 真实 app/server.js。
// 仅监听 127.0.0.1 随机端口；不读取生产配置，不发信。stdout 输出 READY JSON。
const http = require('http');
const net = require('net');
const path = require('path');
const { spawn } = require('child_process');
const { resetDb, mockHandler, listen } = require('./server_check.js');

const ROOT = path.resolve(__dirname, '..', '..');

async function main() {
  resetDb();
  const mock = http.createServer(mockHandler);
  const mockPort = await listen(mock, 0);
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
    await new Promise(r => setTimeout(r, 100));
  }
  if (!started) throw new Error('server did not start: ' + logs);

  let closing = false;
  async function shutdown() {
    if (closing) return;
    closing = true;
    try { child.kill(); } catch (_) {}
    await new Promise(resolve => mock.close(() => resolve()));
    process.exit(0);
  }
  process.on('SIGTERM', shutdown);
  process.on('SIGINT', shutdown);
  child.on('exit', code => {
    if (closing) return;
    process.stderr.write('app server exited early with code ' + code + '\n' + logs);
    process.exit(1);
  });

  process.stdout.write(JSON.stringify({
    ready: true, base, appPort, mockPort,
    users: {
      boss: ['负责人', 'boss-code'],
      zhang: ['张三', 'zhangsan-code'],
      li: ['李四', 'lisi-code'],
      wang: ['王五', 'wangwu-code'],
      zhao: ['赵六', 'zhaoliu-code'],
    },
  }) + '\n');
}

main().catch(e => {
  console.error(e && e.stack || e);
  process.exitCode = 1;
});
