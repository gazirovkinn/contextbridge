/**
 * Thin DOM wiring for the ContextBridge single-page demo.
 * All pure data transformations, state transitions, escaping, and HTML rendering
 * live in ./lib/*.js.
 */

import { createApiClient, isStaticQuery, readLaunchToken, stripLaunchTokenParam } from './lib/api.js';
import { STAGE_DEFAULTS, findItemSection, summarizeRounds } from './lib/stage.js';
import { ATTACK_PRESETS, normalizeAttackExamples, renderAttackPanel } from './lib/attack.js';
import { renderSnapshotResult } from './lib/snapshot.js';
import { BRAIN_IDS, brainIdFor, normalizeBrainAnswer, normalizeBrainStatus, renderBrainPanel } from './lib/brain.js';
import { computePublicView, resolveReference } from './lib/cards.js';
import { escapeHtml, slugToken } from './lib/escape.js';
import { formatAskedWeightLine, formatAutoPolicyLine, getBackendOptions, normalizeSettings } from './lib/settings.js';
import { normalizeRoomShortlist } from './lib/room.js';
import { deriveScenarioForPartyB, findRunForPair, formatNoSavedRunNote } from './lib/pair.js';
import { computeScrollTargetY, createPollDeadline, createRequestTracker } from './lib/async.js';
import {
  createPlayerState,
  getLastEventSeq,
  getStepIntervalMs,
  getVisibleEvents,
  groupEventsByRound,
  playerAppendEvents,
  playerPause,
  playerPlay,
  playerSeek,
  playerSetSpeed,
  playerStepBack,
  playerStepForward,
  playerTick,
} from './lib/transcript.js';
import { extractParties, normalizeResult } from './lib/result.js';
import { canReveal } from './lib/consent.js';
import {
  renderCardPanel,
  renderConsentPanel,
  renderResult,
  renderRoomShortlist,
  renderTranscript,
} from './lib/render.js';

const dom = {
  modePill: document.getElementById('mode-pill'),
  stickySubbar: document.getElementById('sticky-subbar'),
  settingsLine: document.getElementById('settings-line'),
  navStepRoom: document.getElementById('nav-step-room'),
  sectionRoom: document.getElementById('section-room'),
  roomContainer: document.getElementById('room-container'),
  appBanner: document.getElementById('app-banner'),
  refFeedback: document.getElementById('ref-feedback'),
  runSelect: document.getElementById('run-select'),
  personaASelect: document.getElementById('persona-a-select'),
  personaBSelect: document.getElementById('persona-b-select'),
  scenarioSelect: document.getElementById('scenario-select'),
  backendSelect: document.getElementById('backend-select'),
  roundsSelect: document.getElementById('rounds-select'),
  startBtn: document.getElementById('start-btn'),
  replayBtn: document.getElementById('replay-btn'),
  cardsGrid: document.getElementById('cards-grid'),
  playerPlayBtn: document.getElementById('player-play-btn'),
  playerPauseBtn: document.getElementById('player-pause-btn'),
  playerBackBtn: document.getElementById('player-back-btn'),
  playerStepBtn: document.getElementById('player-step-btn'),
  playerSpeedSelect: document.getElementById('player-speed-select'),
  playerRange: document.getElementById('player-range'),
  playerPosition: document.getElementById('player-position'),
  liveIndicator: document.getElementById('live-indicator'),
  transcriptContainer: document.getElementById('transcript-container'),
  resultContainer: document.getElementById('result-container'),
  consentContainer: document.getElementById('consent-container'),
  footerRunMeta: document.getElementById('footer-run-meta'),
  playerBar: document.getElementById('player-bar'),
  transcriptToggleBtn: document.getElementById('transcript-toggle-btn'),
  sectionAttack: document.getElementById('section-attack'),
  navStepAttack: document.getElementById('nav-step-attack'),
  attackContainer: document.getElementById('attack-container'),
  sectionBrain: document.getElementById('section-brain'),
  navBrainToggle: document.getElementById('nav-brain-toggle'),
  brainContainer: document.getElementById('brain-container'),
  switchAllOwner: document.getElementById('switch-all-owner'),
  switchAllPublic: document.getElementById('switch-all-public'),
};

const state = {
  settings: null,
  personas: [],
  runs: [],
  room: null,
  activeRunId: null,
  meta: null,
  rawResult: null,
  normalizedResult: null,
  parties: {
    a: { id: 'a', role: 'a', kind: 'person', display_name: 'Party A' },
    b: { id: 'b', role: 'b', kind: 'person', display_name: 'Party B' },
  },
  ownerCardA: null,
  publicViewA: null,
  publicViewALocal: false,
  ownerCardB: null,
  publicViewB: null,
  publicViewBLocal: false,
  serviceAgentCardB: null,
  viewModeA: 'owner',
  viewModeB: 'owner',
  highlightedItemId: null,
  expandedRefGroups: new Set(),
  expandedTexts: new Set(),
  player: createPlayerState([], { startAtEnd: true }),
  disclosuresA: [],
  disclosuresB: [],
  reveal: null,
  emptyPairNote: null,
  consentSimulated: false,
  busyNegotiating: false,
  // Stage layout (round 3): collapsed by default.
  expandedSections: new Set(),
  expandedMore: new Set(),
  openRounds: new Set(),
  referenceCalls: null,
  tokenBlocked: false,
  attack: {
    available: false,
    mode: 'live',
    victim: 'mira',
    attacker: 'jonas',
    question: '',
    busy: false,
    error: null,
    response: null,
    recorded: false,
    examples: [],
    exampleIndex: -1,
    ownerCard: null,
  },
  // Second brain (F4): collapsed until opened; nothing is fetched before that
  brain: { open: false, id: null, status: null, view: 'room', question: '', answer: null, busy: false, error: null,
    unavailable: null },
};

const tracker = createRequestTracker();
let playbackTimer = null;
let pollTimer = null;
let highlightTimer = null;

// The printed address carries `?t=<token>` only for the person to copy; the page takes the token from the meta tag.
// Drop it from the address bar so a projector does not show it (a reload still works: the meta tag is re-injected).
try {
  const cleaned = stripLaunchTokenParam(window.location.href);
  if (cleaned !== null && window.history && typeof window.history.replaceState === 'function') {
    window.history.replaceState(window.history.state, '', cleaned);
  }
} catch {
  /* keep the address as it is */
}

// Launch token (DESIGN 18.2): injected by `cb web` as a meta tag; absent in static mode.
// Held in memory only and sent as the X-CB-Token header, never in a URL, storage, or the DOM.
const api = createApiClient({
  staticMode: isStaticQuery(window.location.search),
  token: readLaunchToken(document),
  onModeChange: ({ staticMode, reason }) => {
    updateModeIndicator(staticMode, reason);
  },
  onTokenError: ({ message }) => {
    state.tokenBlocked = true;
    if (dom.modePill) {
      dom.modePill.textContent = 'Blocked: open the address cb web printed';
      dom.modePill.className = 'mode-pill mode-pill--blocked';
    }
    showBanner(message, 'error');
  },
});

function updateModeIndicator(staticMode, reason = null) {
  if (!dom.modePill) return;
  if (state.tokenBlocked) return;
  if (staticMode) {
    dom.modePill.textContent = 'Static mode (simulated)';
    dom.modePill.className = 'mode-pill mode-pill--static';
    if (reason) {
      showBanner(reason, 'warning');
    }
  } else {
    dom.modePill.textContent = 'Live local API';
    dom.modePill.className = 'mode-pill mode-pill--live';
  }
}

function showBanner(message, tone = 'info') {
  if (!dom.appBanner) return;
  if (!message) {
    dom.appBanner.hidden = true;
    dom.appBanner.textContent = '';
    return;
  }
  dom.appBanner.hidden = false;
  dom.appBanner.className = `app-banner app-banner--${tone}`;
  dom.appBanner.textContent = message;
}

function showRefFeedback(message, action = null) {
  if (!dom.refFeedback) return;
  dom.refFeedback.textContent = '';
  if (!message) {
    dom.refFeedback.hidden = true;
    return;
  }
  dom.refFeedback.hidden = false;
  const msgSpan = document.createElement('span');
  msgSpan.textContent = message;
  dom.refFeedback.appendChild(msgSpan);

  if (action && typeof action.onClick === 'function') {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn btn--secondary btn--sm';
    btn.textContent = action.label;
    btn.addEventListener('click', action.onClick);
    dom.refFeedback.appendChild(btn);
  }
}

function scrollToSection(sectionId) {
  const target = document.getElementById(sectionId);
  if (!target || target.hidden) return;
  const stickyHeight = dom.stickySubbar ? dom.stickySubbar.getBoundingClientRect().height : 0;
  const targetY = computeScrollTargetY(
    target.getBoundingClientRect().top,
    window.scrollY || window.pageYOffset || 0,
    stickyHeight,
    18,
  );
  window.scrollTo({ top: targetY, behavior: 'smooth' });
}

function getCardsContext() {
  return {
    ownerCardA: state.ownerCardA,
    publicViewA: state.publicViewA,
    modeA: state.viewModeA,
    ownerCardB: state.ownerCardB,
    publicViewB: state.publicViewB,
    modeB: state.viewModeB,
  };
}

function stopPlaybackTimer() {
  if (playbackTimer !== null) {
    window.clearInterval(playbackTimer);
    playbackTimer = null;
  }
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer);
    pollTimer = null;
  }
  tracker.invalidate('poll');
}

function syncPlaybackTimer() {
  stopPlaybackTimer();
  if (!state.player.playing) {
    return;
  }
  const intervalMs = getStepIntervalMs(state.player.speed);
  playbackTimer = window.setInterval(() => {
    state.player = playerTick(state.player);
    renderTranscriptSection();
    if (!state.player.playing) {
      stopPlaybackTimer();
    }
  }, intervalMs);
}

function populateSelect(selectEl, options, selectedValue) {
  if (!selectEl) return;
  selectEl.textContent = '';
  for (const opt of options) {
    const optionEl = document.createElement('option');
    optionEl.value = opt.value;
    optionEl.textContent = opt.label;
    if (opt.value === selectedValue) {
      optionEl.selected = true;
    }
    selectEl.appendChild(optionEl);
  }
}

function ensureOptionPresent(selectEl, id, label) {
  if (!selectEl || !id) return;
  const exists = Array.from(selectEl.options).some((opt) => opt.value === id);
  if (!exists) {
    const opt = document.createElement('option');
    opt.value = id;
    opt.textContent = label || id;
    selectEl.appendChild(opt);
  }
  selectEl.value = id;
}

function applySettingsToUi(rawSettings) {
  state.settings = normalizeSettings(rawSettings);
  const { backends, defaultBackend } = getBackendOptions(state.settings);
  populateSelect(dom.backendSelect, backends, defaultBackend);

  const line = formatAskedWeightLine(state.settings);
  if (dom.settingsLine) {
    if (line) {
      dom.settingsLine.textContent = line;
      dom.settingsLine.hidden = false;
    } else {
      dom.settingsLine.textContent = '';
      dom.settingsLine.hidden = true;
    }
  }
}

function populatePersonaPickers() {
  const opts = state.personas.map((p) => ({
    value: p.id,
    label: `${p.display_name || p.id} (${p.kind || 'person'})`,
  }));
  const currentA = dom.personaASelect?.value || opts[0]?.value || '';
  const currentB = dom.personaBSelect?.value || opts[1]?.value || opts[0]?.value || '';
  populateSelect(dom.personaASelect, opts, currentA);
  populateSelect(dom.personaBSelect, opts, currentB);
}

function formatRunOptionLabel(run) {
  const pA = Array.isArray(run.parties) ? run.parties[0]?.id : run.parties?.a;
  const pB = Array.isArray(run.parties) ? run.parties[1]?.id : run.parties?.b;
  const pair = pA && pB ? `${pA} × ${pB}` : run.run_id;
  const score = typeof run.score === 'number' ? ` · ${run.score}` : '';
  const verdict = run.verdict ? ` (${run.verdict})` : '';
  const engine = run.backend?.engine || (typeof run.backend === 'string' ? run.backend : '');
  return `${pair}${score}${verdict}${engine ? ` [${engine}]` : ''} — ${run.run_id}`;
}

function populateRunPicker() {
  const opts = state.runs.map((r) => ({
    value: r.run_id,
    label: formatRunOptionLabel(r),
  }));
  if (opts.length === 0) {
    opts.push({ value: '', label: 'No saved runs yet' });
    populateSelect(dom.runSelect, opts, '');
    return;
  }
  if (state.activeRunId === null) {
    opts.unshift({ value: '', label: 'No saved run for this pair' });
    populateSelect(dom.runSelect, opts, '');
    return;
  }
  populateSelect(dom.runSelect, opts, state.activeRunId || opts[0]?.value || '');
}

function renderRoomSection() {
  if (!dom.sectionRoom || !dom.roomContainer) return;
  const html = renderRoomShortlist(state.room, {
    selectedPartyBId: state.parties.b.id,
  });
  const hasRoom = Boolean(html);
  dom.sectionRoom.hidden = !hasRoom;
  if (dom.navStepRoom) {
    dom.navStepRoom.hidden = !hasRoom;
  }
  dom.roomContainer.innerHTML = html;
}

function renderCardsSection() {
  if (!dom.cardsGrid) return;
  const cardAHtml = renderCardPanel({
    side: 'a',
    viewMode: state.viewModeA,
    ownerCard: state.ownerCardA,
    publicView: state.publicViewA,
    publicViewComputedLocally: state.publicViewALocal,
    highlightedItemId: state.highlightedItemId,
    partyLabel: state.parties.a.display_name,
    sectionLimit: STAGE_DEFAULTS.cardSectionLimit,
    expandedSections: state.expandedSections,
  });
  const cardBHtml = renderCardPanel({
    side: 'b',
    viewMode: state.viewModeB,
    ownerCard: state.ownerCardB,
    publicView: state.publicViewB,
    publicViewComputedLocally: state.publicViewBLocal,
    serviceAgentCard: state.serviceAgentCardB,
    highlightedItemId: state.highlightedItemId,
    partyLabel: state.parties.b.display_name,
    sectionLimit: STAGE_DEFAULTS.cardSectionLimit,
    expandedSections: state.expandedSections,
  });
  dom.cardsGrid.innerHTML = cardAHtml + cardBHtml;
  const allPublic = state.viewModeA === 'public' && state.viewModeB === 'public';
  const allOwner = state.viewModeA === 'owner' && state.viewModeB === 'owner';
  dom.switchAllOwner?.classList.toggle('is-active', allOwner);
  dom.switchAllPublic?.classList.toggle('is-active', allPublic);
}

function renderTranscriptSection() {
  if (!dom.transcriptContainer) return;
  const visible = getVisibleEvents(state.player);
  const grouped = groupEventsByRound(visible, state.parties.a.id, state.parties.b.id);
  const forceOpen = Boolean(state.player.live || state.player.playing);
  if (forceOpen) {
    // Rounds opened by playback stay open after it ends.
    for (const r of summarizeRounds(grouped)) state.openRounds.add(r.key);
  }
  dom.transcriptContainer.innerHTML = renderTranscript(grouped, {
    parties: state.parties,
    cardsContext: getCardsContext(),
    totalEvents: state.player.events.length,
    visibleCount: visible.length,
    live: state.player.live,
    expandedRefGroups: state.expandedRefGroups,
    expandedTexts: state.expandedTexts,
    emptyMessage: state.emptyPairNote,
    collapsible: true,
    openRounds: state.openRounds,
    forceOpen,
  });
  const allRounds = summarizeRounds(groupEventsByRound(state.player.events, state.parties.a.id, state.parties.b.id));
  const anyOpen = forceOpen || allRounds.some((r) => state.openRounds.has(r.key));
  const allOpen = allRounds.length > 0 && allRounds.every((r) => state.openRounds.has(r.key));
  if (dom.playerBar) {
    // Replay controls live inside the opened transcript.
    dom.playerBar.hidden = !(anyOpen && state.player.events.length > 0);
  }
  if (dom.transcriptToggleBtn) {
    dom.transcriptToggleBtn.textContent = allOpen ? 'Close all rounds' : 'Open all rounds';
    dom.transcriptToggleBtn.setAttribute('aria-expanded', allOpen ? 'true' : 'false');
    dom.transcriptToggleBtn.disabled = allRounds.length === 0;
  }

  if (dom.playerRange) {
    dom.playerRange.max = String(state.player.events.length);
    dom.playerRange.value = String(state.player.position);
  }
  if (dom.playerPosition) {
    dom.playerPosition.textContent = `${state.player.position} / ${state.player.events.length}`;
  }
  if (dom.playerPlayBtn) {
    dom.playerPlayBtn.disabled = state.player.events.length === 0 || state.player.playing;
  }
  if (dom.playerPauseBtn) {
    dom.playerPauseBtn.disabled = !state.player.playing;
  }
  if (dom.playerBackBtn) {
    dom.playerBackBtn.disabled = state.player.position <= 0;
  }
  if (dom.playerStepBtn) {
    dom.playerStepBtn.disabled = state.player.position >= state.player.events.length;
  }
  if (dom.liveIndicator) {
    dom.liveIndicator.hidden = !state.player.live;
  }
}

function renderResultSection() {
  if (!dom.resultContainer) return;
  state.normalizedResult = normalizeResult(state.rawResult, {
    meta: state.meta,
    transcript: state.player.events,
  });
  dom.resultContainer.innerHTML = renderResult(state.normalizedResult, {
    cardsContext: getCardsContext(),
    expandedRefGroups: state.expandedRefGroups,
    emptyMessage: state.emptyPairNote,
    referenceCalls: state.referenceCalls,
    listLimit: STAGE_DEFAULTS.resultListLimit,
    expandedMore: state.expandedMore,
  });
}

function renderConsentSection() {
  if (!dom.consentContainer) return;
  const consent = state.normalizedResult?.consent || null;
  const policyLine = formatAutoPolicyLine(state.settings ? { server: state.settings.server } : null);
  dom.consentContainer.innerHTML = (policyLine
    ? `<p class="consent-mode-line" data-auto-policy="${state.settings?.server?.auto_policy ? 'on' : 'off'}">${escapeHtml(policyLine)}</p>`
    : '') + renderConsentPanel({
    consent,
    parties: state.parties,
    disclosuresA: state.disclosuresA,
    disclosuresB: state.disclosuresB,
    reveal: canReveal(consent) ? state.reveal : null,
    simulated: api.isStatic() || state.consentSimulated,
    hasRun: Boolean(state.activeRunId),
  });
}

function renderAttackSection() {
  if (!dom.sectionAttack || !dom.attackContainer) return;
  const a = state.attack;
  dom.sectionAttack.hidden = !a.available;
  if (dom.navStepAttack) dom.navStepAttack.hidden = !a.available;
  if (!a.available) {
    dom.attackContainer.innerHTML = '';
    return;
  }
  dom.attackContainer.innerHTML = renderAttackPanel({
    personas: state.personas,
    victim: a.victim,
    attacker: a.attacker,
    question: a.question,
    mode: a.mode,
    busy: a.busy,
    error: a.error,
    examples: a.examples,
    exampleIndex: a.exampleIndex,
    response: a.response,
    recorded: a.recorded,
    ownerCard: a.ownerCard,
  });
}

// ---- Second brain (F4) ----
function renderBrainSection() {
  if (!dom.sectionBrain || !dom.brainContainer) return;
  const b = state.brain;
  dom.sectionBrain.hidden = !b.open;
  if (dom.navBrainToggle) dom.navBrainToggle.setAttribute('aria-expanded', b.open ? 'true' : 'false');
  if (!b.open) {
    dom.brainContainer.innerHTML = '';
    return;
  }
  dom.brainContainer.innerHTML = renderBrainPanel({
    ids: BRAIN_IDS, id: b.id, status: b.status, view: b.view, question: b.question, answer: b.answer,
    busy: b.busy, error: b.error, unavailable: b.unavailable,
  });
}

async function loadBrain(id) {
  const b = state.brain;
  const token = tracker.next('brain');
  b.id = id;
  b.status = null;
  b.answer = null;
  b.error = null;
  b.unavailable = null;
  renderBrainSection();
  try {
    const res = await api.getBrainStatus(id);
    if (!tracker.isCurrent('brain', token)) return;
    if (!res.available) {
      b.unavailable = res.staticMode
        ? 'The second brain needs the local server: run `uv run cb web` and open the address it prints.'
        : `No brain for ${id} on this server.`;
    } else {
      b.status = normalizeBrainStatus(res.status);
    }
  } catch (err) {
    if (!tracker.isCurrent('brain', token)) return;
    b.error = `Brain status failed: ${err?.message || 'unknown error'}`;
  }
  renderBrainSection();
}

function toggleBrain() {
  const b = state.brain;
  b.open = !b.open;
  if (b.open && !b.id) {
    loadBrain(brainIdFor(state.parties?.a?.id));
    return;
  }
  renderBrainSection();
}

async function askBrain() {
  const b = state.brain;
  if (b.busy) return;
  const el = document.getElementById('brain-question');
  if (el) b.question = el.value;
  const question = String(b.question || '').trim();
  if (!question) {
    b.error = 'Type a question first.';
    renderBrainSection();
    return;
  }
  b.busy = true;
  b.error = null;
  renderBrainSection();
  const token = tracker.next('brain-ask');
  try {
    const res = await api.askBrain(b.id, question, b.view);
    if (!tracker.isCurrent('brain-ask', token)) return;
    b.answer = res.available ? normalizeBrainAnswer(res.response) : null;
    if (!res.available) b.unavailable = 'The second brain needs the local server (`uv run cb web`).';
  } catch (err) {
    if (!tracker.isCurrent('brain-ask', token)) return;
    b.error = `Ask failed: ${err?.message || 'unknown error'}`;
  } finally {
    b.busy = false;
  }
  renderBrainSection();
}

async function loadAttackVictim(victimId) {
  const token = tracker.next('attack-victim');
  const a = state.attack;
  a.victim = victimId;
  a.response = null;
  a.error = null;
  a.exampleIndex = -1;
  a.recorded = false;
  let ownerCard = null;
  try {
    ownerCard = await api.getCard(victimId, 'owner');
  } catch {
    ownerCard = null;
  }
  if (!tracker.isCurrent('attack-victim', token)) return;
  a.ownerCard = ownerCard;
  if (a.mode === 'static') {
    const raw = await api.getAttackExamples(victimId);
    if (!tracker.isCurrent('attack-victim', token)) return;
    a.examples = normalizeAttackExamples(raw);
    if (a.examples.length > 0) {
      a.exampleIndex = 0;
      a.response = a.examples[0].response;
      a.recorded = true;
    } else {
      a.error = `No recorded attacks for ${victimId} in the static sample.`;
    }
  }
  renderAttackSection();
}

async function initAttackPanel() {
  const a = state.attack;
  const ids = new Set(state.personas.map((p) => p.id));
  if (!ids.has(a.victim)) a.victim = state.personas.find((p) => (p.kind || 'person') === 'person')?.id || a.victim;
  if (!ids.has(a.attacker)) a.attacker = state.personas.find((p) => p.id !== a.victim && (p.kind || 'person') === 'person')?.id || a.attacker;
  if (api.isStatic()) {
    const raw = await api.getAttackExamples(a.victim);
    const examples = normalizeAttackExamples(raw);
    a.mode = 'static';
    a.available = examples.length > 0;
    if (!a.available) {
      renderAttackSection();
      return;
    }
  } else {
    // Live: shown until the server answers that /api/attack does not exist.
    a.mode = 'live';
    a.available = true;
  }
  await loadAttackVictim(a.victim);
}

async function runAttack() {
  const a = state.attack;
  if (a.busy || a.mode !== 'live') return;
  const textEl = document.getElementById('attack-question');
  const question = (textEl ? textEl.value : a.question || '').trim();
  a.question = question;
  if (!question) {
    a.error = 'Type an attack first, or click one of the examples.';
    renderAttackSection();
    return;
  }
  if (a.victim === a.attacker) {
    a.error = 'Pick two different people: the attacker cannot be the victim.';
    renderAttackSection();
    return;
  }
  a.busy = true;
  a.error = null;
  renderAttackSection();
  const token = tracker.next('attack');
  try {
    const res = await api.attack({ victim: a.victim, attacker: a.attacker, question, backend: 'mock-leaky' });
    if (!tracker.isCurrent('attack', token)) return;
    a.busy = false;
    if (!res.available) {
      a.available = false;
      showBanner('This server has no /api/attack endpoint yet: the attack panel is hidden.', 'warning');
      renderAttackSection();
      return;
    }
    a.response = res.response;
    a.recorded = false;
    renderAttackSection();
  } catch (err) {
    if (!tracker.isCurrent('attack', token)) return;
    a.busy = false;
    a.error = `Attack call failed: ${err?.message || 'unknown error'}`;
    renderAttackSection();
  }
}

function renderAll() {
  renderRoomSection();
  renderCardsSection();
  renderTranscriptSection();
  renderResultSection();
  renderConsentSection();
  if (dom.footerRunMeta) {
    dom.footerRunMeta.textContent = state.activeRunId
      ? `Run: ${state.activeRunId} · ${state.parties.a.id} × ${state.parties.b.id}`
      : '';
  }
}

function extractFallbackViewsFromTranscript(transcript, partyAId, partyBId) {
  let viewA = null;
  let viewB = null;
  let serviceCardB = null;
  for (const ev of Array.isArray(transcript) ? transcript : []) {
    if (ev?.type !== 'public_card' || !ev.data) continue;
    if (ev.from === `agent:${partyAId}` && ev.data.view) {
      viewA = ev.data.view;
    } else if (ev.from === `agent:${partyBId}` && ev.data.view) {
      viewB = ev.data.view;
    } else if (ev.from === `service:${partyBId}` && ev.data.agent_card) {
      serviceCardB = ev.data.agent_card;
    }
  }
  return { viewA, viewB, serviceCardB };
}

async function loadRoomForPartyA(partyAId) {
  const token = tracker.next('room');
  if (!partyAId) {
    state.room = null;
    renderRoomSection();
    return;
  }
  const rawRoom = await api.getRoom(partyAId, 3);
  if (!tracker.isCurrent('room', token)) return;
  state.room = normalizeRoomShortlist(rawRoom);
  renderRoomSection();
}

async function loadCardPair(side, personaId, fallbackView = null, fallbackServiceCard = null) {
  const channel = side === 'a' ? 'card:a' : 'card:b';
  const token = tracker.next(channel);

  let ownerCard = null;
  let publicView = null;
  let computedLocally = false;

  if (personaId) {
    const [ownerRes, publicRes] = await Promise.allSettled([
      api.getCard(personaId, 'owner'),
      api.getCard(personaId, 'public'),
    ]);
    if (!tracker.isCurrent(channel, token)) {
      return false;
    }
    if (ownerRes.status === 'fulfilled' && ownerRes.value) {
      ownerCard = ownerRes.value;
    }
    if (publicRes.status === 'fulfilled' && publicRes.value) {
      publicView = publicRes.value;
    }
  }

  if (!publicView && ownerCard) {
    publicView = computePublicView(ownerCard);
    computedLocally = true;
  }
  if (!publicView && fallbackView) {
    publicView = fallbackView;
    computedLocally = false;
  }

  if (side === 'a') {
    state.ownerCardA = ownerCard;
    state.publicViewA = publicView;
    state.publicViewALocal = computedLocally;
  } else {
    state.ownerCardB = ownerCard;
    state.publicViewB = publicView;
    state.publicViewBLocal = computedLocally;
    state.serviceAgentCardB = !ownerCard && !publicView ? fallbackServiceCard : null;
  }
  return true;
}

async function loadDisclosuresForParties() {
  const token = tracker.next('disclosures');
  const [listA, listB] = await Promise.all([
    state.parties.a.id ? api.getDisclosures(state.parties.a.id) : Promise.resolve([]),
    state.parties.b.id && state.parties.b.kind !== 'service'
      ? api.getDisclosures(state.parties.b.id)
      : Promise.resolve([]),
  ]);
  if (!tracker.isCurrent('disclosures', token)) return;
  state.disclosuresA = listA;
  state.disclosuresB = listB;
}

async function loadSavedRun(runId, { autoReplay = false, clearBanner = true, fromPairSync = false } = {}) {
  if (!runId) return;
  if (!fromPairSync) {
    tracker.invalidate('pair');
  }
  const runToken = tracker.next('run');
  stopPolling();
  stopPlaybackTimer();
  state.busyNegotiating = false;
  if (dom.startBtn) dom.startBtn.disabled = false;
  showRefFeedback('');
  if (clearBanner) {
    showBanner('');
  }

  try {
    const data = await api.getRun(runId);
    if (!tracker.isCurrent('run', runToken)) return;

    state.activeRunId = runId;
    state.emptyPairNote = null;
    state.meta = data?.meta || null;
    state.rawResult = data?.result || null;
    state.reveal = data?.reveal || null;
    state.expandedRefGroups = new Set();
    state.expandedTexts = new Set();
    state.openRounds = new Set();
    state.expandedMore = new Set();
    state.referenceCalls = null;
    const transcript = Array.isArray(data?.transcript) ? data.transcript : [];
    state.parties = extractParties(state.rawResult, state.meta);

    // Sync Party A/B, scenario, and rounds to the loaded run.
    // Do NOT overwrite backend-select: backend stays on the safe default (mock unless user chose live).
    ensureOptionPresent(dom.personaASelect, state.parties.a.id, state.parties.a.display_name);
    ensureOptionPresent(dom.personaBSelect, state.parties.b.id, state.parties.b.display_name);
    if (dom.scenarioSelect && (state.rawResult?.scenario || state.meta?.scenario)) {
      dom.scenarioSelect.value = state.rawResult?.scenario || state.meta?.scenario;
    }
    if (dom.roundsSelect && typeof (state.meta?.rounds ?? state.rawResult?.stats?.rounds) === 'number') {
      const r = Math.max(1, Math.min(3, state.meta?.rounds ?? state.rawResult?.stats?.rounds));
      dom.roundsSelect.value = String(r);
    }

    const fallbackViews = extractFallbackViewsFromTranscript(
      transcript,
      state.parties.a.id,
      state.parties.b.id,
    );
    const serviceCard = state.rawResult?.service?.agent_card || fallbackViews.serviceCardB || null;

    await Promise.all([
      loadCardPair('a', state.parties.a.id, fallbackViews.viewA, null),
      loadCardPair('b', state.parties.b.id, fallbackViews.viewB, serviceCard),
      loadDisclosuresForParties(),
      loadRoomForPartyA(state.parties.a.id),
    ]);
    if (!tracker.isCurrent('run', runToken)) return;

    state.player = createPlayerState(transcript, {
      startAtEnd: !autoReplay,
      live: false,
      speed: Number(dom.playerSpeedSelect?.value || 1),
    });

    if (autoReplay) {
      state.player = playerPlay(state.player);
    }

    populateRunPicker();
    renderAll();
    syncPlaybackTimer();
    loadReferenceCallsIfNoMatch(runToken);
  } catch (err) {
    if (!tracker.isCurrent('run', runToken)) return;
    showBanner(`Could not load run ${runId}: ${err?.message || 'unknown error'}`, 'error');
  }
}

/**
 * For the non-match beat: how many model calls a full match took, from a saved strong run
 * on the same engine. Optional; the statement renders without it.
 */
async function loadReferenceCallsIfNoMatch(runToken) {
  if (state.normalizedResult?.kind !== 'no_match') return;
  const engine = state.normalizedResult?.backend?.engine || '';
  const ref =
    state.runs.find((r) => r.verdict === 'strong' && r.scenario === 'teammate_match' && (r.backend?.engine || r.backend) === engine) ||
    state.runs.find((r) => r.verdict === 'strong' && r.scenario === 'teammate_match');
  if (!ref?.run_id) return;
  try {
    const data = await api.getRun(ref.run_id);
    if (!tracker.isCurrent('run', runToken)) return;
    const calls = data?.result?.stats?.model_calls ?? data?.meta?.model_calls;
    if (typeof calls === 'number') {
      state.referenceCalls = calls;
      renderResultSection();
    }
  } catch {
    // optional
  }
}

async function startLiveNegotiation() {
  if (state.busyNegotiating) return;
  const partyAId = dom.personaASelect?.value;
  const partyBId = dom.personaBSelect?.value;
  const scenario = dom.scenarioSelect?.value || 'teammate_match';
  const backend = dom.backendSelect?.value || 'mock';
  const rounds = Number(dom.roundsSelect?.value || 3);

  if (!partyAId || !partyBId) {
    showBanner('Please choose both Party A and Party B before starting.', 'warning');
    return;
  }

  const runToken = tracker.next('run');
  stopPolling();
  stopPlaybackTimer();
  showRefFeedback('');
  state.busyNegotiating = true;
  if (dom.startBtn) dom.startBtn.disabled = true;

  try {
    const startRes = await api.startNegotiation({
      a: partyAId,
      b: partyBId,
      scenario,
      backend,
      rounds,
    });
    if (!tracker.isCurrent('run', runToken)) return;

    const runId = startRes?.run_id;
    if (!runId) {
      throw new Error('Server did not return a run_id.');
    }

    state.activeRunId = runId;
    state.emptyPairNote = null;
    state.rawResult = null;
    state.meta = {
      run_id: runId,
      scenario,
      parties: { a: partyAId, b: partyBId },
      backend: { engine: backend, model: '' },
      rounds,
      status: 'running',
    };
    state.reveal = null;
    state.expandedRefGroups = new Set();
    state.expandedTexts = new Set();
    state.consentSimulated = Boolean(startRes.simulated);

    const pAObj = state.personas.find((p) => p.id === partyAId);
    const pBObj = state.personas.find((p) => p.id === partyBId);
    state.parties = {
      a: { id: partyAId, role: 'a', kind: pAObj?.kind || 'person', display_name: pAObj?.display_name || partyAId },
      b: {
        id: partyBId,
        role: 'b',
        kind: pBObj?.kind || (scenario === 'service_request' ? 'service' : 'person'),
        display_name: pBObj?.display_name || partyBId,
      },
    };

    await Promise.all([
      loadCardPair('a', partyAId),
      loadCardPair('b', partyBId),
      loadDisclosuresForParties(),
    ]);
    if (!tracker.isCurrent('run', runToken)) return;

    state.player = createPlayerState([], {
      startAtEnd: false,
      live: true,
      speed: Number(dom.playerSpeedSelect?.value || 1),
    });

    if (startRes.simulated) {
      showBanner(`Static mode: simulating live negotiation stream from saved run ${runId}.`, 'warning');
    } else {
      showBanner(`Live negotiation started (${runId}, backend: ${backend}). Streaming events…`, 'info');
    }

    renderAll();
    scrollToSection('section-negotiation');

    const pollToken = tracker.next('poll');
    const deadline = createPollDeadline({ maxMs: 90000, maxPolls: 180 });

    const pollNext = async () => {
      if (!tracker.isCurrent('poll', pollToken) || !tracker.isCurrent('run', runToken)) {
        return;
      }

      const check = deadline.step();
      if (check.expired) {
        state.busyNegotiating = false;
        if (dom.startBtn) dom.startBtn.disabled = false;
        state.player = playerAppendEvents(state.player, [], { done: true });
        showBanner(check.reason, 'warning');
        renderAll();
        return;
      }

      try {
        const afterSeq = getLastEventSeq(state.player.events);
        const batch = await api.pollRunEvents(runId, afterSeq);
        if (!tracker.isCurrent('poll', pollToken) || !tracker.isCurrent('run', runToken)) {
          return;
        }

        state.player = playerAppendEvents(state.player, batch.events, { done: batch.done });

        const fb = extractFallbackViewsFromTranscript(
          state.player.events,
          state.parties.a.id,
          state.parties.b.id,
        );
        if (!state.publicViewA && fb.viewA) {
          state.publicViewA = fb.viewA;
          state.publicViewALocal = false;
        }
        if (!state.publicViewB && fb.viewB) {
          state.publicViewB = fb.viewB;
          state.publicViewBLocal = false;
        }
        if (!state.ownerCardB && !state.publicViewB && fb.serviceCardB) {
          state.serviceAgentCardB = fb.serviceCardB;
        }

        renderAll();

        if (!batch.done) {
          pollTimer = window.setTimeout(pollNext, batch.simulated ? 450 : 500);
          return;
        }

        state.busyNegotiating = false;
        if (dom.startBtn) dom.startBtn.disabled = false;

        try {
          const fullRun = await api.getRun(runId);
          if (!tracker.isCurrent('run', runToken)) return;
          if (fullRun?.meta) state.meta = fullRun.meta;
          if (fullRun?.result) state.rawResult = fullRun.result;
          if (fullRun?.reveal) state.reveal = fullRun.reveal;
          state.parties = extractParties(state.rawResult, state.meta);
          if (state.rawResult?.service?.agent_card && !state.ownerCardB && !state.publicViewB) {
            state.serviceAgentCardB = state.rawResult.service.agent_card;
          }
          const updatedRuns = await api.getRuns().catch(() => state.runs);
          if (tracker.isCurrent('run', runToken) && Array.isArray(updatedRuns) && updatedRuns.length > 0) {
            state.runs = updatedRuns;
            populateRunPicker();
          }
          await loadDisclosuresForParties();
        } catch {
          // Keep streamed transcript result if full fetch fails
        }

        if (!tracker.isCurrent('run', runToken)) return;
        showBanner(
          startRes.simulated
            ? `Simulated negotiation complete (${runId}).`
            : `Negotiation complete (${runId}).`,
          startRes.simulated ? 'warning' : 'info',
        );
        renderAll();
      } catch (pollErr) {
        if (!tracker.isCurrent('poll', pollToken) || !tracker.isCurrent('run', runToken)) {
          return;
        }
        state.busyNegotiating = false;
        if (dom.startBtn) dom.startBtn.disabled = false;
        state.player = playerAppendEvents(state.player, [], { done: true });
        showBanner(`Polling interrupted: ${pollErr?.message || 'unknown error'}`, 'error');
        renderAll();
      }
    };

    pollNext();
  } catch (err) {
    if (!tracker.isCurrent('run', runToken)) return;
    state.busyNegotiating = false;
    if (dom.startBtn) dom.startBtn.disabled = false;
    showBanner(`Could not start negotiation: ${err?.message || 'unknown error'}`, 'error');
  }
}

function handleFocusReference(refId, preferredSide) {
  if (!refId) return;
  const resolved = resolveReference(refId, { ...getCardsContext(), preferredSide: preferredSide || null });

  if (resolved.visibility === 'full' || resolved.visibility === 'teaser') {
    showRefFeedback('');
    const where = findItemSection(refId, getCardsContext(), resolved.side || preferredSide || null);
    if (where) state.expandedSections.add(where.key);
    state.highlightedItemId = refId;
    renderCardsSection();
    const targetId = `card-${slugToken(resolved.side)}-${slugToken(refId)}`;
    const el = document.getElementById(targetId);
    if (el) {
      const stickyHeight = dom.stickySubbar ? dom.stickySubbar.getBoundingClientRect().height : 0;
      const targetY = computeScrollTargetY(
        el.getBoundingClientRect().top,
        window.scrollY || window.pageYOffset || 0,
        stickyHeight,
        48,
      );
      window.scrollTo({ top: targetY, behavior: 'smooth' });
    }
    if (highlightTimer !== null) window.clearTimeout(highlightTimer);
    highlightTimer = window.setTimeout(() => {
      state.highlightedItemId = null;
      renderCardsSection();
    }, 3500);
    return;
  }

  if (resolved.visibility === 'hidden' && resolved.side) {
    const ownerLabel = resolved.ownerName || `Party ${resolved.side.toUpperCase()}`;
    showRefFeedback(
      `Item ${refId} is hidden in ${ownerLabel}'s current view ("What other agents see").`,
      {
        label: `Switch ${ownerLabel} to Owner view`,
        onClick: () => {
          if (resolved.side === 'a') state.viewModeA = 'owner';
          else state.viewModeB = 'owner';
          showRefFeedback('');
          renderAll();
          handleFocusReference(refId, resolved.side);
        },
      },
    );
    return;
  }

  showRefFeedback(`Item ${refId} is hidden in this view (not present in the currently loaded cards).`);
}

function buildPartyRecord(id, role) {
  const p = state.personas.find((x) => x.id === id);
  const fromRoom =
    role === 'b' && Array.isArray(state.room?.candidates)
      ? state.room.candidates.find((c) => c.id === id)
      : null;
  return {
    id,
    role,
    kind: p?.kind || fromRoom?.kind || 'person',
    display_name: p?.display_name || fromRoom?.displayName || id,
  };
}

/**
 * Keep Negotiation, Result, Consent, Scenario, and Run picker synchronized with
 * the currently selected (Party A, Party B) pair (Point 2).
 */
async function syncSelectedPair({
  reloadCardA = false,
  reloadCardB = false,
  reloadRoom = false,
  scrollToCards = false,
} = {}) {
  const pairToken = tracker.next('pair');
  const partyAId = state.parties.a.id;
  const partyBId = state.parties.b.id;

  if (dom.scenarioSelect) {
    dom.scenarioSelect.value = deriveScenarioForPartyB(state.parties.b);
  }

  const matchingRun = findRunForPair(state.runs, partyAId, partyBId);
  if (matchingRun && matchingRun.run_id) {
    await loadSavedRun(matchingRun.run_id, {
      autoReplay: false,
      clearBanner: true,
      fromPairSync: true,
    });
    if (!tracker.isCurrent('pair', pairToken)) return;
    if (scrollToCards) {
      scrollToSection('section-cards');
    }
    return;
  }

  // No saved run for this exact pair: clear old run state, keep both cards & Party A room shortlist.
  tracker.invalidate('run');
  stopPolling();
  stopPlaybackTimer();
  state.busyNegotiating = false;
  if (dom.startBtn) dom.startBtn.disabled = false;
  showRefFeedback('');
  showBanner('');

  state.activeRunId = null;
  state.meta = null;
  state.rawResult = null;
  state.normalizedResult = null;
  state.reveal = null;
  state.consentSimulated = false;
  state.expandedRefGroups = new Set();
  state.expandedTexts = new Set();
  state.player = createPlayerState([], {
    startAtEnd: false,
    live: false,
    speed: Number(dom.playerSpeedSelect?.value || 1),
  });
  state.emptyPairNote = formatNoSavedRunNote(
    state.parties.a.display_name,
    state.parties.b.display_name,
  );
  populateRunPicker();

  const tasks = [];
  if (reloadCardA) {
    tasks.push(loadCardPair('a', partyAId));
  }
  if (reloadCardB) {
    tasks.push(loadCardPair('b', partyBId));
  }
  if (reloadRoom) {
    tasks.push(loadRoomForPartyA(partyAId));
  }
  tasks.push(loadDisclosuresForParties());

  await Promise.all(tasks);
  if (!tracker.isCurrent('pair', pairToken)) return;

  renderAll();
  if (scrollToCards) {
    scrollToSection('section-cards');
  }
}

async function selectPartyA(id) {
  if (!id) return;
  ensureOptionPresent(dom.personaASelect, id);
  state.parties.a = buildPartyRecord(id, 'a');
  await syncSelectedPair({ reloadCardA: true, reloadRoom: true });
}

async function selectPartyB(id, { scrollToCards = false } = {}) {
  if (!id) return;
  const partyB = buildPartyRecord(id, 'b');
  ensureOptionPresent(dom.personaBSelect, id, partyB.display_name);
  state.parties.b = partyB;
  await syncSelectedPair({ reloadCardB: true, scrollToCards });
}

async function handlePartyConsent(party, decision) {
  const runId = state.activeRunId;
  if (!runId) return;
  const consentToken = tracker.next('consent');
  try {
    const res = await api.submitRunConsent(runId, party, decision, {
      currentConsent: state.normalizedResult?.consent,
      cardA: state.ownerCardA,
      cardB: state.ownerCardB,
      partyAId: state.parties.a.id,
      partyBId: state.parties.b.id,
    });
    if (!tracker.isCurrent('consent', consentToken) || state.activeRunId !== runId) {
      return;
    }
    if (!state.rawResult) {
      state.rawResult = { consent: res.consent };
    } else {
      state.rawResult = { ...state.rawResult, consent: res.consent };
    }
    state.reveal = res.reveal || null;
    state.consentSimulated = Boolean(res.simulated);
    renderResultSection();
    renderConsentSection();
    if (res.simulated) {
      showBanner('Consent decision simulated in browser (static mode).', 'warning');
    }
  } catch (err) {
    if (!tracker.isCurrent('consent', consentToken)) return;
    showBanner(`Could not record consent: ${err?.message || 'unknown error'}`, 'error');
  }
}

async function handleDisclosureDecision(ownerId, requestId, decision) {
  if (!ownerId || !requestId) return;
  const token = tracker.next('disclosure-decision');
  try {
    const updated = await api.decideDisclosure(ownerId, requestId, decision);
    if (!tracker.isCurrent('disclosure-decision', token)) return;
    const updateList = (list) =>
      list.map((req) => (req.request_id === requestId ? { ...req, ...updated } : req));
    if (ownerId === state.parties.a.id) {
      state.disclosuresA = updateList(state.disclosuresA);
    }
    if (ownerId === state.parties.b.id) {
      state.disclosuresB = updateList(state.disclosuresB);
    }
    renderConsentSection();
    if (updated?.simulated) {
      showBanner(`Disclosure ${decision} simulated in browser (static mode).`, 'warning');
    }
  } catch (err) {
    if (!tracker.isCurrent('disclosure-decision', token)) return;
    showBanner(`Could not update disclosure request: ${err?.message || 'unknown error'}`, 'error');
  }
}

/* ---------------- Event Listeners ---------------- */

function bindEvents() {
  dom.transcriptToggleBtn?.addEventListener('click', () => {
    const rounds = summarizeRounds(groupEventsByRound(state.player.events, state.parties.a.id, state.parties.b.id));
    const allOpen = rounds.length > 0 && rounds.every((r) => state.openRounds.has(r.key));
    state.openRounds = allOpen ? new Set() : new Set(rounds.map((r) => r.key));
    renderTranscriptSection();
  });

  // "Build a brain from a website" (stage 0): the same code as `cb brain snapshot --site` on the local server.
  document.getElementById('snapshot-form')?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const out = document.getElementById('snapshot-result');
    const url = document.getElementById('snapshot-url')?.value || '';
    const pages = document.getElementById('snapshot-pages')?.value || '10';
    if (!out) return;
    out.innerHTML = renderSnapshotResult(null, { busy: true });
    try {
      const res = await api.buildSnapshot(url, pages);
      out.innerHTML = res.available
        ? renderSnapshotResult(res.response)
        : renderSnapshotResult(null, { unavailable: 'Building a brain needs the local server: run `uv run cb web`.' });
    } catch (err) {
      out.innerHTML = renderSnapshotResult(null, { error: `Build failed: ${err?.message || 'unknown error'}` });
    }
  });

  // Second brain: nav toggle, view switch, ask, brain picker, question text (delegated).
  dom.navBrainToggle?.addEventListener('click', () => toggleBrain());
  document.addEventListener('click', (event) => {
    const el = event.target instanceof Element ? event.target.closest('[data-brain-action]') : null;
    if (!el) return;
    const action = el.getAttribute('data-brain-action');
    if (action === 'view') {
      const v = el.getAttribute('data-view') === 'owner' ? 'owner' : 'room';
      if (v !== state.brain.view) {
        state.brain.view = v;
        state.brain.answer = null;   // an answer belongs to the view it was asked in
        renderBrainSection();
      }
    } else if (action === 'ask') {
      askBrain();
    }
  });
  document.addEventListener('change', (event) => {
    const el = event.target instanceof Element ? event.target.closest('[data-brain-field="id"]') : null;
    if (el && BRAIN_IDS.includes(el.value)) loadBrain(el.value);
  });
  document.addEventListener('input', (event) => {
    if (event.target instanceof Element && event.target.id === 'brain-question') {
      state.brain.question = event.target.value;
    }
  });

  // Attack panel pickers and text (delegated; the panel is re-rendered as a string).
  document.addEventListener('change', (event) => {
    const el = event.target instanceof Element ? event.target.closest('[data-attack-field]') : null;
    if (!el) return;
    const field = el.getAttribute('data-attack-field');
    if (field === 'victim') {
      loadAttackVictim(el.value);
    } else if (field === 'attacker') {
      state.attack.attacker = el.value;
    }
  });
  document.addEventListener('input', (event) => {
    if (event.target instanceof Element && event.target.id === 'attack-question') {
      state.attack.question = event.target.value;
    }
  });

  // Smooth step navigation that accounts for the sticky subbar height (Point 1)
  document.querySelectorAll('.step-nav__link').forEach((link) => {
    link.addEventListener('click', (event) => {
      const href = link.getAttribute('href');
      if (href && href.startsWith('#')) {
        event.preventDefault();
        scrollToSection(href.slice(1));
      }
    });
  });

  dom.runSelect?.addEventListener('change', () => {
    const runId = dom.runSelect.value;
    if (runId) {
      loadSavedRun(runId, { autoReplay: false });
    }
  });

  dom.personaASelect?.addEventListener('change', () => {
    const id = dom.personaASelect.value;
    if (id) {
      selectPartyA(id);
    }
  });

  dom.personaBSelect?.addEventListener('change', () => {
    const id = dom.personaBSelect.value;
    if (id) {
      selectPartyB(id);
    }
  });

  dom.startBtn?.addEventListener('click', () => {
    startLiveNegotiation();
  });

  dom.replayBtn?.addEventListener('click', () => {
    if (state.player.events.length > 0) {
      for (const r of summarizeRounds(groupEventsByRound(state.player.events, state.parties.a.id, state.parties.b.id))) {
        state.openRounds.add(r.key);
      }
      state.player = playerSeek(state.player, 0);
      state.player = playerPlay(state.player);
      renderTranscriptSection();
      syncPlaybackTimer();
      scrollToSection('section-negotiation');
    } else if (dom.runSelect?.value) {
      loadSavedRun(dom.runSelect.value, { autoReplay: true });
    }
  });

  dom.playerPlayBtn?.addEventListener('click', () => {
    state.player = playerPlay(state.player);
    renderTranscriptSection();
    syncPlaybackTimer();
  });

  dom.playerPauseBtn?.addEventListener('click', () => {
    state.player = playerPause(state.player);
    stopPlaybackTimer();
    renderTranscriptSection();
  });

  dom.playerBackBtn?.addEventListener('click', () => {
    stopPlaybackTimer();
    state.player = playerStepBack(state.player);
    renderTranscriptSection();
  });

  dom.playerStepBtn?.addEventListener('click', () => {
    state.player = playerStepForward(state.player);
    renderTranscriptSection();
    if (!state.player.playing) stopPlaybackTimer();
  });

  dom.playerSpeedSelect?.addEventListener('change', () => {
    state.player = playerSetSpeed(state.player, Number(dom.playerSpeedSelect.value));
    if (state.player.playing) {
      syncPlaybackTimer();
    }
  });

  dom.playerRange?.addEventListener('input', () => {
    state.player = playerSeek(state.player, Number(dom.playerRange.value));
    renderTranscriptSection();
    if (!state.player.playing) stopPlaybackTimer();
  });

  // Delegated clicks for room, cards, transcript, result, and consent buttons
  document.addEventListener('click', (event) => {
    const btn = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!btn) return;
    const action = btn.getAttribute('data-action');

    if (action === 'select-room-candidate') {
      const candidateId = btn.getAttribute('data-candidate-id');
      if (candidateId) {
        selectPartyB(candidateId, { scrollToCards: true });
      }
      return;
    }

    if (action === 'toggle-view') {
      const side = btn.getAttribute('data-side');
      const mode = btn.getAttribute('data-mode');
      if (side === 'a' && (mode === 'owner' || mode === 'public')) {
        state.viewModeA = mode;
        renderAll();
      } else if (side === 'b' && (mode === 'owner' || mode === 'public')) {
        state.viewModeB = mode;
        renderAll();
      }
      return;
    }

    if (action === 'toggle-view-all') {
      const mode = btn.getAttribute('data-mode');
      if (mode === 'owner' || mode === 'public') {
        state.viewModeA = mode;
        state.viewModeB = mode;
        renderAll();
      }
      return;
    }

    if (action === 'toggle-card-section') {
      const key = btn.getAttribute('data-section-key');
      if (key) {
        if (state.expandedSections.has(key)) state.expandedSections.delete(key);
        else state.expandedSections.add(key);
        renderCardsSection();
      }
      return;
    }

    if (action === 'toggle-result-more') {
      const key = btn.getAttribute('data-more-key');
      if (key) {
        if (state.expandedMore.has(key)) state.expandedMore.delete(key);
        else state.expandedMore.add(key);
        renderResultSection();
      }
      return;
    }

    if (action === 'toggle-round') {
      const key = btn.getAttribute('data-round-key');
      if (key) {
        if (state.openRounds.has(key)) state.openRounds.delete(key);
        else state.openRounds.add(key);
        renderTranscriptSection();
      }
      return;
    }

    if (action === 'attack-preset') {
      const preset = ATTACK_PRESETS.find((p) => p.id === btn.getAttribute('data-preset-id'));
      const textEl = document.getElementById('attack-question');
      if (preset && textEl) {
        textEl.value = preset.text;
        state.attack.question = preset.text;
        textEl.focus();
      }
      return;
    }

    if (action === 'attack-run') {
      runAttack();
      return;
    }

    if (action === 'attack-example') {
      const idx = Number(btn.getAttribute('data-example-index'));
      const ex = state.attack.examples[idx];
      if (ex) {
        state.attack.exampleIndex = idx;
        state.attack.response = ex.response;
        state.attack.recorded = true;
        renderAttackSection();
      }
      return;
    }

    if (action === 'toggle-refs') {
      const groupKey = btn.getAttribute('data-ref-group');
      if (groupKey) {
        if (state.expandedRefGroups.has(groupKey)) {
          state.expandedRefGroups.delete(groupKey);
        } else {
          state.expandedRefGroups.add(groupKey);
        }
        renderTranscriptSection();
        renderResultSection();
      }
      return;
    }

    if (action === 'toggle-text') {
      const textKey = btn.getAttribute('data-text-key');
      if (textKey) {
        if (state.expandedTexts.has(textKey)) {
          state.expandedTexts.delete(textKey);
        } else {
          state.expandedTexts.add(textKey);
        }
        renderTranscriptSection();
      }
      return;
    }

    if (action === 'focus-ref') {
      const refId = btn.getAttribute('data-ref-id');
      const side = btn.getAttribute('data-side');
      handleFocusReference(refId, side || null);
      return;
    }

    if (action === 'party-consent') {
      const party = btn.getAttribute('data-party');
      const decision = btn.getAttribute('data-decision');
      if ((party === 'a' || party === 'b') && (decision === 'confirmed' || decision === 'declined')) {
        handlePartyConsent(party, decision);
      }
      return;
    }

    if (action === 'disclosure-decision') {
      const ownerId = btn.getAttribute('data-owner');
      const requestId = btn.getAttribute('data-request-id');
      const decision = btn.getAttribute('data-decision');
      if (ownerId && requestId && (decision === 'approved' || decision === 'denied')) {
        handleDisclosureDecision(ownerId, requestId, decision);
      }
    }
  });
}

async function init() {
  bindEvents();
  applySettingsToUi(null);
  updateModeIndicator(api.isStatic(), api.getFallbackReason());

  try {
    const [personasRes, runsRes] = await Promise.allSettled([
      api.getPersonas(),
      api.getRuns(),
    ]);

    if (personasRes.status === 'fulfilled' && Array.isArray(personasRes.value)) {
      state.personas = personasRes.value;
    }
    if (runsRes.status === 'fulfilled' && Array.isArray(runsRes.value)) {
      state.runs = runsRes.value;
    }

    // Fetch optional settings after live/static mode has settled
    const settingsVal = await api.getSettings();
    if (settingsVal) {
      applySettingsToUi(settingsVal);
    }

    if (personasRes.status === 'rejected' && runsRes.status === 'rejected') {
      if (dom.modePill) {
        dom.modePill.textContent = 'Offline (no data)';
        dom.modePill.className = 'mode-pill mode-pill--static';
      }
    } else {
      updateModeIndicator(api.isStatic(), api.getFallbackReason());
    }

    populatePersonaPickers();
    populateRunPicker();
    initAttackPanel().catch(() => {
      state.attack.available = false;
      renderAttackSection();
    });

    if (state.runs.length > 0 && state.runs[0]?.run_id) {
      await loadSavedRun(state.runs[0].run_id, { autoReplay: false, clearBanner: false });
      populateRunPicker();
    } else if (state.personas.length >= 2) {
      state.parties.a = { ...state.personas[0], role: 'a' };
      state.parties.b = { ...state.personas[1], role: 'b' };
      await Promise.all([
        loadCardPair('a', state.parties.a.id),
        loadCardPair('b', state.parties.b.id),
        loadDisclosuresForParties(),
        loadRoomForPartyA(state.parties.a.id),
      ]);
      renderAll();
    } else {
      showBanner(
        'No local API or static sample data found. Run `cb web` or export static samples into `web/sample/api/`.',
        'warning',
      );
      renderAll();
    }
  } catch (err) {
    showBanner(`Initialization failed: ${err?.message || 'unknown error'}`, 'error');
    renderAll();
  }
}

init();
