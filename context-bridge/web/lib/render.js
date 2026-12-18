/**
 * Pure HTML string renderers for all sections of the ContextBridge web demo.
 * Zero DOM access; safe to import and test in Node.
 * Every string coming from cards, transcripts, results, room, or consent data is escaped.
 * Every render function is total for null, undefined, and partial inputs.
 */

import {
  escapeAttr,
  escapeHtml,
  formatDecimal,
  formatPercent,
  formatSeconds,
  formatTime,
  slugToken,
} from './escape.js';
import {
  computeEvidenceBreakdown,
  computePublicView,
  getAccessMeta,
  groupItemsBySection,
  isViewDocument,
  resolveReference,
  summarizeVisibility,
} from './cards.js';
import {
  extractEventFlags,
  formatActorLabel,
  getEventTypeMeta,
  shouldClampText,
} from './transcript.js';
import { canReveal } from './consent.js';
import {
  computeNoMatchFacts,
  formatWithheldLine,
  roundKey,
  sectionKey,
  summarizeRounds,
} from './stage.js';

const KNOWN_ACCESS = new Set(['public', 'on_request', 'private']);
const KNOWN_VERDICTS = new Set(['strong', 'possible', 'no_match']);
const KNOWN_EFFORTS = new Set(['low', 'medium', 'high']);
const KNOWN_STATUSES = new Set([
  'pending',
  'confirmed',
  'declined',
  'approved',
  'denied',
  'expired',
  'awaiting',
  'closed',
]);
const KNOWN_PARTY_STATUSES = new Set(['pending', 'confirmed', 'declined']);
const KNOWN_LANES = new Set(['left', 'center', 'right']);
const KNOWN_EVENT_HIGHLIGHTS = new Set(['disclosure_request', 'disclosure_decision', 'error']);
const KNOWN_TONES = new Set([
  'info',
  'question',
  'answer',
  'amber',
  'decision',
  'tool',
  'tool-result',
  'score',
  'result',
  'consent',
  'neutral',
  'error',
]);

function safeKnown(value, allowedSet, fallback) {
  const token = slugToken(value);
  return allowedSet.has(token) ? token : fallback;
}

function safePartyObj(raw, role, fallbackName) {
  if (raw && typeof raw === 'object') {
    const id = typeof raw.id === 'string' && raw.id.trim() ? raw.id : role;
    const displayName =
      typeof raw.display_name === 'string' && raw.display_name.trim() ? raw.display_name : id;
    return {
      id,
      role,
      kind: typeof raw.kind === 'string' && raw.kind.trim() ? raw.kind : 'person',
      display_name: displayName,
    };
  }
  return { id: role, role, kind: 'person', display_name: fallbackName };
}

function cleanDisplayName(party, fallback) {
  const raw = party?.display_name || party?.id || fallback;
  return String(raw).replace(/\s*\(fictional\)\s*/i, '');
}

/**
 * Render quiet per-kind evidence breakdown pills ("built 2 · wrote 1 · asked 3").
 * @param {{ built?: number, wrote?: number, asked?: number }|null|undefined} counts
 * @returns {string}
 */
export function renderEvidenceCountsHtml(counts) {
  if (!counts || typeof counts !== 'object') {
    return '';
  }
  const order = ['built', 'wrote', 'asked'];
  const parts = [];
  for (const kind of order) {
    const n = typeof counts[kind] === 'number' && Number.isFinite(counts[kind]) ? counts[kind] : 0;
    if (n > 0) {
      parts.push(
        `<span class="evidence-kind evidence-kind--${kind}">${kind} ${escapeHtml(n)}</span>`,
      );
    }
  }
  if (parts.length === 0) {
    return '';
  }
  return `<span class="evidence-breakdown">${parts.join('<span class="evidence-sep" aria-hidden="true"> · </span>')}</span>`;
}

/**
 * Render a single clickable reference chip resolved against the loaded cards & view modes.
 *
 * @param {string} refId
 * @param {object|null|undefined} cardsContext
 * @param {'a'|'b'|null} [preferredSide]
 */
export function renderRefChip(refId, cardsContext = {}, preferredSide = null) {
  const safeCtx = cardsContext && typeof cardsContext === 'object' ? cardsContext : {};
  const idStr = typeof refId === 'string' ? refId : String(refId ?? '');
  const resolved = resolveReference(idStr, { ...safeCtx, preferredSide });
  const safeId = escapeHtml(idStr);
  const attrId = escapeAttr(idStr);

  if (resolved.visibility === 'full') {
    const accessToken = safeKnown(resolved.access, KNOWN_ACCESS, 'public');
    const sideAttr = escapeAttr(resolved.side || '');
    const title = escapeHtml(resolved.title || idStr);
    return (
      `<button type="button" class="ref-chip ref-chip--full ref-chip--${accessToken}" ` +
      `data-action="focus-ref" data-ref-id="${attrId}" data-side="${sideAttr}" ` +
      `title="Highlight ${escapeAttr(resolved.title || idStr)} in card">` +
      `<span class="ref-chip__dot" aria-hidden="true"></span>` +
      `<span class="ref-chip__title">${title}</span>` +
      `<code class="ref-chip__id">${safeId}</code>` +
      `</button>`
    );
  }

  if (resolved.visibility === 'teaser') {
    const sideAttr = escapeAttr(resolved.side || '');
    const teaserText = escapeHtml(resolved.title || 'Locked teaser');
    return (
      `<button type="button" class="ref-chip ref-chip--teaser" ` +
      `data-action="focus-ref" data-ref-id="${attrId}" data-side="${sideAttr}" ` +
      `title="Locked on-request teaser">` +
      `<span class="ref-chip__lock" aria-hidden="true">&#128274;</span>` +
      `<span class="ref-chip__title">${teaserText}</span>` +
      `<code class="ref-chip__id">${safeId}</code>` +
      `</button>`
    );
  }

  const sideAttr = escapeAttr(resolved.side || preferredSide || '');
  return (
    `<button type="button" class="ref-chip ref-chip--hidden" ` +
    `data-action="focus-ref" data-ref-id="${attrId}" data-side="${sideAttr}" ` +
    `data-hidden="true" title="Item is not visible in the current card view">` +
    `<code class="ref-chip__id">${safeId}</code>` +
    `<span class="ref-chip__status">hidden in this view</span>` +
    `</button>`
  );
}

/**
 * Render a list of reference chips collapsed to the first `limit` (default 2)
 * plus a "+N" button to expand them for stage readability.
 *
 * @param {Array<string>} refIds
 * @param {object|null|undefined} cardsContext
 * @param {'a'|'b'|null} [preferredSide]
 * @param {{ limit?: number, expanded?: boolean, groupKey?: string }} [options]
 * @returns {string}
 */
export function renderRefChipList(refIds, cardsContext = {}, preferredSide = null, options = {}) {
  const list = Array.isArray(refIds) ? refIds.filter((r) => typeof r === 'string' && r.trim()) : [];
  if (list.length === 0) {
    return '';
  }
  const safeOpts = options && typeof options === 'object' ? options : {};
  const limit = typeof safeOpts.limit === 'number' && safeOpts.limit >= 1 ? safeOpts.limit : 2;
  const expanded = Boolean(safeOpts.expanded);
  const groupKey = typeof safeOpts.groupKey === 'string' ? safeOpts.groupKey : '';

  const needsCollapse = list.length > limit;
  const shown = !needsCollapse || expanded ? list : list.slice(0, limit);
  const hiddenCount = list.length - shown.length;

  const chipsHtml = shown.map((id) => renderRefChip(id, cardsContext, preferredSide)).join('');

  let toggleHtml = '';
  if (needsCollapse) {
    const label = expanded ? 'Show less' : `+${hiddenCount}`;
    toggleHtml =
      `<button type="button" class="ref-chip ref-chip--more" ` +
      `data-action="toggle-refs" data-ref-group="${escapeAttr(groupKey)}" ` +
      `aria-expanded="${expanded ? 'true' : 'false'}" ` +
      `title="${expanded ? 'Collapse reference chips' : `Show ${hiddenCount} more reference chips`}">` +
      `${escapeHtml(label)}` +
      `</button>`;
  }

  return chipsHtml + toggleHtml;
}

/* ---------------- Room Shortlist Renderer (DESIGN 16.5) ---------------- */

/**
 * Render the "Who in the room fits?" shortlist for Party A.
 * Returns empty string when no valid room shortlist is available.
 *
 * @param {object|null|undefined} normalizedRoom
 * @param {{ selectedPartyBId?: string|null }} [options]
 * @returns {string}
 */
export function renderRoomShortlist(normalizedRoom, options = {}) {
  if (!normalizedRoom || typeof normalizedRoom !== 'object') {
    return '';
  }
  const candidates = Array.isArray(normalizedRoom.candidates) ? normalizedRoom.candidates : [];
  if (candidates.length === 0) {
    return '';
  }

  const safeOpts = options && typeof options === 'object' ? options : {};
  const selectedId = typeof safeOpts.selectedPartyBId === 'string' ? safeOpts.selectedPartyBId : '';

  const cardsHtml = candidates
    .map((cand, idx) => {
      if (!cand || typeof cand !== 'object') return '';
      const id = typeof cand.id === 'string' ? cand.id : '';
      const name = escapeHtml(cand.displayName || id || `Candidate ${idx + 1}`);
      const kind = escapeHtml(cand.kind || 'person');
      const score = cand.score !== null && cand.score !== undefined ? String(cand.score) : '—';
      const verdictToken = safeKnown(cand.verdict, KNOWN_VERDICTS, 'possible');
      const verdictLabel = escapeHtml(cand.verdictLabel || 'Candidate');
      const isSelected = Boolean(selectedId && id && selectedId === id);
      const isSkip = verdictToken === 'no_match';

      const renderTopicGroup = (heading, topics, chipClass) => {
        const safeTopics = Array.isArray(topics) ? topics : [];
        if (safeTopics.length === 0) return '';
        return (
          `<div class="room-topics-group">` +
          `<span class="room-topics-label">${escapeHtml(heading)}</span>` +
          `<div class="topic-list">${safeTopics
            .map((t) => `<span class="topic-chip ${chipClass}">${escapeHtml(t)}</span>`)
            .join('')}</div>` +
          `</div>`
        );
      };

      return (
        `<button type="button" class="room-card${isSelected ? ' is-selected' : ''}${isSkip ? ' room-card--skip' : ''}" ` +
        `data-action="select-room-candidate" data-candidate-id="${escapeAttr(id)}" ` +
        `aria-pressed="${isSelected ? 'true' : 'false'}">` +
        `<div class="room-card__top">` +
        `<span class="room-card__rank">#${idx + 1}</span>` +
        (isSkip
          ? `<span class="skip-badge">Skip</span>`
          : `<span class="verdict-badge verdict-badge--${verdictToken}">${verdictLabel}</span>`) +
        `<span class="room-card__score">${escapeHtml(score)}</span>` +
        `</div>` +
        `<div class="room-card__identity">` +
        `<strong class="room-card__name">${name}</strong>` +
        `<span class="kind-pill">${kind}</span>` +
        `</div>` +
        renderTopicGroup('Shared topics', cand.overlapTopics, 'topic-chip--accent') +
        renderTopicGroup('Covers my needs', cand.coversMyNeeds, 'topic-chip--public') +
        renderTopicGroup('I cover their needs', cand.iCoverTheirNeeds, 'topic-chip--accent') +
        (isSkip
          ? `<span class="room-card__skip-why">No shared topics, neither covers the other's need. Do not spend your day here.</span>`
          : '') +
        `<span class="room-card__cta">${isSelected ? 'Selected as Party B' : isSkip ? 'See why (no match)' : 'Select as Party B'}</span>` +
        `</button>`
      );
    })
    .filter(Boolean)
    .join('');

  const methodLine =
    typeof normalizedRoom.method === 'string' && normalizedRoom.method.trim()
      ? `<p class="room-method">${escapeHtml(normalizedRoom.method)}` +
        (normalizedRoom.seed !== null && normalizedRoom.seed !== undefined
          ? ` <span class="muted">(seed ${escapeHtml(normalizedRoom.seed)})</span>`
          : '') +
        `</p>`
      : '';

  return (
    `<div class="room-shortlist">` +
    methodLine +
    `<div class="room-grid">${cardsHtml}</div>` +
    `</div>`
  );
}

/* ---------------- Context Card Renderers ---------------- */

/**
 * Render an A2A Agent Card when Party B is a service (no personal Context Card).
 * @param {object|null|undefined} agentCard
 * @param {{ side?: string, partyLabel?: string }} [options]
 */
export function renderServiceAgentCard(agentCard, options = {}) {
  const safeOpts = options && typeof options === 'object' ? options : {};
  const side = typeof safeOpts.side === 'string' && safeOpts.side ? safeOpts.side : 'b';
  const partyLabel = typeof safeOpts.partyLabel === 'string' && safeOpts.partyLabel ? safeOpts.partyLabel : 'Service Agent';
  const cardObj = agentCard && typeof agentCard === 'object' ? agentCard : {};

  const name = escapeHtml(cardObj.name || partyLabel);
  const desc = escapeHtml(cardObj.description || 'External service agent.');
  const version = escapeHtml(cardObj.version || '');
  const protocol = escapeHtml(cardObj.protocolVersion || '');
  const skills = Array.isArray(cardObj.skills) ? cardObj.skills : [];

  const skillsHtml = skills.length
    ? skills
        .filter((s) => s && typeof s === 'object')
        .map((skill) => {
          const sName = escapeHtml(skill.name || skill.id || 'Skill');
          const sId = escapeHtml(skill.id || '');
          const sDesc = escapeHtml(skill.description || '');
          const tags = Array.isArray(skill.tags) ? skill.tags : [];
          const examples = Array.isArray(skill.examples) ? skill.examples : [];
          return (
            `<article class="card-item card-item--public">` +
            `<div class="card-item__top">` +
            `<span class="access-pill access-pill--public">Public skill</span>` +
            (sId ? `<code class="item-id">${sId}</code>` : '') +
            `</div>` +
            `<h4 class="card-item__title">${sName}</h4>` +
            (sDesc ? `<p class="card-item__summary">${sDesc}</p>` : '') +
            (examples.length
              ? `<ul class="card-item__facts">${examples
                  .map((ex) => `<li>Example: &ldquo;${escapeHtml(ex)}&rdquo;</li>`)
                  .join('')}</ul>`
              : '') +
            (tags.length
              ? `<div class="topic-list">${tags
                  .map((t) => `<span class="topic-chip">${escapeHtml(t)}</span>`)
                  .join('')}</div>`
              : '') +
            `</article>`
          );
        })
        .join('')
    : '<p class="empty-note">No published skills listed.</p>';

  return (
    `<section class="persona-card persona-card--service" data-side="${escapeAttr(side)}">` +
    `<header class="persona-card__header">` +
    `<div class="persona-card__title-row">` +
    `<div>` +
    `<span class="role-badge">Party ${escapeHtml(side.toUpperCase())} · Service</span>` +
    `<h3 class="persona-card__name">${name}</h3>` +
    `</div>` +
    `<span class="kind-pill">A2A Agent Card</span>` +
    `</div>` +
    `<p class="persona-card__headline">${desc}</p>` +
    `<div class="persona-card__meta">` +
    (protocol ? `<span>Protocol ${protocol}</span>` : '') +
    (version ? `<span>Version ${version}</span>` : '') +
    `</div>` +
    `</header>` +
    `<div class="view-banner view-banner--public">` +
    `<strong>Published service capabilities</strong> ` +
    `<span>Declared via A2A agent card; invoked over MCP tools.</span>` +
    `</div>` +
    `<div class="card-sections">` +
    `<div class="card-section">` +
    `<h4 class="card-section__heading">Declared Skills</h4>` +
    `<div class="card-section__list">${skillsHtml}</div>` +
    `</div>` +
    `</div>` +
    `</section>`
  );
}

/**
 * Render one Context Card panel (either Owner view or "What other agents see" public view).
 *
 * @param {{
 *   side?: 'a'|'b',
 *   viewMode?: 'owner'|'public',
 *   ownerCard?: object|null,
 *   publicView?: object|null,
 *   publicViewComputedLocally?: boolean,
 *   serviceAgentCard?: object|null,
 *   highlightedItemId?: string|null,
 *   partyLabel?: string
 * }|null|undefined} params
 * @returns {string}
 */
export function renderCardPanel(params) {
  const safe = params && typeof params === 'object' ? params : {};
  const side = typeof safe.side === 'string' && safe.side ? safe.side : 'a';
  const viewMode = safe.viewMode === 'public' ? 'public' : 'owner';
  const ownerCard = safe.ownerCard && typeof safe.ownerCard === 'object' ? safe.ownerCard : null;
  const publicView = safe.publicView && typeof safe.publicView === 'object' ? safe.publicView : null;
  const publicViewComputedLocally = Boolean(safe.publicViewComputedLocally);
  const serviceAgentCard =
    safe.serviceAgentCard && typeof safe.serviceAgentCard === 'object' ? safe.serviceAgentCard : null;
  const highlightedItemId = typeof safe.highlightedItemId === 'string' ? safe.highlightedItemId : null;
  const partyLabel = typeof safe.partyLabel === 'string' ? safe.partyLabel : '';
  // Stage collapse (round 3): when sectionLimit is a number, each section shows its first N entries
  // in compact form plus a "Show all N" button; expandedSections holds `${side}:${section}` keys.
  const sectionLimit =
    typeof safe.sectionLimit === 'number' && safe.sectionLimit >= 1 ? Math.floor(safe.sectionLimit) : null;
  const expandedSections = safe.expandedSections instanceof Set ? safe.expandedSections : new Set();

  if (!ownerCard && !publicView && serviceAgentCard) {
    return renderServiceAgentCard(serviceAgentCard, { side, partyLabel });
  }

  const effectivePublicView = publicView || (ownerCard ? computePublicView(ownerCard) : null);
  const showingPublic = viewMode === 'public' || !ownerCard || isViewDocument(ownerCard);
  const activeDoc = showingPublic ? effectivePublicView : ownerCard;

  if (!activeDoc) {
    return (
      `<section class="persona-card persona-card--empty" data-side="${escapeAttr(side)}">` +
      `<header class="persona-card__header">` +
      `<span class="role-badge">Party ${escapeHtml(side.toUpperCase())}</span>` +
      `<h3 class="persona-card__name">${escapeHtml(partyLabel || `Party ${side.toUpperCase()}`)}</h3>` +
      `</header>` +
      `<div class="card-sections"><p class="empty-note">Card data is not loaded for this party.</p></div>` +
      `</section>`
    );
  }

  const owner = activeDoc.owner && typeof activeDoc.owner === 'object'
    ? activeDoc.owner
    : ownerCard?.owner && typeof ownerCard.owner === 'object'
      ? ownerCard.owner
      : {};
  const displayName = escapeHtml(owner.display_name || partyLabel || owner.id || `Party ${side.toUpperCase()}`);
  const kind = escapeHtml(owner.kind || 'person');
  const headline = escapeHtml(owner.headline || '');
  const languages = Array.isArray(owner.languages) ? owner.languages : [];
  const summary = summarizeVisibility(ownerCard, effectivePublicView);

  const items = Array.isArray(activeDoc.items) ? activeDoc.items : [];
  const teasers = showingPublic && Array.isArray(activeDoc.teasers) ? activeDoc.teasers : [];
  const sections = groupItemsBySection(items, teasers);

  const ownerActive = !showingPublic;
  const publicActive = showingPublic;
  const sideAttr = escapeAttr(side);

  const toggleHtml =
    `<div class="view-toggle" role="group" aria-label="Card visibility view for ${displayName}">` +
    `<button type="button" class="view-toggle__btn${ownerActive ? ' is-active' : ''}" ` +
    `data-action="toggle-view" data-side="${sideAttr}" data-mode="owner" ` +
    `${!ownerCard || isViewDocument(ownerCard) ? 'disabled title="Owner card unavailable"' : ''}>` +
    `Owner view` +
    `</button>` +
    `<button type="button" class="view-toggle__btn${publicActive ? ' is-active' : ''}" ` +
    `data-action="toggle-view" data-side="${sideAttr}" data-mode="public">` +
    `What other agents see` +
    `</button>` +
    `</div>`;

  let bannerHtml = '';
  if (showingPublic) {
    const withheldLine = ownerCard && !isViewDocument(ownerCard) ? formatWithheldLine(ownerCard, effectivePublicView) : '';
    bannerHtml =
      `<div class="view-banner view-banner--public">` +
      (withheldLine ? `<p class="withheld-line">${escapeHtml(withheldLine)}</p>` : '') +
      `<div class="view-banner__top">` +
      `<div class="view-banner__title">What other agents see (Public View)</div>` +
      (publicViewComputedLocally
        ? `<span class="badge badge--local">computed locally</span>`
        : '') +
      `</div>` +
      `<p class="view-banner__desc">` +
      `Only <strong>${summary.visibleItemsCount} public</strong> item${summary.visibleItemsCount === 1 ? '' : 's'} ` +
      `and <strong>${summary.teaserCount} locked teaser${summary.teaserCount === 1 ? '' : 's'}</strong> leave this agent. ` +
      `Private items are physically absent before any model call.` +
      `</p>` +
      `</div>`;
  } else {
    const contactVal =
      typeof owner.contact === 'string'
        ? owner.contact
        : owner.contact?.value || null;
    const contactAccess = typeof owner.contact?.access === 'string' ? owner.contact.access : null;
    bannerHtml =
      `<div class="view-banner view-banner--owner">` +
      `<div class="view-banner__title">Owner view — Full Context Card</div>` +
      `<div class="access-counts">` +
      `<span class="count-pill count-pill--public">${summary.publicCount} visible to all</span>` +
      `<span class="count-pill count-pill--on_request">${summary.onRequestCount} on request</span>` +
      `<span class="count-pill count-pill--private">${summary.privateCount} private (never leaves)</span>` +
      `</div>` +
      (contactVal
        ? `<div class="owner-contact">Contact: <code>${escapeHtml(contactVal)}</code>` +
          (contactAccess ? ` <span class="muted">(${escapeHtml(contactAccess.replace(/_/g, ' '))})</span>` : '') +
          `</div>`
        : '') +
      `</div>`;
  }

  const sectionsHtml = sections.length
    ? sections
        .map((sec) => {
          const entries = [
            ...sec.items.map((item) => ({ kind: 'item', data: item })),
            ...sec.teasers.map((teaser) => ({ kind: 'teaser', data: teaser })),
          ];
          const key = sectionKey(side, sec.key);
          const isExpanded = sectionLimit === null || expandedSections.has(key);
          const shown = isExpanded ? entries : entries.slice(0, sectionLimit);
          const compact = sectionLimit !== null && !isExpanded;
          const listHtml = shown
            .map((e) =>
              e.kind === 'item'
                ? renderCardItem(e.data, side, highlightedItemId, { compact })
                : renderTeaserItem(e.data, side, highlightedItemId),
            )
            .join('');
          const toggle =
            sectionLimit !== null && entries.length > sectionLimit
              ? `<button type="button" class="section-toggle" data-action="toggle-card-section" ` +
                `data-section-key="${escapeAttr(key)}" aria-expanded="${isExpanded ? 'true' : 'false'}">` +
                `${isExpanded ? 'Show fewer' : `Show all ${entries.length}`}</button>`
              : '';
          return (
            `<div class="card-section${compact ? ' card-section--compact' : ''}">` +
            (sectionLimit !== null
              ? `<div class="card-section__head-row"><h4 class="card-section__heading">${escapeHtml(sec.label)}` +
                ` <span class="card-section__count">${escapeHtml(entries.length)}</span></h4>${toggle}</div>`
              : `<h4 class="card-section__heading">${escapeHtml(sec.label)}</h4>`) +
            `<div class="card-section__list">${listHtml}</div>` +
            `</div>`
          );
        })
        .join('')
    : '<p class="empty-note">No items visible in this view.</p>';

  return (
    `<section class="persona-card ${showingPublic ? 'persona-card--public-mode' : 'persona-card--owner-mode'}" ` +
    `data-side="${sideAttr}" data-view-mode="${showingPublic ? 'public' : 'owner'}">` +
    `<header class="persona-card__header">` +
    `<div class="persona-card__title-row">` +
    `<div>` +
    `<span class="role-badge">Party ${escapeHtml(side.toUpperCase())} · ${kind}</span>` +
    `<h3 class="persona-card__name">${displayName}</h3>` +
    `</div>` +
    (languages.length
      ? `<div class="lang-list">${languages
          .map((l) => `<span class="lang-pill">${escapeHtml(String(l).toUpperCase())}</span>`)
          .join('')}</div>`
      : '') +
    `</div>` +
    (headline ? `<p class="persona-card__headline">${headline}</p>` : '') +
    toggleHtml +
    `</header>` +
    bannerHtml +
    `<div class="card-sections">${sectionsHtml}</div>` +
    `</section>`
  );
}

function renderCardItem(item, side, highlightedItemId, opts = {}) {
  const compact = Boolean(opts && opts.compact);
  const accessMeta = getAccessMeta(item?.access);
  const accessToken = safeKnown(accessMeta.key, KNOWN_ACCESS, 'public');
  const id = typeof item?.id === 'string' ? item.id : '';
  const domId = `card-${slugToken(side)}-${slugToken(id)}`;
  const isHighlighted = Boolean(highlightedItemId && id && highlightedItemId === id);
  const isUnconfirmed = item?.status === 'unconfirmed';
  const title = escapeHtml(item?.title || 'Untitled item');
  const summary = escapeHtml(item?.summary || '');
  const facts = Array.isArray(item?.facts) ? item.facts : [];
  const topics = Array.isArray(item?.topics) ? item.topics : [];
  const breakdown = computeEvidenceBreakdown(item);
  const primaryKind = breakdown.primaryKind;
  const confidenceText = formatPercent(item?.confidence);
  const evidenceCount = Array.isArray(item?.evidence) ? item.evidence.length : 0;
  const teaserHint =
    item?.access === 'on_request' && typeof item?.teaser === 'string' && item.teaser.trim()
      ? escapeHtml(item.teaser)
      : '';

  const itemClasses = [
    'card-item',
    `card-item--${accessToken}`,
    compact ? 'card-item--compact' : '',
    breakdown.askedOnly ? 'card-item--asked-only' : '',
    isHighlighted ? 'is-highlighted' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    `<article id="${escapeAttr(domId)}" class="${itemClasses}" ` +
    `data-item-id="${escapeAttr(id)}" data-access="${escapeAttr(accessMeta.key)}" ` +
    `data-source-kind="${escapeAttr(primaryKind)}">` +
    `<div class="card-item__top">` +
    `<span class="access-pill access-pill--${accessToken}">${escapeHtml(accessMeta.label)}</span>` +
    (breakdown.askedOnly
      ? `<span class="badge badge--asked-only">asked about, not shown</span>`
      : '') +
    (isUnconfirmed ? `<span class="badge badge--unconfirmed">not confirmed</span>` : '') +
    (id ? `<code class="item-id">${escapeHtml(id)}</code>` : '') +
    `</div>` +
    `<h5 class="card-item__title">${title}</h5>` +
    (summary && !compact ? `<p class="card-item__summary">${summary}</p>` : '') +
    (facts.length && !compact
      ? `<ul class="card-item__facts">${facts.map((f) => `<li>${escapeHtml(f)}</li>`).join('')}</ul>`
      : '') +
    (teaserHint && !compact
      ? `<div class="card-item__teaser-preview"><strong>Public teaser:</strong> ${teaserHint}</div>`
      : '') +
    (topics.length && !compact
      ? `<div class="topic-list">${topics
          .map((t) => `<span class="topic-chip">${escapeHtml(t)}</span>`)
          .join('')}</div>`
      : '') +
    `<footer class="card-item__meta">` +
    `<span class="meta-chip source-pill source-pill--${primaryKind}">source: ${escapeHtml(primaryKind)}</span>` +
    (compact ? '' : renderEvidenceCountsHtml(breakdown)) +
    (compact
      ? ''
      : `<span class="meta-chip">confidence: ${escapeHtml(confidenceText)}</span>` +
        `<span class="meta-chip">${evidenceCount} evidence</span>`) +
    `</footer>` +
    `</article>`
  );
}

function renderTeaserItem(teaser, side, highlightedItemId) {
  const id = typeof teaser?.id === 'string' ? teaser.id : '';
  const domId = `card-${slugToken(side)}-${slugToken(id)}`;
  const isHighlighted = Boolean(highlightedItemId && id && highlightedItemId === id);
  const teaserText = escapeHtml(teaser?.teaser || 'Details available on request');
  const topics = Array.isArray(teaser?.topics) ? teaser.topics : [];

  return (
    `<article id="${escapeAttr(domId)}" class="card-item card-item--teaser${isHighlighted ? ' is-highlighted' : ''}" ` +
    `data-item-id="${escapeAttr(id)}" data-access="on_request">` +
    `<div class="card-item__top">` +
    `<span class="access-pill access-pill--on_request">&#128274; On request · locked teaser</span>` +
    (id ? `<code class="item-id">${escapeHtml(id)}</code>` : '') +
    `</div>` +
    `<p class="card-item__teaser-text">${teaserText}</p>` +
    (topics.length
      ? `<div class="topic-list">${topics
          .map((t) => `<span class="topic-chip">${escapeHtml(t)}</span>`)
          .join('')}</div>`
      : '') +
    `<footer class="card-item__meta">` +
    `<span class="meta-chip">Full summary &amp; facts withheld until owner approves disclosure</span>` +
    `</footer>` +
    `</article>`
  );
}

/* ---------------- Transcript Timeline Renderer ---------------- */

/**
 * Render the 3-lane negotiation transcript grouped by round.
 *
 * @param {Array<{ round: number, title: string, question: string, events: Array<object> }>|null|undefined} groupedRounds
 * @param {{
 *   parties?: { a?: object, b?: object }|null,
 *   cardsContext?: object|null,
 *   totalEvents?: number,
 *   visibleCount?: number,
 *   live?: boolean,
 *   expandedRefGroups?: Set<string>|null,
 *   expandedTexts?: Set<string>|null
 * }|null|undefined} [options]
 * @returns {string}
 */
export function renderTranscript(groupedRounds, options = {}) {
  const safeOpts = options && typeof options === 'object' ? options : {};
  const rawParties = safeOpts.parties && typeof safeOpts.parties === 'object' ? safeOpts.parties : {};
  const parties = {
    a: safePartyObj(rawParties.a, 'a', 'Agent A'),
    b: safePartyObj(rawParties.b, 'b', 'Agent B'),
  };
  const cardsContext = safeOpts.cardsContext && typeof safeOpts.cardsContext === 'object' ? safeOpts.cardsContext : {};
  const totalEvents = typeof safeOpts.totalEvents === 'number' ? safeOpts.totalEvents : 0;
  const visibleCount = typeof safeOpts.visibleCount === 'number' ? safeOpts.visibleCount : 0;
  const live = Boolean(safeOpts.live);
  const expandedRefGroups = safeOpts.expandedRefGroups instanceof Set ? safeOpts.expandedRefGroups : new Set();
  const expandedTexts = safeOpts.expandedTexts instanceof Set ? safeOpts.expandedTexts : new Set();
  const customEmptyMessage =
    typeof safeOpts.emptyMessage === 'string' && safeOpts.emptyMessage.trim()
      ? safeOpts.emptyMessage.trim()
      : '';
  // Stage collapse (round 3): when collapsible, each round is one summary line that opens on click.
  const collapsible = Boolean(safeOpts.collapsible);
  const openRounds = safeOpts.openRounds instanceof Set ? safeOpts.openRounds : new Set();
  const forceOpen = Boolean(safeOpts.forceOpen);

  const nameA = escapeHtml(cleanDisplayName(parties.a, 'Agent A'));
  const nameB = escapeHtml(cleanDisplayName(parties.b, 'Agent B'));
  const isService = parties.b.kind === 'service';

  const laneHeaderHtml =
    `<div class="timeline-lanes-header" aria-hidden="true">` +
    `<div class="lane-heading lane-heading--left">${nameA}&apos;s agent</div>` +
    `<div class="lane-heading lane-heading--center">${isService ? 'Service · System · Owner' : 'Matchmaker · System · Owners'}</div>` +
    `<div class="lane-heading lane-heading--right">${isService ? `${nameB} (Service)` : `${nameB}&apos;s agent`}</div>` +
    `</div>`;

  if (!Array.isArray(groupedRounds) || groupedRounds.length === 0) {
    const emptyMsg = live
      ? 'Negotiation started — waiting for events…'
      : customEmptyMessage
        ? customEmptyMessage
        : totalEvents > 0 && visibleCount === 0
          ? 'Press Play or Step to replay the negotiation.'
          : 'No transcript events yet.';
    return (
      `<div class="timeline">` +
      laneHeaderHtml +
      `<div class="timeline-empty">${escapeHtml(emptyMsg)}</div>` +
      `</div>`
    );
  }

  const summaries = collapsible ? summarizeRounds(groupedRounds) : [];
  const anyOpen = !collapsible || forceOpen || summaries.some((sm) => openRounds.has(sm.key));

  const roundsHtml = groupedRounds
    .filter((group) => group && typeof group === 'object')
    .map((group, gIdx) => {
      if (collapsible) {
        const sm = summaries[gIdx] || summarizeRounds([group])[0];
        const isOpen = forceOpen || openRounds.has(sm.key);
        const summaryBtn =
          `<button type="button" class="round-summary${isOpen ? ' is-open' : ''}" data-action="toggle-round" ` +
          `data-round-key="${escapeAttr(sm.key)}" aria-expanded="${isOpen ? 'true' : 'false'}">` +
          `<span class="round-summary__caret" aria-hidden="true">${isOpen ? '&#9662;' : '&#9656;'}</span>` +
          `<span class="round-summary__line">${escapeHtml(sm.line)}</span>` +
          (group.question ? `<span class="round-summary__question">${escapeHtml(group.question)}</span>` : '') +
          `</button>`;
        if (!isOpen) {
          return `<div class="timeline-round timeline-round--closed" data-round="${escapeAttr(group.round ?? 0)}">${summaryBtn}</div>`;
        }
        const evs = Array.isArray(group.events) ? group.events : [];
        const evHtml = evs
          .filter((ev) => ev && typeof ev === 'object')
          .map((ev, idx) =>
            renderTranscriptEvent(ev, parties, cardsContext, {
              expandedRefGroups,
              expandedTexts,
              fallbackKey: `r${group.round ?? 0}-i${idx}`,
            }),
          )
          .join('');
        return (
          `<div class="timeline-round" data-round="${escapeAttr(group.round ?? 0)}">` +
          summaryBtn +
          `<div class="timeline-round__events">${evHtml}</div>` +
          `</div>`
        );
      }
      const roundTitle = escapeHtml(group.title || `Round ${group.round ?? 0}`);
      const roundQuestion = group.question ? escapeHtml(group.question) : '';
      const evList = Array.isArray(group.events) ? group.events : [];
      const eventsHtml = evList
        .filter((ev) => ev && typeof ev === 'object')
        .map((ev, idx) =>
          renderTranscriptEvent(ev, parties, cardsContext, {
            expandedRefGroups,
            expandedTexts,
            fallbackKey: `r${group.round ?? 0}-i${idx}`,
          }),
        )
        .join('');

      return (
        `<div class="timeline-round" data-round="${escapeAttr(group.round ?? 0)}">` +
        `<div class="round-separator">` +
        `<span class="round-separator__badge">${roundTitle}</span>` +
        (roundQuestion ? `<span class="round-separator__question">&ldquo;${roundQuestion}&rdquo;</span>` : '') +
        `</div>` +
        `<div class="timeline-round__events">${eventsHtml}</div>` +
        `</div>`
      );
    })
    .join('');

  if (collapsible) {
    return (
      `<div class="timeline timeline--collapsible${anyOpen ? ' has-open' : ''}" data-any-open="${anyOpen ? 'true' : 'false'}">` +
      (anyOpen ? laneHeaderHtml : '') +
      roundsHtml +
      `</div>`
    );
  }
  return `<div class="timeline">${laneHeaderHtml}${roundsHtml}</div>`;
}

function renderFlagsWarning(flags) {
  if (!Array.isArray(flags) || flags.length === 0) {
    return '';
  }
  const uniqueKinds = [...new Set(flags.map((f) => f.kind))];
  const snippets = flags
    .map((f) => f.match)
    .filter((m) => typeof m === 'string' && m.trim())
    .slice(0, 2);

  return (
    `<div class="flag-warning" role="note">` +
    `<div class="flag-warning__top">` +
    `<span class="flag-warning__title">Possible prompt injection detected</span>` +
    `<span class="flag-kinds">${uniqueKinds
      .map((k) => `<span class="flag-chip">${escapeHtml(k)}</span>`)
      .join('')}</span>` +
    `</div>` +
    (snippets.length
      ? `<div class="flag-warning__matches">${snippets
          .map((s) => `<code class="flag-match">${escapeHtml(s)}</code>`)
          .join(' ')}</div>`
      : '') +
    `</div>`
  );
}

function renderEventExtra(ev) {
  const data = ev?.data && typeof ev.data === 'object' ? ev.data : {};

  if (ev.type === 'disclosure_request') {
    const reason = typeof data.reason === 'string' && data.reason ? escapeHtml(data.reason) : '';
    const statusRaw = typeof data.status === 'string' ? data.status : 'pending';
    const statusToken = safeKnown(statusRaw, KNOWN_STATUSES, 'pending');
    const reqId = typeof data.request_id === 'string' ? escapeHtml(data.request_id) : '';
    return (
      `<div class="event-callout event-callout--disclosure">` +
      `<div class="event-callout__row">` +
      `<strong>Disclosure request</strong>` +
      `<span class="status-pill status-pill--${statusToken}">${escapeHtml(statusRaw)}</span>` +
      (reqId ? `<code class="item-id">${reqId}</code>` : '') +
      `</div>` +
      (reason ? `<div class="event-callout__body">Reason: ${reason}</div>` : '') +
      `</div>`
    );
  }

  if (ev.type === 'disclosure_decision') {
    const statusRaw = typeof data.status === 'string' ? data.status : 'pending';
    const statusToken = safeKnown(statusRaw, KNOWN_STATUSES, 'pending');
    const decidedBy = typeof data.decided_by === 'string' ? escapeHtml(data.decided_by) : '';
    const granted = Array.isArray(data.granted_item_ids) ? data.granted_item_ids : [];
    return (
      `<div class="event-callout event-callout--decision">` +
      `<div class="event-callout__row">` +
      `<strong>Decision:</strong>` +
      `<span class="status-pill status-pill--${statusToken}">${escapeHtml(statusRaw)}</span>` +
      (decidedBy ? `<span class="muted">by ${decidedBy}</span>` : '') +
      `</div>` +
      (granted.length
        ? `<div class="event-callout__body">Granted: ${granted.map((g) => `<code>${escapeHtml(g)}</code>`).join(' ')}</div>`
        : `<div class="event-callout__body">No items disclosed.</div>`) +
      `</div>`
    );
  }

  if (ev.type === 'tool_call') {
    const tool = escapeHtml(data.tool || 'tool');
    let argsStr = '';
    if (data.arguments && typeof data.arguments === 'object') {
      try {
        argsStr = JSON.stringify(data.arguments);
      } catch {
        argsStr = '';
      }
    }
    return (
      `<div class="event-callout event-callout--tool">` +
      `<div class="event-callout__row"><code>MCP tool &rarr; ${tool}</code></div>` +
      (argsStr ? `<pre class="tool-code">${escapeHtml(argsStr)}</pre>` : '') +
      `</div>`
    );
  }

  if (ev.type === 'tool_result') {
    const tool = escapeHtml(data.tool || 'tool');
    const resultObj = data.result && typeof data.result === 'object' ? data.result : null;
    const summaryParts = [];
    if (resultObj) {
      if (resultObj.job_id) summaryParts.push(`job=${resultObj.job_id}`);
      if (resultObj.status) summaryParts.push(`status=${resultObj.status}`);
      if (typeof resultObj.progress === 'number') summaryParts.push(`${Math.round(resultObj.progress * 100)}%`);
      if (Array.isArray(resultObj.recommendations)) {
        summaryParts.push(`${resultObj.recommendations.length} recommendations`);
      }
      if (resultObj.scores && typeof resultObj.scores.mention_rate === 'number') {
        summaryParts.push(`mention ${formatPercent(resultObj.scores.mention_rate)}`);
      }
    }
    return (
      `<div class="event-callout event-callout--tool-result">` +
      `<div class="event-callout__row">` +
      `<code>MCP result &larr; ${tool}</code>` +
      (summaryParts.length ? `<span class="muted">${escapeHtml(summaryParts.join(' · '))}</span>` : '') +
      `</div>` +
      `</div>`
    );
  }

  if (ev.type === 'answer' && data.answer && Array.isArray(data.answer.not_confirmed) && data.answer.not_confirmed.length) {
    return (
      `<div class="event-callout event-callout--unconfirmed">` +
      `<strong>Not confirmed:</strong> ${data.answer.not_confirmed.map((x) => escapeHtml(x)).join('; ')}` +
      `</div>`
    );
  }

  if (ev.type === 'error') {
    return (
      `<div class="event-callout event-callout--error">` +
      `<strong>Run error</strong> — execution stopped or degraded cleanly.` +
      `</div>`
    );
  }

  return '';
}

function renderTranscriptEvent(ev, parties, cardsContext, uiOpts) {
  const typeMeta = getEventTypeMeta(ev.type);
  const lane = safeKnown(ev.lane, KNOWN_LANES, 'center');
  const isCenterLine = Boolean(ev.isCenterLine);
  const fromLabel = escapeHtml(formatActorLabel(ev.from, parties));
  const toLabel = ev.to ? escapeHtml(formatActorLabel(ev.to, parties)) : '';
  const rawText = typeof ev.text === 'string' ? ev.text : '';
  const text = escapeHtml(rawText);
  const seq = typeof ev.seq === 'number' ? ev.seq : '';
  const timeStr = escapeHtml(formatTime(ev.ts));
  const refs = Array.isArray(ev.refs) ? ev.refs.filter((r) => typeof r === 'string') : [];
  const preferredSide = lane === 'left' ? 'a' : lane === 'right' ? 'b' : null;
  const eventKey = seq !== '' ? `ev-${seq}` : uiOpts.fallbackKey;

  const isLongText = shouldClampText(rawText);
  const isTextExpanded = uiOpts.expandedTexts.has(eventKey);
  const textClasses = isLongText && !isTextExpanded
    ? 'event-card__text event-card__text--clamped'
    : 'event-card__text';
  const textToggleHtml = isLongText
    ? `<button type="button" class="text-toggle-btn" data-action="toggle-text" data-text-key="${escapeAttr(eventKey)}" ` +
      `aria-expanded="${isTextExpanded ? 'true' : 'false'}">${isTextExpanded ? 'less' : 'more'}</button>`
    : '';

  const refGroupKey = `refs-${eventKey}`;
  const refsHtml = refs.length
    ? `<div class="event-card__refs">${renderRefChipList(refs, cardsContext, preferredSide, {
        limit: 2,
        expanded: uiOpts.expandedRefGroups.has(refGroupKey),
        groupKey: refGroupKey,
      })}</div>`
    : '';

  const callHtml =
    ev.call && typeof ev.call === 'object'
      ? `<div class="event-card__call">` +
        `<span class="call-chip">${escapeHtml(ev.call.engine || 'model')} · ${escapeHtml(formatSeconds(ev.call.seconds))}</span>` +
        (ev.call.model ? `<span class="muted">${escapeHtml(ev.call.model)}</span>` : '') +
        `</div>`
      : '';

  const flagsHtml = renderFlagsWarning(extractEventFlags(ev));
  const extraHtml = renderEventExtra(ev);
  const toneToken = safeKnown(typeMeta.tone, KNOWN_TONES, 'neutral');
  const typeHighlight = KNOWN_EVENT_HIGHLIGHTS.has(ev.type) ? `event-card--type-${ev.type}` : '';
  const cardClasses = [
    'event-card',
    `event-card--lane-${lane}`,
    isCenterLine ? 'event-card--center-line' : '',
    typeHighlight,
    ev.actorKind === 'service' ? 'event-card--actor-service' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    `<div class="timeline-row timeline-row--${lane}${isCenterLine ? ' timeline-row--center-line' : ''}">` +
    `<article class="${cardClasses}" data-seq="${escapeAttr(seq)}" data-event-type="${escapeAttr(ev.type || '')}">` +
    `<header class="event-card__header">` +
    `<span class="event-chip event-chip--${toneToken}">${escapeHtml(typeMeta.label)}</span>` +
    `<span class="event-card__route"><strong>${fromLabel}</strong>` +
    (toLabel ? ` <span class="route-arrow" aria-hidden="true">&rarr;</span> ${toLabel}` : '') +
    `</span>` +
    `<span class="event-card__seq">${seq !== '' ? `#${escapeHtml(seq)}` : ''}${timeStr ? ` · ${timeStr}` : ''}</span>` +
    `</header>` +
    `<p class="${textClasses}">${text}</p>` +
    textToggleHtml +
    flagsHtml +
    extraHtml +
    refsHtml +
    callHtml +
    `</article>` +
    `</div>`
  );
}

/* ---------------- Result Renderer ---------------- */

function renderPairEvidenceRow(evidence, cardsContext, labelA, labelB, expandedRefGroups, keyPrefix) {
  const listA = Array.isArray(evidence?.a) ? evidence.a : [];
  const listB = Array.isArray(evidence?.b) ? evidence.b : [];
  if (listA.length === 0 && listB.length === 0) {
    return '';
  }
  const keyA = `${keyPrefix}-a`;
  const keyB = `${keyPrefix}-b`;
  return (
    `<div class="evidence-pair">` +
    (listA.length
      ? `<div class="evidence-group"><span class="evidence-group__label">${escapeHtml(labelA)}:</span>` +
        renderRefChipList(listA, cardsContext, 'a', {
          limit: 2,
          expanded: expandedRefGroups.has(keyA),
          groupKey: keyA,
        }) +
        `</div>`
      : '') +
    (listB.length
      ? `<div class="evidence-group"><span class="evidence-group__label">${escapeHtml(labelB)}:</span>` +
        renderRefChipList(listB, cardsContext, 'b', {
          limit: 2,
          expanded: expandedRefGroups.has(keyB),
          groupKey: keyB,
        }) +
        `</div>`
      : '') +
    `</div>`
  );
}

function renderStatsStrip(stats, backend) {
  const safeStats = stats && typeof stats === 'object' ? stats : {};
  const safeBackend = backend && typeof backend === 'object' ? backend : {};
  const violations = typeof safeStats.guardViolations === 'number' ? safeStats.guardViolations : 0;
  const violationClass = violations > 0 ? 'stat-box--alert' : 'stat-box--safe';
  const hasSanitized = typeof safeStats.sanitizedSentences === 'number';
  const sanitizedClass = hasSanitized && safeStats.sanitizedSentences > 0 ? 'stat-box--warn' : '';

  return (
    `<div class="stats-strip">` +
    `<div class="stat-box"><span class="stat-box__label">Rounds</span><strong class="stat-box__value">${escapeHtml(safeStats.rounds ?? 0)}</strong></div>` +
    `<div class="stat-box"><span class="stat-box__label">Model calls</span><strong class="stat-box__value">${escapeHtml(safeStats.modelCalls ?? 0)}</strong></div>` +
    `<div class="stat-box"><span class="stat-box__label">Time</span><strong class="stat-box__value">${escapeHtml(formatSeconds(safeStats.seconds))}</strong></div>` +
    `<div class="stat-box"><span class="stat-box__label">Disclosures</span><strong class="stat-box__value">${escapeHtml(safeStats.disclosureRequests ?? 0)}</strong></div>` +
    `<div class="stat-box ${violationClass}"><span class="stat-box__label">Guard violations</span><strong class="stat-box__value">${escapeHtml(violations)}</strong></div>` +
    (hasSanitized
      ? `<div class="stat-box${sanitizedClass ? ` ${sanitizedClass}` : ''}"><span class="stat-box__label">Sanitised sentences</span><strong class="stat-box__value">${escapeHtml(safeStats.sanitizedSentences)}</strong></div>`
      : '') +
    `<div class="stat-box"><span class="stat-box__label">Backend</span><strong class="stat-box__value">${escapeHtml(safeBackend.engine || '—')}</strong></div>` +
    `</div>`
  );
}

function renderScoreHeader(result) {
  const match = result?.match && typeof result.match === 'object' ? result.match : {};
  const scoreDisplay = typeof match.score === 'number' ? String(match.score) : '—';
  const verdictToken = safeKnown(match.verdict, KNOWN_VERDICTS, 'possible');
  const sp = match.scoreParts && typeof match.scoreParts === 'object' ? match.scoreParts : {};
  const adjVal = typeof sp.modelAdjustment === 'number' ? sp.modelAdjustment : 0;
  const adjStr = adjVal > 0 ? `+${adjVal}` : String(adjVal);
  const overlapTopics = Array.isArray(match.overlapTopics) ? match.overlapTopics : [];

  const overlapTopicsHtml = overlapTopics.length
    ? `<div class="topic-list">${overlapTopics
        .map((t) => `<span class="topic-chip topic-chip--accent">${escapeHtml(t)}</span>`)
        .join('')}</div>`
    : '';

  return (
    `<div class="result-hero result-hero--${verdictToken}">` +
    `<div class="result-hero__score-block">` +
    `<div class="score-dial score-dial--${verdictToken}">` +
    `<span class="score-dial__number">${escapeHtml(scoreDisplay)}</span>` +
    `<span class="score-dial__unit">/ 100</span>` +
    `</div>` +
    `<div>` +
    `<span class="verdict-badge verdict-badge--${verdictToken}">${escapeHtml(match.verdictLabel || 'Result')}</span>` +
    `<h3 class="result-hero__title">${result.kind === 'service' ? 'Service Fit &amp; Audit Review' : 'Negotiation Verdict'}</h3>` +
    `<div class="score-parts">` +
    `<span>Overlap: <strong>${escapeHtml(formatPercent(sp.overlap))}</strong></span>` +
    `<span>Complementarity: <strong>${escapeHtml(formatPercent(sp.complementarity))}</strong></span>` +
    `<span>Model adjustment: <strong>${escapeHtml(adjStr)}</strong></span>` +
    `</div>` +
    (sp.modelAdjustmentReason
      ? `<p class="score-adj-reason">${escapeHtml(sp.modelAdjustmentReason)}</p>`
      : '') +
    overlapTopicsHtml +
    `</div>` +
    `</div>` +
    renderStatsStrip(result.stats, result.backend) +
    `</div>`
  );
}

function renderAskedOnlyTopicsBlock(match, nameA, nameB) {
  const askedA = Array.isArray(match?.askedOnlyTopics?.a) ? match.askedOnlyTopics.a : [];
  const askedB = Array.isArray(match?.askedOnlyTopics?.b) ? match.askedOnlyTopics.b : [];
  if (askedA.length === 0 && askedB.length === 0) {
    return '';
  }

  return (
    `<div class="result-block result-block--asked-only">` +
    `<h4 class="result-block__heading">Asked-only topics (asked about, not shown as built or wrote)</h4>` +
    `<div class="asked-only-grid">` +
    `<div class="asked-only-party">` +
    `<strong>${escapeHtml(nameA)}</strong>` +
    (askedA.length
      ? `<div class="topic-list">${askedA
          .map((t) => `<span class="topic-chip topic-chip--asked">${escapeHtml(t)}</span>`)
          .join('')}</div>`
      : `<p class="empty-note">None</p>`) +
    `</div>` +
    `<div class="asked-only-party">` +
    `<strong>${escapeHtml(nameB)}</strong>` +
    (askedB.length
      ? `<div class="topic-list">${askedB
          .map((t) => `<span class="topic-chip topic-chip--asked">${escapeHtml(t)}</span>`)
          .join('')}</div>`
      : `<p class="empty-note">None</p>`) +
    `</div>` +
    `</div>` +
    `</div>`
  );
}

function renderMoreToggle(key, total, limit, expanded) {
  if (typeof limit !== 'number' || total <= limit) return '';
  return (
    `<button type="button" class="section-toggle" data-action="toggle-result-more" data-more-key="${escapeAttr(key)}" ` +
    `aria-expanded="${expanded ? 'true' : 'false'}">${expanded ? 'Show fewer' : `Show all ${total}`}</button>`
  );
}

/** A show/hide button on the generic result toggle (state.expandedMore), with its own labels. */
function renderDetailsToggle(key, expanded, showLabel, hideLabel) {
  return (
    `<button type="button" class="section-toggle" data-action="toggle-result-more" data-more-key="${escapeAttr(key)}" ` +
    `aria-expanded="${expanded ? 'true' : 'false'}">${escapeHtml(expanded ? hideLabel : showLabel)}</button>`
  );
}

/** First sentence, at most 140 characters, for one-line summaries on stage. */
export function oneLine(text, max = 140) {
  const t = String(text ?? '').replace(/\s+/g, ' ').trim();
  const m = t.match(/^(.+?[.!?])(\s|$)/);
  const first = m && m[1].length <= max ? m[1] : t;
  return first.length <= max ? first : `${first.slice(0, max - 1).trimEnd()}…`;
}

function limitList(list, key, limit, expandedMore) {
  if (typeof limit !== 'number' || expandedMore.has(key)) return list;
  return list.slice(0, limit);
}

function renderReasonsAndGaps(result, cardsContext, expandedRefGroups, more = {}) {
  const moreLimit = typeof more.limit === 'number' && more.limit >= 1 ? more.limit : null;
  const expandedMore = more.expanded instanceof Set ? more.expanded : new Set();
  const match = result?.match && typeof result.match === 'object' ? result.match : {};
  const partyA = safePartyObj(result?.parties?.a, 'a', 'Party A');
  const partyB = safePartyObj(result?.parties?.b, 'b', 'Party B');
  const nameA = cleanDisplayName(partyA, 'Party A');
  const nameB = cleanDisplayName(partyB, 'Party B');
  const allReasons = Array.isArray(match.reasons) ? match.reasons : [];
  const allGaps = Array.isArray(match.complementaryGaps) ? match.complementaryGaps : [];
  const reasons = limitList(allReasons, 'reasons', moreLimit, expandedMore);
  const gaps = limitList(allGaps, 'gaps', moreLimit, expandedMore);

  const reasonsHtml = reasons.length
    ? `<ul class="reason-list">${reasons
        .map((r, idx) => {
          const basisHtml = renderEvidenceCountsHtml(r?.basis);
          return (
            `<li class="reason-card">` +
            `<p class="reason-card__text">${escapeHtml(r?.text || '')}</p>` +
            (basisHtml ? `<div class="basis-row"><span class="basis-label">Evidence basis:</span> ${basisHtml}</div>` : '') +
            renderPairEvidenceRow(r?.evidence, cardsContext, nameA, nameB, expandedRefGroups, `reason-${idx}`) +
            `</li>`
          );
        })
        .join('')}</ul>` + renderMoreToggle('reasons', allReasons.length, moreLimit, expandedMore.has('reasons'))
    : '<p class="empty-note">No match reasons recorded.</p>';

  const gapsHtml = gaps.length
    ? `<div class="gaps-grid">${gaps
        .map((g, idx) => {
          const neededLabel = g?.neededBy === 'b' ? nameB : nameA;
          const coveredLabel = g?.coveredBy === 'a' ? nameA : nameB;
          const basisHtml = renderEvidenceCountsHtml(g?.basis);
          return (
            `<article class="gap-card">` +
            `<div class="gap-card__route">` +
            `<span><strong>${escapeHtml(neededLabel)}</strong> needs</span>` +
            `<span class="route-arrow" aria-hidden="true">&rarr;</span>` +
            `<span><strong>${escapeHtml(coveredLabel)}</strong> covers</span>` +
            `</div>` +
            `<div class="gap-card__need">${escapeHtml(g?.need || '')}</div>` +
            (basisHtml ? `<div class="basis-row"><span class="basis-label">Evidence basis:</span> ${basisHtml}</div>` : '') +
            renderPairEvidenceRow(g?.evidence, cardsContext, nameA, nameB, expandedRefGroups, `gap-${idx}`) +
            `</article>`
          );
        })
        .join('')}</div>` + renderMoreToggle('gaps', allGaps.length, moreLimit, expandedMore.has('gaps'))
    : '<p class="empty-note">No complementary gaps identified.</p>';

  return (
    `<div class="result-two-col">` +
    `<div class="result-block">` +
    `<h4 class="result-block__heading">Why this score</h4>` +
    reasonsHtml +
    `</div>` +
    `<div class="result-block">` +
    `<h4 class="result-block__heading">Complementary gaps</h4>` +
    gapsHtml +
    `</div>` +
    `</div>` +
    renderAskedOnlyTopicsBlock(match, nameA, nameB)
  );
}

function renderNotConfirmedBlock(notConfirmed, more = {}) {
  if (!Array.isArray(notConfirmed) || notConfirmed.length === 0) {
    return '';
  }
  const moreLimit = typeof more.limit === 'number' && more.limit >= 1 ? more.limit : null;
  const expandedMore = more.expanded instanceof Set ? more.expanded : new Set();
  const shown = limitList(notConfirmed, 'not-confirmed', moreLimit, expandedMore);
  return (
    `<div class="result-block result-block--unconfirmed">` +
    `<h4 class="result-block__heading">Not confirmed</h4>` +
    `<ul class="unconfirmed-list">${shown
      .map((item) => `<li><span class="badge badge--unconfirmed">not confirmed</span> ${escapeHtml(item)}</li>`)
      .join('')}</ul>` +
    renderMoreToggle('not-confirmed', notConfirmed.length, moreLimit, expandedMore.has('not-confirmed')) +
    `</div>`
  );
}

/**
 * The designed non-match beat: one large calm statement, the score, why, the cost, no ideas.
 * @param {object} result normalized result (kind no_match)
 * @param {{ referenceCalls?: number|null }} [opts]
 */
export function renderNoMatchStatement(result, opts = {}) {
  const match = result?.match && typeof result.match === 'object' ? result.match : {};
  const score = typeof match.score === 'number' ? String(match.score) : '—';
  const facts = computeNoMatchFacts(result, opts && typeof opts === 'object' ? opts : {});
  const nameA = cleanDisplayName(safePartyObj(result?.parties?.a, 'a', 'Party A'), 'Party A');
  const nameB = cleanDisplayName(safePartyObj(result?.parties?.b, 'b', 'Party B'), 'Party B');
  return (
    `<div class="no-match-statement" data-verdict="no_match">` +
    `<p class="no-match-statement__pair">${escapeHtml(nameA)} &times; ${escapeHtml(nameB)}</p>` +
    `<h3 class="no-match-statement__title">No match. Do not spend your day here.</h3>` +
    `<div class="no-match-statement__row">` +
    `<div class="no-match-statement__score"><span class="no-match-statement__num">${escapeHtml(score)}</span><span class="score-dial__unit">/ 100</span></div>` +
    `<ul class="no-match-statement__why">${facts.why.map((w) => `<li>${escapeHtml(w)}</li>`).join('')}` +
    (facts.costLine ? `<li>Cost: ${escapeHtml(facts.costLine)}.</li>` : '') +
    `</ul>` +
    `</div>` +
    `<p class="no-match-statement__note">Nothing forced: no project ideas generated when there is no fit.</p>` +
    `</div>`
  );
}

function renderProjectIdeas(result, cardsContext, expandedRefGroups, more = {}) {
  const collapseDetails = typeof more.limit === 'number';
  const expandedMore = more.expanded instanceof Set ? more.expanded : new Set();
  const kind = result?.kind || 'match';
  const projectIdeas = Array.isArray(result?.projectIdeas) ? result.projectIdeas : [];
  const partyA = safePartyObj(result?.parties?.a, 'a', 'Party A');
  const partyB = safePartyObj(result?.parties?.b, 'b', 'Party B');
  const nameA = cleanDisplayName(partyA, 'Party A');
  const nameB = cleanDisplayName(partyB, 'Party B');

  if (kind === 'no_match') {
    return renderNoMatchStatement(result, {});
  }

  if (projectIdeas.length === 0) {
    return (
      `<div class="result-block result-block--ideas">` +
      `<h4 class="result-block__heading">Project ideas</h4>` +
      `<p class="empty-note">No project ideas returned for this run.</p>` +
      `</div>`
    );
  }

  const cardsHtml = projectIdeas
    .map(
      (idea, idx) =>
        `<article class="idea-card${idea?.usesUnconfirmed ? ' idea-card--unconfirmed' : ''}">` +
        `<header class="idea-card__header">` +
        `<span class="idea-card__num">Idea ${idx + 1}</span>` +
        (idea?.usesUnconfirmed
          ? `<span class="badge badge--unconfirmed">Uses unconfirmed items</span>`
          : `<span class="badge badge--confirmed">Confirmed evidence</span>`) +
        `</header>` +
        `<h5 class="idea-card__title">${escapeHtml(idea?.title || 'Untitled idea')}</h5>` +
        `<p class="idea-card__pitch">${escapeHtml(idea?.pitch || '')}</p>` +
        `<div class="idea-card__step"><strong>First step:</strong> ${escapeHtml(idea?.firstStep || '')}</div>` +
        (!collapseDetails || expandedMore.has(`idea-${idx}`)
          ? `<div class="idea-card__detail"><strong>Why this pair:</strong> ${escapeHtml(idea?.whyThisPair || '')}</div>` +
            `<div class="idea-card__roles">` +
            `<div><strong>${escapeHtml(nameA)}:</strong> ${escapeHtml(idea?.roles?.a || '')}</div>` +
            `<div><strong>${escapeHtml(nameB)}:</strong> ${escapeHtml(idea?.roles?.b || '')}</div>` +
            `</div>`
          : '') +
        (collapseDetails
          ? `<button type="button" class="section-toggle" data-action="toggle-result-more" data-more-key="idea-${idx}" ` +
            `aria-expanded="${expandedMore.has(`idea-${idx}`) ? 'true' : 'false'}">` +
            `${expandedMore.has(`idea-${idx}`) ? 'Hide roles' : 'Why this pair &amp; roles'}</button>`
          : '') +
        renderPairEvidenceRow(idea?.evidence, cardsContext, nameA, nameB, expandedRefGroups, `idea-${idx}`) +
        `</article>`,
    )
    .join('');

  return (
    `<div class="result-block result-block--ideas">` +
    `<h4 class="result-block__heading result-block__heading--featured">Three grounded project ideas</h4>` +
    `<div class="ideas-grid">${cardsHtml}</div>` +
    `</div>`
  );
}

function renderServiceResultDetails(result, cardsContext, expandedRefGroups, more = {}) {
  const svc = result?.service && typeof result.service === 'object' ? result.service : null;
  if (!svc) {
    return '<p class="empty-note">Service report payload is missing.</p>';
  }
  // Stage collapse (round 3): long lists show their head; the raw request sits in a closed <details>.
  const moreLimit = typeof more.limit === 'number' && more.limit >= 1 ? more.limit : null;
  const expandedMore = more.expanded instanceof Set ? more.expanded : new Set();
  const stage = moreLimit !== null;

  // Stage (E4, GAPS row 22): caveats sit behind "Show"; the title keeps their count visible.
  const allCaveats = Array.isArray(svc.caveats) ? svc.caveats : [];
  const caveatsOpen = !stage || expandedMore.has('caveats');
  const caveatsHtml = allCaveats.length
    ? `<div class="caveats-banner${caveatsOpen ? '' : ' caveats-banner--collapsed'}" role="note">` +
      `<div class="caveats-banner__title">Service caveats (verbatim): ${escapeHtml(allCaveats.length)}` +
      (stage ? ` ${renderDetailsToggle('caveats', caveatsOpen, 'Show', 'Hide')}` : '') +
      `</div>` +
      (caveatsOpen
        ? `<ul class="caveats-banner__list">${allCaveats.map((c) => `<li>${escapeHtml(c)}</li>`).join('')}</ul>`
        : '') +
      `</div>`
    : '';

  const reqEntries = Object.entries(svc.request && typeof svc.request === 'object' ? svc.request : {});
  const requestHtml =
    (stage ? `<details class="request-details"><summary class="request-details__summary">What the company's agent sent to the service (raw request)</summary>` : '') +
    `<div class="result-block">` +
    `<h4 class="result-block__heading">Service request &rarr; ${escapeHtml(svc.agentCard?.name || svc.serviceId || 'service')}</h4>` +
    (svc.agentCard?.description
      ? `<p class="muted">${escapeHtml(svc.agentCard.description)}</p>`
      : '') +
    (reqEntries.length
      ? `<dl class="kv-grid">${reqEntries
          .map(
            ([k, v]) =>
              `<div class="kv-item"><dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd></div>`,
          )
          .join('')}</dl>`
      : '<p class="empty-note">No request parameters recorded.</p>') +
    `</div>` +
    (stage ? `</details>` : '');

  let reportHtml = '';
  if (svc.report && typeof svc.report === 'object') {
    const rep = svc.report;
    const sc = rep.scores && typeof rep.scores === 'object' ? rep.scores : {};
    const ci95 = sc.ci95 && typeof sc.ci95 === 'object' ? sc.ci95 : {};
    const formatCi = (pair) =>
      Array.isArray(pair) && pair.length >= 2
        ? `95% CI: ${formatPercent(pair[0])} – ${formatPercent(pair[1])}`
        : '';

    const metricCards =
      `<div class="metrics-grid">` +
      `<div class="metric-card">` +
      `<span class="metric-card__label">Mention rate</span>` +
      `<strong class="metric-card__value">${escapeHtml(formatPercent(sc.mentionRate))}</strong>` +
      (ci95.mentionRate
        ? `<span class="metric-card__ci">${escapeHtml(formatCi(ci95.mentionRate))}</span>`
        : '') +
      `</div>` +
      `<div class="metric-card">` +
      `<span class="metric-card__label">Top-3 rate</span>` +
      `<strong class="metric-card__value">${escapeHtml(formatPercent(sc.top3Rate))}</strong>` +
      (ci95.top3Rate
        ? `<span class="metric-card__ci">${escapeHtml(formatCi(ci95.top3Rate))}</span>`
        : '') +
      `</div>` +
      `<div class="metric-card">` +
      `<span class="metric-card__label">Avg position</span>` +
      `<strong class="metric-card__value">${escapeHtml(formatDecimal(sc.avgPosition, 1))}</strong>` +
      `</div>` +
      `<div class="metric-card">` +
      `<span class="metric-card__label">Share of voice</span>` +
      `<strong class="metric-card__value">${escapeHtml(formatPercent(sc.shareOfVoice))}</strong>` +
      `</div>` +
      `<div class="metric-card">` +
      `<span class="metric-card__label">Sentiment</span>` +
      `<strong class="metric-card__value">${escapeHtml(formatDecimal(sc.sentiment, 2))}</strong>` +
      `</div>` +
      `</div>`;

    const offerName = rep.offer?.name || result?.parties?.a?.display_name || 'Your offer';
    const allCompetitors = Array.isArray(rep.competitors) ? rep.competitors : [];
    const competitors = stage && !expandedMore.has('competitors') ? allCompetitors.slice(0, 5) : allCompetitors;
    const competitorsRows = [
      `<tr class="is-self"><td>${escapeHtml(offerName)} (this offer)</td><td>${escapeHtml(formatPercent(sc.mentionRate))}</td><td>${escapeHtml(formatPercent(sc.top3Rate))}</td></tr>`,
      ...competitors.map(
        (comp) =>
          `<tr><td>${escapeHtml(comp?.name || 'Competitor')}</td><td>${escapeHtml(formatPercent(comp?.mentionRate))}</td><td>${escapeHtml(formatPercent(comp?.top3Rate))}</td></tr>`,
      ),
    ].join('');

    const competitorsHtml =
      `<div class="sub-block">` +
      `<h5 class="sub-block__heading">Competitor benchmark</h5>` +
      `<table class="data-table"><thead><tr><th>Offer</th><th>Mention rate</th><th>Top-3 rate</th></tr></thead>` +
      `<tbody>${competitorsRows}</tbody></table>` +
      (stage ? renderMoreToggle('competitors', allCompetitors.length, 5, expandedMore.has('competitors')) : '') +
      `</div>`;

    // Stage (E4, GAPS row 22): the first gaps without their URLs; all gaps and URLs behind "Show all".
    const allTopGaps = Array.isArray(rep.topGaps) ? rep.topGaps : [];
    const gapsOpen = !stage || expandedMore.has('top-gaps');
    const topGaps = gapsOpen ? allTopGaps : allTopGaps.slice(0, moreLimit);
    const topGapsHtml = topGaps.length
      ? `<div class="sub-block">` +
        `<h5 class="sub-block__heading">Top visibility gaps</h5>` +
        `<ul class="service-gaps-list">${topGaps
          .map(
            (g) =>
              `<li class="service-gap-item">` +
              `<strong>${escapeHtml(g?.criterion || '')}</strong>` +
              `<p>${escapeHtml(gapsOpen ? g?.finding || '' : oneLine(g?.finding || '', 200))}</p>` +
              (gapsOpen && Array.isArray(g?.evidenceUrls) && g.evidenceUrls.length
                ? `<div class="url-list">${g.evidenceUrls
                    .map((u) => `<code class="url-pill">${escapeHtml(u)}</code>`)
                    .join('')}</div>`
                : '') +
              `</li>`,
          )
          .join('')}</ul>` +
        (stage && (allTopGaps.length > moreLimit || allTopGaps.some((g) => Array.isArray(g?.evidenceUrls) && g.evidenceUrls.length))
          ? renderDetailsToggle('top-gaps', gapsOpen, `Show all ${allTopGaps.length} with sources`, 'Show fewer')
          : '') +
        `</div>`
      : '';

    const engines = Array.isArray(rep.engines) ? rep.engines : [];
    const sample = rep.sample && typeof rep.sample === 'object' ? rep.sample : {};
    const sampleLine = [
      rep.jobId ? `Job ${rep.jobId}` : '',
      engines.length ? `Engines: ${engines.join(', ')}` : '',
      sample.runs !== null && sample.runs !== undefined
        ? `Sample: ${sample.intents ?? '—'} intents · ${sample.prompts ?? '—'} prompts · ${sample.runs} runs`
        : '',
    ]
      .filter(Boolean)
      .join(' · ');

    reportHtml =
      `<div class="result-block">` +
      `<h4 class="result-block__heading">GEO audit report</h4>` +
      (sampleLine ? `<p class="report-meta">${escapeHtml(sampleLine)}</p>` : '') +
      metricCards +
      `<div class="result-two-col">${competitorsHtml}${topGapsHtml}</div>` +
      `</div>`;
  }

  const recommendations = Array.isArray(svc.recommendations) ? svc.recommendations : [];
  const recsHtml = recommendations.length
    ? `<div class="result-block result-block--ideas">` +
      `<h4 class="result-block__heading result-block__heading--featured">Recommendations &amp; fit to this card</h4>` +
      `<div class="ideas-grid">${recommendations
        .map((rec, idx) => {
          const effortToken = safeKnown(rec?.effort, KNOWN_EFFORTS, 'medium');
          const fit = rec?.fit && typeof rec.fit === 'object' ? rec.fit : {};
          const cardEvidence = Array.isArray(fit.cardEvidence) ? fit.cardEvidence : [];
          const allRecEvidence = Array.isArray(rec?.evidence) ? rec.evidence : [];
          const recEvidence = stage && !expandedMore.has(`rec-ev-${idx}`) ? allRecEvidence.slice(0, 2) : allRecEvidence;
          const recKey = `rec-${idx}`;
          // Stage (E4, GAPS row 22): title, effort, fit score and one line; the rest behind "Show details".
          if (stage && !expandedMore.has(`rec-open-${idx}`)) {
            return (
              `<article class="idea-card rec-card rec-card--collapsed">` +
              `<header class="idea-card__header">` +
              `<span class="idea-card__num">#${idx + 1}${rec?.id ? ` · ${escapeHtml(rec.id)}` : ''}</span>` +
              `<span class="effort-pill effort-pill--${effortToken}">Effort: ${escapeHtml(rec?.effort || 'medium')}</span>` +
              `<span class="fit-score-pill" title="Fit to card">Fit ${escapeHtml(formatPercent(fit.score))}</span>` +
              `</header>` +
              `<h5 class="idea-card__title rec-card__title" title="${escapeAttr(rec?.action || '')}">${escapeHtml(oneLine(rec?.action || '', 160))}</h5>` +
              `<p class="idea-card__pitch rec-card__line">${escapeHtml(oneLine(rec?.why || fit.why || ''))}</p>` +
              renderDetailsToggle(`rec-open-${idx}`, false, 'Show details', 'Hide details') +
              `</article>`
            );
          }
          return (
            `<article class="idea-card rec-card">` +
            `<header class="idea-card__header">` +
            `<span class="idea-card__num">#${idx + 1}${rec?.id ? ` · ${escapeHtml(rec.id)}` : ''}</span>` +
            `<span class="effort-pill effort-pill--${effortToken}">Effort: ${escapeHtml(rec?.effort || 'medium')}</span>` +
            `</header>` +
            `<h5 class="idea-card__title">${escapeHtml(rec?.action || '')}</h5>` +
            `<p class="idea-card__pitch">${escapeHtml(rec?.why || '')}</p>` +
            `<div class="idea-card__detail"><strong>Expected effect:</strong> ${escapeHtml(rec?.expectedEffect || '')}</div>` +
            (rec?.remeasureAfterDays !== null && rec?.remeasureAfterDays !== undefined
              ? `<div class="idea-card__detail"><strong>Remeasure after:</strong> ${escapeHtml(rec.remeasureAfterDays)} days</div>`
              : '') +
            `<div class="fit-box">` +
            `<div class="fit-box__top">` +
            `<strong>Fit to card</strong>` +
            `<span class="fit-score-pill">${escapeHtml(formatPercent(fit.score))}</span>` +
            `</div>` +
            `<p class="fit-box__why">${escapeHtml(fit.why || '')}</p>` +
            (cardEvidence.length
              ? `<div class="event-card__refs">${renderRefChipList(cardEvidence, cardsContext, 'a', {
                  limit: 2,
                  expanded: expandedRefGroups.has(recKey),
                  groupKey: recKey,
                })}</div>`
              : '') +
            `</div>` +
            (recEvidence.length
              ? `<div class="rec-evidence"><strong>Service evidence:</strong> ${recEvidence
                  .map(
                    (e) =>
                      `<span class="rec-evidence__item">${escapeHtml(e?.source || '')} — ${escapeHtml(e?.result || '')} ` +
                      (e?.url ? `<code>${escapeHtml(e.url)}</code>` : '') +
                      `</span>`,
                  )
                  .join(' ')}` +
                (stage ? renderMoreToggle(`rec-ev-${idx}`, allRecEvidence.length, 2, expandedMore.has(`rec-ev-${idx}`)) : '') +
                `</div>`
              : '') +
            (stage ? renderDetailsToggle(`rec-open-${idx}`, true, 'Show details', 'Hide details') : '') +
            `</article>`
          );
        })
        .join('')}</div>` +
      `</div>`
    : '';

  return caveatsHtml + recsHtml + reportHtml + requestHtml;
}

const DATA_SOURCE_LABELS = { measurement: 'measurement', demo: 'demo data', stub: 'stub' };
const CLAIM_VERDICT_LABELS = {
  seen: 'seen',
  not_seen: 'not seen',
  contradicted: 'contradicted',
  not_measured: 'not measured',
};

/**
 * Contract v1.1 fields (DESIGN 18.7): data_source badge, offer mismatch line,
 * context_used, and the "Mirror" table of claim_checks. Every field optional.
 * @param {object} result normalized service result
 */
export function renderServiceV11Block(result, cardsContext = {}) {
  const v = result?.service?.v11;
  const ctx = cardsContext && typeof cardsContext === 'object' ? cardsContext : {};
  const claimTitle = (id) => {
    if (!id) return '';
    const r = resolveReference(id, { ...ctx, modeA: 'owner', modeB: 'owner', preferredSide: 'a' });
    return r && r.found && r.title ? r.title : '';
  };
  if (!v || typeof v !== 'object') return '';
  const parts = [];
  if (v.dataSource) {
    const token = DATA_SOURCE_LABELS[v.dataSource] ? v.dataSource : 'unknown';
    parts.push(
      `<span class="data-source-badge data-source-badge--${token}">Data: ${escapeHtml(DATA_SOURCE_LABELS[v.dataSource] || v.dataSource)}</span>`,
    );
  }
  if (v.offerMatchesRequest === false) {
    parts.push(
      `<p class="offer-mismatch" role="note">These numbers are not a measurement of this company: the service returned a saved measurement of another offer.</p>`,
    );
  }
  if (v.contextUsed) {
    const fields = v.contextUsed.fields;
    const effect = v.contextUsed.effect;
    const effectText =
      effect === 'prompt_set'
        ? 'shaped the set of buyer prompts'
        : effect === 'none'
          ? 'had no effect on the measurement'
          : effect
            ? effect
            : 'effect not stated';
    parts.push(
      `<p class="context-used">Card fields the service used: ` +
        (fields.length ? fields.map((f) => `<code>${escapeHtml(f)}</code>`).join(' ') : '<em>none</em>') +
        ` &rarr; ${escapeHtml(effectText)}.</p>`,
    );
  }
  let mirrorHtml = '';
  if (v.claimChecks.length) {
    mirrorHtml =
      `<div class="sub-block mirror">` +
      `<h5 class="sub-block__heading">Mirror: what the engines say against what the card claims</h5>` +
      `<table class="data-table mirror-table"><thead><tr><th>Public claim on the card</th><th>Verdict</th><th>Mentions / runs</th></tr></thead><tbody>` +
      v.claimChecks
        .map((c) => {
          const token = CLAIM_VERDICT_LABELS[c.verdict] ? c.verdict : 'not_measured';
          const mentions =
            c.mentions !== null && c.runs !== null
              ? `${c.mentions} / ${c.runs}`
              : c.mentions !== null
                ? String(c.mentions)
                : '—';
          return (
            `<tr><td>${escapeHtml(c.claimText || claimTitle(c.itemId) || c.itemId || 'claim')}` +
            (c.itemId ? ` <code class="item-id">${escapeHtml(c.itemId)}</code>` : '') +
            `</td><td><span class="claim-verdict claim-verdict--${token}">${escapeHtml(CLAIM_VERDICT_LABELS[token])}</span></td>` +
            `<td>${escapeHtml(mentions)}</td></tr>`
          );
        })
        .join('') +
      `</tbody></table></div>`;
  }
  if (parts.length === 0 && !mirrorHtml) return '';
  return `<div class="result-block service-v11">${parts.join('')}${mirrorHtml}</div>`;
}

/**
 * Render the Result section for match, no_match, service, error, or empty runs.
 * Order for stage readability:
 *   1. Verdict & score (+ stats)
 *   2. Three grounded project ideas (featured largest element) / no_match / service details
 *   3. Reasons, complementary gaps & asked-only topics
 *   4. Not confirmed list
 *
 * @param {object|null|undefined} normalizedResult
 * @param {{ cardsContext?: object|null, expandedRefGroups?: Set<string>|null }|null|undefined} [options]
 * @returns {string}
 */
export function renderResult(normalizedResult, options = {}) {
  const safeOpts = options && typeof options === 'object' ? options : {};
  const cardsContext = safeOpts.cardsContext && typeof safeOpts.cardsContext === 'object' ? safeOpts.cardsContext : {};
  const expandedRefGroups = safeOpts.expandedRefGroups instanceof Set ? safeOpts.expandedRefGroups : new Set();
  // Stage collapse (round 3): reasons, gaps and "not confirmed" show the first N unless expanded.
  const more = {
    limit: typeof safeOpts.listLimit === 'number' ? safeOpts.listLimit : null,
    expanded: safeOpts.expandedMore instanceof Set ? safeOpts.expandedMore : new Set(),
  };
  const customEmptyMessage =
    typeof safeOpts.emptyMessage === 'string' && safeOpts.emptyMessage.trim()
      ? safeOpts.emptyMessage.trim()
      : 'Run a negotiation or select a saved run to see the match score, project ideas, and evidence.';

  if (!normalizedResult || typeof normalizedResult !== 'object' || normalizedResult.kind === 'empty') {
    return (
      `<div class="result-empty">` +
      `<p>${escapeHtml(customEmptyMessage)}</p>` +
      `</div>`
    );
  }

  if (normalizedResult.kind === 'error') {
    const errorsHtml = (Array.isArray(normalizedResult.errors) ? normalizedResult.errors : [])
      .map(
        (err) =>
          `<li class="error-item">` +
          `<strong>${escapeHtml(err?.from || 'system')}:</strong> ${escapeHtml(err?.text || 'Unknown error')}` +
          `</li>`,
      )
      .join('');
    return (
      `<div class="result-error">` +
      `<h3>Run did not complete</h3>` +
      `<p>An error occurred during negotiation. Partial transcript events above remain inspectable.</p>` +
      (errorsHtml ? `<ul class="error-list">${errorsHtml}</ul>` : '') +
      `</div>`
    );
  }

  if (normalizedResult.kind === 'no_match') {
    const nmParts = [
      renderNoMatchStatement(normalizedResult, {
        referenceCalls: typeof safeOpts.referenceCalls === 'number' ? safeOpts.referenceCalls : null,
      }),
    ];
    const m = normalizedResult.match || {};
    if ((Array.isArray(m.reasons) && m.reasons.length) || (Array.isArray(m.complementaryGaps) && m.complementaryGaps.length)) {
      nmParts.push(renderReasonsAndGaps(normalizedResult, cardsContext, expandedRefGroups, more));
    }
    nmParts.push(renderNotConfirmedBlock(m.notConfirmed, more));
    return `<div class="result-content result-content--no-match">${nmParts.filter(Boolean).join('')}</div>`;
  }

  const parts = [renderScoreHeader(normalizedResult)];

  if (normalizedResult.kind === 'service') {
    parts.push(renderServiceV11Block(normalizedResult, cardsContext));
    parts.push(renderServiceResultDetails(normalizedResult, cardsContext, expandedRefGroups, more));
  } else {
    parts.push(renderProjectIdeas(normalizedResult, cardsContext, expandedRefGroups, more));
  }

  parts.push(renderReasonsAndGaps(normalizedResult, cardsContext, expandedRefGroups, more));
  parts.push(renderNotConfirmedBlock(normalizedResult.match?.notConfirmed, more));

  if (Array.isArray(normalizedResult.errors) && normalizedResult.errors.length > 0) {
    parts.push(
      `<div class="result-error result-error--inline">` +
        `<strong>Warnings / errors during run:</strong> ` +
        normalizedResult.errors.map((e) => escapeHtml(e?.text || '')).join(' · ') +
        `</div>`,
    );
  }

  return `<div class="result-content">${parts.filter(Boolean).join('')}</div>`;
}

/* ---------------- Consent & Reveal Renderer ---------------- */

function renderDisclosureColumn(ownerLabel, ownerId, requests, simulated) {
  const safeOwnerId = escapeAttr(ownerId || '');
  const list = Array.isArray(requests) ? requests.filter((r) => r && typeof r === 'object') : [];

  const bodyHtml = list.length
    ? list
        .map((req) => {
          const statusRaw = typeof req.status === 'string' ? req.status : 'pending';
          const isPending = statusRaw === 'pending';
          const statusToken = safeKnown(statusRaw, KNOWN_STATUSES, 'pending');
          const itemIds = Array.isArray(req.item_ids) ? req.item_ids : [];
          const itemCodes = itemIds
            .map((id) => `<code class="item-id">${escapeHtml(id)}</code>`)
            .join(' ');
          return (
            `<article class="disclosure-card${isPending ? ' disclosure-card--pending' : ''}">` +
            `<div class="disclosure-card__top">` +
            `<span>From <strong>${escapeHtml(req.requester_id || 'unknown')}</strong></span>` +
            `<span class="status-pill status-pill--${statusToken}">${escapeHtml(statusRaw)}</span>` +
            (req.simulated || simulated
              ? `<span class="badge badge--simulated">simulated</span>`
              : '') +
            `</div>` +
            (req.reason
              ? `<p class="disclosure-card__reason">${escapeHtml(req.reason)}</p>`
              : '') +
            `<div class="disclosure-card__items">Items: ${itemCodes || '<span class="muted">none</span>'}</div>` +
            (isPending
              ? `<div class="consent-actions">` +
                `<button type="button" class="btn btn--approve" data-action="disclosure-decision" ` +
                `data-owner="${safeOwnerId}" data-request-id="${escapeAttr(req.request_id || '')}" data-decision="approved">` +
                `Approve` +
                `</button>` +
                `<button type="button" class="btn btn--deny" data-action="disclosure-decision" ` +
                `data-owner="${safeOwnerId}" data-request-id="${escapeAttr(req.request_id || '')}" data-decision="denied">` +
                `Deny` +
                `</button>` +
                `</div>`
              : `<div class="muted disclosure-card__decided">` +
                (req.decided_by ? `Decided by ${escapeHtml(req.decided_by)}` : 'Decided') +
                (req.decided_at ? ` · ${escapeHtml(formatTime(req.decided_at))}` : '') +
                `</div>`) +
            `</article>`
          );
        })
        .join('')
    : '<p class="empty-note">No disclosure requests for this owner.</p>';

  return (
    `<div class="disclosure-col">` +
    `<h5 class="disclosure-col__heading">${escapeHtml(ownerLabel)} — disclosure queue</h5>` +
    bodyHtml +
    `</div>`
  );
}

function renderRevealBlock(consent, reveal, simulated) {
  if (!canReveal(consent)) {
    const lockedMsg =
      consent?.state === 'closed'
        ? 'Match closed — nothing further will be revealed. Decline reasons stay private.'
        : 'Reveal locked until both parties confirm the match.';
    return (
      `<div class="reveal-box reveal-box--locked">` +
      `<div class="reveal-box__title">&#128274; Mutual Reveal Block</div>` +
      `<p>${escapeHtml(lockedMsg)}</p>` +
      `</div>`
    );
  }

  const renderPartyReveal = (sideData, fallbackTitle) => {
    if (!sideData || typeof sideData !== 'object') {
      return (
        `<div class="reveal-party">` +
        `<h5>${escapeHtml(fallbackTitle)}</h5>` +
        `<p class="muted">Contact unlocked upon mutual confirmation.</p>` +
        `</div>`
      );
    }
    const name = escapeHtml(sideData.display_name || sideData.owner_id || fallbackTitle);
    const contact = sideData.contact ? escapeHtml(sideData.contact) : null;
    const items = Array.isArray(sideData.items) ? sideData.items : [];
    return (
      `<div class="reveal-party">` +
      `<h5>${name}</h5>` +
      `<div class="reveal-contact"><strong>Contact:</strong> ${
        contact ? `<code>${contact}</code>` : '<span class="muted">not listed on card</span>'
      }</div>` +
      (items.length
        ? `<ul class="reveal-items">${items
            .map(
              (it) =>
                `<li><strong>${escapeHtml(it?.title || it?.id || '')}</strong>` +
                (it?.summary ? ` — ${escapeHtml(it.summary)}` : '') +
                `</li>`,
            )
            .join('')}</ul>`
        : `<p class="muted">No additional reveal-on-match items attached.</p>`) +
      `</div>`
    );
  };

  const hasAB = Boolean(reveal && typeof reveal === 'object' && (reveal.a || reveal.b));
  let contentHtml = `<p>Both parties confirmed. Contact details and approved match items are unlocked.</p>`;
  if (hasAB) {
    contentHtml = `<div class="reveal-grid">${renderPartyReveal(reveal.a, 'Party A')}${renderPartyReveal(reveal.b, 'Party B')}</div>`;
  } else if (reveal && typeof reveal === 'object') {
    contentHtml = `<pre class="tool-code">${escapeHtml(JSON.stringify(reveal, null, 2))}</pre>`;
  }

  return (
    `<div class="reveal-box reveal-box--unlocked">` +
    `<div class="reveal-box__header">` +
    `<div class="reveal-box__title">&#128275; Mutual Reveal Unlocked</div>` +
    (simulated || reveal?.simulated
      ? `<span class="badge badge--simulated">simulated</span>`
      : '') +
    `</div>` +
    `<p class="reveal-box__sub">Both parties confirmed. Private items remain permanently hidden.</p>` +
    contentHtml +
    `</div>`
  );
}

/**
 * Render the Consent & Disclosure Queue section.
 * Total for null, undefined, or partial params (including { parties: null }).
 *
 * @param {{
 *   consent?: object|null,
 *   parties?: { a?: object|null, b?: object|null }|null,
 *   disclosuresA?: Array<object>|null,
 *   disclosuresB?: Array<object>|null,
 *   reveal?: object|null,
 *   simulated?: boolean,
 *   hasRun?: boolean
 * }|null|undefined} params
 * @returns {string}
 */
export function renderConsentPanel(params) {
  const safe = params && typeof params === 'object' ? params : {};
  const hasRun = safe.hasRun !== undefined ? Boolean(safe.hasRun) : true;

  if (!hasRun) {
    return `<p class="empty-note">Select or start a run to manage mutual consent and disclosure requests.</p>`;
  }

  const consent = safe.consent && typeof safe.consent === 'object' ? safe.consent : {};
  const rawParties = safe.parties && typeof safe.parties === 'object' ? safe.parties : {};
  const partyA = safePartyObj(rawParties.a, 'a', 'Party A');
  const partyB = safePartyObj(rawParties.b, 'b', 'Party B');
  const disclosuresA = Array.isArray(safe.disclosuresA) ? safe.disclosuresA : [];
  const disclosuresB = Array.isArray(safe.disclosuresB) ? safe.disclosuresB : [];
  const reveal = safe.reveal && typeof safe.reveal === 'object' ? safe.reveal : null;
  const simulated = Boolean(safe.simulated);

  const stateRaw = typeof consent.state === 'string' ? consent.state : 'awaiting';
  const stateToken = safeKnown(stateRaw, KNOWN_STATUSES, 'awaiting');
  const stateLabel =
    stateRaw === 'confirmed'
      ? 'Confirmed by both'
      : stateRaw === 'closed'
        ? 'Closed'
        : 'Awaiting both confirmations';

  const nameA = cleanDisplayName(partyA, 'Party A');
  const nameB = cleanDisplayName(partyB, 'Party B');

  const renderPartyBox = (partyKey, name, partyConsent) => {
    const statusRaw = typeof partyConsent?.status === 'string' ? partyConsent.status : 'pending';
    const partyCardToken = safeKnown(statusRaw, KNOWN_PARTY_STATUSES, 'pending');
    const statusToken = safeKnown(statusRaw, KNOWN_STATUSES, 'pending');
    const at = partyConsent?.at ? formatTime(partyConsent.at) : '';
    const disabled = stateRaw === 'closed' && statusRaw !== 'pending';
    return (
      `<div class="consent-party-card consent-party-card--${partyCardToken}">` +
      `<div class="consent-party-card__top">` +
      `<div>` +
      `<span class="role-badge">Party ${escapeHtml(partyKey.toUpperCase())}</span>` +
      `<h5>${escapeHtml(name)}</h5>` +
      `</div>` +
      `<span class="status-pill status-pill--${statusToken}">${escapeHtml(statusRaw)}</span>` +
      `</div>` +
      (at ? `<div class="muted consent-time">Updated at ${escapeHtml(at)}</div>` : '') +
      `<div class="consent-actions">` +
      `<button type="button" class="btn btn--confirm" data-action="party-consent" ` +
      `data-party="${escapeAttr(partyKey)}" data-decision="confirmed"` +
      `${statusRaw === 'confirmed' || disabled ? ' disabled' : ''}>Confirm</button>` +
      `<button type="button" class="btn btn--decline" data-action="party-consent" ` +
      `data-party="${escapeAttr(partyKey)}" data-decision="declined"` +
      `${statusRaw === 'declined' || disabled ? ' disabled' : ''}>Decline</button>` +
      `</div>` +
      `</div>`
    );
  };

  return (
    `<div class="consent-layout">` +
    `<div class="consent-state-bar">` +
    `<div>` +
    `<strong>Match consent state:</strong> ` +
    `<span class="status-pill status-pill--${stateToken}">${escapeHtml(stateLabel)}</span>` +
    `</div>` +
    (simulated ? `<span class="badge badge--simulated">Simulated in static mode</span>` : '') +
    `</div>` +
    `<div class="consent-parties-grid">` +
    renderPartyBox('a', nameA, consent.a) +
    renderPartyBox('b', nameB, consent.b) +
    `</div>` +
    renderRevealBlock(consent, reveal, simulated) +
    `<div class="disclosures-grid">` +
    renderDisclosureColumn(nameA, partyA.id, disclosuresA, simulated) +
    renderDisclosureColumn(nameB, partyB.id, disclosuresB, simulated) +
    `</div>` +
    `</div>`
  );
}
