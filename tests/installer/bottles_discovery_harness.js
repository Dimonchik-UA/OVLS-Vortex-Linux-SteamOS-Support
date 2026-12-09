'use strict';

// Node harness for src/extension/bottlesDiscovery.js.
// Run directly: node tests/installer/bottles_discovery_harness.js
// The Python test test_extension_host.py runs it and expects the final marker.

const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

const EXT = path.join(__dirname, '..', '..', 'src', 'extension', 'bottlesDiscovery.js');
const ld = require(EXT);

function mkTmp() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'ovls-bd-'));
}
function rmTmp(dir) {
  fs.rmSync(dir, { recursive: true, force: true });
}
function writeSnapshot(dir, obj) {
  fs.writeFileSync(path.join(dir, 'bottles-discovery.json'), JSON.stringify(obj), 'utf8');
}
function makeFs(files, dirs) {
  const fileSet = new Set((files || []).map(p => path.win32.normalize(p).toLowerCase()));
  const dirSet = new Set((dirs || []).map(p => path.win32.normalize(p).toLowerCase()));
  for (const d of Array.from(dirSet)) {
    let cur = d;
    while (cur && cur !== path.win32.dirname(cur)) { dirSet.add(cur); cur = path.win32.dirname(cur).toLowerCase(); }
  }
  for (const f of Array.from(fileSet)) {
    let cur = path.win32.dirname(f).toLowerCase();
    while (cur && cur !== path.win32.dirname(cur)) { dirSet.add(cur); cur = path.win32.dirname(cur).toLowerCase(); }
  }
  function isWin(p) { return typeof p === 'string' && /^[a-zA-Z]:[\\/]/.test(p); }
  return {
    existsSync(p) {
      if (isWin(p)) {
        const n = path.win32.normalize(p).toLowerCase();
        return fileSet.has(n) || dirSet.has(n);
      }
      return fs.existsSync(p);
    },
    statSync(p) {
      if (isWin(p)) {
        const n = path.win32.normalize(p).toLowerCase();
        if (dirSet.has(n)) return { isDirectory: () => true, isFile: () => false, isSymbolicLink: () => false };
        if (fileSet.has(n)) return { isDirectory: () => false, isFile: () => true, isSymbolicLink: () => false };
        throw new Error('ENOENT: ' + p);
      }
      return fs.statSync(p);
    },
    lstatSync(p) {
      if (isWin(p)) {
        const n = path.win32.normalize(p).toLowerCase();
        if (dirSet.has(n)) return { isDirectory: () => true, isFile: () => false, isSymbolicLink: () => false };
        if (fileSet.has(n)) return { isDirectory: () => false, isFile: () => true, isSymbolicLink: () => false };
        throw new Error('ENOENT: ' + p);
      }
      return fs.lstatSync(p);
    },
    readFileSync(p, enc) { return fs.readFileSync(p, enc); },
  };
}

const GOG_STORED = {
  id: 'skyrimse',
  name: 'Skyrim Special Edition',
  requiredFiles: ['SkyrimSE.exe'],
  executable: 'SkyrimSE.exe',
};
const EPIC_STORED = {
  id: 'fallout4',
  name: 'Fallout 4',
  requiredFiles: ['Fallout4.exe'],
  executable: 'Fallout4.exe',
};
const GOG_FULL = Object.assign({}, GOG_STORED, { queryArgs: { gog: [{ id: '1711230643' }] } });
const EPIC_FULL = Object.assign({}, EPIC_STORED, { queryArgs: { epic: [{ id: '61d52ce4d09d41e48800c22784d13ae8' }] } });
const FULL_GAMES = { skyrimse: GOG_FULL, fallout4: EPIC_FULL };
function defaultGetGame(id) { return FULL_GAMES[id] || null; }

function baseState(known, discovered) {
  return {
    session: { gameMode: { known: known || [GOG_STORED, EPIC_STORED] } },
    settings: { gameMode: { discovered: discovered || {} } },
  };
}

function runApply(snapshot, state, fsApi, getGame) {
  const dir = mkTmp();
  try {
    writeSnapshot(dir, snapshot);
    const dispatches = [];
    const result = ld.applySnapshot({ api: { log() {} } }, {
      snapshotDir: dir,
      state,
      fsApi,
      getGame: getGame === undefined ? defaultGetGame : getGame,
      dispatch: (action) => dispatches.push(action),
    });
    return { result, dispatches };
  } finally {
    rmTmp(dir);
  }
}

function okSnapshot(games) {
  return { schema_version: 1, generated_at: '2026-12-06T00:00:00Z', prefix_path: '/pfx', games, errors: [] };
}

function gogCandidate(overrides) {
  return Object.assign({
    service: 'gog',
    store: 'gog',
    bottles_id: '1711230643',
    title: 'Skyrim Special Edition',
    source: 'native',
    linux_install_path: '/home/deck/Games/SkyrimSE',
    windows_install_path: 'Z:\\home\\deck\\Games\\SkyrimSE',
  }, overrides || {});
}

function epicCandidate(overrides) {
  return Object.assign({
    service: 'egs',
    store: 'epic',
    bottles_id: '61d52ce4d09d41e48800c22784d13ae8',
    title: 'Fallout 4',
    source: 'flatpak',
    linux_install_path: '/home/deck/Games/Fallout4',
    windows_install_path: 'Z:\\home\\deck\\Games/Fallout4',
  }, overrides || {});
}

function pass(msg) { process.stdout.write('PASS ' + msg + '\n'); }

// 1. GOG match -> one ADD_DISCOVERED_GAME
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'skyrimse');
  assert.strictEqual(dispatches.length, 1);
  assert.strictEqual(dispatches[0].type, 'ADD_DISCOVERED_GAME');
  assert.strictEqual(dispatches[0].payload.id, 'skyrimse');
  assert.strictEqual(dispatches[0].payload.result.path, 'Z:\\home\\deck\\Games\\SkyrimSE');
  assert.strictEqual(dispatches[0].payload.result.pathSetManually, false);
  assert.strictEqual(dispatches[0].payload.result.store, 'gog');
  pass('gog-match');
}

// 2. Epic match
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe'], ['Z:\\home\\deck\\Games\\Fallout4']);
  const { result, dispatches } = runApply(okSnapshot([epicCandidate()]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(dispatches[0].payload.result.store, 'epic');
  pass('epic-match');
}

// 3. No match
{
  const fsApi = makeFs([], ['Z:\\home\\deck\\Games\\Nope']);
  const { result, dispatches } = runApply(okSnapshot([gogCandidate({ bottles_id: '999', title: 'No Such Game' })]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'no_match');
  assert.strictEqual(dispatches.length, 0);
  pass('no-match');
}

// 4. Ambiguous match
{
  const known = [{ id: 'a', requiredFiles: ['a.exe'] }, { id: 'b', requiredFiles: ['b.exe'] }];
  const getGame = () => ({ queryArgs: { gog: [{ id: '42' }] } });
  const fsApi = makeFs([], ['Z:\\games\\x']);
  const { result } = runApply(okSnapshot([gogCandidate({ bottles_id: '42' })]), baseState(known), fsApi, getGame);
  assert.strictEqual(result.skipped[0].reason, 'ambiguous_match');
  pass('ambiguous');
}

// 5. Manual path is never overwritten
{
  const fsApi = makeFs(['Z:\\games\\x\\SkyrimSE.exe'], ['Z:\\games\\x']);
  const { result } = runApply(
    okSnapshot([gogCandidate({ windows_install_path: 'Z:\\games\\x' })]),
    baseState(undefined, { skyrimse: { path: 'Z:\\other', pathSetManually: true } }),
    fsApi
  );
  assert.strictEqual(result.skipped[0].reason, 'path_set_manually');
  pass('path-set-manually');
}

// 6. Already discovered
{
  const fsApi = makeFs([], ['Z:\\games\\x']);
  const { result } = runApply(
    okSnapshot([gogCandidate({ windows_install_path: 'Z:\\games\\x' })]),
    baseState(undefined, { skyrimse: { path: 'Z:\\other' } }),
    fsApi
  );
  assert.strictEqual(result.skipped[0].reason, 'already_discovered');
  pass('already-discovered');
}

// 7. requiredFiles check
{
  const fsApi = makeFs([], ['Z:\\games\\x']);
  const { result } = runApply(okSnapshot([gogCandidate({ windows_install_path: 'Z:\\games\\x' })]), baseState(), fsApi);
  assert.ok(String(result.skipped[0].reason).startsWith('required_file_missing:'), result.skipped[0].reason);
  pass('required-file-missing');
}

// 8. Install path missing
{
  const { result } = runApply(okSnapshot([gogCandidate()]), baseState(), makeFs([], []));
  assert.strictEqual(result.skipped[0].reason, 'install_path_missing');
  pass('install-path-missing');
}

// 9. Deferred while known games are not loaded yet
{
  const { result } = runApply(okSnapshot([gogCandidate()]), baseState([]), makeFs([], []));
  assert.strictEqual(result.reason, 'no_known_games');
  pass('deferred-no-known');
}

// 10. Unsupported service
{
  const { result } = runApply(okSnapshot([gogCandidate({ service: 'origin', store: 'origin' })]), baseState(), makeFs([], []));
  assert.strictEqual(result.skipped[0].reason, 'unsupported_service');
  pass('unsupported-service');
}

// 10b. Steam service is supported for store games inside bottles
{
  const fsApi = makeFs([], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const { result } = runApply(okSnapshot([gogCandidate({ service: 'steam', store: 'steam', bottles_id: '440', title: 'Team Fortress 2' })]), baseState(), fsApi);
  assert.strictEqual(result.skipped[0].reason, 'no_match');
  pass('steam-service-supported');
}

// 10c. Steam match by appid from queryArgs (display name may differ)
{
  const known = [{ id: 'tf2', name: 'Team Fortress 2', requiredFiles: ['hl2.exe'] }];
  const getGame = () => ({ queryArgs: { steam: [{ id: '440' }] }, requiredFiles: ['hl2.exe'] });
  const fsApi = makeFs(['Z:\\games\\tf2\\hl2.exe'], ['Z:\\games\\tf2']);
  const candidate = gogCandidate({
    service: 'steam', store: 'steam', bottles_id: '440',
    title: 'TF2 In-Bottle Display Name', windows_install_path: 'Z:\\games\\tf2',
  });
  const { result, dispatches } = runApply(okSnapshot([candidate]), baseState(known), fsApi, getGame);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'tf2');
  assert.strictEqual(result.applied[0].matchedBy, 'store_id');
  assert.strictEqual(dispatches[0].payload.result.store, 'steam');
  pass('steam-match-by-appid');
}

// 10d. Steam match by stored details.steamAppId
{
  const known = [{ id: 'tf2stored', name: 'Team Fortress 2', details: { steamAppId: '440' }, requiredFiles: ['hl2.exe'] }];
  const getGame = () => ({ requiredFiles: ['hl2.exe'] });
  const fsApi = makeFs(['Z:\\games\\tf2\\hl2.exe'], ['Z:\\games\\tf2']);
  const candidate = gogCandidate({
    service: 'steam', store: 'steam', bottles_id: '440',
    title: 'Another Display Name', windows_install_path: 'Z:\\games\\tf2',
  });
  const { result } = runApply(okSnapshot([candidate]), baseState(known), fsApi, getGame);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].matchedBy, 'stored_store_id');
  pass('steam-match-by-stored-appid');
}

// 11. No duplicate dispatch in one run
{
  const fsApi = makeFs(['Z:\\games\\x\\SkyrimSE.exe'], ['Z:\\games\\x']);
  const { result, dispatches } = runApply(
    okSnapshot([
      gogCandidate({ windows_install_path: 'Z:\\games\\x' }),
      gogCandidate({ windows_install_path: 'Z:\\games\\x' }),
    ]),
    baseState(),
    fsApi
  );
  assert.strictEqual(dispatches.length, 1);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.skipped[0].reason, 'already_discovered');
  pass('no-duplicate-dispatch');
}

// 12. Conflicts are surfaced, not applied
{
  const snap = okSnapshot([]);
  snap.errors = [{ service: 'gog', bottles_id: '1', title: 'X', reason: 'conflicting_install_path' }];
  const { result } = runApply(snap, baseState(), makeFs([], []));
  assert.strictEqual(result.conflicts.length, 1);
  assert.strictEqual(result.conflicts[0].service, 'gog');
  pass('conflict-surfaced');
}

// 13. Stored app id fallback when queryArgs are unavailable
{
  const known = [{ id: 'g1', requiredFiles: ['g.exe'], details: { gogAppId: '555' } }];
  const getGame = () => null;
  const fsApi = makeFs(['Z:\\games\\g\\g.exe'], ['Z:\\games\\g']);
  const { dispatches } = runApply(
    okSnapshot([gogCandidate({ bottles_id: '555', windows_install_path: 'Z:\\games\\g' })]),
    baseState(known),
    fsApi,
    getGame
  );
  assert.strictEqual(dispatches.length, 1);
  pass('stored-app-id-fallback');
}

// 14. Invalid snapshot schema is not applied
{
  const dir = mkTmp();
  try {
    writeSnapshot(dir, { schema_version: 99, games: [] });
    const result = ld.applySnapshot({ api: { log() {} } }, { snapshotDir: dir, state: baseState() });
    assert.strictEqual(result.reason, 'unsupported_schema:99');
  } finally {
    rmTmp(dir);
  }
  pass('schema-guard');
}


// 15. Name fallback when store ids are unknown
{
  const known = [{ id: 'skyrimse', name: 'Skyrim Special Edition', requiredFiles: ['SkyrimSE.exe'] }];
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const { result, dispatches } = runApply(
    okSnapshot([gogCandidate({ bottles_id: 'unknown', title: 'Skyrim Special Edition' })]),
    baseState(known), fsApi, () => null
  );
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(dispatches[0].payload.id, 'skyrimse');
  pass('name-fallback');
}

// 16. Ambiguous name fallback is skipped
{
  const known = [
    { id: 'a', name: 'Same Game', requiredFiles: ['a.exe'] },
    { id: 'b', name: 'Same Game', requiredFiles: ['b.exe'] },
  ];
  const fsApi = makeFs([], ['Z:\\games\\x']);
  const { result, dispatches } = runApply(
    okSnapshot([gogCandidate({ bottles_id: 'unknown', title: 'Same Game' })]),
    baseState(known), fsApi, () => null
  );
  assert.strictEqual(result.applied.length, 0);
  assert.ok(result.skipped.some(s => s.reason === 'ambiguous_name_match'));
  assert.strictEqual(dispatches.length, 0);
  pass('name-fallback-ambiguous');
}

// 17. Missing snapshot and invalid JSON are handled
{
  const dir = mkTmp();
  try {
    let r = ld.readSnapshot(dir, fs);
    assert.strictEqual(r.reason, 'missing');
    fs.writeFileSync(path.join(dir, 'bottles-discovery.json'), '{not json', 'utf8');
    r = ld.readSnapshot(dir, fs);
    assert.ok(String(r.reason).startsWith('invalid:'));
  } finally {
    rmTmp(dir);
  }
  pass('snapshot-read-errors');
}

// 18. Fingerprint changes with snapshot content
{
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([]));
    const a = ld.snapshotFingerprint(dir, fs);
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const b = ld.snapshotFingerprint(dir, fs);
    assert.ok(a.fingerprint && b.fingerprint);
    assert.notStrictEqual(a.fingerprint, b.fingerprint);
    assert.strictEqual(ld.snapshotFingerprint(dir, fs).fingerprint, b.fingerprint);
  } finally {
    rmTmp(dir);
  }
  pass('snapshot-fingerprint');
}

// 19. index.js: deferred discovery is retried via onStateChange
{
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetBottlesDiscoveryState();
  const origApply = index.bottlesDiscovery.applySnapshot;
  let calls = 0;
  let state = baseState([], {});
  const handlers = [];
  const dispatches = [];
  index.bottlesDiscovery.applySnapshot = function () {
    calls += 1;
    const known = (state.session.gameMode.known || []);
    if (known.length === 0) return { applied: [], skipped: [], reason: 'no_known_games', knownGameCount: 0 };
    dispatches.push({ type: 'ADD_DISCOVERED_GAME', payload: { id: 'skyrimse', result: {} } });
    return { applied: [{ gameId: 'skyrimse' }], skipped: [], reason: null, knownGameCount: known.length };
  };
  try {
    const context = {
      api: {
        log() {},
        getState() { return state; },
        onStateChange(pathArg, cb) { handlers.push({ pathArg, cb }); },
        sendNotification() {},
        dismissNotification() {},
      },
    };
    index.tryApplyBottlesDiscovery(context);
    assert.strictEqual(calls, 1);
    assert.strictEqual(handlers.length, 1);
    state = baseState([GOG_STORED], {});
    handlers[0].cb();
    assert.strictEqual(calls, 2);
    assert.strictEqual(dispatches.length, 1);
  } finally {
    index.bottlesDiscovery.applySnapshot = origApply;
    index.resetBottlesDiscoveryState();
  }
  pass('controller-deferred-retry');
}

// 20. index.js: a finalized snapshot is not re-applied without changes
{
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetBottlesDiscoveryState();
  const origApply = index.bottlesDiscovery.applySnapshot;
  let calls = 0;
  index.bottlesDiscovery.applySnapshot = function () {
    calls += 1;
    return { applied: [], skipped: [], reason: null, knownGameCount: 1 };
  };
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([]));
    const context = { api: { log() {}, getState() { return baseState(); }, onStateChange() {} } };
    index.tryApplyBottlesDiscovery(context, { snapshotDir: dir });
    index.tryApplyBottlesDiscovery(context, { force: true, snapshotDir: dir });
    assert.strictEqual(calls, 1);
  } finally {
    rmTmp(dir);
    index.bottlesDiscovery.applySnapshot = origApply;
    index.resetBottlesDiscoveryState();
  }
  pass('controller-fingerprint-guard');
}

// 21. Sideload (service "none") matches by exact name only
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const candidate = {
    service: 'none',
    bottles_id: 'prog-uuid-1',
    title: 'Skyrim Special Edition',
    source: 'native',
    bottles_source: 'bottle',
    linux_install_path: '/home/deck/Games/SkyrimSE',
    windows_install_path: 'Z:\\home\\deck\\Games\\SkyrimSE',
  };
  const { result, dispatches } = runApply(okSnapshot([candidate]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'skyrimse');
  assert.strictEqual(result.applied[0].matchedBy, 'name');
  assert.strictEqual(dispatches.length, 1);
  assert.strictEqual(dispatches[0].payload.result.store, undefined);
  pass('none-name-match');
}

// 22. Ambiguous sideload name is skipped
{
  const known = [
    { id: 'a', name: 'Same Game', requiredFiles: ['a.exe'] },
    { id: 'b', name: 'Same Game', requiredFiles: ['b.exe'] },
  ];
  const candidate = {
    service: 'none',
    bottles_id: 'prog-uuid-9',
    title: 'Same Game',
    source: 'flatpak',
    bottles_source: 'umu',
    linux_install_path: '/games/x',
    windows_install_path: 'Z:\\games\\x',
  };
  const { result, dispatches } = runApply(okSnapshot([candidate]), baseState(known), makeFs([], ['Z:\\games\\x']), () => null);
  assert.strictEqual(result.applied.length, 0);
  assert.ok(result.skipped.some(s => s.reason === 'ambiguous_name_match'));
  assert.strictEqual(dispatches.length, 0);
  pass('none-name-ambiguous');
}

process.stdout.write('BOTTLES_DISCOVERY_HARNESS_OK\n');
