/**
 * Pure helpers for matching a selected (Party A, Party B) pair against saved runs,
 * deriving scenario from Party B's kind, and formatting the empty-pair message.
 * Zero DOM dependencies.
 */

/**
 * Extract party A and party B ids from a run summary's `parties` field.
 * Handles both array shape `[{id, role}, ...]` and object shape `{a, b}`.
 *
 * @param {object|null|undefined} run
 * @returns {{ a: string|null, b: string|null }}
 */
export function extractRunPartyIds(run) {
  const parties = run?.parties;
  if (!parties || typeof parties !== 'object') {
    return { a: null, b: null };
  }

  if (Array.isArray(parties)) {
    let a = null;
    let b = null;
    for (const entry of parties) {
      if (!entry || typeof entry !== 'object' || typeof entry.id !== 'string' || !entry.id.trim()) {
        continue;
      }
      if (entry.role === 'a') {
        a = entry.id.trim();
      } else if (entry.role === 'b') {
        b = entry.id.trim();
      }
    }
    if (!a && typeof parties[0]?.id === 'string' && parties[0].id.trim()) {
      a = parties[0].id.trim();
    }
    if (!b && typeof parties[1]?.id === 'string' && parties[1].id.trim()) {
      b = parties[1].id.trim();
    }
    return { a, b };
  }

  const a = typeof parties.a === 'string' && parties.a.trim() ? parties.a.trim() : null;
  const b = typeof parties.b === 'string' && parties.b.trim() ? parties.b.trim() : null;
  return { a, b };
}

/**
 * Find the first saved run in list order that matches the exact ordered pair (partyAId, partyBId).
 * Returns null if no run matches.
 *
 * @param {Array<object>|null|undefined} runs
 * @param {string|null|undefined} partyAId
 * @param {string|null|undefined} partyBId
 * @returns {object|null}
 */
export function findRunForPair(runs, partyAId, partyBId) {
  if (!Array.isArray(runs) || !partyAId || !partyBId) {
    return null;
  }
  const targetA = String(partyAId).trim();
  const targetB = String(partyBId).trim();
  if (!targetA || !targetB) {
    return null;
  }

  for (const run of runs) {
    if (!run || typeof run !== 'object' || !run.run_id) continue;
    const ids = extractRunPartyIds(run);
    if (ids.a === targetA && ids.b === targetB) {
      return run;
    }
  }
  return null;
}

/**
 * Derive the scenario value from Party B's kind.
 * `service` -> 'service_request', anything else -> 'teammate_match'.
 *
 * @param {object|null|undefined} partyB
 * @returns {'service_request'|'teammate_match'}
 */
export function deriveScenarioForPartyB(partyB) {
  if (partyB && typeof partyB === 'object' && partyB.kind === 'service') {
    return 'service_request';
  }
  return 'teammate_match';
}

/**
 * Format the short note displayed in Negotiation and Result when no saved run
 * exists for the currently selected (A, B) pair.
 *
 * @param {string|null|undefined} nameA
 * @param {string|null|undefined} nameB
 * @returns {string}
 */
export function formatNoSavedRunNote(nameA, nameB) {
  const cleanA =
    typeof nameA === 'string' && nameA.trim()
      ? nameA.replace(/\s*\(fictional\)\s*/i, '').trim()
      : 'Party A';
  const cleanB =
    typeof nameB === 'string' && nameB.trim()
      ? nameB.replace(/\s*\(fictional\)\s*/i, '').trim()
      : 'Party B';
  return `No saved run for ${cleanA} x ${cleanB} yet. Press Start negotiation.`;
}
