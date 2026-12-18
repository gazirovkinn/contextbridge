/**
 * Pure consent & disclosure queue state logic.
 * Implements DESIGN.md section 7 without any DOM dependencies.
 */

const VALID_PARTY_STATUSES = new Set(['pending', 'confirmed', 'declined']);
const VALID_DISCLOSURE_STATUSES = new Set(['pending', 'approved', 'denied', 'expired']);

/**
 * Derive aggregate consent state from party A and party B statuses.
 * - Any decline => 'closed'
 * - Both confirmed => 'confirmed'
 * - Otherwise => 'awaiting'
 *
 * @param {string} statusA
 * @param {string} statusB
 * @returns {'awaiting'|'confirmed'|'closed'}
 */
export function deriveConsentState(statusA, statusB) {
  if (statusA === 'declined' || statusB === 'declined') {
    return 'closed';
  }
  if (statusA === 'confirmed' && statusB === 'confirmed') {
    return 'confirmed';
  }
  return 'awaiting';
}

/**
 * Normalize a consent block from result.json or API response.
 * @param {object|null|undefined} rawConsent
 */
export function normalizeConsent(rawConsent) {
  const rawA = rawConsent?.a || {};
  const rawB = rawConsent?.b || {};
  const statusA = VALID_PARTY_STATUSES.has(rawA.status) ? rawA.status : 'pending';
  const statusB = VALID_PARTY_STATUSES.has(rawB.status) ? rawB.status : 'pending';
  const state = deriveConsentState(statusA, statusB);

  return {
    a: {
      status: statusA,
      at: typeof rawA.at === 'string' ? rawA.at : null,
    },
    b: {
      status: statusB,
      at: typeof rawB.at === 'string' ? rawB.at : null,
    },
    state,
  };
}

/**
 * Apply a party's confirm/decline decision to the consent state.
 * Immutable: returns a new consent object.
 *
 * @param {object|null|undefined} currentConsent
 * @param {'a'|'b'} party
 * @param {'confirmed'|'declined'} decision
 * @param {string} [timestamp]
 */
export function applyPartyConsent(currentConsent, party, decision, timestamp = new Date().toISOString()) {
  if (party !== 'a' && party !== 'b') {
    throw new Error(`Invalid party: ${String(party)}`);
  }
  if (decision !== 'confirmed' && decision !== 'declined') {
    throw new Error(`Invalid decision: ${String(decision)}`);
  }

  const base = normalizeConsent(currentConsent);
  const nextA = party === 'a' ? { status: decision, at: timestamp } : { ...base.a };
  const nextB = party === 'b' ? { status: decision, at: timestamp } : { ...base.b };

  return {
    a: nextA,
    b: nextB,
    state: deriveConsentState(nextA.status, nextB.status),
  };
}

/**
 * True ONLY when both parties have confirmed the match.
 * @param {object|null|undefined} consent
 * @returns {boolean}
 */
export function canReveal(consent) {
  if (!consent || typeof consent !== 'object') {
    return false;
  }
  return (
    consent.state === 'confirmed' &&
    consent.a?.status === 'confirmed' &&
    consent.b?.status === 'confirmed'
  );
}

/**
 * Build a simulated reveal payload (used only in static mode after both parties confirm).
 * Strictly excludes any item with access === 'private'.
 *
 * @param {object|null|undefined} cardA
 * @param {object|null|undefined} cardB
 */
export function buildSimulatedReveal(cardA, cardB) {
  const extractPartyReveal = (card, fallbackLabel) => {
    const owner = card?.owner || {};
    const items = Array.isArray(card?.items) ? card.items : [];
    const contactObj = owner.contact;
    let contact = null;
    if (typeof contactObj === 'string' && contactObj.trim()) {
      contact = contactObj;
    } else if (contactObj && typeof contactObj.value === 'string' && contactObj.access !== 'private') {
      contact = contactObj.value;
    }

    const revealedItems = items
      .filter((it) => it && it.access !== 'private' && it.reveal_on_match === true)
      .map((it) => ({
        id: it.id,
        section: it.section,
        title: it.title,
        summary: it.summary || '',
      }));

    return {
      owner_id: owner.id || null,
      display_name: owner.display_name || fallbackLabel,
      contact,
      items: revealedItems,
    };
  };

  return {
    simulated: true,
    a: extractPartyReveal(cardA, 'Party A'),
    b: extractPartyReveal(cardB, 'Party B'),
  };
}

/**
 * Normalize a list of disclosure requests from `/api/consent/{owner_id}`.
 * @param {unknown} rawList
 * @returns {Array<object>}
 */
export function normalizeDisclosureRequests(rawList) {
  if (!Array.isArray(rawList)) {
    return [];
  }
  return rawList
    .filter((req) => req && typeof req === 'object')
    .map((req) => ({
      request_id: typeof req.request_id === 'string' ? req.request_id : 'req_unknown',
      ts: typeof req.ts === 'string' ? req.ts : null,
      owner_id: typeof req.owner_id === 'string' ? req.owner_id : '',
      requester_id: typeof req.requester_id === 'string' ? req.requester_id : 'unknown',
      item_ids: Array.isArray(req.item_ids) ? req.item_ids.filter((id) => typeof id === 'string') : [],
      reason: typeof req.reason === 'string' ? req.reason : '',
      status: VALID_DISCLOSURE_STATUSES.has(req.status) ? req.status : 'pending',
      decided_at: typeof req.decided_at === 'string' ? req.decided_at : null,
      decided_by: req.decided_by ?? null,
      run_id: typeof req.run_id === 'string' ? req.run_id : null,
      simulated: Boolean(req.simulated),
    }));
}

/**
 * Filter pending disclosure requests.
 * @param {Array<object>} requests
 */
export function getPendingDisclosureRequests(requests) {
  return normalizeDisclosureRequests(requests).filter((req) => req.status === 'pending');
}

/**
 * Apply an owner decision ('approved' | 'denied') to a disclosure request in a list.
 * Returns { requests, updated }.
 *
 * @param {Array<object>} requests
 * @param {string} requestId
 * @param {'approved'|'denied'} decision
 * @param {string} [timestamp]
 * @param {boolean} [simulated]
 */
export function applyDisclosureDecision(
  requests,
  requestId,
  decision,
  timestamp = new Date().toISOString(),
  simulated = false,
) {
  if (decision !== 'approved' && decision !== 'denied') {
    throw new Error(`Invalid disclosure decision: ${String(decision)}`);
  }
  const normalized = normalizeDisclosureRequests(requests);
  let updated = null;
  const nextRequests = normalized.map((req) => {
    if (req.request_id !== requestId) {
      return req;
    }
    updated = {
      ...req,
      status: decision,
      decided_at: timestamp,
      decided_by: 'owner',
      simulated: simulated || req.simulated,
    };
    return updated;
  });

  return { requests: nextRequests, updated };
}
