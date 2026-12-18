# Third-party notices

As of 13.12.2026 ContextBridge contains **no copied third-party source code**. Runtime dependencies are listed in
`pyproject.toml` (mcp, jsonschema, pypdf) under their own licences.

Read as reference only (no code copied, nothing run):

| What | From | Licence | How used |
|---|---|---|---|
| Field names of Claude's `projects.json` (project `uuid`, `name`, `prompt_template`, `docs[uuid, filename, content, created_at]`) | basicmachines-co/basic-memory, `src/basic_memory/importers/claude_projects_importer.py` | AGPL-3.0 | format facts only, checked against our own reader in `contextbridge/brain/sources.py` |
| Retrieval-into-prompt pattern, L0/L1 bio prompts | mindverse/Second-Me (`lpm_kernel/L0/prompt.py`, `api/domains/kernel2/services/prompt_builder.py`) | Apache-2.0 | read; not adopted (see `_status/E1.md`) |

If code under a compatible licence (MIT, Apache-2.0, BSD) is ported later, its notice goes here with the file it came from.
