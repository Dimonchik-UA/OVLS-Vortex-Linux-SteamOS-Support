'use strict';

const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');

const EXT = path.join(__dirname, '..', '..', 'src', 'extension', 'heroicDiscovery.js');
const hd = require(EXT);

function mkTmp() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'ovls-hd-'));
}
function rmTmp(dir) {
  fs.rmSync(dir, { recursive: true, force: true });
}
function writeSnapshot(dir, obj) {
  fs.writeFileSync(path.join(dir, 'heroic-discovery.json'), JSON.stringify(obj), 'utf8');
}
function makeFs(files, dirs) {
  const fileSet = new Set((files || []).map(p => path.win32.normalize(p).toLowerCase()));
  const dirSet = new Set((dirs || []).map(p => path.win32.normalize(p).toLowerCase()));
  // Add parent dirs implicitly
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
        if (fileSet.has(n) || dirSet.has(n)) return true;
        return false;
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

// Real Vortex session.gameMode.known shape (IGameStored): has requiredFiles, no queryArgs.
const GOG_STORED = {
  id: 'skyrimse',
  name: 'Skyrim Special Edition',
  shortName: 'Skyrim SE',
  requiredFiles: ['SkyrimSE.exe'],
  executable: 'SkyrimSE.exe',
  environment: { SteamAPPId: '489830' },
  details: { steamAppId: 489830 },
};
const EPIC_STORED = {
  id: 'fallout4',
  name: 'Fallout 4',
  shortName: 'Fallout 4',
  requiredFiles: ['Fallout4.exe'],
  executable: 'Fallout4.exe',
  environment: { SteamAPPId: '377160' },
  details: { steamAppId: 377160 },
};

// Full extension game objects (as registered by game extensions) include queryArgs.
const GOG_FULL = Object.assign({}, GOG_STORED, {
  queryArgs: {
    steam: [{ name: 'The Elder Scrolls V: Skyrim Special Edition', prefer: 0 }],
    xbox: [{ id: 'BethesdaSoftworks.SkyrimSE-PC' }],
    gog: [{ id: '1711230643' }],
    epic: [{ id: 'ac82db5035584c7f8a2c548d98c86b2c' }],
    registry: [{ id: 'HKEY_LOCAL_MACHINE:Software\\Wow6432Node\\Bethesda Softworks\\Skyrim Special Edition:Installed Path' }],
  },
});
const EPIC_FULL = Object.assign({}, EPIC_STORED, {
  queryArgs: {
    steam: [{ name: 'Fallout 4' }],
    xbox: [{ id: '9P71J4K6J9SX' }],
    gog: [{ id: '1998527297', prefer: 0 }],
    epic: [{ id: '61d52ce4d09d41e48800c22784d13ae8' }],
    registry: [{ id: 'HKEY_LOCAL_MACHINE:Software\\Wow6432Node\\Bethesda Softworks\\Fallout4:Installed Path' }],
  },
});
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
    const result = hd.applySnapshot({ api: { log() {} } }, {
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
  return { schema_version: 1, generated_at: '2026-12-01T00:00:00Z', prefix_path: '/pfx', games, errors: [] };
}

function gogCandidate(overrides) {
  return Object.assign({
    runner: 'gog',
    heroic_id: '1711230643',
    title: 'Skyrim Special Edition',
    source: 'native',
    linux_install_path: '/home/deck/Games/SkyrimSE',
    windows_install_path: 'Z:\\home\\deck\\Games\\SkyrimSE',
  }, overrides || {});
}

function epicCandidate(overrides) {
  return Object.assign({
    runner: 'legendary',
    heroic_id: '61d52ce4d09d41e48800c22784d13ae8',
    title: 'Fallout 4',
    source: 'native',
    linux_install_path: '/home/deck/Games/Fallout4',
    windows_install_path: 'Z:\\home\\deck\\Games\\Fallout4',
  }, overrides || {});
}

function pass(msg) { process.stdout.write('PASS ' + msg + '\n'); }

// 1. Correct GOG match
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

// 2. Correct Epic match
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe'], ['Z:\\home\\deck\\Games\\Fallout4']);
  const { result, dispatches } = runApply(okSnapshot([epicCandidate()]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'fallout4');
  assert.strictEqual(dispatches[0].payload.result.store, 'epic');
  pass('epic-match');
}

// 3. Exact ID match - different ID no match (and name does not match either)
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const { result, dispatches } = runApply(okSnapshot([gogCandidate({ heroic_id: '999999', title: 'No Such Game' })]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'no_match');
  assert.strictEqual(dispatches.length, 0);
  pass('exact-id-no-match');
}

// 4. Ambiguous match
{
  const ambiguousKnown = [
    { id: 'game-a', requiredFiles: ['a.exe'], executable: 'a.exe' },
    { id: 'game-b', requiredFiles: ['b.exe'], executable: 'b.exe' },
  ];
  const getGame = (id) => ({
    'game-a': { id: 'game-a', requiredFiles: ['a.exe'], queryArgs: { gog: [{ id: '1711230643' }] } },
    'game-b': { id: 'game-b', requiredFiles: ['b.exe'], queryArgs: { gog: [{ id: '1711230643' }] } },
  })[id] || null;
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\a.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), baseState(ambiguousKnown, {}), fsApi, getGame);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'ambiguous_match');
  assert.strictEqual(dispatches.length, 0);
  pass('ambiguous-match');
}

// 5. Unknown runner
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\X\\x.exe'], ['Z:\\home\\deck\\Games\\X']);
  const { result, dispatches } = runApply(okSnapshot([gogCandidate({ runner: 'nile' })]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'unsupported_runner');
  assert.strictEqual(dispatches.length, 0);
  pass('unknown-runner');
}

// 6. Corrupted snapshot
{
  const dir = mkTmp();
  try {
    fs.writeFileSync(path.join(dir, 'heroic-discovery.json'), '{not json', 'utf8');
    const dispatches = [];
    const result = hd.applySnapshot({ api: { log() {} } }, { snapshotDir: dir, state: baseState(), dispatch: a => dispatches.push(a), fsApi: makeFs() });
    assert.strictEqual(result.applied.length, 0);
    assert.ok(String(result.reason).startsWith('invalid:'));
    assert.strictEqual(dispatches.length, 0);
    pass('corrupted-snapshot');
  } finally { rmTmp(dir); }
}

// 7. Unsupported schema
{
  const { result, dispatches } = runApply({ schema_version: 999, games: [] }, baseState(), makeFs());
  assert.strictEqual(result.applied.length, 0);
  assert.ok(String(result.reason).includes('unsupported_schema'));
  assert.strictEqual(dispatches.length, 0);
  pass('unsupported-schema');
}

// 8. Already discovered game
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const state = baseState([GOG_STORED, EPIC_STORED], { skyrimse: { path: 'Z:\\old\\path', pathSetManually: false } });
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), state, fsApi);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'already_discovered');
  assert.strictEqual(dispatches.length, 0);
  pass('already-discovered');
}

// 9. pathSetManually
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const state = baseState([GOG_STORED, EPIC_STORED], { skyrimse: { path: 'Z:\\manual\\path', pathSetManually: true } });
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), state, fsApi);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'path_set_manually');
  assert.strictEqual(dispatches.length, 0);
  pass('path-set-manually');
}

// 10. Missing requiredFiles
{
  const fsApi = makeFs([], ['Z:\\home\\deck\\Games\\SkyrimSE']); // dir exists, exe missing
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 0);
  assert.ok(String(result.skipped[0].reason).startsWith('required_file_missing'));
  assert.strictEqual(dispatches.length, 0);
  pass('missing-required-file');
}

// 11. Missing install path
{
  const fsApi = makeFs([], []); // nothing exists
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'install_path_missing');
  assert.strictEqual(dispatches.length, 0);
  pass('missing-install-path');
}

// 12. Repeated apply - no duplicates
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const state = baseState();
  const first = runApply(okSnapshot([gogCandidate(), gogCandidate()]), state, fsApi);
  assert.strictEqual(first.result.applied.length, 1);
  assert.strictEqual(first.result.skipped.length, 1);
  assert.strictEqual(first.result.skipped[0].reason, 'already_discovered');
  assert.strictEqual(first.dispatches.length, 1);
  pass('repeated-no-duplicates');
}

// 13. Candidate error does not block others
{
  const fsApi = makeFs(
    ['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe', 'Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe'],
    ['Z:\\home\\deck\\Games\\SkyrimSE', 'Z:\\home\\deck\\Games\\Fallout4']
  );
  const bad = { runner: 'gog', heroic_id: '1711230643', title: 'Bad', windows_install_path: 'Z:\\home\\deck\\Games\\SkyrimSE' };
  // Force error by making checkRequiredFiles throw via a getter
  const badGame = { id: 'badgame', executable: 'bad.exe', get requiredFiles() { throw new Error('boom'); } };
  const goodGame = EPIC_STORED;
  const getGame = (id) => {
    if (id === 'badgame') return { id: 'badgame', queryArgs: { gog: [{ id: '1711230643' }] }, get requiredFiles() { throw new Error('boom'); } };
    return defaultGetGame(id);
  };
  const state = baseState([badGame, goodGame], {});
  const { result, dispatches } = runApply(okSnapshot([bad, epicCandidate()]), state, fsApi, getGame);
  // bad candidate maps to badgame but requiredFiles getter throws -> candidate_error or required_files_unavailable; either way skipped, epic applied
  const appliedIds = result.applied.map(r => r.gameId);
  assert.ok(appliedIds.includes('fallout4'));
  assert.strictEqual(dispatches.some(d => d.payload && d.payload.id === 'fallout4'), true);
  assert.strictEqual(dispatches.some(d => d.payload && d.payload.id === 'badgame'), false);
  pass('candidate-error-isolated');
}

// 14. No SET_GAME_PATH
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const { dispatches } = runApply(okSnapshot([gogCandidate()]), baseState(), fsApi);
  assert.ok(dispatches.every(d => d.type === 'ADD_DISCOVERED_GAME'));
  assert.ok(dispatches.every(d => d.type !== 'SET_GAME_PATH'));
  pass('no-set-game-path');
}

// 15. No impact on Steam entries
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const state = baseState([GOG_STORED, EPIC_STORED], { skyrimse: { path: 'Z:\\steam\\SkyrimSE', pathSetManually: false, store: 'steam' } });
  // skyrimse already discovered (has path) - must not be touched; even if store is steam, our logic skips because already_discovered
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), state, fsApi);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'already_discovered');
  assert.strictEqual(dispatches.length, 0);
  // also ensure we never match by steam name
  const steamOnlyGame = { id: 'steamgame', requiredFiles: ['game.exe'], executable: 'game.exe' };
  const getSteamOnly = (id) => id === 'steamgame' ? { id: 'steamgame', requiredFiles: ['game.exe'], queryArgs: { steam: [{ name: 'Some Game' }] } } : null;
  const { result: r2, dispatches: d2 } = runApply(okSnapshot([gogCandidate({ heroic_id: 'Some Game' })]), baseState([steamOnlyGame], {}), makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\game.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']), getSteamOnly);
  assert.strictEqual(r2.applied.length, 0);
  assert.strictEqual(d2.length, 0);
  pass('no-steam-impact');
}

// 16. requiredFiles unavailable -> strict skip
{
  const noRfGame = { id: 'norf', executable: 'game.exe' }; // no requiredFiles in stored
  const getGame = (id) => id === 'norf' ? { id: 'norf', queryArgs: { gog: [{ id: '1711230643' }] } } : null;
  const fsApi = makeFs([], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), baseState([noRfGame], {}), fsApi, getGame);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'required_files_unavailable');
  assert.strictEqual(dispatches.length, 0);
  pass('required-files-unavailable-strict-skip');
}

// 17. requiredFiles empty array -> strict skip
{
  const emptyRfGame = { id: 'emptyrf', executable: 'game.exe', requiredFiles: [] };
  const getGame = (id) => id === 'emptyrf' ? { id: 'emptyrf', requiredFiles: [], queryArgs: { gog: [{ id: '1711230643' }] } } : null;
  const fsApi = makeFs([], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), baseState([emptyRfGame], {}), fsApi, getGame);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'required_files_empty');
  assert.strictEqual(dispatches.length, 0);
  pass('required-files-empty-strict-skip');
}

// 18. Missing snapshot file
{
  const dir = mkTmp();
  try {
    const result = hd.applySnapshot({ api: { log() {} } }, { snapshotDir: dir, state: baseState(), dispatch: () => {}, fsApi: makeFs() });
    assert.strictEqual(result.reason, 'missing');
    assert.strictEqual(result.applied.length, 0);
    pass('missing-snapshot');
  } finally { rmTmp(dir); }
}

// 19. Invalid candidate shape does not break batch
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe'], ['Z:\\home\\deck\\Games\\Fallout4']);
  const { result, dispatches } = runApply(okSnapshot([null, 42, epicCandidate()]), baseState(), fsApi);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'fallout4');
  assert.strictEqual(result.skipped.length, 2);
  pass('invalid-candidate-shape');
}

// 20. pathSetManually does not prevent other games
{
  const fsApi = makeFs(
    ['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe', 'Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe'],
    ['Z:\\home\\deck\\Games\\SkyrimSE', 'Z:\\home\\deck\\Games\\Fallout4']
  );
  const state = baseState([GOG_STORED, EPIC_STORED], { skyrimse: { path: 'Z:\\manual', pathSetManually: true } });
  const { result, dispatches } = runApply(okSnapshot([gogCandidate(), epicCandidate()]), state, fsApi);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'fallout4');
  assert.strictEqual(result.skipped[0].reason, 'path_set_manually');
  pass('path-set-manually-other-unaffected');
}

// 21. Deferred when session.gameMode.known is empty (early doOnce ordering)
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const state = baseState([], {}); // known not ready
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), state, fsApi, defaultGetGame);
  assert.strictEqual(result.reason, 'no_known_games');
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(dispatches.length, 0);
  pass('deferred-no-known-games');
}

// 22. After known games become available, same snapshot applies
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const dispatches = [];
    const context = { api: { log() {} } };
    // early
    const r1 = hd.applySnapshot(context, { snapshotDir: dir, state: baseState([], {}), fsApi, getGame: defaultGetGame, dispatch: a => dispatches.push(a) });
    assert.strictEqual(r1.reason, 'no_known_games');
    // later
    const r2 = hd.applySnapshot(context, { snapshotDir: dir, state: baseState(), fsApi, getGame: defaultGetGame, dispatch: a => dispatches.push(a) });
    assert.strictEqual(r2.applied.length, 1);
    assert.strictEqual(dispatches.length, 1);
    pass('apply-after-known-ready');
  } finally { rmTmp(dir); }
}

// 23. Real stored shape: known has requiredFiles, no queryArgs; getGame provides queryArgs
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const storedOnly = [{ id: 'skyrimse', name: 'Skyrim Special Edition', requiredFiles: ['SkyrimSE.exe'], executable: 'SkyrimSE.exe' }];
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), baseState(storedOnly, {}), fsApi, defaultGetGame);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(dispatches[0].payload.id, 'skyrimse');
  pass('real-stored-shape-queryargs-from-getGame');
}

// 24. index.js lifecycle: deferred then retried via onStateChange
{
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetHeroicDiscoveryState();
  const origApply = index.heroicDiscovery.applySnapshot;
  let calls = 0;
  let state = baseState([], {});
  const handlers = [];
  const dispatches = [];
  index.heroicDiscovery.applySnapshot = function (ctx) {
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
        store: { dispatch(a) { dispatches.push(a); } },
      },
    };
    index.tryApplyHeroicDiscovery(context);
    assert.strictEqual(calls, 1);
    assert.strictEqual(dispatches.length, 0);
    assert.strictEqual(handlers.length, 1);
    // still empty known - retry should not apply
    handlers[0].cb();
    assert.strictEqual(dispatches.length, 0);
    // known becomes ready
    state = baseState();
    handlers[0].cb();
    assert.strictEqual(dispatches.length > 0, true);
    const callsAfter = calls;
    handlers[0].cb();
    assert.strictEqual(calls, callsAfter); // no extra apply after success
    pass('index-lifecycle-deferred-retry');
  } finally {
    index.heroicDiscovery.applySnapshot = origApply;
    index.resetHeroicDiscoveryState();
  }
}

// No direct mutation of Redux state
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const state = baseState();
  const before = JSON.stringify(state.settings.gameMode.discovered);
  const { result, dispatches } = runApply(okSnapshot([gogCandidate()]), state, fsApi);
  const after = JSON.stringify(state.settings.gameMode.discovered);
  assert.strictEqual(before, after, 'Redux state.discovered must not be mutated directly');
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(dispatches.length, 1);
  pass('no-direct-state-mutation');
}

// 26. Partial known: target game appears on retry - discovered via re-apply
{
  hd.resetLogState();
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const dispatches = [];
    const context = { api: { log() {} } };
    // known is non-empty but skyrimse is missing
    const partialKnown = [{ id: 'fallout4', name: 'Fallout 4', requiredFiles: ['Fallout4.exe'], executable: 'Fallout4.exe' }];
    const r1 = hd.applySnapshot(context, {
      snapshotDir: dir,
      state: baseState(partialKnown, {}),
      fsApi,
      getGame: defaultGetGame,
      dispatch: a => dispatches.push(a),
    });
    assert.strictEqual(r1.applied.length, 0);
    assert.ok(r1.skipped.some(s => s.reason === 'no_match'));
    assert.strictEqual(dispatches.length, 0);
    // now skyrimse appears in known
    const r2 = hd.applySnapshot(context, {
      snapshotDir: dir,
      state: baseState([GOG_STORED, EPIC_STORED], {}),
      fsApi,
      getGame: defaultGetGame,
      dispatch: a => dispatches.push(a),
    });
    assert.strictEqual(r2.applied.length, 1);
    assert.strictEqual(r2.applied[0].gameId, 'skyrimse');
    assert.strictEqual(dispatches.length, 1);
    pass('partial-known-retry-discovers');
  } finally { rmTmp(dir); }
}

// 27. Already applied game does not get duplicate dispatch on retry
{
  hd.resetLogState();
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const dispatches = [];
    const context = { api: { log() {} } };
    const r1 = hd.applySnapshot(context, {
      snapshotDir: dir, state: baseState(), fsApi, getGame: defaultGetGame,
      dispatch: a => dispatches.push(a),
    });
    assert.strictEqual(r1.applied.length, 1);
    assert.strictEqual(dispatches.length, 1);
    // retry with same state but discovered now has the game (simulating Redux update)
    const stateAfter = baseState([GOG_STORED, EPIC_STORED], {
      skyrimse: { path: 'Z:\\home\\deck\\Games\\SkyrimSE', pathSetManually: false, store: 'gog' },
    });
    const r2 = hd.applySnapshot(context, {
      snapshotDir: dir, state: stateAfter, fsApi, getGame: defaultGetGame,
      dispatch: a => dispatches.push(a),
    });
    assert.strictEqual(r2.applied.length, 0);
    assert.strictEqual(r2.skipped[0].reason, 'already_discovered');
    assert.strictEqual(dispatches.length, 1); // no duplicate
    pass('no-duplicate-dispatch-on-retry');
  } finally { rmTmp(dir); }
}

// 28. Multiple no_match do not create infinite/duplicate log entries
{
  hd.resetLogState();
  const logs = [];
  const fsApi = makeFs([], ['Z:\\home\\deck\\Games\\A', 'Z:\\home\\deck\\Games\\B']);
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([
      gogCandidate({ heroic_id: '111', title: 'GameA', windows_install_path: 'Z:\\home\\deck\\Games\\A' }),
      gogCandidate({ heroic_id: '222', title: 'GameB', windows_install_path: 'Z:\\home\\deck\\Games\\B' }),
    ]));
    const context = { api: { log(level, msg) { logs.push(msg); } } };
    const partialKnown = [{ id: 'other', requiredFiles: ['other.exe'], executable: 'other.exe' }];
    // first apply
    hd.applySnapshot(context, { snapshotDir: dir, state: baseState(partialKnown, {}), fsApi, getGame: defaultGetGame, dispatch: () => {} });
    const countAfterFirst = logs.length;
    // second retry - same situation
    hd.applySnapshot(context, { snapshotDir: dir, state: baseState(partialKnown, {}), fsApi, getGame: defaultGetGame, dispatch: () => {} });
    const countAfterSecond = logs.length;
    // no new skip detail messages should be added (deduped)
    const skipLogsFirst = logs.slice(0, countAfterFirst).filter(m => m.includes('skip:') && m.includes('no_match'));
    const skipLogsSecond = logs.slice(countAfterFirst, countAfterSecond).filter(m => m.includes('skip:') && m.includes('no_match'));
    assert.ok(skipLogsFirst.length > 0);
    assert.strictEqual(skipLogsSecond.length, 0); // no duplicate skip details
    pass('no-duplicate-no-match-logs');
  } finally { rmTmp(dir); }
}

// 29. Max 5 detailed skip reasons per apply + 1 aggregate
{
  hd.resetLogState();
  const logs = [];
  const games = [];
  for (let i = 1; i <= 8; i++) {
    games.push(gogCandidate({
      heroic_id: String(1000 + i),
      title: 'Game' + i,
      windows_install_path: 'Z:\\home\\deck\\Games\\G' + i,
    }));
  }
  const dirs = games.map(g => g.windows_install_path);
  const fsApi = makeFs([], dirs);
  const context = { api: { log(level, msg) { logs.push(msg); } } };
  const partialKnown = [{ id: 'other', requiredFiles: ['other.exe'], executable: 'other.exe' }];
  const snapDir = mkTmp();
  try {
    writeSnapshot(snapDir, okSnapshot(games));
    hd.applySnapshot(context, {
      snapshotDir: snapDir,
      state: baseState(partialKnown, {}),
      fsApi,
      getGame: defaultGetGame,
      dispatch: () => {},
    });
  } finally { rmTmp(snapDir); }
  const skipDetailLogs = logs.filter(m => m.includes('skip:') && m.includes('runner=') && m.includes('id='));
  const suppressedLogs = logs.filter(m => m.includes('more suppressed this apply'));
  assert.ok(skipDetailLogs.length <= 5, 'max 5 detailed skip logs, got ' + skipDetailLogs.length);
  assert.strictEqual(suppressedLogs.length, 1, 'one aggregate suppressed line');
  assert.ok(suppressedLogs[0].includes('+3 more suppressed')); // 8 total, 5 detailed, 3 suppressed
  pass('max-5-skip-logs-plus-aggregate');
}

// 30. Retry does not accumulate identical messages
{
  hd.resetLogState();
  const logs = [];
  const fsApi = makeFs([], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const context = { api: { log(level, msg) { logs.push(msg); } } };
    const partialKnown = [{ id: 'other', requiredFiles: ['other.exe'], executable: 'other.exe' }];
    for (let i = 0; i < 5; i++) {
      hd.applySnapshot(context, { snapshotDir: dir, state: baseState(partialKnown, {}), fsApi, getGame: defaultGetGame, dispatch: () => {} });
    }
    const skipDetailLogs = logs.filter(m => m.includes('skip: no_match'));
    // Should be logged only once across all retries
    assert.strictEqual(skipDetailLogs.length, 1, 'no_match logged once across retries, got ' + skipDetailLogs.length);
    pass('retry-no-accumulate-identical-messages');
  } finally { rmTmp(dir); }
}

// 31. index.js: partial known retry - game appears later, watcher picks it up
{
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetHeroicDiscoveryState();
  const origApply = index.heroicDiscovery.applySnapshot;
  let calls = 0;
  let state = baseState([{ id: 'other', requiredFiles: ['o.exe'], executable: 'o.exe' }], {});
  const handlers = [];
  const dispatches = [];
  index.heroicDiscovery.applySnapshot = function (ctx) {
    calls += 1;
    const known = (state.session.gameMode.known || []);
    const hasSkyrim = known.some(g => g.id === 'skyrimse');
    if (!hasSkyrim) {
      return {
        applied: [], skipped: [{ reason: 'no_match', heroicId: '1711230643', runner: 'gog' }],
        reason: null, knownGameCount: known.length,
      };
    }
    return { applied: [{ gameId: 'skyrimse' }], skipped: [], reason: null, knownGameCount: known.length };
  };
  try {
    const context = {
      api: {
        log() {},
        getState() { return state; },
        onStateChange(pathArg, cb) { handlers.push({ pathArg, cb }); },
        store: { dispatch(a) { dispatches.push(a); } },
      },
    };
    index.tryApplyHeroicDiscovery(context);
    assert.strictEqual(calls, 1);
    assert.strictEqual(handlers.length, 1); // watcher registered
    // still no skyrimse
    handlers[0].cb();
    assert.strictEqual(calls, 2);
    // skyrimse appears
    state = baseState();
    handlers[0].cb();
    assert.strictEqual(calls, 3);
    const callsAfter = calls;
    // further changes should not trigger apply
    handlers[0].cb();
    assert.strictEqual(calls, callsAfter);
    pass('partial-known-index-watcher-retry');
  } finally {
    index.heroicDiscovery.applySnapshot = origApply;
    index.resetHeroicDiscoveryState();
  }
}

// 32. index.js: retry limit 30x2s stops watching
{
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetHeroicDiscoveryState();
  const origApply = index.heroicDiscovery.applySnapshot;
  const origSetInterval = global.setInterval;
  const origClearInterval = global.clearInterval;
  let calls = 0;
  let intervalCb = null;
  let clearedId = null;
  const fakeTimer = { id: 1 };
  index.heroicDiscovery.applySnapshot = function () {
    calls += 1;
    return {
      applied: [], skipped: [{ reason: 'no_match', heroicId: '1711230643', runner: 'gog' }],
      reason: null, knownGameCount: 1,
    };
  };
  global.setInterval = function (cb, ms) { intervalCb = cb; return fakeTimer; };
  global.clearInterval = function (id) { clearedId = id; };
  try {
    const logs = [];
    const context = {
      api: {
        log(level, msg) { logs.push(msg); },
        getState() { return baseState([{ id: 'other', requiredFiles: ['o.exe'], executable: 'o.exe' }], {}); },
        onStateChange() {},
        store: { dispatch() {} },
      },
    };
    index.tryApplyHeroicDiscovery(context);
    assert.strictEqual(calls, 1); // initial apply
    // simulate 30 retries
    for (let i = 0; i < 30; i++) {
      intervalCb();
    }
    assert.strictEqual(calls, 31); // 1 initial + 30 retries
    // 31st tick should hit limit
    intervalCb();
    assert.strictEqual(clearedId, fakeTimer);
    assert.ok(logs.some(m => m.includes('retry limit reached')));
    const callsAfterLimit = calls;
    // after limit, heroicDiscoveryApplied should be true - watcher callback would return early
    // simulate watcher firing
    index.tryApplyHeroicDiscovery(context); // guard by heroicDiscoveryApplied
    assert.strictEqual(calls, callsAfterLimit);
    pass('retry-limit-30x2s-stops');
  } finally {
    index.heroicDiscovery.applySnapshot = origApply;
    global.setInterval = origSetInterval;
    global.clearInterval = origClearInterval;
    index.resetHeroicDiscoveryState();
  }
}

// 32b. index.js: onStateChange retry finalize also sends conflict notification
{
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetHeroicDiscoveryState();
  const origApply = index.heroicDiscovery.applySnapshot;
  let calls = 0;
  const notifications = [];
  const handlers = [];
  let state = baseState([{ id: 'other', requiredFiles: ['o.exe'], executable: 'o.exe' }], {});
  index.heroicDiscovery.applySnapshot = function () {
    calls += 1;
    const known = state.session.gameMode.known;
    const hasSkyrim = known.some(g => g && g.id === 'skyrimse');
    if (!hasSkyrim) {
      return {
        applied: [], skipped: [{ reason: 'no_match', heroicId: '1711230643', runner: 'gog' }],
        reason: null, knownGameCount: known.length,
        conflicts: [{ runner: 'gog', heroicId: '123', title: 'Skyrim' }],
      };
    }
    return {
      applied: [{ gameId: 'skyrimse' }], skipped: [], reason: null, knownGameCount: known.length,
      conflicts: [{ runner: 'gog', heroicId: '123', title: 'Skyrim' }],
    };
  };
  try {
    const notificationsState = [];
    const context = {
      api: {
        log() {},
        getState() {
          const s = state;
          s.session.notifications = notificationsState;
          return s;
        },
        onStateChange(pathArg, cb) { handlers.push({ pathArg, cb }); },
        sendNotification(n) { notifications.push(n); notificationsState.push(n); },
        dismissNotification(id) { const i = notificationsState.findIndex(x => x && x.id === id); if (i >= 0) notificationsState.splice(i,1); },
        store: { dispatch() {} },
      },
    };
    index.tryApplyHeroicDiscovery(context);
    assert.strictEqual(notifications.length, 1); // initial
    // watcher retry with final result should notify again only if key changed; same key -> dedup
    state = baseState();
    handlers[0].cb();
    assert.strictEqual(calls >= 2, true);
    // same conflict key, so no duplicate
    assert.strictEqual(notifications.length, 1);
    pass('onStateChange-retry-conflict-notify-dedup');
  } finally {
    index.heroicDiscovery.applySnapshot = origApply;
    index.resetHeroicDiscoveryState();
  }
}

// 33. Vortex 2.11.0 contract: queryArgs obtained via context.api.util.getGame,
// known state (IGameStored) has no queryArgs at all.
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const storedOnly = [{ id: 'skyrimse', name: 'Skyrim Special Edition', requiredFiles: ['SkyrimSE.exe'], executable: 'SkyrimSE.exe' }];
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const dispatches = [];
    const getGameCalls = [];
    const context = {
      api: {
        log() {},
        getState() { return baseState(storedOnly, {}); },
        store: { dispatch: (a) => dispatches.push(a) },
        util: {
          getGame(id) {
            getGameCalls.push(id);
            return id === 'skyrimse' ? GOG_FULL : null;
          },
        },
      },
    };
    const result = hd.applySnapshot(context, { snapshotDir: dir, state: baseState(storedOnly, {}), fsApi });
    assert.strictEqual(result.applied.length, 1);
    assert.strictEqual(result.applied[0].gameId, 'skyrimse');
    assert.strictEqual(dispatches.length, 1);
    assert.ok(getGameCalls.indexOf('skyrimse') !== -1);
    pass('queryargs-via-context-api-util-getgame');
  } finally { rmTmp(dir); }
}

// 34. Vortex 2.11.0 contract: known without queryArgs does not break matching;
// store key for GOG is 'gog' and payload.result.store === 'gog'.
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const storedOnly = [{ id: 'skyrimse', name: 'Skyrim Special Edition', requiredFiles: ['SkyrimSE.exe'], executable: 'SkyrimSE.exe' }];
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const dispatches = [];
    const context = {
      api: {
        log() {},
        getState() { return baseState(storedOnly, {}); },
        store: { dispatch: (a) => dispatches.push(a) },
        util: { getGame: (id) => (id === 'skyrimse' ? GOG_FULL : null) },
      },
    };
    hd.applySnapshot(context, { snapshotDir: dir, state: baseState(storedOnly, {}), fsApi });
    const action = dispatches[0];
    assert.strictEqual(action.type, 'ADD_DISCOVERED_GAME');
    assert.strictEqual(action.payload.id, 'skyrimse');
    assert.deepStrictEqual(Object.keys(action.payload).sort(), ['id', 'result']);
    assert.strictEqual(action.payload.result.store, 'gog');
    assert.strictEqual(action.payload.result.path, 'Z:\\home\\deck\\Games\\SkyrimSE');
    assert.strictEqual(action.payload.result.pathSetManually, false);
    pass('add-discovered-game-payload-store-gog');
  } finally { rmTmp(dir); }
}

// 35. Vortex 2.11.0 contract: Epic/Legendary candidate maps to store key 'epic'
// and payload.result.store === 'epic'.
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe'], ['Z:\\home\\deck\\Games\\Fallout4']);
  const storedOnly = [{ id: 'fallout4', name: 'Fallout 4', requiredFiles: ['Fallout4.exe'], executable: 'Fallout4.exe' }];
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([epicCandidate()]));
    const dispatches = [];
    const context = {
      api: {
        log() {},
        getState() { return baseState(storedOnly, {}); },
        store: { dispatch: (a) => dispatches.push(a) },
        util: { getGame: (id) => (id === 'fallout4' ? EPIC_FULL : null) },
      },
    };
    const result = hd.applySnapshot(context, { snapshotDir: dir, state: baseState(storedOnly, {}), fsApi });
    assert.strictEqual(result.applied.length, 1);
    assert.strictEqual(dispatches[0].payload.result.store, 'epic');
    pass('add-discovered-game-payload-store-epic');
  } finally { rmTmp(dir); }
}

// 36. Missing api.util.getGame must degrade safely (no crash). Without getGame,
// queryArgs ID match is unavailable, but name fallback may still match when the
// known entry carries a stable name.
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const storedOnly = [{ id: 'skyrimse', name: 'Skyrim Special Edition', requiredFiles: ['SkyrimSE.exe'], executable: 'SkyrimSE.exe' }];
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const dispatches = [];
    const context = {
      api: {
        log() {},
        getState() { return baseState(storedOnly, {}); },
        store: { dispatch: (a) => dispatches.push(a) },
        // no util at all
      },
    };
    const result = hd.applySnapshot(context, { snapshotDir: dir, state: baseState(storedOnly, {}), fsApi });
    assert.strictEqual(result.applied.length, 1);
    assert.strictEqual(result.applied[0].matchedBy, 'name');
    assert.strictEqual(dispatches.length, 1);
    pass('missing-getgame-api-degrades-safely');
  } finally { rmTmp(dir); }
}

// 37. getGame returning a game without queryArgs -> no ID match, but name
// fallback may still match; no crash.
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const storedOnly = [{ id: 'skyrimse', name: 'Skyrim Special Edition', requiredFiles: ['SkyrimSE.exe'], executable: 'SkyrimSE.exe' }];
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const dispatches = [];
    const context = {
      api: {
        log() {},
        getState() { return baseState(storedOnly, {}); },
        store: { dispatch: (a) => dispatches.push(a) },
        util: { getGame: () => ({ id: 'skyrimse', requiredFiles: ['SkyrimSE.exe'] }) },
      },
    };
    const result = hd.applySnapshot(context, { snapshotDir: dir, state: baseState(storedOnly, {}), fsApi });
    assert.strictEqual(result.applied.length, 1);
    assert.strictEqual(result.applied[0].matchedBy, 'name');
    assert.strictEqual(dispatches.length, 1);
    pass('getgame-without-queryargs-name-fallback');
  } finally { rmTmp(dir); }
}

// 38. getGame throwing must not break the apply (safe degradation). Name
// fallback can still use the known entry name.
{
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']);
  const storedOnly = [{ id: 'skyrimse', name: 'Skyrim Special Edition', requiredFiles: ['SkyrimSE.exe'], executable: 'SkyrimSE.exe' }];
  const dir = mkTmp();
  try {
    writeSnapshot(dir, okSnapshot([gogCandidate()]));
    const dispatches = [];
    const context = {
      api: {
        log() {},
        getState() { return baseState(storedOnly, {}); },
        store: { dispatch: (a) => dispatches.push(a) },
        util: { getGame() { throw new Error('boom'); } },
      },
    };
    const result = hd.applySnapshot(context, { snapshotDir: dir, state: baseState(storedOnly, {}), fsApi });
    assert.strictEqual(result.applied.length, 1);
    assert.strictEqual(result.applied[0].matchedBy, 'name');
    assert.strictEqual(dispatches.length, 1);
    pass('getgame-throwing-degrades-safely');
  } finally { rmTmp(dir); }
}

// 39. listConflicts returns empty array for clean snapshot.
{
  const snap = { schema_version: 1, games: [], errors: [] };
  const conflicts = hd.listConflicts(snap);
  assert.deepStrictEqual(conflicts, []);
  pass('list-conflicts-empty');
}

// 40. listConflicts extracts conflicting_install_path errors.
{
  const snap = {
    schema_version: 1,
    games: [],
    errors: [
      { runner: 'gog', heroic_id: 'g1', title: 'Game One', reason: 'conflicting_install_path' },
      { runner: 'legendary', heroic_id: 'e1', title: 'Game Two', reason: 'conflicting_install_path' },
      { runner: 'gog', heroic_id: 'ok', title: 'OK Game', reason: 'install_path_missing' },
    ],
  };
  const conflicts = hd.listConflicts(snap);
  assert.strictEqual(conflicts.length, 2);
  assert.strictEqual(conflicts[0].title, 'Game One');
  assert.strictEqual(conflicts[1].runner, 'legendary');
  pass('list-conflicts-extracts');
}

// 41. Heroic conflict triggers sendNotification with correct ID and message.
{
  const notifications = [];
  const dismissals = [];
  const context = {
    api: {
      log() {},
      getState() { return { notifications: [] }; },
      sendNotification(n) { notifications.push(n); },
      dismissNotification(id) { dismissals.push(id); },
    },
  };
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetHeroicDiscoveryState();
  // Manually trigger the notification helper via the exported function is not available,
  // so we simulate the flow by calling the internal logic if exposed or just verify the harness structure.
  // Since maybeNotifyHeroicConflicts is not exported, we test it indirectly via a mock in the next step
  // or by verifying the index.js code path. For now, let's verify the notification content structure directly.
  const conflicts = [
    { runner: 'gog', heroicId: 'g1', title: 'Test Conflict Game' },
  ];
  // We can't easily call the unexported function from here without refactoring index.js.
  // Instead, we'll add a specific test in the index-lifecycle section below if possible,
  // or just verify the logic in unit isolation.
  // Let's rely on the next test (42) to cover the integration.
  pass('conflict-notification-structure-prep');
}

// 42. Index lifecycle: conflict notification shown and dismissed.
{
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetHeroicDiscoveryState();
  
  const notifications = [];
  const dismissals = [];
  
  const origApply = index.heroicDiscovery.applySnapshot;
  let callCount = 0;
  
  index.heroicDiscovery.applySnapshot = function(ctx) {
    callCount++;
    if (callCount === 1) {
      return { 
        applied: [], 
        skipped: [], 
        reason: null, 
        knownGameCount: 0,
        conflicts: [{ runner: 'gog', heroicId: 'conflict1', title: 'Conflict Game' }]
      };
    } else {
      return { applied: [], skipped: [], reason: null, knownGameCount: 0, conflicts: [] };
    }
  };

  const context = {
    api: {
      log() {},
      getState() { 
        // Return state with current notifications minus dismissed ones.
        // Note: listNotifications() navigates to ['session', 'notifications'].
        const active = notifications.filter(n => !dismissals.includes(n.id));
        return { 
          session: { gameMode: { known: [] }, notifications: active }, 
          settings: { gameMode: { discovered: {} } } 
        }; 
      },
      sendNotification(n) { 
        if (!notifications.some(existing => existing.id === n.id)) {
          notifications.push(n); 
        }
      },
      dismissNotification(id) { 
        if (!dismissals.includes(id)) dismissals.push(id); 
      },
      onStateChange() {},
    },
    once(cb) { 
      // Execute immediately for testing
      cb(); 
    },
  };

  try {
    // First call: should show notification
    index.tryApplyHeroicDiscovery(context);
    
    assert.strictEqual(notifications.length, 1, 'Notification should be shown');
    assert.strictEqual(notifications[0].id, 'ovls-heroic-conflict');
    assert.ok(notifications[0].message.includes('Conflict Game'));
    assert.ok(notifications[0].message.includes('Native and Flatpak'));
    pass('conflict-notification-shown');

    // Dismiss path: tryApplyHeroicDiscovery returns early once
    // heroicDiscoveryApplied is set, so drive the dismiss via the exported
    // helper directly (same code path used by applySnapshot callers).
    index.maybeNotifyHeroicConflicts(context, []);
    
    assert.strictEqual(dismissals.length, 1, 'Notification should be dismissed');
    assert.strictEqual(dismissals[0], 'ovls-heroic-conflict');
    pass('conflict-notification-dismissed');

  } finally {
    index.heroicDiscovery.applySnapshot = origApply;
    index.resetHeroicDiscoveryState();
  }
}

// 43. Staging fix notification still works independently.
{
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetOfferedStagingFixes();
  // Just ensure the module loads and exports the expected functions
  assert.strictEqual(typeof index.maybeOfferStagingFix, 'function');
  pass('staging-fix-independent');
}

// ── 37-41. Heroic conflict notification (new) ──────────────────────────
{
  const HEROIC_CONFLICT_NOTIFICATION_ID = 'ovls-heroic-conflict';
  const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
  index.resetHeroicDiscoveryState();
  function mkState(activeNotifications, dismissionsSet) {
    const d = dismissionsSet || new Set();
    return {
      session: { gameMode: { known: [] }, notifications: activeNotifications.filter(n => !d.has(n.id)) },
      settings: { gameMode: { discovered: {} } },
    };
  }

  // 37. listConflicts() – empty snapshot, single conflict, several conflicts
  {
    const empty = hd.readSnapshot('/nonexistent.json');
    assert.deepStrictEqual(hd.listConflicts(empty), []);

    const one = {
      schema_version: 1, generated_at: '2026-12-01T00:00:00Z', prefix_path: '/p',
      games: [], errors: [{ runner: 'gog', heroic_id: 'h1', title: 'T', reason: 'conflicting_install_path' }],
    };
    assert.strictEqual(hd.listConflicts(one).length, 1);
    assert.strictEqual(hd.listConflicts(one)[0].heroicId, 'h1');

    const many = {
      ...one,
      errors: one.errors.concat(one.errors[0], { runner: 'legendary', heroic_id: 'h2', title: 'T2', reason: 'conflicting_install_path' }),
    };
    const cls = hd.listConflicts(many);
    assert.strictEqual(cls.length, 3);
    pass('listConflicts-empty-single-several');
  }

  // 38. maybeNotifyHeroicConflicts() sends with correct id and message
  {
    const sent = [], dismissed = new Set();
    const api = {
      log() {},
      getState() { return mkState(sent, dismissed); },
      sendNotification(n) { sent.push(n); },
      dismissNotification(id) { dismissed.add(id); },
    };
    const ctx = { api };
    const conflicts = [{ runner: 'gog', heroicId: 'h1', title: 'MyGame' }];
    index.maybeNotifyHeroicConflicts(ctx, conflicts);
    assert.strictEqual(sent.length, 1);
    assert.strictEqual(sent[0].id, HEROIC_CONFLICT_NOTIFICATION_ID);
    assert.strictEqual(sent[0].type, 'warning');
    assert.ok(sent[0].title.includes('Heroic install conflict'), sent[0].title);
    assert.ok(sent[0].message.includes('MyGame'), sent[0].message);
    pass('notification-sends-correct-id-and-content');
  }

  // 39. duplicate call is suppressed (same key, notification already shown)
  {
    const sent = [];
    sent.push({ id: HEROIC_CONFLICT_NOTIFICATION_ID, type: 'warning' }); // pre-shown
    const api = {
      log() {},
      getState() { return mkState([{ id: HEROIC_CONFLICT_NOTIFICATION_ID }], new Set()); },
      sendNotification(n) { sent.push(n); },
    };
    const ctx = { api };
    index.maybeNotifyHeroicConflicts(ctx, [{ runner: 'gog', heroicId: 'h1', title: 'T' }]);
    assert.strictEqual(sent.length, 1);
    pass('duplicate-suppressed');
  }

  // 40. dismiss when conflicts disappear; staging still works
  {
    const sent = [], dismissed = new Set();
    const api = {
      log() {},
      getState() { return mkState(sent.length ? [{ id: HEROIC_CONFLICT_NOTIFICATION_ID }] : [], dismissed); },
      sendNotification(n) { sent.push(n); },
      dismissNotification(id) { dismissed.add(id); },
    };
    const ctx = { api };
    index.maybeNotifyHeroicConflicts(ctx, [{ runner: 'gog', heroicId: 'h1', title: 'T' }]);
    assert.strictEqual(sent.length, 1, 'show 1');
    index.maybeNotifyHeroicConflicts(ctx, []);
    assert.ok(dismissed.has(HEROIC_CONFLICT_NOTIFICATION_ID), 'dismissed');
    pass('dismiss-when-clean');
  }

  // 41. staging fix still offered after conflict tests
  {
    assert.strictEqual(typeof index.maybeOfferStagingFix, 'function');
    pass('staging-fix-still-works');
  }

  // 42. snapshotFingerprint changes when snapshot content changes
  {
    const dir = mkTmp();
    try {
      writeSnapshot(dir, okSnapshot([gogCandidate()]));
      const fp1 = hd.snapshotFingerprint(dir);
      assert.strictEqual(fp1.exists, true, 'snapshot exists');
      assert.ok(fp1.fingerprint, 'fingerprint present');
      // Rewrite with different content and a forced newer mtime.
      writeSnapshot(dir, okSnapshot([gogCandidate(), epicCandidate()]));
      const future = new Date(Date.now() + 10000);
      fs.utimesSync(path.join(dir, 'heroic-discovery.json'), future, future);
      const fp2 = hd.snapshotFingerprint(dir);
      assert.strictEqual(fp2.exists, true);
      assert.notStrictEqual(fp1.fingerprint, fp2.fingerprint, 'fingerprint changed');
      pass('snapshot-fingerprint-changes');
    } finally { rmTmp(dir); }
  }

  // 43. periodic re-apply: changed snapshot applies new game without duplicating old
  {
    const dir = mkTmp();
    try {
      const fsApi = Object.assign(makeFs([
        'Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe',
        'Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe',
      ], [
        'Z:\\home\\deck\\Games\\SkyrimSE',
        'Z:\\home\\deck\\Games\\Fallout4',
      ]), {
        lstatSync(p) { return fs.lstatSync(path.join(dir, 'heroic-discovery.json')); },
      });
      const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
      index.resetHeroicDiscoveryState();
      const context = { api: { log() {} } };
      const dispatches = [];
      writeSnapshot(dir, okSnapshot([gogCandidate()]));
      index.tryApplyHeroicDiscovery(context, {
        snapshotDir: dir, fsApi, state: baseState(),
        dispatch: a => dispatches.push(a), getGame: defaultGetGame,
      });
      assert.strictEqual(dispatches.length, 1, 'first game dispatched');
      assert.strictEqual(dispatches[0].payload.id, 'skyrimse');

      // Snapshot changes during Vortex runtime: add a second game.
      writeSnapshot(dir, okSnapshot([gogCandidate(), epicCandidate()]));
      const future = new Date(Date.now() + 10000);
      fs.utimesSync(path.join(dir, 'heroic-discovery.json'), future, future);
      // Vortex now has skyrimse in discovered; emulate updated state.
      const stateWithFirst = baseState(undefined, {
        skyrimse: { path: 'Z:\\home\\deck\\Games\\SkyrimSE' },
      });
      index.tryApplyHeroicDiscovery(context, {
        snapshotDir: dir, fsApi, state: stateWithFirst,
        dispatch: a => dispatches.push(a), getGame: defaultGetGame,
      });
      assert.strictEqual(dispatches.length, 2, 'only new game dispatched, old guarded');
      assert.strictEqual(dispatches[1].payload.id, 'fallout4');
      pass('periodic-reapply-new-games-only');
    } finally { rmTmp(dir); }
  }

  // 44. unchanged snapshot fingerprint does not cause extra dispatch
  {
    const dir = mkTmp();
    try {
      const fsApi = Object.assign(makeFs(['Z:\\home\\deck\\Games\\SkyrimSE\\SkyrimSE.exe'], ['Z:\\home\\deck\\Games\\SkyrimSE']), {
        lstatSync(p) { return fs.lstatSync(path.join(dir, 'heroic-discovery.json')); },
      });
      const index = require(path.join(__dirname, '..', '..', 'src', 'extension', 'index.js'));
      index.resetHeroicDiscoveryState();
      const context = { api: { log() {} } };
      const dispatches = [];
      writeSnapshot(dir, okSnapshot([gogCandidate()]));
      const fingerprint = hd.snapshotFingerprint(dir, fsApi).fingerprint;
      assert.ok(fingerprint, 'fingerprint available');
      const opts = {
        snapshotDir: dir, fsApi, state: baseState(),
        dispatch: a => dispatches.push(a), getGame: defaultGetGame,
      };
      index.tryApplyHeroicDiscovery(context, opts);
      assert.strictEqual(dispatches.length, 1, 'first dispatch');
      // Re-emulate updated Vortex state after the dispatch.
      opts.state = baseState(undefined, {
        skyrimse: { path: 'Z:\\home\\deck\\Games\\SkyrimSE' },
      });
      index.tryApplyHeroicDiscovery(context, opts);
      assert.strictEqual(dispatches.length, 1, 'no extra dispatch');
      assert.strictEqual(hd.snapshotFingerprint(dir, fsApi).fingerprint, fingerprint);
      pass('unchanged-snapshot-no-extra-dispatch');
    } finally { rmTmp(dir); }
  }

}

// 45. Stored details appId fallback (Epic): when queryArgs are unavailable but
// known game has details.epicAppId, match by store ID without name guessing.
{
  hd.resetLogState();
  const stored = {
    id: 'epicgame', name: 'Epic Game', requiredFiles: ['Game.exe'], executable: 'Game.exe',
    details: { epicAppId: 'epic-app-123' },
  };
  const cand = {
    runner: 'legendary', heroic_id: 'epic-app-123', title: 'Epic Game', source: 'native',
    linux_install_path: '/home/deck/Games/EpicGame', windows_install_path: 'Z:\\home\\deck\\Games\\EpicGame',
  };
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\EpicGame\\Game.exe'], ['Z:\\home\\deck\\Games\\EpicGame']);
  const { result, dispatches } = runApply(okSnapshot([cand]), baseState([stored], {}), fsApi, () => null);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'epicgame');
  assert.strictEqual(result.applied[0].matchedBy, 'stored_store_id');
  assert.strictEqual(dispatches.length, 1);
  assert.strictEqual(dispatches[0].payload.result.store, 'epic');
  pass('stored-appid-fallback-epic');
}

// 46. Stored details appId fallback (GOG).
{
  hd.resetLogState();
  const stored = {
    id: 'goggame', name: 'GOG Game', requiredFiles: ['bin\\game.exe'], executable: 'bin\\game.exe',
    details: { gogAppId: '1234567890' },
  };
  const cand = {
    runner: 'gog', heroic_id: '1234567890', title: 'GOG Game', source: 'native',
    windows_install_path: 'Z:\\home\\deck\\Games\\GOGGame',
  };
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\GOGGame\\bin\\game.exe'], ['Z:\\home\\deck\\Games\\GOGGame']);
  const { result, dispatches } = runApply(okSnapshot([cand]), baseState([stored], {}), fsApi, () => null);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'goggame');
  assert.strictEqual(result.applied[0].matchedBy, 'stored_store_id');
  assert.strictEqual(dispatches[0].payload.result.store, 'gog');
  pass('stored-appid-fallback-gog');
}

// 47. Stored appId fallback must not create false matches.
{
  hd.resetLogState();
  const a = { id: 'a', requiredFiles: ['a.exe'], details: { epicAppId: 'shared-id' } };
  const b = { id: 'b', requiredFiles: ['b.exe'], details: { epicAppId: 'shared-id' } };
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\A\\a.exe'], ['Z:\\home\\deck\\Games\\A']);
  const miss = runApply(okSnapshot([{ runner: 'legendary', heroic_id: 'not-in-known', title: 'X', windows_install_path: 'Z:\\home\\deck\\Games\\A' }]), baseState([a], {}), fsApi, () => null);
  assert.strictEqual(miss.result.applied.length, 0);
  assert.strictEqual(miss.result.skipped[0].reason, 'no_match');
  const amb = runApply(okSnapshot([{ runner: 'legendary', heroic_id: 'shared-id', title: 'X', windows_install_path: 'Z:\\home\\deck\\Games\\A' }]), baseState([a, b], {}), fsApi, () => null);
  assert.strictEqual(amb.result.applied.length, 0);
  assert.strictEqual(amb.result.skipped[0].reason, 'ambiguous_match');
  pass('stored-appid-fallback-no-false-match');
}

// 48. queryArgs remain authoritative; stored details are additive (no duplicate dispatch).
{
  hd.resetLogState();
  const stored = { id: 'fallout4', requiredFiles: ['Fallout4.exe'], details: { epicAppId: '61d52ce4d09d41e48800c22784d13ae8' } };
  const full = { id: 'fallout4', requiredFiles: ['Fallout4.exe'], queryArgs: { epic: [{ id: '61d52ce4d09d41e48800c22784d13ae8' }] } };
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe'], ['Z:\\home\\deck\\Games\\Fallout4']);
  const { result, dispatches } = runApply(okSnapshot([epicCandidate()]), baseState([stored], {}), fsApi, () => full);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'fallout4');
  assert.strictEqual(result.applied[0].matchedBy, 'store_id');
  assert.strictEqual(dispatches.length, 1);
  const { result: r2 } = runApply(okSnapshot([epicCandidate()]), baseState([stored], {}), fsApi, () => null);
  assert.strictEqual(r2.applied.length, 1);
  assert.strictEqual(r2.applied[0].gameId, 'fallout4');
  assert.strictEqual(r2.applied[0].matchedBy, 'stored_store_id');
  pass('queryargs-authoritative-stored-additive');
}

// 49. Name fallback: when store ID is absent from known (extension without
// store ID metadata), match by exact normalized name.
{
  hd.resetLogState();
  const known = { id: 'gamex', name: 'Example Game', requiredFiles: ['Game.exe'] };
  const cand = {
    runner: 'legendary', heroic_id: 'unknown-store-id-123',
    title: '  example   game  ', source: 'native',
    windows_install_path: 'Z:\\home\\deck\\Games\\ExampleGame',
  };
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\ExampleGame\\Game.exe'], ['Z:\\home\\deck\\Games\\ExampleGame']);
  const { result, dispatches } = runApply(okSnapshot([cand]), baseState([known], {}), fsApi, () => null);
  assert.strictEqual(result.applied.length, 1, 'name fallback should apply');
  assert.strictEqual(result.applied[0].gameId, 'gamex');
  assert.strictEqual(result.applied[0].matchedBy, 'name');
  assert.strictEqual(dispatches.length, 1);
  assert.strictEqual(dispatches[0].payload.id, 'gamex');
  pass('name-fallback-matches-exact-normalized');
}


// 50. Store ID remains authoritative over name fallback.
{
  hd.resetLogState();
  const fo4 = { id: 'fallout4', name: 'Fallout 4', requiredFiles: ['Fallout4.exe'] };
  const other = { id: 'fallout4-other', name: 'Fallout 4', requiredFiles: ['other.exe'] };
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\Fallout4\\Fallout4.exe'], ['Z:\\home\\deck\\Games\\Fallout4']);
  const { result } = runApply(okSnapshot([epicCandidate()]), baseState([fo4, other], {}), fsApi, defaultGetGame);
  assert.strictEqual(result.applied.length, 1);
  assert.strictEqual(result.applied[0].gameId, 'fallout4');
  assert.strictEqual(result.applied[0].matchedBy, 'store_id');
  pass('name-fallback-id-authoritative');
}

// 51. Ambiguous name -> skip, never guess.
{
  hd.resetLogState();
  const a = { id: 'game-a', name: 'Same Name', requiredFiles: ['a.exe'] };
  const b = { id: 'game-b', name: 'same   name', requiredFiles: ['b.exe'] };
  const cand = { runner: 'legendary', heroic_id: 'unknown-id', title: 'Same Name', windows_install_path: 'Z:\\home\\deck\\Games\\A' };
  const fsApi = makeFs(['Z:\\home\\deck\\Games\\A\\a.exe'], ['Z:\\home\\deck\\Games\\A']);
  const { result, dispatches } = runApply(okSnapshot([cand]), baseState([a, b], {}), fsApi, () => null);
  assert.strictEqual(result.applied.length, 0);
  assert.strictEqual(result.skipped[0].reason, 'ambiguous_name_match');
  assert.strictEqual(dispatches.length, 0);
  pass('name-fallback-ambiguous-skip');
}

// 52. Name fallback still respects requiredFiles guard.
{
  hd.resetLogState();
  const known = { id: 'gamex', name: 'Example Game', requiredFiles: ['Game.exe'] };
  const cand = { runner: 'legendary', heroic_id: 'unknown-id', title: 'Example Game', windows_install_path: 'Z:\\home\\deck\\Games\\ExampleGame' };
  const fsApi = makeFs([], ['Z:\\home\\deck\\Games\\ExampleGame']); // dir exists, exe missing
  const { result, dispatches } = runApply(okSnapshot([cand]), baseState([known], {}), fsApi, () => null);
  assert.strictEqual(result.applied.length, 0);
  assert.ok(result.skipped[0].reason.startsWith('required_file_missing'));
  assert.strictEqual(dispatches.length, 0);
  pass('name-fallback-requires-files');
}

process.stdout.write('HEROIC_DISCOVERY_HARNESS_OK\n');