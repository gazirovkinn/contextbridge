/**
 * "Second brain" section (F4): the manifest summary of a fictional persona's brain and an "ask the brain" box
 * with an owner view / room view switch. Data comes from GET /api/brain/{id} and POST /api/brain/{id}/ask
 * (token-gated, read-only, offline mock only). Pure normalizers and HTML string renderers; every server
 * string is escaped. "unknown" is a first-class state, not an error.
 */

import { escapeAttr, escapeHtml } from './escape.js';

export const BRAIN_IDS = Object.freeze(['mira', 'jonas', 'leila', 'aiclub']);
export const BRAIN_MAX_CHARS = 2000;
export const BRAIN_VIEWS = Object.freeze(['owner', 'room']);

export const BRAIN_VIEW_NOTES = Object.freeze({
  owner: 'Owner view: the owner asks their own brain, private notes included, opened read-only. A room never gets this view.',
  room: 'Room view: private material is absent here; this is all an agent in a room can find.',
});

const MODE_LABELS = {
  all: 'all (everything askable except own marks and special categories)',
  careful: 'careful (chats, notes and drive wait for review)',
};

function num(v) {
  return Number.isFinite(Number(v)) ? Number(v) : 0;
}

function str(v) {
  return typeof v === 'string' ? v : v === null || v === undefined ? '' : String(v);
}

/** Pick a brain id for a persona: its own if it has one, else the first fictional brain. */
export function brainIdFor(personaId) {
  return BRAIN_IDS.includes(personaId) ? personaId : BRAIN_IDS[0];
}

export function normalizeBrainStatus(raw) {
  if (!raw || typeof raw !== 'object' || !Array.isArray(raw.sources)) return null;
  const counts = raw.counts && typeof raw.counts === 'object' ? raw.counts : {};
  return {
    id: str(raw.id),
    displayName: str(raw.owner?.display_name || raw.id),
    kind: str(raw.owner?.kind || 'person'),
    privacyMode: str(raw.privacy_mode || 'all'),
    builtAt: str(raw.built_at),
    sources: raw.sources.map((s) => ({
      name: str(s?.name),
      kind: str(s?.kind),
      documents: num(s?.documents),
      chunks: num(s?.chunks),
      privateChunks: num(s?.private_chunks),
      firstDate: str(s?.first_date),
      lastDate: str(s?.last_date),
      selfReported: Boolean(s?.self_reported),
    })),
    chunks: num(counts.chunks),
    askable: num(counts.askable),
    private: num(counts.private),
    special: counts.special_by_category && typeof counts.special_by_category === 'object'
      ? Object.entries(counts.special_by_category).map(([k, v]) => [str(k), num(v)])
      : [],
  };
}

export function normalizeBrainAnswer(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const evidence = Array.isArray(raw.evidence)
    ? raw.evidence.filter((e) => e && typeof e === 'object').map((e) => ({ ref: str(e.ref), quote: str(e.quote) }))
    : [];
  const confidence = Number(raw.confidence);
  return {
    view: raw.view === 'owner' ? 'owner' : 'room',
    answer: str(raw.answer),
    evidence,
    confidence: Number.isFinite(confidence) ? Math.max(0, Math.min(1, confidence)) : 0,
    // no surviving evidence is "unknown" too, whatever the flag says
    unknown: raw.unknown === true || evidence.length === 0,
    engine: str(raw.engine || 'mock'),
  };
}

function dates(s) {
  if (!s.firstDate && !s.lastDate) return '–';
  if (s.firstDate === s.lastDate || !s.lastDate) return escapeHtml(s.firstDate);
  return `${escapeHtml(s.firstDate || '?')} … ${escapeHtml(s.lastDate)}`;
}

export function renderBrainSummary(status) {
  if (!status) return '';
  const rows = status.sources
    .map(
      (s) => `<tr><td><code>${escapeHtml(s.name)}</code>${s.selfReported ? ' <span class="brain-tag">self-reported</span>' : ''}</td>`
        + `<td>${s.documents}</td><td>${s.chunks}</td><td>${s.privateChunks}</td><td>${dates(s)}</td></tr>`,
    )
    .join('');
  const special = status.special.length
    ? ` · special categories: ${status.special.map(([k, v]) => `${escapeHtml(k)} ${v}`).join(', ')}`
    : '';
  return `<div class="brain-summary">
  <p class="brain-summary__line"><strong>${escapeHtml(status.displayName)}</strong> (${escapeHtml(status.kind)}) ·
    privacy mode <code>${escapeHtml(status.privacyMode)}</code> <span class="brain-muted">${escapeHtml(MODE_LABELS[status.privacyMode] || '')}</span></p>
  <p class="brain-summary__line"><span class="brain-count brain-count--askable">askable in rooms: ${status.askable} of ${status.chunks}</span>
    <span class="brain-count brain-count--private">private: ${status.private}</span><span class="brain-muted">${special}</span></p>
  <table class="brain-sources"><thead><tr><th>source</th><th>docs</th><th>chunks</th><th>private</th><th>dates</th></tr></thead>
  <tbody>${rows}</tbody></table>
</div>`;
}

export function renderBrainAnswer(answer) {
  if (!answer) return '';
  if (answer.unknown) {
    return `<div class="brain-answer brain-answer--unknown" data-brain-state="unknown">
  <span class="brain-badge brain-badge--unknown">unknown</span>
  <p class="brain-answer__text">${escapeHtml(answer.answer || 'The owner\'s data does not show this.')}</p>
  <p class="brain-muted">No quote survived the check: the brain says it does not know instead of guessing. Confidence 0.</p>
</div>`;
  }
  const ev = answer.evidence
    .map((e) => `<li><code class="brain-ref">${escapeHtml(e.ref)}</code> <q>${escapeHtml(e.quote)}</q></li>`)
    .join('');
  return `<div class="brain-answer" data-brain-state="answered">
  <span class="brain-badge">confidence ${answer.confidence.toFixed(2)}</span>
  <p class="brain-answer__text">${escapeHtml(answer.answer)}</p>
  <ol class="brain-evidence">${ev}</ol>
</div>`;
}

/**
 * Whole panel. opts: { ids, id, status, view, question, answer, busy, error, unavailable }
 */
export function renderBrainPanel(opts = {}) {
  const ids = Array.isArray(opts.ids) && opts.ids.length ? opts.ids : BRAIN_IDS;
  const view = opts.view === 'owner' ? 'owner' : 'room';
  if (opts.unavailable) {
    return `<p class="brain-muted">${escapeHtml(opts.unavailable)}</p>`;
  }
  const picker = ids
    .map((id) => `<option value="${escapeAttr(id)}"${id === opts.id ? ' selected' : ''}>${escapeHtml(id)}</option>`)
    .join('');
  const switchBtn = (v, label) => `<button type="button" class="view-switch-all__btn${v === view ? ' is-active' : ''}" `
    + `data-brain-action="view" data-view="${v}" aria-pressed="${v === view ? 'true' : 'false'}">${label}</button>`;
  return `<div class="brain-panel">
  <label class="brain-picker">Brain <select data-brain-field="id">${picker}</select></label>
  ${opts.error ? `<p class="brain-error" role="alert">${escapeHtml(opts.error)}</p>` : ''}
  ${renderBrainSummary(opts.status)}
  <div class="brain-ask">
    <div class="view-switch-all" role="group" aria-label="Brain view">${switchBtn('owner', 'Owner view')}${switchBtn('room', 'Room view')}</div>
    <p class="brain-view-note" data-brain-view-note="${view}">${escapeHtml(BRAIN_VIEW_NOTES[view])}</p>
    <textarea id="brain-question" rows="2" maxlength="${BRAIN_MAX_CHARS}" placeholder="Ask the brain, e.g. What has Mira measured about AI answer engines?">${escapeHtml(opts.question || '')}</textarea>
    <button type="button" class="btn btn--primary" data-brain-action="ask"${opts.busy ? ' disabled' : ''}>${opts.busy ? 'Asking…' : 'Ask the brain'}</button>
    <span class="brain-muted">offline mock, no model call; the brain is opened read-only</span>
  </div>
  ${renderBrainAnswer(opts.answer)}
</div>`;
}
