/**
 * Pure HTML escaping and safe display formatting helpers.
 * No DOM dependencies; safe to import in Node and browser.
 */

const HTML_ESCAPE_MAP = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

const HTML_ESCAPE_RE = /[&<>"']/g;

/**
 * Escape arbitrary model/data text before interpolation into HTML.
 * @param {unknown} value
 * @returns {string}
 */
export function escapeHtml(value) {
  if (value === null || value === undefined) {
    return '';
  }
  return String(value).replace(HTML_ESCAPE_RE, (ch) => HTML_ESCAPE_MAP[ch]);
}

/**
 * Escape text for HTML attribute values.
 * @param {unknown} value
 * @returns {string}
 */
export function escapeAttr(value) {
  return escapeHtml(value);
}

/**
 * Produce a safe CSS class / DOM id token from untrusted text.
 * @param {unknown} value
 * @returns {string}
 */
export function slugToken(value) {
  if (value === null || value === undefined) {
    return 'unknown';
  }
  const cleaned = String(value)
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return cleaned || 'unknown';
}

/**
 * Format a duration in seconds for display.
 * @param {unknown} seconds
 * @returns {string}
 */
export function formatSeconds(seconds) {
  const n = Number(seconds);
  if (seconds === null || seconds === undefined || Number.isNaN(n) || !Number.isFinite(n)) {
    return '—';
  }
  if (n < 0.01 && n > 0) {
    return '<0.01s';
  }
  if (n < 10) {
    return `${n.toFixed(2)}s`;
  }
  return `${n.toFixed(1)}s`;
}

/**
 * Format a ratio in [0, 1] as an integer percentage string.
 * @param {unknown} ratio
 * @returns {string}
 */
export function formatPercent(ratio) {
  const n = Number(ratio);
  if (ratio === null || ratio === undefined || Number.isNaN(n) || !Number.isFinite(n)) {
    return '—';
  }
  return `${Math.round(n * 100)}%`;
}

/**
 * Format a decimal metric cleanly.
 * @param {unknown} value
 * @param {number} digits
 * @returns {string}
 */
export function formatDecimal(value, digits = 2) {
  const n = Number(value);
  if (value === null || value === undefined || Number.isNaN(n) || !Number.isFinite(n)) {
    return '—';
  }
  return n.toFixed(digits);
}

/**
 * Format an ISO timestamp as a short readable time or date-time string.
 * @param {unknown} iso
 * @returns {string}
 */
export function formatTime(iso) {
  if (typeof iso !== 'string' || !iso.trim()) {
    return '';
  }
  const match = iso.match(/T(\d{2}:\d{2}:\d{2})/);
  if (match) {
    return match[1];
  }
  return iso;
}
