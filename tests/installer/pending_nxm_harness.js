'use strict';

// Pending NXM handoff regression harness. Uses throw-away directories only.

const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

const EXTENSION_PATH = path.join(__dirname, '..', '..', 'src', 'extension', 'index.js');
const checkPendingNxm = require(EXTENSION_PATH).checkPendingNxm;
const PENDING_NXM_FILE = 'ovls-pending-nxm.json';

function payload(url) {
  return { url: url, ts: 1, pid: 1 };
}

function writePending(file, url) {
  fs.writeFileSync(file, JSON.stringify(payload(url)), 'utf8');
}

function makeContext(userData, events) {
  return {
    api: {
      getPath: function (name) { return name === 'userData' ? userData : ''; },
      log: function () {},
      events: {
        emit: function (name, url) { events.push({ name: name, url: url }); }
      }
    }
  };
}

async function testRepeatedProcessing(file, events) {
  const url = 'nxm://game/mods/1/files/1';
  const context = makeContext(path.dirname(file), events);
  writePending(file, url);

  checkPendingNxm(context);
  checkPendingNxm(context);
  checkPendingNxm(context);

  assert.deepStrictEqual(events, [{ name: 'start-download-url', url: url }]);
  assert.strictEqual(fs.existsSync(file), false);
}

async function testConcurrentProcessing(file, events) {
  const url = 'nxm://game/mods/1/files/2';
  const context = makeContext(path.dirname(file), events);
  writePending(file, url);

  await Promise.all([
    Promise.resolve().then(function () { checkPendingNxm(context); }),
    Promise.resolve().then(function () { checkPendingNxm(context); }),
    Promise.resolve().then(function () { checkPendingNxm(context); })
  ]);

  assert.deepStrictEqual(events, [{ name: 'start-download-url', url: url }]);
  checkPendingNxm(context);
  assert.strictEqual(events.length, 1, 'repeat after concurrent checks must not replay');
}

async function testConcurrentWriteDuringProcessing(file, events) {
  const firstUrl = 'nxm://game/mods/1/files/3';
  const concurrentUrl = 'nxm://game/mods/1/files/4';
  const context = makeContext(path.dirname(file), events);
  writePending(file, firstUrl);

  const originalReadFileSync = fs.readFileSync;
  const originalWriteFileSync = fs.writeFileSync;
  const originalRenameSync = fs.renameSync;
  const temporaryFile = file + '.concurrent.tmp';
  let injected = false;

  fs.readFileSync = function (filePath) {
    const args = Array.prototype.slice.call(arguments, 1);
    const result = originalReadFileSync.call(this, filePath, ...args);
    if (!injected && path.basename(String(filePath)) === PENDING_NXM_FILE) {
      injected = true;
      originalWriteFileSync.call(fs, temporaryFile, JSON.stringify(payload(concurrentUrl)), 'utf8');
      originalRenameSync.call(fs, temporaryFile, file);
    }
    return result;
  };

  try {
    checkPendingNxm(context);
  } finally {
    fs.readFileSync = originalReadFileSync;
    try { fs.unlinkSync(temporaryFile); } catch (error) { /* already moved */ }
  }

  assert.strictEqual(injected, true, 'concurrent write must be injected during read');
  assert.deepStrictEqual(events, [{ name: 'start-download-url', url: firstUrl }]);
  assert.strictEqual(fs.existsSync(file), true, 'concurrently written request must remain');
  assert.strictEqual(JSON.parse(originalReadFileSync.call(fs, file, 'utf8')).url, concurrentUrl);

  checkPendingNxm(context);
  checkPendingNxm(context);
  assert.deepStrictEqual(events.map(function (event) { return event.url; }), [firstUrl, concurrentUrl]);
}

async function run() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ovls-pending-nxm-'));
  try {
    const scenarios = [testRepeatedProcessing, testConcurrentProcessing, testConcurrentWriteDuringProcessing];
    for (let i = 0; i < scenarios.length; i += 1) {
      const userData = path.join(tmp, 'scenario-' + i);
      fs.mkdirSync(userData, { recursive: true });
      await scenarios[i](path.join(userData, PENDING_NXM_FILE), []);
    }
    console.log('PENDING_NXM_HARNESS_OK');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

run().catch(function (error) {
  console.error('PENDING_NXM_HARNESS_FAILED: ' + (error && error.stack ? error.stack : error));
  process.exit(1);
});
