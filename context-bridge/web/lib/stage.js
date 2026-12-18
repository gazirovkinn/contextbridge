/**
 * Stage layout helpers (round 3, DESIGN 18 / IMPROVE should 7): collapsed defaults,
 * round summaries for the transcript, jump targets for evidence chips, and the
 * facts the designed non-match shows. Pure functions, no DOM.
 */

import { computePublicView } from './cards.js';

/** Defaults the page starts with. Cards show the first N entries per section; transcript rounds start closed. */
export const STAGE_DEFAULTS = Object.freeze({
  cardSectionLimit: 2,
  resultListLimit: 2,
  transcriptRoundsOpen: false,
});

/** Key used in the expanded-sections set. */
export function sectionKey(side, section) {
  return `${side}:${section || 'other'}`;
}

/** Key used in the open-rounds set. */
export function roundKey(round) {
  return `round-${Number.isFinite(Number(round)) ? Number(round) : 0}`;
}

/**
 * One summary per transcript round: "Round 1 · 6 events · 4 model calls".
 * @param {Array<{round:number,title?:string,events?:Array<object>}>} groupedRounds
 */
export function summarizeRounds(groupedRounds) {
  const groups = Array.isArray(groupedRounds) ? groupedRounds : [];
  return groups
    .filter((g) => g && typeof g === 'object')
    .map((g) => {
      const events = Array.isArray(g.events) ? g.events.filter((e) => e && typeof e === 'object') : [];
      const modelCalls = events.filter((e) => e.call && typeof e.call === 'object').length;
      const round = Number.isFinite(Number(g.round)) ? Number(g.round) : 0;
      const title = typeof g.title === 'string' && g.title.trim() ? g.title : round === 0 ? 'Setup' : `Round ${round}`;
      return {
        round,
        key: roundKey(round),
        title,
        eventCount: events.length,
        modelCalls,
        line: `${title} · ${events.length} event${events.length === 1 ? '' : 's'} · ${modelCalls} model call${modelCalls === 1 ? '' : 's'}`,
      };
    });
}

/**
 * Find which side and section an item (or teaser) id lives in, so a chip can open it.
 * @returns {{ side: 'a'|'b', section: string, key: string }|null}
 */
export function findItemSection(refId, ctx = {}, preferredSide = null) {
  if (typeof refId !== 'string' || !refId) return null;
  const order = preferredSide === 'b' ? ['b', 'a'] : ['a', 'b'];
  for (const side of order) {
    const owner = side === 'a' ? ctx.ownerCardA : ctx.ownerCardB;
    const view = side === 'a' ? ctx.publicViewA : ctx.publicViewB;
    const pools = [
      Array.isArray(owner?.items) ? owner.items : [],
      Array.isArray(view?.items) ? view.items : [],
      Array.isArray(view?.teasers) ? view.teasers : [],
    ];
    for (const pool of pools) {
      const hit = pool.find((it) => it && it.id === refId);
      if (hit) {
        const section = typeof hit.section === 'string' && hit.section ? hit.section : 'other';
        return { side, section, key: sectionKey(side, section) };
      }
    }
  }
  return null;
}

/**
 * The line that makes the card switch legible from the back of the room, exact about teasers (GAPS row 21):
 * "The content of 12 on-request items and all 3 private items is not in what the other agent's model receives
 * (only a one-line teaser of each on-request item is)." Teasers are counted from the view, so a view without
 * teasers does not claim them.
 * @returns {string}
 */
export function formatWithheldLine(ownerCard, publicView) {
  const items = Array.isArray(ownerCard?.items) ? ownerCard.items : [];
  if (items.length === 0) return '';
  const view = publicView || computePublicView(ownerCard);
  const visibleIds = new Set((Array.isArray(view?.items) ? view.items : []).map((i) => i?.id));
  let onRequest = 0;
  let priv = 0;
  for (const it of items) {
    if (!it || visibleIds.has(it.id)) continue;
    if (it.access === 'on_request') onRequest += 1;
    else if (it.access === 'private') priv += 1;
  }
  if (onRequest === 0 && priv === 0) {
    return 'Every item on this card is public: the other agent sees all of it.';
  }
  const hiddenIds = new Set(items.filter((it) => it && it.access === 'on_request' && !visibleIds.has(it.id)).map((it) => it.id));
  const teased = (Array.isArray(view?.teasers) ? view.teasers : []).filter((t) => t && hiddenIds.has(t.id)).length;
  const reqPart = onRequest > 0 ? `${onRequest} on-request item${onRequest === 1 ? '' : 's'}` : '';
  const privPart = priv > 0 ? `${priv === 1 ? 'the' : `all ${priv}`} private item${priv === 1 ? '' : 's'}` : '';
  const subject = reqPart && privPart ? `${reqPart} and ${privPart}` : reqPart || privPart;
  let teaserNote = '';
  if (teased > 0) {
    teaserNote = teased >= onRequest
      ? ` (only a one-line teaser of each on-request item is)`
      : ` (only one-line teasers of ${teased} on-request item${teased === 1 ? '' : 's'} are)`;
  }
  return `The content of ${subject} is not in what the other agent's model receives${teaserNote}.`;
}

/**
 * Facts for the designed non-match beat.
 * @param {object} norm normalized result (kind no_match)
 * @param {{ referenceCalls?: number|null }} [opts]
 */
export function computeNoMatchFacts(norm, opts = {}) {
  const match = norm?.match && typeof norm.match === 'object' ? norm.match : {};
  const overlap = Array.isArray(match.overlapTopics) ? match.overlapTopics : [];
  const gaps = Array.isArray(match.complementaryGaps) ? match.complementaryGaps : [];
  const notConfirmed = Array.isArray(match.notConfirmed) ? match.notConfirmed : [];
  const calls = typeof norm?.stats?.modelCalls === 'number' ? norm.stats.modelCalls : null;
  const ref = typeof opts.referenceCalls === 'number' && opts.referenceCalls > 0 ? opts.referenceCalls : null;
  const uncoveredNeeds = notConfirmed.filter((l) => /nothing .* covers it/i.test(l)).length;
  const why = [];
  why.push(overlap.length === 0 ? 'No shared topics.' : `Only ${overlap.length} shared topic${overlap.length === 1 ? '' : 's'}.`);
  if (gaps.length === 0) {
    why.push(
      uncoveredNeeds > 0
        ? `Neither covers what the other is looking for (${uncoveredNeeds} need${uncoveredNeeds === 1 ? '' : 's'} checked, none covered).`
        : 'Neither covers what the other is looking for.',
    );
  }
  let costLine = '';
  if (calls !== null) {
    costLine = `${calls} model call${calls === 1 ? '' : 's'}`;
    if (ref !== null && ref > calls) {
      costLine += ` instead of ${ref} for a full match (stopped early)`;
    }
  }
  return { why, costLine, calls, referenceCalls: ref };
}
