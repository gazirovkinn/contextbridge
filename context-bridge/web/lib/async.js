/**
 * Pure async robustness helpers (stale-response guard, polling deadline)
 * and sticky-header scroll offset calculation.
 * Zero DOM dependencies.
 */

/**
 * Create a channel-keyed monotonic token tracker to drop stale async responses
 * when the user switches runs or personas while a request is in flight.
 */
export function createRequestTracker() {
  const counters = new Map();

  return {
    /**
     * Issue a new request token for a channel (invalidating earlier tokens).
     * @param {string} channel
     * @returns {number}
     */
    next(channel) {
      const nextVal = (counters.get(channel) || 0) + 1;
      counters.set(channel, nextVal);
      return nextVal;
    },

    /**
     * Return true only if token is still the most recent for channel.
     * @param {string} channel
     * @param {number} token
     * @returns {boolean}
     */
    isCurrent(channel, token) {
      return counters.get(channel) === token;
    },

    /**
     * Invalidate all in-flight tokens for a channel without issuing one to use.
     * @param {string} channel
     */
    invalidate(channel) {
      counters.set(channel, (counters.get(channel) || 0) + 1);
    },

    /**
     * Inspect current token value for a channel (0 if unused).
     * @param {string} channel
     * @returns {number}
     */
    current(channel) {
      return counters.get(channel) || 0;
    },
  };
}

/**
 * Create a bounded polling deadline guard so live event polling stops cleanly
 * if `done: true` never arrives.
 *
 * @param {{ maxMs?: number, maxPolls?: number, now?: () => number }} [options]
 */
export function createPollDeadline(options = {}) {
  const maxMs = typeof options.maxMs === 'number' && options.maxMs > 0 ? options.maxMs : 90000;
  const maxPolls = typeof options.maxPolls === 'number' && options.maxPolls > 0 ? options.maxPolls : 180;
  const now = typeof options.now === 'function' ? options.now : () => Date.now();
  const startedAt = now();
  let polls = 0;

  return {
    /**
     * Record one poll iteration and check whether the deadline has been reached.
     * @returns {{ expired: boolean, reason: string|null, elapsedMs: number, polls: number }}
     */
    step() {
      polls += 1;
      const elapsedMs = Math.max(0, now() - startedAt);
      if (elapsedMs >= maxMs) {
        return {
          expired: true,
          reason: `Polling timed out after ${Math.round(elapsedMs / 1000)}s without completion.`,
          elapsedMs,
          polls,
        };
      }
      if (polls > maxPolls) {
        return {
          expired: true,
          reason: `Polling stopped after ${maxPolls} attempts without completion.`,
          elapsedMs,
          polls,
        };
      }
      return {
        expired: false,
        reason: null,
        elapsedMs,
        polls,
      };
    },
  };
}

/**
 * Compute the vertical scroll target so a section heading lands cleanly
 * underneath any sticky navigation bar without scrolling to top.
 *
 * @param {number} elementRectTop  Target element's viewport-relative top
 * @param {number} currentScrollY  Current document scrollY
 * @param {number} stickyHeight    Height of sticky header/subbar in pixels
 * @param {number} [breathingRoom] Extra top margin in pixels
 * @returns {number}
 */
export function computeScrollTargetY(elementRectTop, currentScrollY, stickyHeight = 0, breathingRoom = 16) {
  const top = Number.isFinite(elementRectTop) ? elementRectTop : 0;
  const scrollY = Number.isFinite(currentScrollY) ? currentScrollY : 0;
  const offset = Number.isFinite(stickyHeight) ? Math.max(0, stickyHeight) : 0;
  const pad = Number.isFinite(breathingRoom) ? Math.max(0, breathingRoom) : 0;
  return Math.max(0, Math.round(top + scrollY - offset - pad));
}
