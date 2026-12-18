/**
 * Pure normalization for the "Who in the room fits?" shortlist endpoint
 * (GET /api/room/{id}?top=3, static sample/api/room/{id}.json; DESIGN 16.5).
 * Zero DOM dependencies.
 */

const VERDICT_LABELS = {
  strong: 'Strong match',
  possible: 'Possible match',
  no_match: 'No match',
};

/**
 * Normalize a room shortlist payload. Returns null if absent or missing candidates.
 * @param {unknown} raw
 */
export function normalizeRoomShortlist(raw) {
  if (!raw || typeof raw !== 'object' || !Array.isArray(raw.candidates)) {
    return null;
  }

  const candidates = raw.candidates
    .filter((c) => c && typeof c === 'object' && typeof c.id === 'string' && c.id.trim())
    .map((c) => {
      const verdict = typeof c.verdict === 'string' && VERDICT_LABELS[c.verdict] ? c.verdict : 'unknown';
      const sp = c.score_parts && typeof c.score_parts === 'object' ? c.score_parts : {};
      return {
        id: c.id.trim(),
        displayName: typeof c.display_name === 'string' && c.display_name.trim() ? c.display_name : c.id.trim(),
        kind: typeof c.kind === 'string' && c.kind.trim() ? c.kind : 'person',
        score: typeof c.score === 'number' && Number.isFinite(c.score) ? c.score : null,
        verdict,
        verdictLabel: VERDICT_LABELS[verdict] || (typeof c.verdict === 'string' ? c.verdict : 'Candidate'),
        scoreParts: {
          overlap: typeof sp.overlap === 'number' ? sp.overlap : null,
          complementarity: typeof sp.complementarity === 'number' ? sp.complementarity : null,
        },
        overlapTopics: Array.isArray(c.overlap_topics)
          ? c.overlap_topics.filter((t) => typeof t === 'string' && t.trim())
          : [],
        coversMyNeeds: Array.isArray(c.covers_my_needs)
          ? c.covers_my_needs.filter((t) => typeof t === 'string' && t.trim())
          : [],
        iCoverTheirNeeds: Array.isArray(c.i_cover_their_needs)
          ? c.i_cover_their_needs.filter((t) => typeof t === 'string' && t.trim())
          : [],
      };
    });

  return {
    me: typeof raw.me === 'string' ? raw.me : '',
    seed: typeof raw.seed === 'number' && Number.isFinite(raw.seed) ? raw.seed : null,
    method: typeof raw.method === 'string' ? raw.method : '',
    candidates,
  };
}
