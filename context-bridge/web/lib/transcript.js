/**
 * Pure logic for negotiation transcript parsing, round/lane grouping,
 * and step/play/pause/seek/live player state machine.
 */

export const ROUND_META = {
  0: {
    title: 'Setup',
    question: 'Sharing public views',
  },
  1: {
    title: 'Round 1 · Overlap',
    question: 'What do we have in common?',
  },
  2: {
    title: 'Round 2 · Gaps',
    question: 'What is missing?',
  },
  3: {
    title: 'Round 3 · Project',
    question: 'What could we build together?',
  },
};

export const EVENT_TYPE_META = {
  public_card: { label: 'Public view', tone: 'info' },
  question: { label: 'Question', tone: 'question' },
  answer: { label: 'Answer', tone: 'answer' },
  disclosure_request: { label: 'Disclosure request', tone: 'amber' },
  disclosure_decision: { label: 'Disclosure decision', tone: 'decision' },
  tool_call: { label: 'Tool call', tone: 'tool' },
  tool_result: { label: 'Tool result', tone: 'tool-result' },
  score: { label: 'Score', tone: 'score' },
  result: { label: 'Result', tone: 'result' },
  consent: { label: 'Consent', tone: 'consent' },
  note: { label: 'Note', tone: 'neutral' },
  error: { label: 'Error', tone: 'error' },
};

export const ALLOWED_SPEEDS = [0.5, 1, 2, 4];

/**
 * Parse a JSONL string into an array of transcript event objects.
 * Malformed or empty lines are skipped safely.
 * @param {string} text
 * @returns {Array<object>}
 */
export function parseTranscriptJsonl(text) {
  if (typeof text !== 'string' || !text.trim()) {
    return [];
  }
  const events = [];
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    try {
      const parsed = JSON.parse(line);
      if (parsed && typeof parsed === 'object') {
        events.push(parsed);
      }
    } catch {
      // Ignore malformed lines rather than crashing the page.
    }
  }
  return events;
}

/**
 * Return display metadata for an event type, with a safe fallback for unknown types.
 * @param {string} type
 */
export function getEventTypeMeta(type) {
  if (type && EVENT_TYPE_META[type]) {
    return EVENT_TYPE_META[type];
  }
  const label = typeof type === 'string' && type.trim()
    ? type.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase())
    : 'Event';
  return { label, tone: 'neutral' };
}

/**
 * Return round header metadata for a round index.
 * @param {number} round
 */
export function getRoundMeta(round) {
  const num = Number.isFinite(Number(round)) ? Number(round) : 0;
  if (ROUND_META[num]) {
    return { round: num, ...ROUND_META[num] };
  }
  return {
    round: num,
    title: `Round ${num}`,
    question: '',
  };
}

/**
 * Classify a transcript event into one of the three timeline lanes:
 * - agent A -> left
 * - matchmaker -> center
 * - agent B -> right
 * - system, owner:*, service:*, or unknown -> center line (isCenterLine: true)
 *
 * @param {object} event
 * @param {string|null|undefined} partyAId
 * @param {string|null|undefined} partyBId
 * @returns {{ lane: 'left'|'center'|'right', isCenterLine: boolean, actorKind: string }}
 */
export function classifyEventLane(event, partyAId, partyBId) {
  const from = typeof event?.from === 'string' ? event.from : 'system';

  if (partyAId && from === `agent:${partyAId}`) {
    return { lane: 'left', isCenterLine: false, actorKind: 'agent_a' };
  }
  if (partyBId && from === `agent:${partyBId}`) {
    return { lane: 'right', isCenterLine: false, actorKind: 'agent_b' };
  }
  if (from === 'matchmaker') {
    return { lane: 'center', isCenterLine: false, actorKind: 'matchmaker' };
  }
  if (from === 'system') {
    return { lane: 'center', isCenterLine: true, actorKind: 'system' };
  }
  if (from.startsWith('owner:')) {
    return { lane: 'center', isCenterLine: true, actorKind: 'owner' };
  }
  if (from.startsWith('service:')) {
    return { lane: 'center', isCenterLine: true, actorKind: 'service' };
  }
  if (from.startsWith('agent:')) {
    // Fallback if party IDs were not yet resolved: first seen agent goes left if unknown.
    return { lane: 'center', isCenterLine: true, actorKind: 'agent_other' };
  }
  return { lane: 'center', isCenterLine: true, actorKind: 'unknown' };
}

/**
 * Group transcript events into consecutive round blocks, annotating each event
 * with its lane and center-line classification.
 *
 * @param {Array<object>} events
 * @param {string|null|undefined} partyAId
 * @param {string|null|undefined} partyBId
 * @returns {Array<{ round: number, title: string, question: string, events: Array<object> }>}
 */
export function groupEventsByRound(events, partyAId, partyBId) {
  if (!Array.isArray(events) || events.length === 0) {
    return [];
  }

  const groups = [];
  for (const ev of events) {
    if (!ev || typeof ev !== 'object') continue;
    const roundNum = Number.isFinite(Number(ev.round)) ? Number(ev.round) : 0;
    const laneInfo = classifyEventLane(ev, partyAId, partyBId);
    const annotated = {
      ...ev,
      round: roundNum,
      lane: laneInfo.lane,
      isCenterLine: laneInfo.isCenterLine,
      actorKind: laneInfo.actorKind,
    };

    const lastGroup = groups[groups.length - 1];
    if (!lastGroup || lastGroup.round !== roundNum) {
      const meta = getRoundMeta(roundNum);
      groups.push({
        round: meta.round,
        title: meta.title,
        question: meta.question,
        events: [annotated],
      });
    } else {
      lastGroup.events.push(annotated);
    }
  }
  return groups;
}

/**
 * Format a compact display label for a transcript actor string (e.g. "agent:nora").
 * @param {string} actor
 * @param {{ a?: { id?: string, display_name?: string }, b?: { id?: string, display_name?: string } }} [parties]
 */
export function formatActorLabel(actor, parties = {}) {
  if (!actor || typeof actor !== 'string') {
    return 'System';
  }
  if (actor === 'matchmaker') return 'Matchmaker';
  if (actor === 'system') return 'System';
  if (actor === 'all') return 'All';

  const colonIdx = actor.indexOf(':');
  if (colonIdx === -1) {
    return actor;
  }
  const prefix = actor.slice(0, colonIdx);
  const id = actor.slice(colonIdx + 1);
  const nameA = parties?.a?.id === id ? (parties.a.display_name || id) : null;
  const nameB = parties?.b?.id === id ? (parties.b.display_name || id) : null;
  const shortName = (nameA || nameB || id).replace(/\s*\(fictional\)\s*/i, '');

  if (prefix === 'agent') return `${shortName}'s agent`;
  if (prefix === 'owner') return `${shortName} (owner)`;
  if (prefix === 'service') return `${shortName} (service)`;
  return `${prefix}:${shortName}`;
}

/* ---------------- Player State Machine ---------------- */

/**
 * Create an initial transcript player state.
 * @param {Array<object>} [events]
 * @param {{ startAtEnd?: boolean, live?: boolean, speed?: number }} [options]
 */
export function createPlayerState(events = [], options = {}) {
  const safeEvents = Array.isArray(events) ? [...events] : [];
  const { startAtEnd = false, live = false, speed = 1 } = options;
  const validSpeed = ALLOWED_SPEEDS.includes(speed) ? speed : 1;
  return {
    events: safeEvents,
    position: startAtEnd ? safeEvents.length : 0,
    playing: false,
    speed: validSpeed,
    live: Boolean(live),
    done: !live,
    followLive: Boolean(live),
  };
}

/**
 * Start or resume playback. If already at the end of a completed run, restarts from 0.
 * @param {object} state
 */
export function playerPlay(state) {
  if (!state || state.events.length === 0) {
    return { ...state, playing: false };
  }
  const atEnd = state.position >= state.events.length;
  if (atEnd && state.done) {
    return {
      ...state,
      position: 0,
      playing: true,
      followLive: state.live,
    };
  }
  return {
    ...state,
    playing: true,
    followLive: state.live && atEnd,
  };
}

/**
 * Pause playback.
 * @param {object} state
 */
export function playerPause(state) {
  return {
    ...state,
    playing: false,
    followLive: false,
  };
}

/**
 * Step forward by one event.
 * @param {object} state
 */
export function playerStepForward(state) {
  const nextPos = Math.min(state.events.length, state.position + 1);
  const reachedEnd = nextPos >= state.events.length;
  return {
    ...state,
    position: nextPos,
    playing: reachedEnd && state.done ? false : state.playing,
    followLive: state.live && reachedEnd,
  };
}

/**
 * Step backward by one event (pauses playback).
 * @param {object} state
 */
export function playerStepBack(state) {
  const nextPos = Math.max(0, state.position - 1);
  return {
    ...state,
    position: nextPos,
    playing: false,
    followLive: false,
  };
}

/**
 * Seek to a specific visible event count (0..events.length).
 * @param {object} state
 * @param {number} targetPosition
 */
export function playerSeek(state, targetPosition) {
  const num = Number.isFinite(Number(targetPosition)) ? Math.round(Number(targetPosition)) : 0;
  const clamped = Math.max(0, Math.min(state.events.length, num));
  const atEnd = clamped >= state.events.length;
  return {
    ...state,
    position: clamped,
    playing: atEnd && state.done ? false : state.playing,
    followLive: state.live && atEnd,
  };
}

/**
 * Update playback speed multiplier.
 * @param {object} state
 * @param {number} speed
 */
export function playerSetSpeed(state, speed) {
  const n = Number(speed);
  const validSpeed = Number.isFinite(n) && n > 0 ? n : 1;
  return {
    ...state,
    speed: validSpeed,
  };
}

/**
 * Advance the player by one timer tick while playing.
 * Stops cleanly once it reaches the end of a completed run.
 * @param {object} state
 */
export function playerTick(state) {
  if (!state.playing) {
    return state;
  }
  if (state.position < state.events.length) {
    const nextPos = state.position + 1;
    const reachedEnd = nextPos >= state.events.length;
    return {
      ...state,
      position: nextPos,
      playing: reachedEnd && state.done ? false : true,
    };
  }
  if (state.done) {
    return {
      ...state,
      playing: false,
    };
  }
  return state;
}

/**
 * Append incoming live events (deduplicating by seq) and update done state.
 * When live and following, new events become visible immediately as they arrive.
 *
 * @param {object} state
 * @param {Array<object>} incomingEvents
 * @param {{ done?: boolean }} [options]
 */
export function playerAppendEvents(state, incomingEvents, options = {}) {
  const incoming = Array.isArray(incomingEvents) ? incomingEvents : [];
  const seenSeq = new Set(
    state.events
      .map((ev) => (ev && typeof ev.seq === 'number' ? ev.seq : null))
      .filter((s) => s !== null),
  );

  const merged = [...state.events];
  for (const ev of incoming) {
    if (!ev || typeof ev !== 'object') continue;
    if (typeof ev.seq === 'number') {
      if (seenSeq.has(ev.seq)) continue;
      seenSeq.add(ev.seq);
    }
    merged.push(ev);
  }

  merged.sort((a, b) => {
    const sa = typeof a?.seq === 'number' ? a.seq : Number.MAX_SAFE_INTEGER;
    const sb = typeof b?.seq === 'number' ? b.seq : Number.MAX_SAFE_INTEGER;
    return sa - sb;
  });

  const nextDone = typeof options.done === 'boolean' ? options.done : state.done;
  const wasAtEnd = state.position >= state.events.length;
  const shouldFollow = state.followLive || (state.live && wasAtEnd);
  const nextPosition = shouldFollow ? merged.length : state.position;
  const nextPlaying = nextDone && nextPosition >= merged.length ? false : state.playing;

  return {
    ...state,
    events: merged,
    position: nextPosition,
    done: nextDone,
    live: !nextDone && state.live,
    playing: nextPlaying,
    followLive: !nextDone && shouldFollow,
  };
}

/**
 * Return the slice of events currently visible according to player position.
 * @param {object} state
 * @returns {Array<object>}
 */
export function getVisibleEvents(state) {
  if (!state || !Array.isArray(state.events)) {
    return [];
  }
  return state.events.slice(0, Math.max(0, state.position));
}

/**
 * Compute timer interval in milliseconds for a playback speed.
 * @param {number} speed
 * @returns {number}
 */
export function getStepIntervalMs(speed) {
  const n = Number(speed);
  const safeSpeed = Number.isFinite(n) && n > 0 ? n : 1;
  return Math.max(150, Math.round(900 / safeSpeed));
}

/**
 * Return the highest event seq seen so far, or -1 if none.
 * Used for polling `/api/runs/{run_id}/events?after={seq}`.
 * @param {Array<object>} events
 * @returns {number}
 */
export function getLastEventSeq(events) {
  if (!Array.isArray(events) || events.length === 0) {
    return -1;
  }
  let maxSeq = -1;
  for (const ev of events) {
    if (typeof ev?.seq === 'number' && ev.seq > maxSeq) {
      maxSeq = ev.seq;
    }
  }
  return maxSeq;
}

/**
 * Extract normalized prompt-injection flags from a transcript event (DESIGN 16.3).
 * Checks `event.data.flags`, falling back to `event.data.answer.basis.flags`.
 *
 * @param {object|null|undefined} event
 * @returns {Array<{ kind: string, match: string, start: number|null, end: number|null }>}
 */
export function extractEventFlags(event) {
  const rawList = Array.isArray(event?.data?.flags)
    ? event.data.flags
    : Array.isArray(event?.data?.answer?.basis?.flags)
      ? event.data.answer.basis.flags
      : [];

  return rawList
    .filter((f) => f && typeof f === 'object' && typeof f.kind === 'string' && f.kind.trim())
    .map((f) => ({
      kind: f.kind.trim(),
      match: typeof f.match === 'string' ? f.match : '',
      start: typeof f.start === 'number' && Number.isFinite(f.start) ? f.start : null,
      end: typeof f.end === 'number' && Number.isFinite(f.end) ? f.end : null,
    }));
}

/**
 * Decide whether a transcript event's body text should be clamped to ~4 lines
 * with a "more" toggle for stage readability.
 *
 * @param {unknown} text
 * @param {number} [maxChars]
 * @param {number} [maxLines]
 * @returns {boolean}
 */
export function shouldClampText(text, maxChars = 240, maxLines = 4) {
  if (typeof text !== 'string') {
    return false;
  }
  if (text.length > maxChars) {
    return true;
  }
  const lineCount = text.split(/\r?\n/).length;
  return lineCount > maxLines;
}
