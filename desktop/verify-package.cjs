'use strict';

// Fail early instead of generating an installer with a missing or stale agent.
const fs = require('node:fs');
const path = require('node:path');
const pkg = require('./package.json');
const root = path.resolve(__dirname, '..');
const required = [
  ['Electron main process', path.join(__dirname, 'main.cjs')],
  ['Dashboard preload', path.join(__dirname, 'dashboard-preload.cjs')],
  ['Agent status preload', path.join(__dirname, 'status-preload.cjs')],
  ['Agent status window', path.join(__dirname, 'agent-status.html')],
  ['Agent status script', path.join(__dirname, 'agent-status.js')],
  ['Python agent GUI source', path.join(root, 'agent', 'kd_agent_gui.py')],
  ['Python agent engine source', path.join(root, 'agent', 'kd_agent.py')],
];
let failed = false;
for (const [label, file] of required) {
  const ok = fs.existsSync(file) && fs.statSync(file).isFile();
  process.stdout.write(`${ok ? 'OK' : 'MISSING'}  ${label}\n`);
  failed ||= !ok;
}
const dist = path.join(root, 'agent', 'dist');
const executables = [
  'KD-Continuous-Authentication.exe',
  'KD-Agent-Engine.exe',
];
for (const name of executables) {
  const file = path.join(dist, name);
  const ok = fs.existsSync(file) && fs.statSync(file).size > 1024;
  process.stdout.write(`${ok ? 'OK' : 'MISSING'}  Bundled executable: ${name}\n`);
  failed ||= !ok;
}
const build = pkg.build || {};
const extra = (build.extraResources || []).some((item) =>
  item.from === '../agent/dist' && item.to === 'agent' &&
  executables.every((name) => (item.filter || []).includes(name))
);
if (!extra) {
  console.error('MISSING  electron-builder extraResources mapping for both agent executables');
  failed = true;
} else {
  console.log('OK  electron-builder agent resource mapping');
}
if (build.asar !== true) {
  console.error('MISSING  ASAR packaging configuration');
  failed = true;
}
if (failed) {
  console.error('\nPackaging preflight failed. Build both agent executables before running npm run dist.');
  process.exit(1);
}
console.log(`\nPackaging preflight passed for ${build.productName || pkg.name} ${pkg.version}.`);
