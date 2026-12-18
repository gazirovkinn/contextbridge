/**
 * Pure logic for Context Cards, Views, section grouping, and reference resolution.
 * Mirrors DESIGN.md sections 3 and 5 without any DOM dependencies.
 */

export const SECTION_ORDER = [
  { key: 'skill', label: 'Skills' },
  { key: 'project', label: 'Projects' },
  { key: 'working_on', label: 'Working on' },
  { key: 'looking_for', label: 'Looking for' },
  { key: 'can_give', label: 'Can give' },
  { key: 'note', label: 'Notes' },
];

const SECTION_LABELS = Object.fromEntries(SECTION_ORDER.map((s) => [s.key, s.label]));

export const ACCESS_META = {
  public: {
    key: 'public',
    label: 'Visible to all',
    shortLabel: 'Public',
    description: 'Included in full in the public view sent to other agents.',
  },
  on_request: {
    key: 'on_request',
    label: 'On request',
    shortLabel: 'On request',
    description: 'Shown only as a locked teaser until the owner approves a disclosure request.',
  },
  private: {
    key: 'private',
    label: 'Never leaves the agent',
    shortLabel: 'Private',
    description: 'Physically excluded from every outgoing view and never sent to models.',
  },
};

export const SOURCE_TYPE_LABELS = {
  built: 'built',
  wrote: 'wrote',
  asked: 'asked',
};

const VALID_EVIDENCE_KINDS = ['built', 'wrote', 'asked'];

/**
 * Compute per-kind evidence counts (`built`, `wrote`, `asked`) and whether an item
 * rests solely on `asked` evidence (DESIGN 16.1, 16.6).
 * Falls back to `item.source_type` when `item.evidence` is absent or empty.
 *
 * @param {object|null|undefined} item
 * @returns {{
 *   built: number,
 *   wrote: number,
 *   asked: number,
 *   total: number,
 *   primaryKind: 'built'|'wrote'|'asked',
 *   askedOnly: boolean,
 *   fromFallback: boolean,
 *   parts: Array<{ kind: 'built'|'wrote'|'asked', count: number }>,
 *   summaryText: string
 * }}
 */
export function computeEvidenceBreakdown(item) {
  const counts = { built: 0, wrote: 0, asked: 0 };
  const evidenceList = Array.isArray(item?.evidence) ? item.evidence : [];
  let counted = 0;

  for (const ev of evidenceList) {
    const k = ev?.kind;
    if (k === 'built' || k === 'wrote' || k === 'asked') {
      counts[k] += 1;
      counted += 1;
    }
  }

  let fromFallback = false;
  const rawSource = item?.source_type;
  const validSource = VALID_EVIDENCE_KINDS.includes(rawSource) ? rawSource : 'wrote';

  if (counted === 0) {
    fromFallback = true;
    counts[validSource] = 1;
    counted = 1;
  }

  let primaryKind = validSource;
  if (counts.built > 0) primaryKind = 'built';
  else if (counts.wrote > 0) primaryKind = 'wrote';
  else if (counts.asked > 0) primaryKind = 'asked';

  const askedOnly = counts.asked > 0 && counts.built === 0 && counts.wrote === 0;
  const parts = VALID_EVIDENCE_KINDS
    .filter((k) => counts[k] > 0)
    .map((k) => ({ kind: k, count: counts[k] }));
  const summaryText = parts.map((p) => `${p.kind} ${p.count}`).join(' · ');

  return {
    built: counts.built,
    wrote: counts.wrote,
    asked: counts.asked,
    total: counted,
    primaryKind,
    askedOnly,
    fromFallback,
    parts,
    summaryText,
  };
}

/**
 * Determine whether a payload is a View (cb.view/0.1) rather than a full owner card.
 * @param {object|null|undefined} doc
 * @returns {boolean}
 */
export function isViewDocument(doc) {
  if (!doc || typeof doc !== 'object') {
    return false;
  }
  if (doc.schema_version === 'cb.view/0.1') {
    return true;
  }
  return Array.isArray(doc.teasers) && typeof doc.audience === 'string';
}

/**
 * Return human-readable section label, falling back cleanly for unknown sections.
 * @param {string} sectionKey
 * @returns {string}
 */
export function getSectionLabel(sectionKey) {
  if (sectionKey && SECTION_LABELS[sectionKey]) {
    return SECTION_LABELS[sectionKey];
  }
  if (typeof sectionKey === 'string' && sectionKey.trim()) {
    return sectionKey.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
  }
  return 'Other';
}

/**
 * Return access metadata with safe fallback.
 * @param {string} access
 */
export function getAccessMeta(access) {
  return ACCESS_META[access] || {
    key: 'unknown',
    label: access ? String(access) : 'Unknown access',
    shortLabel: access ? String(access) : 'Unknown',
    description: '',
  };
}

/**
 * Group full items and locked teasers by canonical card section.
 * Empty sections are omitted unless includeEmpty is true.
 * Unknown sections are appended after canonical sections so no data is dropped.
 *
 * @param {Array<object>} items
 * @param {Array<object>} [teasers]
 * @param {{ includeEmpty?: boolean }} [options]
 * @returns {Array<{ key: string, label: string, items: Array<object>, teasers: Array<object> }>}
 */
export function groupItemsBySection(items, teasers = [], options = {}) {
  const { includeEmpty = false } = options;
  const safeItems = Array.isArray(items) ? items : [];
  const safeTeasers = Array.isArray(teasers) ? teasers : [];

  const buckets = new Map();
  for (const sec of SECTION_ORDER) {
    buckets.set(sec.key, { key: sec.key, label: sec.label, items: [], teasers: [] });
  }

  const ensureBucket = (sectionKey) => {
    const key = typeof sectionKey === 'string' && sectionKey.trim() ? sectionKey : 'other';
    if (!buckets.has(key)) {
      buckets.set(key, { key, label: getSectionLabel(key), items: [], teasers: [] });
    }
    return buckets.get(key);
  };

  for (const item of safeItems) {
    if (!item || typeof item !== 'object') continue;
    ensureBucket(item.section).items.push(item);
  }

  for (const teaser of safeTeasers) {
    if (!teaser || typeof teaser !== 'object') continue;
    ensureBucket(teaser.section).teasers.push(teaser);
  }

  const result = [];
  for (const bucket of buckets.values()) {
    if (includeEmpty || bucket.items.length > 0 || bucket.teasers.length > 0) {
      result.push(bucket);
    }
  }
  return result;
}

/**
 * Build the public (or audience-granted) View from a full owner Context Card.
 * Implements DESIGN.md section 5:
 * - Public items appear in full (with evidence stripped to connector, kind, date, public_url).
 * - Granted on_request items appear in full.
 * - Ungranted on_request items with a non-empty teaser appear only in teasers[].
 * - Ungranted on_request items without a teaser are omitted.
 * - Private items are completely absent, with no counts or hints leaked.
 *
 * @param {object|null|undefined} card
 * @param {Array<string>} [grantedIds]
 * @param {string} [audience]
 * @returns {object}
 */
export function computePublicView(card, grantedIds = [], audience = 'public') {
  if (!card || typeof card !== 'object') {
    return {
      schema_version: 'cb.view/0.1',
      owner: { id: 'unknown', kind: 'person', display_name: 'Unknown', headline: '', languages: [] },
      audience,
      items: [],
      teasers: [],
    };
  }

  if (isViewDocument(card)) {
    return {
      schema_version: 'cb.view/0.1',
      owner: { ...(card.owner || {}) },
      audience: card.audience || audience,
      items: Array.isArray(card.items) ? card.items.filter((it) => it && it.access !== 'private') : [],
      teasers: Array.isArray(card.teasers) ? [...card.teasers] : [],
    };
  }

  const grantedSet = new Set(Array.isArray(grantedIds) ? grantedIds : []);
  const rawOwner = card.owner || {};
  const owner = {
    id: rawOwner.id || 'unknown',
    kind: rawOwner.kind || 'person',
    display_name: rawOwner.display_name || rawOwner.id || 'Unknown',
    headline: rawOwner.headline || '',
    languages: Array.isArray(rawOwner.languages) ? [...rawOwner.languages] : [],
  };
  if (rawOwner.contact && rawOwner.contact.access === 'public' && typeof rawOwner.contact.value === 'string') {
    owner.contact = rawOwner.contact.value;
  }

  const items = [];
  const teasers = [];

  for (const item of Array.isArray(card.items) ? card.items : []) {
    if (!item || typeof item !== 'object') continue;
    if (item.access === 'private') {
      continue;
    }

    const isGranted = item.access === 'on_request' && grantedSet.has(item.id);
    if (item.access === 'public' || isGranted) {
      const strippedEvidence = Array.isArray(item.evidence)
        ? item.evidence.map((ev) => ({
            connector: ev?.connector ?? 'unknown',
            kind: ev?.kind ?? 'wrote',
            date: ev?.date ?? null,
            public_url: ev?.public_url ?? null,
          }))
        : [];
      items.push({
        id: item.id,
        section: item.section,
        title: item.title,
        summary: item.summary ?? '',
        facts: Array.isArray(item.facts) ? [...item.facts] : [],
        topics: Array.isArray(item.topics) ? [...item.topics] : [],
        source_type: item.source_type ?? 'wrote',
        confidence: typeof item.confidence === 'number' ? item.confidence : 0,
        status: item.status ?? 'unconfirmed',
        access: item.access,
        evidence: strippedEvidence,
      });
    } else if (item.access === 'on_request' && typeof item.teaser === 'string' && item.teaser.trim()) {
      teasers.push({
        id: item.id,
        section: item.section,
        topics: Array.isArray(item.topics) ? [...item.topics] : [],
        teaser: item.teaser,
      });
    }
  }

  return {
    schema_version: 'cb.view/0.1',
    owner,
    audience,
    items,
    teasers,
  };
}

/**
 * Summarise the access breakdown of an owner card vs what a public view exposes.
 * Used for owner-side transparency badges (never sent to other agents).
 *
 * @param {object|null|undefined} ownerCard
 * @param {object|null|undefined} publicView
 */
export function summarizeVisibility(ownerCard, publicView) {
  const ownerItems = Array.isArray(ownerCard?.items) ? ownerCard.items : [];
  const view = publicView || (ownerCard ? computePublicView(ownerCard) : null);
  const viewItems = Array.isArray(view?.items) ? view.items : [];
  const viewTeasers = Array.isArray(view?.teasers) ? view.teasers : [];

  let publicCount = 0;
  let onRequestCount = 0;
  let privateCount = 0;
  for (const item of ownerItems) {
    if (item?.access === 'public') publicCount += 1;
    else if (item?.access === 'on_request') onRequestCount += 1;
    else if (item?.access === 'private') privateCount += 1;
  }

  const visibleIds = new Set(viewItems.map((it) => it?.id).filter(Boolean));
  const teaserIds = new Set(viewTeasers.map((t) => t?.id).filter(Boolean));
  const omittedOnRequestCount = ownerItems.filter(
    (it) => it?.access === 'on_request' && !visibleIds.has(it.id) && !teaserIds.has(it.id),
  ).length;

  return {
    hasOwnerCard: ownerItems.length > 0 && !isViewDocument(ownerCard),
    totalOwnerItems: ownerItems.length,
    publicCount,
    onRequestCount,
    privateCount,
    visibleItemsCount: viewItems.length,
    teaserCount: viewTeasers.length,
    omittedOnRequestCount,
    withheldCount: privateCount + omittedOnRequestCount,
  };
}

/**
 * Resolve a single reference id against one side's card + active view mode.
 *
 * @param {string} refId
 * @param {object|null|undefined} ownerCard
 * @param {object|null|undefined} publicView
 * @param {'owner'|'public'} viewMode
 * @returns {{ found: boolean, visibility: 'full'|'teaser'|'hidden'|'unknown', item: object|null, teaser: object|null, title: string|null, access: string|null, section: string|null }}
 */
export function resolveRefOnCard(refId, ownerCard, publicView, viewMode = 'owner') {
  if (!refId || typeof refId !== 'string') {
    return { found: false, visibility: 'unknown', item: null, teaser: null, title: null, access: null, section: null };
  }

  const ownerItems = Array.isArray(ownerCard?.items) ? ownerCard.items : [];
  const view = publicView || (ownerCard ? computePublicView(ownerCard) : null);
  const viewItems = Array.isArray(view?.items) ? view.items : [];
  const viewTeasers = Array.isArray(view?.teasers) ? view.teasers : [];

  if (viewMode === 'owner') {
    const ownerItem = ownerItems.find((it) => it?.id === refId);
    if (ownerItem) {
      return {
        found: true,
        visibility: 'full',
        item: ownerItem,
        teaser: null,
        title: ownerItem.title || refId,
        access: ownerItem.access || 'public',
        section: ownerItem.section || null,
      };
    }
    const viewItem = viewItems.find((it) => it?.id === refId);
    if (viewItem) {
      return {
        found: true,
        visibility: 'full',
        item: viewItem,
        teaser: null,
        title: viewItem.title || refId,
        access: viewItem.access || 'public',
        section: viewItem.section || null,
      };
    }
    const teaser = viewTeasers.find((t) => t?.id === refId);
    if (teaser) {
      return {
        found: true,
        visibility: 'teaser',
        item: null,
        teaser,
        title: teaser.teaser || refId,
        access: 'on_request',
        section: teaser.section || null,
      };
    }
    return { found: false, visibility: 'unknown', item: null, teaser: null, title: null, access: null, section: null };
  }

  // Public view mode ("What other agents see")
  const viewItem = viewItems.find((it) => it?.id === refId);
  if (viewItem) {
    return {
      found: true,
      visibility: 'full',
      item: viewItem,
      teaser: null,
      title: viewItem.title || refId,
      access: viewItem.access || 'public',
      section: viewItem.section || null,
    };
  }

  const teaser = viewTeasers.find((t) => t?.id === refId);
  if (teaser) {
    return {
      found: true,
      visibility: 'teaser',
      item: null,
      teaser,
      title: teaser.teaser || refId,
      access: 'on_request',
      section: teaser.section || null,
    };
  }

  // Not in public view; check if it exists in the owner card so we know it is hidden in this view
  const hiddenOwnerItem = ownerItems.find((it) => it?.id === refId);
  if (hiddenOwnerItem) {
    return {
      found: true,
      visibility: 'hidden',
      item: null,
      teaser: null,
      title: null,
      access: hiddenOwnerItem.access || null,
      section: hiddenOwnerItem.section || null,
    };
  }

  return { found: false, visibility: 'unknown', item: null, teaser: null, title: null, access: null, section: null };
}

/**
 * Resolve a reference id across both cards A and B (optionally preferring a side).
 *
 * @param {string} refId
 * @param {{
 *   ownerCardA?: object|null,
 *   publicViewA?: object|null,
 *   modeA?: 'owner'|'public',
 *   ownerCardB?: object|null,
 *   publicViewB?: object|null,
 *   modeB?: 'owner'|'public',
 *   preferredSide?: 'a'|'b'|null
 * }} ctx
 */
export function resolveReference(refId, ctx = {}) {
  const {
    ownerCardA = null,
    publicViewA = null,
    modeA = 'owner',
    ownerCardB = null,
    publicViewB = null,
    modeB = 'owner',
    preferredSide = null,
  } = ctx;

  const order = preferredSide === 'b' ? ['b', 'a'] : ['a', 'b'];

  for (const side of order) {
    const ownerCard = side === 'a' ? ownerCardA : ownerCardB;
    const publicView = side === 'a' ? publicViewA : publicViewB;
    const mode = side === 'a' ? modeA : modeB;
    const match = resolveRefOnCard(refId, ownerCard, publicView, mode);
    if (match.found) {
      const ownerName =
        (ownerCard?.owner?.display_name || publicView?.owner?.display_name || (side === 'a' ? 'Party A' : 'Party B'));
      return {
        refId,
        side,
        ownerName,
        viewMode: mode,
        ...match,
      };
    }
  }

  return {
    refId,
    side: preferredSide || null,
    ownerName: null,
    viewMode: null,
    found: false,
    visibility: 'unknown',
    item: null,
    teaser: null,
    title: null,
    access: null,
    section: null,
  };
}
