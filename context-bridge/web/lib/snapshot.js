// "Build a brain from a website" (stage 0, docs/BRAIN_SNAPSHOT.md): the form's result, rendered as an escaped string.
// The server runs the same code as `cb brain snapshot --site` (POST /api/snapshot) and returns what was read and
// what was left out; this module only shows it.
import { escapeHtml } from './escape.js';

const MAX_ROWS = 60;

function list(items, render) {
  if (!items.length) return '<p class="brain-muted">none</p>';
  const rows = items.slice(0, MAX_ROWS).map((x) => `<li>${render(x)}</li>`).join('');
  const more = items.length > MAX_ROWS ? `<li class="brain-muted">… ${items.length - MAX_ROWS} more</li>` : '';
  return `<ul class="snapshot-list">${rows}${more}</ul>`;
}

/**
 * @param {object|null} res  response of POST /api/snapshot, or null
 * @param {{ busy?: boolean, error?: string|null, unavailable?: string|null }} [ui]
 * @returns {string}
 */
export function renderSnapshotResult(res, ui = {}) {
  if (ui.busy) return '<p class="brain-muted">Reading the website… (one page a second, as robots.txt allows)</p>';
  if (ui.unavailable) return `<p class="brain-muted">${escapeHtml(ui.unavailable)}</p>`;
  if (ui.error) return `<p class="snapshot-error">${escapeHtml(ui.error)}</p>`;
  if (!res || typeof res !== 'object') return '';
  const pages = Array.isArray(res.pages) ? res.pages : [];
  const left = Array.isArray(res.left_out) ? res.left_out : [];
  const dropped = Array.isArray(res.dropped_sentences) ? res.dropped_sentences : [];
  const items = Array.isArray(res.items) ? res.items : [];
  const priv = Array.isArray(res.private_documents) ? res.private_documents : [];
  return [
    `<p class="brain-summary__line">Brain <strong>${escapeHtml(res.owner)}</strong> in ${escapeHtml(res.path_label)}: `
      + `${Number(res.askable) || 0} items askable in rooms, ${Number(res.private) || 0} private. ${escapeHtml(res.robots)}.</p>`,
    `<h4>Read (${pages.length} pages)</h4>`,
    list(pages, (p) => `${escapeHtml(p.url)} · ${escapeHtml(p.title)} · ${Number(p.chunks) || 0} items`
      + (p.truncated ? ' · cut at the size cap' : '')),
    `<h4>Left out (${left.length})</h4>`,
    list(left, (x) => `${escapeHtml(x.url)} · ${escapeHtml(x.why)}`),
    `<h4>Dropped as instructions to an agent (${dropped.length})</h4>`,
    list(dropped, (d) => `${escapeHtml(d.url)} · “${escapeHtml(d.sentence)}”`),
    `<h4>Kept private (${priv.length} pages)</h4>`,
    list(priv, (d) => `${escapeHtml(d.doc)} · ${escapeHtml(Object.keys(d.reasons || {}).join(', '))}`),
    `<h4>Brain items (${items.length}), each with its page</h4>`,
    list(items, (i) => `${escapeHtml(i.title)} ← ${escapeHtml(i.from)}`),
  ].join('');
}
