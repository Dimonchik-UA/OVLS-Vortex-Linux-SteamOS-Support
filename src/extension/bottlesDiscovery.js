'use strict';

// Bottles discovery snapshot: reads bottles-discovery.json (written by OVLS
// outside Vortex) and adds matching games through Vortex's native
// ADD_DISCOVERED_GAME flow. Store games (GOG/Epic/Steam) match by store ID first
// (ids exposed by game extensions), then stored app ids, then exact
// normalized names. Sideload entries (service "none": classic bottle
// programs and UMU games without a store) match by exact normalized name
// only. Generic matching helpers are reused from heroicDiscovery.js; this
// module never touches Heroic or Lutris state.

const fs = require('fs');
const path = require('path');
const base = require('./heroicDiscovery');

const SNAPSHOT_FILE = 'bottles-discovery.json';
const SUPPORTED_SCHEMA = 1;
// Bottles UMU store service name -> Vortex store id.
const SUPPORTED_SERVICES = Object.assign(Object.create(null), { gog: 'gog', egs: 'epic', steam: 'steam' });
const ADD_DISCOVERED_GAME = 'ADD_DISCOVERED_GAME';

const MAX_SKIP_LOGS_PER_APPLY = 5;
const MAX_LOG_MSG_LEN = 160;
let loggedSkipKeys = new Set();
let lastSummaryKey = '';

function log(context, level, message) {
  const line = 'OVLS:BottlesDiscovery: ' + message;
  try {
    if (context && context.api && typeof context.api.log === 'function') {
      context.api.log(level, line);
      return;
    }
    console.log('OVLS:BottlesDiscovery [' + level + ']: ' + message);
  } catch (e) {
    try { console.log('OVLS:BottlesDiscovery [' + level + ']: ' + message); } catch (e2) {}
  }
}

function truncateLogMsg(msg) {
  if (typeof msg !== 'string') return '';
  return msg.length > MAX_LOG_MSG_LEN ? msg.slice(0, MAX_LOG_MSG_LEN) + '...' : msg;
}

function skipLogKey(s) {
  const reason = String(s && s.reason || 'unknown');
  const id = String(s && s.bottlesId || s && s.gameId || '');
  const service = String(s && s.service || '');
  return reason + '|' + service + '|' + id;
}

function resetLogState() {
  loggedSkipKeys = new Set();
  lastSummaryKey = '';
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
    const data = JSON.parse(f.readFileSync(file, 'utf8'));
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      return { snapshot: null, reason: 'invalid:not_object' };
    }
    if (data.schema_version !== SUPPORTED_SCHEMA) {
      return { snapshot: null, reason: 'unsupported_schema:' + data.schema_version };
    }
    if (!Array.isArray(data.games)) return { snapshot: null, reason: 'invalid:games' };
    return { snapshot: data, reason: null };
  } catch (e) {
    return { snapshot: null, reason: 'invalid:' + String(e && e.message ? e.message : e) };
  }
}

function resolveGameForMatch(game, getGame) {
  if (!game || typeof game !== 'object') return null;
  const gameId = base.normalizeId(safeGet(game, 'id'));
  if (!gameId) return null;
  let full = null;
  try { full = (typeof getGame === 'function' ? getGame(gameId) : null); } catch (e) { full = null; }
  const fullQa = safeGet(full, 'queryArgs');
  const gameQa = safeGet(game, 'queryArgs');
  const queryArgs = (fullQa && typeof fullQa === 'object') ? fullQa
    : (gameQa && typeof gameQa === 'object') ? gameQa : null;
  const gameRf = safeGet(game, 'requiredFiles');
  const fullRf = safeGet(full, 'requiredFiles');
  const requiredFiles = Array.isArray(gameRf) ? gameRf : (Array.isArray(fullRf) ? fullRf : gameRf);
  return { id: gameId, queryArgs, requiredFiles };
}

function safeGet(obj, prop) {
  try { return obj ? obj[prop] : undefined; } catch (e) { return undefined; }
}

function gameById(knownGames, getGame) {
  const map = {};
  for (const game of knownGames) {
    const resolved = resolveGameForMatch(game, getGame);
    if (resolved) map[resolved.id] = resolved;
  }
  return map;
}

// The shared heroicDiscovery indexes cover only GOG/Epic runners.
// Steam games inside bottles match by appid, so this module builds
// its own Steam indexes (queryArgs.steam, then details.steamAppId)
// and merges them into the shared ones; Heroic state is untouched.
function addToStoreIndex(index, store, id, gameId) {
  const key = store + '\u0000' + id;
  if (!index[key]) index[key] = [];
  if (index[key].indexOf(gameId) === -1) index[key].push(gameId);
}

function indexSteamByStoreId(knownGames, getGame) {
  const index = Object.create(null);
  for (const game of knownGames) {
    const resolved = resolveGameForMatch(game, getGame);
    if (!resolved || !resolved.queryArgs) continue;
    const entries = resolved.queryArgs.steam;
    if (!Array.isArray(entries)) continue;
    for (const entry of entries) {
      const id = base.normalizeId(entry && (entry.id !== undefined ? entry.id : entry.appId));
      if (!id) continue;
      addToStoreIndex(index, 'steam', id, resolved.id);
    }
  }
  return index;
}

function indexSteamByStoredAppId(knownGames) {
  const index = Object.create(null);
  for (const game of knownGames) {
    const gameId = base.normalizeId(safeGet(game, 'id'));
    if (!gameId) continue;
    const details = safeGet(game, 'details');
    if (!details || typeof details !== 'object') continue;
    const raw = safeGet(details, 'steamAppId');
    const ids = Array.isArray(raw) ? raw : [raw];
    for (const item of ids) {
      const id = base.normalizeId(item);
      if (!id) continue;
      addToStoreIndex(index, 'steam', id, gameId);
    }
  }
  return index;
}

function mergeStoreIndexes(target, source) {
  for (const key of Object.keys(source)) {
    if (!target[key]) target[key] = [];
    for (const gameId of source[key]) {
      if (target[key].indexOf(gameId) === -1) target[key].push(gameId);
    }
  }
  return target;
}

function normalizeWindowsPath(p) {
  if (typeof p !== 'string') return null;
  const trimmed = p.trim();
  if (!trimmed) return null;
  return trimmed.replace(/\//g, '\\');
}

function discoverCandidate(candidate, discovered, index, gameMap, fsApi, storedIndex, nameIndex) {
  const f = fsApi || fs;
  const service = candidate && candidate.service;
  const bottlesId = base.normalizeId(candidate && candidate.bottles_id);
  const title = candidate && candidate.title;
  const store = SUPPORTED_SERVICES[service] || null;
  if (service !== 'none' && !store) {
    return { status: 'skipped', reason: 'unsupported_service', bottlesId, service, title };
  }
  if (store && !bottlesId) {
    return { status: 'skipped', reason: 'invalid_bottles_id', bottlesId, service, title };
  }
  // Sideload entries (service "none") have no store id to match by; they go
  // straight to the exact-name fallback below.
  let matches = [];
  let matchedBy = 'name';
  if (store) {
    const key = store + '\u0000' + bottlesId;
    matches = index[key] || [];
    matchedBy = 'store_id';
    if (matches.length === 0 && storedIndex) {
      matches = storedIndex[key] || [];
      if (matches.length > 0) matchedBy = 'stored_store_id';
    }
  }
  if (matches.length === 0 && nameIndex) {
    const normalizedName = base.normalizeGameName(title);
    if (normalizedName) {
      matches = nameIndex[normalizedName] || [];
      if (matches.length > 0) matchedBy = 'name';
    }
  }
  if (matches.length === 0) {
    return { status: 'skipped', reason: 'no_match', bottlesId, service, title, store };
  }
  if (matches.length > 1) {
    const reason = matchedBy === 'name' ? 'ambiguous_name_match' : 'ambiguous_match';
    return { status: 'skipped', reason, bottlesId, service, title, store, matches };
  }
  const gameId = matches[0];
  const existing = discovered[gameId];
  if (existing && existing.pathSetManually) {
    return { status: 'skipped', reason: 'path_set_manually', bottlesId, service, title, gameId };
  }
  if (existing && typeof existing.path === 'string' && existing.path.trim()) {
    return { status: 'skipped', reason: 'already_discovered', bottlesId, service, title, gameId };
  }
  const windowsInstallPath = normalizeWindowsPath(candidate.windows_install_path);
  if (!windowsInstallPath) {
    return { status: 'skipped', reason: 'missing_windows_install_path', bottlesId, service, title, gameId };
  }
  try {
    if (!f.existsSync(windowsInstallPath)) {
      return { status: 'skipped', reason: 'install_path_missing', bottlesId, service, title, gameId };
    }
    if (!f.statSync(windowsInstallPath).isDirectory()) {
      return { status: 'skipped', reason: 'install_path_not_directory', bottlesId, service, title, gameId };
    }
  } catch (e) {
    return { status: 'skipped', reason: 'install_path_check_error', bottlesId, service, title, gameId };
  }
  const game = gameMap[gameId];
  if (!game) {
    return { status: 'skipped', reason: 'known_game_missing', bottlesId, service, title, gameId };
  }
  const rf = base.checkRequiredFiles(game, windowsInstallPath, f);
  if (!rf.ok) {
    return { status: 'skipped', reason: rf.reason, bottlesId, service, title, gameId };
  }
  return {
    status: 'candidate',
    gameId,
    bottlesId,
    service,
    title,
    store,
    path: windowsInstallPath,
    matchedBy,
  };
}

function listConflicts(snapshot) {
  const errors = snapshot && Array.isArray(snapshot.errors) ? snapshot.errors : [];
  const result = [];
  for (const e of errors) {
    if (e && e.reason === 'conflicting_install_path') {
      result.push({
        service: e.service || '-',
        bottlesId: e.bottles_id || '-',
        title: (typeof e.title === 'string' && e.title) ? e.title : (e.bottles_id || '-'),
      });
    }
  }
  return result;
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
  const knownGames = base.knownGamesList(state);
  // Work on a local copy; Redux state changes only through dispatch below.
  const discovered = Object.assign({}, base.discoveredMap(state));
  const getGame = base.makeGetGame(context, opts);
  const index = base.indexKnownByStoreId(knownGames, getGame);
  const storedIndex = base.indexKnownByStoredAppId(knownGames);
  mergeStoreIndexes(index, indexSteamByStoreId(knownGames, getGame));
  mergeStoreIndexes(storedIndex, indexSteamByStoredAppId(knownGames));
  const nameIndex = base.indexKnownByName(knownGames, getGame);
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

  const supportedCandidates = read.snapshot.games.filter(c => c && (SUPPORTED_SERVICES[c.service] || c.service === 'none'));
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
      const result = discoverCandidate(candidate, discovered, index, gameMap, fsApi, storedIndex, nameIndex);
      if (result.status !== 'candidate') {
        skipped.push(result);
        continue;
      }
      const discovery = { path: result.path, pathSetManually: false };
      if (result.store) discovery.store = result.store;
      dispatch({ type: ADD_DISCOVERED_GAME, payload: { id: result.gameId, result: discovery } });
      // Avoid a duplicate dispatch in the same run; Redux updates via dispatch.
      discovered[result.gameId] = Object.assign({}, discovered[result.gameId] || {}, discovery);
      applied.push(result);
    } catch (e) {
      skipped.push({
        status: 'skipped',
        reason: 'candidate_error:' + String(e && e.message ? e.message : e),
        bottlesId: base.normalizeId(candidate && candidate.bottles_id),
        service: candidate && candidate.service,
      });
    }
  }

  let detailLogged = 0;
  let newlySuppressed = 0;
  for (const s of skipped) {
    const key = skipLogKey(s);
    if (loggedSkipKeys.has(key)) continue;
    loggedSkipKeys.add(key);
    if (detailLogged < MAX_SKIP_LOGS_PER_APPLY) {
      detailLogged++;
      const reason = String(s && s.reason || 'unknown');
      const id = String(s && s.bottlesId || s && s.gameId || '-');
      const service = String(s && s.service || '-');
      log(context, 'info', truncateLogMsg('skip: ' + reason + ' service=' + service + ' id=' + id));
    } else {
      newlySuppressed++;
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
  return {
    applied,
    skipped,
    reason: null,
    knownGameCount: knownGames.length,
    conflicts: listConflicts(read.snapshot),
  };
}

module.exports = {
  ADD_DISCOVERED_GAME,
  SUPPORTED_SCHEMA,
  SUPPORTED_SERVICES,
  SNAPSHOT_FILE,
  snapshotPath,
  snapshotFingerprint,
  readSnapshot,
  discoverCandidate,
  indexSteamByStoreId,
  indexSteamByStoredAppId,
  applySnapshot,
  listConflicts,
  resetLogState,
};
