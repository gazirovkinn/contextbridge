/**
 * Pure logic for /api/settings normalization, backend picker rules,
 * and the asked.match_weight explanation line (DESIGN 16.1).
 * Zero DOM dependencies.
 */

const BACKEND_LABELS = {
  mock: 'mock (offline)',
  'mock-leaky': 'mock-leaky (offline, leaks on purpose)',
  'claude-cli': 'claude-cli (live)',
  'xai-api': 'xai-api (live)',
  'grok-cli': 'grok-cli (live)',
};

/**
 * Return true if a backend id is an offline mock backend (`mock` or `mock-*`).
 * @param {unknown} backendId
 * @returns {boolean}
 */
export function isOfflineBackend(backendId) {
  if (typeof backendId !== 'string') {
    return false;
  }
  const clean = backendId.trim();
  return clean === 'mock' || clean.startsWith('mock-');
}

/**
 * Return a human-readable dropdown label for a backend identifier.
 * @param {string} backendId
 * @returns {string}
 */
export function formatBackendLabel(backendId) {
  if (typeof backendId !== 'string' || !backendId.trim()) {
    return 'mock (offline)';
  }
  return BACKEND_LABELS[backendId] || backendId;
}

/**
 * Safely normalize a /api/settings response (or null/missing).
 * @param {unknown} raw
 */
export function normalizeSettings(raw) {
  if (!raw || typeof raw !== 'object') {
    return null;
  }

  const rawAsked = raw.asked && typeof raw.asked === 'object' ? raw.asked : null;
  const matchWeight =
    rawAsked && typeof rawAsked.match_weight === 'number' && Number.isFinite(rawAsked.match_weight)
      ? rawAsked.match_weight
      : null;
  const confidenceBase =
    rawAsked && typeof rawAsked.confidence_base === 'number' && Number.isFinite(rawAsked.confidence_base)
      ? rawAsked.confidence_base
      : null;

  const rawServer = raw.server && typeof raw.server === 'object' ? raw.server : null;
  const liveAllowed = Boolean(rawServer && rawServer.live_backends_allowed === true);
  const rawBackends = Array.isArray(rawServer?.backends)
    ? rawServer.backends.filter((b) => typeof b === 'string' && b.trim())
    : [];
  const defaultBackend =
    typeof rawServer?.default_backend === 'string' && rawServer.default_backend.trim()
      ? rawServer.default_backend.trim()
      : 'mock';

  return {
    asked: {
      confidence_base: confidenceBase,
      match_weight: matchWeight,
    },
    model_adjustment: {
      enabled: Boolean(raw.model_adjustment?.enabled),
    },
    matchmaker: {
      hide_names: raw.matchmaker?.hide_names !== false,
    },
    rounds_max:
      typeof raw.rounds_max === 'number' && raw.rounds_max >= 1
        ? Math.min(3, Math.floor(raw.rounds_max))
        : 3,
    live_call_cap:
      typeof raw.live_call_cap === 'number' && Number.isFinite(raw.live_call_cap)
        ? raw.live_call_cap
        : null,
    server: rawServer
      ? {
          live_backends_allowed: liveAllowed,
          backends: rawBackends,
          default_backend: defaultBackend,
          // null when the server does not say (older servers, recordings): the page then shows no consent-mode line
          auto_policy: typeof rawServer.auto_policy === 'boolean' ? rawServer.auto_policy : null,
        }
      : null,
  };
}

/**
 * Determine which backends to offer in #backend-select and which one is preselected.
 * Rules:
 * - Missing settings or missing `server` block: offer only `mock`.
 * - Offline entries (`mock` or starting with `mock-`) of `server.backends` are always offered,
 *   in the server's order with `mock` first.
 * - Every other entry (e.g. `claude-cli`) is offered only when `server.live_backends_allowed === true`.
 * - Preselect `server.default_backend` when it is in the offered list, otherwise `mock`.
 *
 * @param {unknown} rawSettings
 * @returns {{ backends: Array<{ value: string, label: string }>, defaultBackend: string, liveAllowed: boolean }}
 */
export function getBackendOptions(rawSettings) {
  const settings = normalizeSettings(rawSettings);
  const server = settings?.server || null;

  if (!server) {
    return {
      backends: [{ value: 'mock', label: formatBackendLabel('mock') }],
      defaultBackend: 'mock',
      liveAllowed: false,
    };
  }

  const liveAllowed = server.live_backends_allowed === true;
  const seen = new Set();
  const offered = [];

  const pushUnique = (id) => {
    if (typeof id === 'string' && id.trim() && !seen.has(id.trim())) {
      const clean = id.trim();
      seen.add(clean);
      offered.push({ value: clean, label: formatBackendLabel(clean) });
    }
  };

  // Keep `mock` first, followed by other permitted entries in server order.
  pushUnique('mock');
  for (const b of server.backends) {
    if (isOfflineBackend(b) || liveAllowed) {
      pushUnique(b);
    }
  }

  const defaultBackend = seen.has(server.default_backend) ? server.default_backend : 'mock';
  return {
    backends: offered,
    defaultBackend,
    liveAllowed,
  };
}

/**
 * Format the compact asked.match_weight settings line (DESIGN 16.1).
 * Returns empty string when settings or asked.match_weight is absent.
 *
 * @param {unknown} rawSettings
 * @returns {string}
 */
export function formatAskedWeightLine(rawSettings) {
  const settings = normalizeSettings(rawSettings);
  const w = settings?.asked?.match_weight;
  if (w === null || w === undefined) {
    return '';
  }
  if (w === 1) {
    return "asked counts as knowledge (owner's rule)";
  }
  if (w === 0) {
    return 'asked counts as interest only';
  }
  return `asked match weight: ${w}`;
}

/**
 * One line next to the consent section saying how disclosures get approved on this server (`server.auto_policy`
 * of /api/settings, set by `cb web --auto-policy`). Empty when the server does not report it.
 * @param {object} rawSettings
 * @returns {string}
 */
export function formatAutoPolicyLine(rawSettings) {
  const settings = normalizeSettings(rawSettings);
  const v = settings?.server?.auto_policy;
  if (v === true) {
    return "Auto policy: on (demo recording). Rules in the owner's policy file approve matching items without a click.";
  }
  if (v === false) {
    return "Auto policy: off. Every disclosure waits for the owner's click.";
  }
  return '';
}
