'use strict';

const fs = require('fs');
const path = require('path');

const SNAPSHOT_FILE = 'heroic-discovery.json';
const SUPPORTED_SCHEMA = 1;
const SUPPORTED_RUNNERS = { gog: 'gog', legendary: 'epic' };
const ADD_DISCOVERED_GAME = 'ADD_DISCOVERED_GAME';

const MAX_SKIP_LOGS_PER_APPLY = 5;
const MAX_LOG_MSG_LEN = 160;
let loggedSkipKeys = new Set();
let lastSummaryKey = '';

function skipLogKey(s) {
  const reason = String(s && s.reason || 'unknown');
  const id = String(s && s.heroicId || s && s.gameId || '');
  const runner = String(s && s.runner || '');
  return reason + '|' + runner + '|' + id;
}

function truncateLogMsg(msg) {
  if (typeof msg !== 'string') return '';
  return msg.length > MAX_LOG_MSG_LEN ? msg.slice(0, MAX_LOG_MSG_LEN) + '...' : msg;
}

function resetLogState() {
  loggedSkipKeys = new Set();
  lastSummaryKey = '';
}

function log(context, level, message) {
  const line = 'OVLS:HeroicDiscovery: ' + message;
  try {
    if (context && context.api && typeof context.api.log === 'function') {
      context.api.log(level, line);
      return;
    }
    console.log('OVLS:HeroicDiscovery [' + level + ']: ' + message);
  } catch (e) {
    try { console.log('OVLS:HeroicDiscovery [' + level + ']: ' + message); } catch (e2) {}
  }
}

function snapshotPath(dir) {
  return path.join(dir || __dirname, SNAPSHOT_FILE);
}

function snapshotFingerprint(dir, fsApi) {
  const f = fsApi || fs;
  const file = snapshotPath(dir);
  try {
    if (!f.existsSync(file)) return { exists: false, fingerprint: null, reason: 'missing' };
    const stat = f.lstatSync(file);
    if (stat.isSymbolicLink() || !stat.isFile()) {
      return { exists: true, fingerprint: null, reason: 'invalid_type' };
    }
    // mtimeMs+size is sufficient for change detection; content is still
    // semantically validated by readSnapshot/applySnapshot.
    return {
      exists: true,
      fingerprint: String(stat.mtimeMs) + ':' + String(stat.size),
      reason: null,
    };
  } catch (e) {
    return { exists: false, fingerprint: null, reason: 'stat_error' };
  }
}

function readSnapshot(dir, fsApi) {
  const f = fsApi || fs;
  const file = snapshotPath(dir);
  try {
    if (!f.existsSync(file)) return { snapshot: null, reason: 'missing' };
    const stat = f.lstatSync(file);
    if (stat.isSymbolicLink() || !stat.isFile()) return { snapshot: null, reason: 'invalid_type' };
    const raw = f.readFileSync(file, 'utf8');
    const data = JSON.parse(raw);
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      return { snapshot: null, reason: 'invalid:not_object' };
    }
    if (data.schema_version !== SUPPORTED_SCHEMA) {
      return { snapshot: null, reason: 'unsupported_schema:' + data.schema_version };
    }
    if (!Array.isArray(data.games)) {
      return { snapshot: null, reason: 'invalid:games' };
    }
    return { snapshot: data, reason: null };
  } catch (e) {
    return { snapshot: null, reason: 'invalid:' + String(e && e.message ? e.message : e) };
  }
}

function normalizeId(value) {
  if (value === null || value === undefined) return null;
  const s = String(value).trim();
  return s ? s : null;
}

function knownGamesList(state) {
  const known = state && state.session && state.session.gameMode && state.session.gameMode.known;
  if (Array.isArray(known)) return known;
  if (known && typeof known === 'object') return Object.values(known);
  return [];
}

function discoveredMap(state) {
  const discovered = state && state.settings && state.settings.gameMode && state.settings.gameMode.discovered;
  return discovered && typeof discovered === 'object' ? discovered : {};
}

function tryGetVortexGame(gameId) {
  try {
    // eslint-disable-next-line global-require
    const api = require('vortex-api');
    if (api && api.util && typeof api.util.getGame === 'function') {
      return api.util.getGame(gameId);
    }
  } catch (e) {
    // Not running inside Vortex or vortex-api unavailable.
  }
  return null;
}

function safeGet(obj, prop) {
  try { return obj ? obj[prop] : undefined; } catch (e) { return undefined; }
}

// Vortex 2.11.0: session.gameMode.known (IGameStored) does NOT contain
// queryArgs. Store IDs live on the live IGame object, reachable only through
// api.util.getGame(gameId) (renderer-only util/getGame.ts).
// Resolution order: explicit test hook -> context.api.util.getGame ->
// require('vortex-api').util.getGame -> null.
function makeGetGame(context, opts) {
  if (opts && typeof opts.getGame === 'function') return opts.getGame;
  const api = context && context.api;
  if (api && api.util && typeof api.util.getGame === 'function') {
    return function (gameId) {
      try { return api.util.getGame(gameId); } catch (e) { return null; }
    };
  }
  return tryGetVortexGame;
}

function resolveGameForMatch(game, getGame) {
  if (!game || typeof game !== 'object') return null;
  const gameId = normalizeId(safeGet(game, 'id'));
  if (!gameId) return null;
  let full = null;
  try { full = (typeof getGame === 'function' ? getGame(gameId) : null); } catch (e) { full = null; }
  const queryArgs = (full && safeGet(full, 'queryArgs') && typeof safeGet(full, 'queryArgs') === 'object') ? full.queryArgs
    : (safeGet(game, 'queryArgs') && typeof safeGet(game, 'queryArgs') === 'object') ? game.queryArgs : null;
  const gameRf = safeGet(game, 'requiredFiles');
  const fullRf = safeGet(full, 'requiredFiles');
  const requiredFiles = Array.isArray(gameRf) ? gameRf : (Array.isArray(fullRf) ? fullRf : gameRf);
  return { id: gameId, queryArgs, requiredFiles };
}

function indexKnownByStoreId(knownGames, getGame) {
  const index = Object.create(null);
  for (const game of knownGames) {
    const resolved = resolveGameForMatch(game, getGame);
    if (!resolved || !resolved.queryArgs) continue;
    const gameId = resolved.id;
    const queryArgs = resolved.queryArgs;
    for (const store of Object.keys(SUPPORTED_RUNNERS).map(r => SUPPORTED_RUNNERS[r])) {
      const entries = queryArgs[store];
      if (!Array.isArray(entries)) continue;
      for (const entry of entries) {
        const id = normalizeId(entry && (entry.id !== undefined ? entry.id : entry.appId));
        if (!id) continue;
        const key = store + '\u0000' + id;
        if (!index[key]) index[key] = [];
        if (index[key].indexOf(gameId) === -1) index[key].push(gameId);
      }
    }
  }
  return index;
}

// Fallback for game extensions whose live IGame has no queryArgs but the
// stored known-game entry carries details.epicAppId / details.gogAppId.
const STORED_APPID_FIELDS = { gog: 'gogAppId', epic: 'epicAppId' };

function indexKnownByStoredAppId(knownGames) {
  const index = Object.create(null);
  for (const game of knownGames) {
    const gameId = normalizeId(safeGet(game, 'id'));
    if (!gameId) continue;
    const details = safeGet(game, 'details');
    if (!details || typeof details !== 'object') continue;
    for (const store of Object.keys(STORED_APPID_FIELDS)) {
      const raw = safeGet(details, STORED_APPID_FIELDS[store]);
      const ids = Array.isArray(raw) ? raw : [raw];
      for (const item of ids) {
        const id = normalizeId(item);
        if (!id) continue;
        const key = store + '\u0000' + id;
        if (!index[key]) index[key] = [];
        if (index[key].indexOf(gameId) === -1) index[key].push(gameId);
      }
    }
  }
  return index;
}

function normalizeGameName(name) {
  if (typeof name !== 'string') return null;
  const normalized = name.trim().toLowerCase().replace(/\s+/g, ' ');
  return normalized || null;
}

function knownGameName(game, getGame) {
  if (!game || typeof game !== 'object') return null;
  const direct = normalizeGameName(safeGet(game, 'name'));
  if (direct) return direct;
  const gameId = normalizeId(safeGet(game, 'id'));
  if (!gameId || typeof getGame !== 'function') return null;
  try {
    const full = getGame(gameId);
    return normalizeGameName(safeGet(full, 'name'));
  } catch (e) {
    return null;
  }
}

// Last-resort fallback: some community extensions do not declare
// details.epicAppId/gogAppId or queryArgs, but do register a stable game name.
// Match only on exact normalized name with a single known candidate.
function indexKnownByName(knownGames, getGame) {
  const index = Object.create(null);
  for (const game of knownGames) {
    const gameId = normalizeId(safeGet(game, 'id'));
    if (!gameId) continue;
    const name = knownGameName(game, getGame);
    if (!name) continue;
    if (!index[name]) index[name] = [];
    if (index[name].indexOf(gameId) === -1) index[name].push(gameId);
  }
  return index;
}

function gameById(knownGames, getGame) {
  const map = {};
  for (const game of knownGames) {
    const resolved = resolveGameForMatch(game, getGame);
    if (resolved) map[resolved.id] = resolved;
  }
  return map;
}

function normalizeWindowsPath(p) {
  if (typeof p !== 'string') return null;
  const trimmed = p.trim();
  if (!trimmed) return null;
  return trimmed.replace(/\//g, '\\');
}

function isSafeRelativeRequiredFile(file) {
  if (typeof file !== 'string' || !file.trim()) return false;
  const normalized = file.trim().replace(/\//g, '\\');
  if (path.win32.isAbsolute(normalized)) return false;
  if (/^[a-zA-Z]:/.test(normalized)) return false;
  if (normalized.split(/[\\\/]+/).includes('..')) return false;
  return true;
}

function checkRequiredFiles(game, windowsInstallPath, fsApi) {
  const f = fsApi || fs;
  const requiredFiles = game && game.requiredFiles;
  if (!Array.isArray(requiredFiles)) {
    return { ok: false, reason: 'required_files_unavailable' };
  }
  if (requiredFiles.length === 0) {
    // No required files declared - strict skip, cannot verify reliably.
    return { ok: false, reason: 'required_files_empty' };
  }
  for (const file of requiredFiles) {
    if (!isSafeRelativeRequiredFile(file)) {
      return { ok: false, reason: 'required_file_unsafe' };
    }
    const full = path.win32.join(windowsInstallPath, file);
    try {
      if (!f.existsSync(full)) return { ok: false, reason: 'required_file_missing:' + file };
      const st = f.statSync(full);
      if (!st.isFile()) return { ok: false, reason: 'required_file_not_file:' + file };
    } catch (e) {
      return { ok: false, reason: 'required_file_check_error:' + file };
    }
  }
  return { ok: true, reason: null };
}

function discoverCandidate(candidate, knownGames, discovered, index, gameMap, fsApi, storedIndex, nameIndex) {
  const f = fsApi || fs;
  const runner = candidate && candidate.runner;
  const heroicId = normalizeId(candidate && candidate.heroic_id);
  const title = candidate && candidate.title;
  if (!SUPPORTED_RUNNERS[runner]) {
    return { status: 'skipped', reason: 'unsupported_runner', heroicId, runner, title };
  }
  if (!heroicId) {
    return { status: 'skipped', reason: 'invalid_heroic_id', heroicId, runner, title };
  }
  const store = SUPPORTED_RUNNERS[runner];
  const key = store + '\u0000' + heroicId;
  let matches = index[key] || [];
  let matchedBy = 'store_id';
  if (matches.length === 0 && storedIndex) {
    matches = storedIndex[key] || [];
    if (matches.length > 0) matchedBy = 'stored_store_id';
  }
  if (matches.length === 0 && nameIndex) {
    const normalizedName = normalizeGameName(title);
    if (normalizedName) {
      matches = nameIndex[normalizedName] || [];
      if (matches.length > 0) matchedBy = 'name';
    }
  }
  if (matches.length === 0) {
    return { status: 'skipped', reason: 'no_match', heroicId, runner, title, store };
  }
  if (matches.length > 1) {
    const reason = matchedBy === 'name' ? 'ambiguous_name_match' : 'ambiguous_match';
    return { status: 'skipped', reason, heroicId, runner, title, store, matches };
  }
  const gameId = matches[0];
  const existing = discovered[gameId];
  if (existing && existing.pathSetManually) {
    return { status: 'skipped', reason: 'path_set_manually', heroicId, runner, title, gameId };
  }
  if (existing && typeof existing.path === 'string' && existing.path.trim()) {
    return { status: 'skipped', reason: 'already_discovered', heroicId, runner, title, gameId };
  }
  const windowsInstallPath = normalizeWindowsPath(candidate.windows_install_path);
  if (!windowsInstallPath) {
    return { status: 'skipped', reason: 'missing_windows_install_path', heroicId, runner, title, gameId };
  }
  try {
    if (!f.existsSync(windowsInstallPath)) {
      return { status: 'skipped', reason: 'install_path_missing', heroicId, runner, title, gameId };
    }
    const st = f.statSync(windowsInstallPath);
    if (!st.isDirectory()) {
      return { status: 'skipped', reason: 'install_path_not_directory', heroicId, runner, title, gameId };
    }
  } catch (e) {
    return { status: 'skipped', reason: 'install_path_check_error', heroicId, runner, title, gameId };
  }
  const game = gameMap[gameId];
  if (!game) {
    return { status: 'skipped', reason: 'known_game_missing', heroicId, runner, title, gameId };
  }
  const rf = checkRequiredFiles(game, windowsInstallPath, f);
  if (!rf.ok) {
    return { status: 'skipped', reason: rf.reason, heroicId, runner, title, gameId };
  }
  return {
    status: 'candidate',
    gameId,
    heroicId,
    runner,
    title,
    store,
    path: windowsInstallPath,
    matchedBy,
  };
}

function applySnapshot(context, options) {
  const opts = options || {};
  const dir = opts.snapshotDir || __dirname;
  const fsApi = opts.fsApi || fs;
  const state = (opts.state !== undefined) ? opts.state : (context.api && context.api.getState ? context.api.getState() : null);
  const read = readSnapshot(dir, fsApi);
  if (!read.snapshot) {
    log(context, 'info', 'snapshot not applied: ' + read.reason);
    return { applied: [], skipped: [], reason: read.reason };
  }
  const knownGames = knownGamesList(state);
  // Work on a local copy so Redux state is never mutated directly; state
  // updates happen only through the ADD_DISCOVERED_GAME dispatch below.
  const discovered = Object.assign({}, discoveredMap(state));
  const getGame = makeGetGame(context, opts);
  const index = indexKnownByStoreId(knownGames, getGame);
  const storedIndex = indexKnownByStoredAppId(knownGames);
  const nameIndex = indexKnownByName(knownGames, getGame);
  const gameMap = gameById(knownGames, getGame);
  const applied = [];
  const skipped = [];
  const dispatch = (opts.dispatch !== undefined)
    ? opts.dispatch
    : (context.api && context.api.store && typeof context.api.store.dispatch === 'function'
        ? context.api.store.dispatch.bind(context.api.store)
        : null);
  if (!dispatch) {
    log(context, 'warn', 'snapshot not applied: no dispatch');
    return { applied: [], skipped: [], reason: 'no_dispatch', knownGameCount: knownGames.length };
  }

  // If session.gameMode.known is not populated yet, defer - applying now would
  // produce false no_match for all candidates.
  const supportedCandidates = read.snapshot.games.filter(c => c && SUPPORTED_RUNNERS[c.runner]);
  if (knownGames.length === 0 && supportedCandidates.length > 0) {
    if (lastSummaryKey !== 'deferred:no_known_games') {
      lastSummaryKey = 'deferred:no_known_games';
      log(context, 'info', 'snapshot deferred: no known games yet');
    }
    return {
      applied: [],
      skipped: [],
      conflicts: listConflicts(read.snapshot),
      reason: 'no_known_games',
      knownGameCount: 0,
    };
  }

  for (const candidate of read.snapshot.games) {
    try {
      if (!candidate || typeof candidate !== 'object' || Array.isArray(candidate)) {
        skipped.push({ status: 'skipped', reason: 'invalid_candidate' });
        continue;
      }
      const result = discoverCandidate(candidate, knownGames, discovered, index, gameMap, fsApi, storedIndex, nameIndex);
      if (result.status !== 'candidate') {
        skipped.push(result);
        continue;
      }
      const discovery = { path: result.path, pathSetManually: false };
      if (result.store) discovery.store = result.store;
      dispatch({ type: ADD_DISCOVERED_GAME, payload: { id: result.gameId, result: discovery } });
      // Mark as discovered in the local (non-state) map to avoid duplicate
      // dispatch in the same run. Redux state is updated only via dispatch.
      discovered[result.gameId] = Object.assign({}, discovered[result.gameId] || {}, discovery);
      applied.push(result);
    } catch (e) {
      skipped.push({
        status: 'skipped',
        reason: 'candidate_error:' + String(e && e.message ? e.message : e),
        heroicId: normalizeId(candidate && candidate.heroic_id),
        runner: candidate && candidate.runner,
      });
    }
  }

  // Bounded skip logging: max 5 detailed per apply, no duplicates across retries
  let detailLogged = 0;
  let newlySuppressed = 0;
  for (const s of skipped) {
    const key = skipLogKey(s);
    if (loggedSkipKeys.has(key)) continue;
    if (detailLogged < MAX_SKIP_LOGS_PER_APPLY) {
      loggedSkipKeys.add(key);
      detailLogged++;
      const reason = String(s && s.reason || 'unknown');
      const id = s && s.heroicId ? String(s.heroicId) : (s && s.gameId ? String(s.gameId) : '-');
      const runner = s && s.runner ? String(s.runner) : '-';
      log(context, 'info', truncateLogMsg('skip: ' + reason + ' runner=' + runner + ' id=' + id));
    } else {
      newlySuppressed++;
      loggedSkipKeys.add(key);
    }
  }
  if (newlySuppressed > 0) {
    log(context, 'info', 'skip: +' + newlySuppressed + ' more suppressed this apply');
  }
  const summaryKey = 'applied=' + applied.length + ' skipped=' + skipped.length;
  if (summaryKey !== lastSummaryKey) {
    lastSummaryKey = summaryKey;
    log(context, 'info', 'snapshot apply: ' + summaryKey);
  }
  const conflicts = listConflicts(read.snapshot);
  return { applied, skipped, reason: null, knownGameCount: knownGames.length, conflicts };
}

// Conflicts are written by Stage 1 into snapshot.errors with the reason
// "conflicting_install_path" (see heroic_discovery.build_snapshot). Stage 2
// does not act on them - it only surfaces them so the caller can notify.
function listConflicts(snapshot) {
  const errors = snapshot && Array.isArray(snapshot.errors) ? snapshot.errors : [];
  const result = [];
  for (const e of errors) {
    if (e && e.reason === 'conflicting_install_path') {
      result.push({
        runner: e.runner || '-',
        heroicId: e.heroic_id || '-',
        title: (typeof e.title === 'string' && e.title) ? e.title : (e.heroic_id || '-'),
      });
    }
  }
  return result;
}

module.exports = {
  ADD_DISCOVERED_GAME,
  SUPPORTED_SCHEMA,
  SUPPORTED_RUNNERS,
  SNAPSHOT_FILE,
  snapshotPath,
  snapshotFingerprint,
  readSnapshot,
  normalizeId,
  normalizeGameName,
  knownGamesList,
  discoveredMap,
  indexKnownByStoreId,
  indexKnownByStoredAppId,
  indexKnownByName,
  discoverCandidate,
  checkRequiredFiles,
  applySnapshot,
  makeGetGame,
  listConflicts,
  resetLogState,
};
