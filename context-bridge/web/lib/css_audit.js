/**
 * Pure helpers to extract emitted CSS class names from HTML strings
 * and defined class selectors from CSS stylesheets for automated CSS coverage tests.
 * Zero DOM dependencies.
 */

/**
 * Extract all unique class names appearing in `class="..."` attributes of an HTML string.
 * @param {string} html
 * @returns {Set<string>}
 */
export function extractEmittedClasses(html) {
  const classes = new Set();
  if (typeof html !== 'string' || !html) {
    return classes;
  }
  const attrRe = /\bclass="([^"]*)"/g;
  let match;
  while ((match = attrRe.exec(html)) !== null) {
    const tokens = match[1].split(/\s+/);
    for (const token of tokens) {
      if (token) {
        classes.add(token);
      }
    }
  }
  return classes;
}

/**
 * Extract all unique `.class-name` selectors defined in a CSS stylesheet string.
 * Strips comments and property blocks `{ ... }` so decimal values like `.5rem`
 * inside declarations are never misread as class names.
 *
 * @param {string} cssText
 * @returns {Set<string>}
 */
export function extractCssClasses(cssText) {
  const defined = new Set();
  if (typeof cssText !== 'string' || !cssText) {
    return defined;
  }
  // Remove CSS comments
  const noComments = cssText.replace(/\/\*[\s\S]*?\*\//g, '');
  // Extract selector text outside declaration blocks while keeping @media bodies intact
  const selectorChunks = [];
  let depth = 0;
  let buf = '';
  let inMediaHeader = false;

  for (let i = 0; i < noComments.length; i += 1) {
    const ch = noComments[i];
    if (ch === '{') {
      const trimmed = buf.trim();
      if (trimmed.startsWith('@media') || trimmed.startsWith('@supports')) {
        inMediaHeader = true;
        buf = '';
      } else {
        if (depth === 0 || (depth === 1 && inMediaHeader)) {
          selectorChunks.push(trimmed);
        }
        buf = '';
      }
      depth += 1;
    } else if (ch === '}') {
      depth = Math.max(0, depth - 1);
      if (depth === 0) {
        inMediaHeader = false;
      }
      buf = '';
    } else {
      buf += ch;
    }
  }

  const classRe = /\.([a-zA-Z_-][a-zA-Z0-9_-]*)/g;
  for (const chunk of selectorChunks) {
    let m;
    while ((m = classRe.exec(chunk)) !== null) {
      defined.add(m[1]);
    }
  }
  return defined;
}

/**
 * Return sorted list of class names present in emitted HTML that have no rule in CSS.
 * @param {string} html
 * @param {string} cssText
 * @returns {Array<string>}
 */
export function findUnstyledClasses(html, cssText) {
  const emitted = extractEmittedClasses(html);
  const defined = extractCssClasses(cssText);
  const missing = [];
  for (const cls of emitted) {
    if (!defined.has(cls)) {
      missing.push(cls);
    }
  }
  missing.sort();
  return missing;
}
