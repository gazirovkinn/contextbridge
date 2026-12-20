// Saved run files (web/sample/api/runs/<run_id>.json) are exported from the kept runs in runs/. The public copy of
// the repository leaves both out on purpose. A test that reads them is skipped with this reason when they are
// absent, and runs unchanged when they are present. Not a test file itself (no .test.js suffix).
import { existsSync, readFileSync } from 'node:fs';

const web = (rel) => new URL(`../${rel}`, import.meta.url);

function listedRunIds() {
  try {
    return JSON.parse(readFileSync(web('sample/api/runs.json'), 'utf8')).map((e) => e.run_id);
  } catch {
    return null;
  }
}

// Returns false when every needed file exists, else the skip reason (a string) for node:test's { skip }.
// No run ids: every run listed in web/sample/api/runs.json is needed.
export function skipUnlessSavedRuns(...runIds) {
  const ids = runIds.length ? runIds : listedRunIds();
  const missing = ids === null
    ? ['web/sample/api/runs.json']
    : ids.map((id) => `web/sample/api/runs/${id}.json`).filter((rel) => !existsSync(web(rel.slice(4))));
  if (!missing.length) return false;
  const more = missing.length > 1 ? ` and ${missing.length - 1} more` : '';
  return `saved run file absent: ${missing[0]}${more} (the public repository leaves saved runs out on purpose; ` +
    'export them with `cb demo --export-sample` in a checkout that has runs/)';
}
