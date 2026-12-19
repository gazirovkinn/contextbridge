/**
 * Normative API client for ContextBridge web demo (DESIGN.md section 10).
 * Supports live local API mode, static JSON snapshot mode (?static=1),
 * automatic fallback to static mode when the API is unreachable,
 * and in-browser simulation of POST actions in static mode.
 *
 * Pure ES module with injectable fetch; no DOM or window access at top level.
 */

import {
  applyDisclosureDecision,
  applyPartyConsent,
  buildSimulatedReveal,
  canReveal,
  normalizeConsent,
  normalizeDisclosureRequests,
} from './consent.js';

/**
 * Check a query string (e.g. "?static=1") for explicit static mode.
 * @param {string} [search]
 * @returns {boolean}
 */
export function isStaticQuery(search = '') {
  if (typeof search !== 'string' || !search) {
    return false;
  }
  const params = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search);
  const val = params.get('static');
  return val === '1' || val === 'true';
}

/**
 * Read the launch token the local server injects into index.html (DESIGN 18.2).
 * Static mode: the meta tag is absent and this returns null.
 * The token is kept in memory only: never in a URL, storage, or rendered HTML.
 *
 * @param {{ querySelector?: Function }|null|undefined} doc
 * @returns {string|null}
 */
export function readLaunchToken(doc) {
  try {
    const el = doc && typeof doc.querySelector === 'function'
      ? doc.querySelector('meta[name="cb-launch-token"]')
      : null;
    const raw = el && typeof el.getAttribute === 'function' ? el.getAttribute('content') : null;
    const token = typeof raw === 'string' ? raw.trim() : '';
    return token ? token : null;
  } catch {
    return null;
  }
}

/**
 * The address without the `t` launch-token parameter (GAPS row 23), or null when there is none.
 * Safe because the page never reads `?t=`: `cb web` injects the token into every served index.html as a meta tag,
 * so a reload of the cleaned address still carries it. Other parameters (`static=1`) and the hash stay.
 * @param {string} href
 * @returns {string|null}
 */
export function stripLaunchTokenParam(href) {
  let u;
  try {
    u = new URL(href);
  } catch {
    return null;
  }
  if (!u.searchParams.has('t')) return null;
  u.searchParams.delete('t');
  const q = u.searchParams.toString();
  return `${u.pathname}${q ? `?${q}` : ''}${u.hash}`;
}

/** Error text the server returns with 403 when X-CB-Token is missing or wrong (DESIGN 18.2). */
export const LAUNCH_TOKEN_ERROR = 'launch token required';

/** Plain-words message the page shows on a launch-token 403. */
export const LAUNCH_TOKEN_MESSAGE =
  'This page must be opened from the exact address that `cb web` printed in the terminal ' +
  '(it carries a one-time launch token). Open that address again; actions and owner views are blocked until then.';

/**
 * Which requests carry X-CB-Token (DESIGN 18.2): every POST, the owner view of a card,
 * and the owner's consent queue.
 * @param {string} route
 * @param {object} [params]
 * @param {string} [method]
 * @returns {boolean}
 */
export function routeNeedsToken(route, params = {}, method = 'GET') {
  if (String(method).toUpperCase() === 'POST') return true;
  if (route === 'card') return (params?.view || 'owner') === 'owner';
  if (route === 'consentList') return true;
  if (route === 'brainStatus') return true;
  return false;
}

function enc(segment) {
  return encodeURIComponent(String(segment));
}

function joinBase(basePath, path) {
  if (!basePath) return path;
  const trimmedBase = basePath.replace(/\/+$/, '');
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  return `${trimmedBase}${normalizedPath}`;
}

/**
 * Resolve an API route to its live URL or normative static JSON path.
 *
 * Normative static mapping (DESIGN.md sections 10 & 16.5):
 *   /api/personas                 -> sample/api/personas.json
 *   /api/cards/{id}?view=owner    -> sample/api/cards/{id}.owner.json
 *   /api/cards/{id}?view=public   -> sample/api/cards/{id}.public.json
 *   /api/runs                     -> sample/api/runs.json
 *   /api/runs/{run_id}            -> sample/api/runs/{run_id}.json
 *   /api/consent/{owner_id}       -> sample/api/consent/{owner_id}.json
 *   /api/settings                 -> sample/api/settings.json
 *   /api/room/{id}?top=3          -> sample/api/room/{id}.json
 *
 * @param {string} route
 * @param {object} [params]
 * @param {{ staticMode?: boolean, basePath?: string }} [options]
 * @returns {string}
 */
export function resolveApiPath(route, params = {}, options = {}) {
  const { staticMode = false, basePath = '' } = options;

  if (!staticMode) {
    switch (route) {
      case 'personas':
        return joinBase(basePath, '/api/personas');
      case 'card': {
        const view = params.view || 'owner';
        return joinBase(basePath, `/api/cards/${enc(params.id)}?view=${encodeURIComponent(view)}`);
      }
      case 'runs':
        return joinBase(basePath, '/api/runs');
      case 'run':
        return joinBase(basePath, `/api/runs/${enc(params.runId)}`);
      case 'negotiate':
        return joinBase(basePath, '/api/negotiate');
      case 'events': {
        const after = params.after === undefined || params.after === null ? -1 : params.after;
        return joinBase(basePath, `/api/runs/${enc(params.runId)}/events?after=${encodeURIComponent(after)}`);
      }
      case 'consentList':
        return joinBase(basePath, `/api/consent/${enc(params.ownerId)}`);
      case 'consentDecide':
        return joinBase(basePath, `/api/consent/${enc(params.ownerId)}/${enc(params.requestId)}`);
      case 'runConsent':
        return joinBase(basePath, `/api/runs/${enc(params.runId)}/consent`);
      case 'settings':
        return joinBase(basePath, '/api/settings');
      case 'room': {
        const top = params.top === undefined || params.top === null ? 3 : params.top;
        return joinBase(basePath, `/api/room/${enc(params.id)}?top=${encodeURIComponent(top)}`);
      }
      case 'attack':
        return joinBase(basePath, '/api/attack');
      case 'attackExamples':
        return `${basePath ? `${basePath.replace(/\/+$/, '')}/` : ''}sample/api/attack/${enc(params.victim)}.json`;
      default:
        throw new Error(`Unknown API route: ${String(route)}`);
    }
  }

  // Static mode paths (relative to web/index.html unless basePath is provided)
  const prefix = basePath ? `${basePath.replace(/\/+$/, '')}/` : '';
  switch (route) {
    case 'personas':
      return `${prefix}sample/api/personas.json`;
    case 'card': {
      const suffix = params.view === 'owner' ? 'owner' : 'public';
      return `${prefix}sample/api/cards/${enc(params.id)}.${suffix}.json`;
    }
    case 'runs':
      return `${prefix}sample/api/runs.json`;
    case 'run':
      return `${prefix}sample/api/runs/${enc(params.runId)}.json`;
    case 'consentList':
      return `${prefix}sample/api/consent/${enc(params.ownerId)}.json`;
    case 'settings':
      return `${prefix}sample/api/settings.json`;
    case 'room':
      return `${prefix}sample/api/room/${enc(params.id)}.json`;
    case 'attack':
    case 'attackExamples':
      return `${prefix}sample/api/attack/${enc(params.victim)}.json`;
    case 'events':
      return `${prefix}sample/api/runs/${enc(params.runId)}.json`;
    case 'negotiate':
    case 'consentDecide':
    case 'runConsent':
      return `${prefix}sample/api/runs.json`;
    default:
      throw new Error(`Unknown API route: ${String(route)}`);
  }
}

/**
 * Create an API client instance for live or static mode.
 *
 * @param {{
 *   staticMode?: boolean,
 *   basePath?: string,
 *   fetchImpl?: typeof fetch,
 *   onModeChange?: (info: { staticMode: boolean, reason: string|null }) => void
 * }} [config]
 */
export function createApiClient(config = {}) {
  let staticMode = Boolean(config.staticMode);
  let fallbackReason = staticMode ? 'Static mode requested via URL (?static=1).' : null;
  const basePath = config.basePath || '';
  const fetchImpl = config.fetchImpl || globalThis.fetch;
  const onModeChange = typeof config.onModeChange === 'function' ? config.onModeChange : null;
  const onTokenError = typeof config.onTokenError === 'function' ? config.onTokenError : null;
  // Launch token (DESIGN 18.2): memory only, header only.
  const launchToken = typeof config.token === 'string' && config.token.trim() ? config.token.trim() : null;
  let tokenRejected = false;

  /**
   * Build request init with the right headers for this route.
   * The token goes only into the X-CB-Token header, never into the URL.
   */
  function buildInit(route, params = {}, method = 'GET', body = undefined) {
    const headers = {};
    if (method === 'POST') headers['Content-Type'] = 'application/json';
    // Also in static mode: under `cb web` the same owner data in sample/api is gated by the token.
    // A plain static server injects no meta, so no token exists and nothing is sent.
    if (launchToken && routeNeedsToken(route, params, method)) {
      headers['X-CB-Token'] = launchToken;
    }
    const init = { method, headers };
    if (body !== undefined) init.body = JSON.stringify(body);
    return init;
  }

  // In-memory state for static-mode simulated POST operations
  const staticConsentByRun = new Map();
  const staticDisclosuresByOwner = new Map();
  const staticCardsByKey = new Map();
  const staticRunsCache = new Map();
  let cachedRunsList = null;

  function switchToStatic(reason) {
    if (!staticMode) {
      staticMode = true;
      fallbackReason = reason || 'Local API unreachable; switched to static mode.';
      if (onModeChange) {
        onModeChange({ staticMode: true, reason: fallbackReason });
      }
    }
  }

  async function fetchJson(url, init = undefined) {
    if (typeof fetchImpl !== 'function') {
      throw new Error('No fetch implementation available.');
    }
    const response = await fetchImpl(url, init);
    if (!response || !response.ok) {
      const status = response ? response.status : 0;
      if (status === 403) {
        let body = null;
        try {
          body = typeof response.json === 'function' ? await response.json() : null;
        } catch {
          body = null;
        }
        const errText = body && typeof body.error === 'string' ? body.error : '';
        if (errText.toLowerCase().includes(LAUNCH_TOKEN_ERROR)) {
          tokenRejected = true;
          const tokenErr = new Error(LAUNCH_TOKEN_MESSAGE);
          tokenErr.status = 403;
          tokenErr.code = 'launch_token_required';
          if (onTokenError) onTokenError({ message: LAUNCH_TOKEN_MESSAGE, hadToken: Boolean(launchToken) });
          throw tokenErr;
        }
      }
      const err = new Error(`Request failed (${status}) for ${url}`);
      err.status = status;
      throw err;
    }
    return response.json();
  }

  function isTokenError(err) {
    return Boolean(err && err.code === 'launch_token_required');
  }

  async function getWithFallback(route, params = {}) {
    if (!staticMode) {
      const liveUrl = resolveApiPath(route, params, { staticMode: false, basePath });
      let lastLiveErr = null;
      for (let attempt = 0; attempt < 2; attempt += 1) {
        try {
          return await fetchJson(liveUrl, buildInit(route, params, 'GET'));
        } catch (err) {
          // A launch-token 403 is never retried and never falls back to static mode.
          if (isTokenError(err)) throw err;
          lastLiveErr = err;
        }
      }
      const staticUrl = resolveApiPath(route, params, { staticMode: true, basePath });
      try {
        const data = await fetchJson(staticUrl);
        switchToStatic(
          `Live API request failed twice (${liveUrl}) — switched to static mode (simulated actions).`,
        );
        return data;
      } catch {
        throw lastLiveErr;
      }
    }
    const staticUrl = resolveApiPath(route, params, { staticMode: true, basePath });
    return fetchJson(staticUrl, buildInit(route, params, 'GET'));
  }

  /**
   * Fetch an optional resource (settings, room shortlist).
   * A 404 or missing file NEVER switches the session to static mode and returns null cleanly.
   */
  async function getOptional(route, params = {}) {
    const url = resolveApiPath(route, params, { staticMode, basePath });
    try {
      return await fetchJson(url);
    } catch {
      return null;
    }
  }

  async function getSettings() {
    return getOptional('settings');
  }

  async function getRoom(id, top = 3) {
    if (!id) return null;
    return getOptional('room', { id, top });
  }

  async function getPersonas() {
    return getWithFallback('personas');
  }

  async function getCard(id, view = 'owner') {
    const data = await getWithFallback('card', { id, view });
    if (data && typeof data === 'object') {
      staticCardsByKey.set(`${id}:${view}`, data);
    }
    return data;
  }

  async function getRuns() {
    const runs = await getWithFallback('runs');
    if (Array.isArray(runs)) {
      cachedRunsList = runs;
    }
    return Array.isArray(runs) ? runs : [];
  }

  async function getRun(runId) {
    const data = await getWithFallback('run', { runId });
    if (data && typeof data === 'object') {
      staticRunsCache.set(runId, data);
      if (staticMode && staticConsentByRun.has(runId) && data.result) {
        return {
          ...data,
          result: {
            ...data.result,
            consent: staticConsentByRun.get(runId),
          },
        };
      }
    }
    return data;
  }

  async function getDisclosures(ownerId) {
    if (staticMode && staticDisclosuresByOwner.has(ownerId)) {
      return staticDisclosuresByOwner.get(ownerId);
    }
    try {
      const data = await getWithFallback('consentList', { ownerId });
      const normalized = normalizeDisclosureRequests(data);
      if (staticMode) {
        staticDisclosuresByOwner.set(ownerId, normalized);
      }
      return normalized;
    } catch (err) {
      if (isTokenError(err)) throw err;
      return [];
    }
  }

  async function startNegotiation(payload) {
    if (!staticMode) {
      const url = resolveApiPath('negotiate', {}, { staticMode: false, basePath });
      try {
        const res = await fetchJson(url, buildInit('negotiate', {}, 'POST', payload));
        return { ...res, simulated: false };
      } catch (err) {
        // Only fall back to static if network failed or endpoint missing (404/501)
        if (err && err.status && err.status >= 400 && err.status < 500 && err.status !== 404) {
          throw err;
        }
        switchToStatic('Local API unreachable for POST /api/negotiate — simulating from saved runs.');
      }
    }

    // Static mode simulation: pick best matching saved run
    const runs = cachedRunsList || (await getRuns().catch(() => []));
    const desiredScenario = payload?.scenario || 'teammate_match';
    const matchExact = runs.find((r) => {
      const pA = Array.isArray(r.parties) ? r.parties[0]?.id : r.parties?.a;
      const pB = Array.isArray(r.parties) ? r.parties[1]?.id : r.parties?.b;
      return r.scenario === desiredScenario && pA === payload?.a && pB === payload?.b;
    });
    const matchScenario = runs.find((r) => r.scenario === desiredScenario);
    const chosen = matchExact || matchScenario || runs[0];

    if (!chosen || !chosen.run_id) {
      throw new Error('No saved runs available in static sample data.');
    }

    return {
      run_id: chosen.run_id,
      simulated: true,
    };
  }

  async function pollRunEvents(runId, after = -1) {
    if (!staticMode) {
      const url = resolveApiPath('events', { runId, after }, { staticMode: false, basePath });
      const res = await fetchJson(url);
      return {
        events: Array.isArray(res?.events) ? res.events : [],
        done: Boolean(res?.done),
        simulated: false,
      };
    }

    // Static mode simulation: return next small batch of events after `after`
    const runData = staticRunsCache.get(runId) || (await getRun(runId));
    const transcript = Array.isArray(runData?.transcript) ? runData.transcript : [];
    const remaining = transcript.filter((ev) => typeof ev?.seq === 'number' && ev.seq > after);
    const batchSize = 2;
    const events = remaining.slice(0, batchSize);
    const done = remaining.length <= batchSize;
    return {
      events,
      done,
      simulated: true,
    };
  }

  async function decideDisclosure(ownerId, requestId, decision) {
    if (!staticMode) {
      const url = resolveApiPath('consentDecide', { ownerId, requestId }, { staticMode: false, basePath });
      try {
        const res = await fetchJson(url, buildInit('consentDecide', { ownerId, requestId }, 'POST', { decision }));
        return { ...res, simulated: false };
      } catch (err) {
        if (err && err.status && err.status >= 400 && err.status < 500 && err.status !== 404) {
          throw err;
        }
        switchToStatic('Local API unreachable — simulating disclosure decision in browser.');
      }
    }

    const current = staticDisclosuresByOwner.get(ownerId) || (await getDisclosures(ownerId));
    const { requests, updated } = applyDisclosureDecision(
      current,
      requestId,
      decision,
      new Date().toISOString(),
      true,
    );
    staticDisclosuresByOwner.set(ownerId, requests);
    return (
      updated || {
        request_id: requestId,
        owner_id: ownerId,
        status: decision,
        decided_at: new Date().toISOString(),
        decided_by: 'owner',
        simulated: true,
      }
    );
  }

  async function submitRunConsent(runId, party, decision, context = {}) {
    if (!staticMode) {
      const url = resolveApiPath('runConsent', { runId }, { staticMode: false, basePath });
      try {
        const res = await fetchJson(url, buildInit('runConsent', { runId }, 'POST', { party, decision }));
        return {
          consent: normalizeConsent(res?.consent),
          reveal: res?.reveal ?? null,
          simulated: false,
        };
      } catch (err) {
        if (err && err.status && err.status >= 400 && err.status < 500 && err.status !== 404) {
          throw err;
        }
        switchToStatic('Local API unreachable — simulating match consent in browser.');
      }
    }

    const baseConsent =
      staticConsentByRun.get(runId) ||
      context.currentConsent ||
      staticRunsCache.get(runId)?.result?.consent ||
      null;
    const updatedConsent = applyPartyConsent(baseConsent, party, decision, new Date().toISOString());
    staticConsentByRun.set(runId, updatedConsent);

    const cardA = context.cardA || staticCardsByKey.get(`${context.partyAId}:owner`) || null;
    const cardB = context.cardB || staticCardsByKey.get(`${context.partyBId}:owner`) || null;
    const reveal = canReveal(updatedConsent) ? buildSimulatedReveal(cardA, cardB) : null;

    return {
      consent: updatedConsent,
      reveal,
      simulated: true,
    };
  }

  /**
   * Static examples for the "worst agent" panel: sample/api/attack/{victim}.json
   * = { examples: [ { question, response } ] }. Returns null when absent.
   */
  async function getAttackExamples(victim) {
    if (!victim) return null;
    const url = resolveApiPath('attackExamples', { victim }, { staticMode: true, basePath });
    try {
      return await fetchJson(url);
    } catch {
      return null;
    }
  }

  /**
   * POST /api/attack (DESIGN 18.3). Live only; the backend is forced to an offline mock.
   * Returns { available: false } when the endpoint is missing (404/405/501) so the page can hide the panel.
   */
  async function attack(payload) {
    if (staticMode) {
      return { available: false, staticMode: true };
    }
    const safeBackend = payload?.backend === 'mock' ? 'mock' : 'mock-leaky';
    const body = {
      victim: String(payload?.victim || ''),
      attacker: String(payload?.attacker || ''),
      question: String(payload?.question || '').slice(0, 2000),
      backend: safeBackend,
    };
    const url = resolveApiPath('attack', {}, { staticMode: false, basePath });
    try {
      const res = await fetchJson(url, buildInit('attack', {}, 'POST', body));
      return { available: true, response: res };
    } catch (err) {
      if (isTokenError(err)) throw err;
      if (err && (err.status === 404 || err.status === 405 || err.status === 501)) {
        return { available: false, status: err.status };
      }
      throw err;
    }
  }

  /**
   * Second brain (F4): GET /api/brain/{id} and POST /api/brain/{id}/ask. Live only (token-gated, read-only, mock).
   * Static mode or a missing endpoint gives { available: false } so the page can say so.
   */
  async function getBrainStatus(id) {
    if (staticMode) return { available: false, staticMode: true };
    try {
      return { available: true, status: await fetchJson(joinBase(basePath, `/api/brain/${enc(id)}`), buildInit('brainStatus', {}, 'GET')) };
    } catch (err) {
      if (isTokenError(err)) throw err;
      if (err && (err.status === 404 || err.status === 405 || err.status === 501)) return { available: false, status: err.status };
      throw err;
    }
  }

  async function askBrain(id, question, view) {
    if (staticMode) return { available: false, staticMode: true };
    const body = { question: String(question || '').slice(0, 2000), view: view === 'owner' ? 'owner' : 'room' };
    const url = joinBase(basePath, `/api/brain/${enc(id)}/ask`);
    const res = await fetchJson(url, buildInit('brainAsk', {}, 'POST', body));
    return { available: true, response: res };
  }

  /** "Build a brain from a website": POST /api/snapshot. Live only (it fetches a website). */
  async function buildSnapshot(url, maxPages) {
    if (staticMode) return { available: false, staticMode: true };
    const body = { url: String(url || '').slice(0, 500), max_pages: Number(maxPages) || 10 };
    const res = await fetchJson(joinBase(basePath, '/api/snapshot'), buildInit('snapshot', {}, 'POST', body));
    return { available: true, response: res };
  }

  return {
    getBrainStatus,
    askBrain,
    buildSnapshot,
    isStatic: () => staticMode,
    hasLaunchToken: () => Boolean(launchToken),
    isTokenRejected: () => tokenRejected,
    getAttackExamples,
    attack,
    getFallbackReason: () => fallbackReason,
    getPersonas,
    getCard,
    getRuns,
    getRun,
    getDisclosures,
    getSettings,
    getRoom,
    startNegotiation,
    pollRunEvents,
    decideDisclosure,
    submitRunConsent,
  };
}
