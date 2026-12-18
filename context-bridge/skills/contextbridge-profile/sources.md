# Where each source comes from

The person gets every export themselves; you explain how and wait. Menus change, so say "at the time this was
written" and let the person look for the current wording.

## Claude data export
In claude.ai: Settings, then Privacy, then "Export data". A download link arrives by email; the file is a zip
with `conversations.json` (and projects). Pass the zip or the unpacked folder: `--claude-export PATH`.
It contains every chat of the account. Before ingesting, say so. If the person prefers to open it bit by bit, that is
`--mode careful`: every chat waits for their review and they release sources or documents with `cb brain review`.

## Memory-export answer
The prompt is in `memory_export_prompt.txt` (identical to `docs/MEMORY_EXPORT_PROMPT.md` in the project). The answer
is the assistant's summary of what it knows about the person: self-reported, so it is weaker evidence than a file.
The person reads and edits it, then saves it as a `.md` or `.txt` file: `--memory-export FILE`.

## Obsidian vault or any notes folder
The vault is a plain folder of `.md` files; any folder with `.md`, `.txt` or `.pdf` works: `--notes DIR`.
Subfolders are read too, so check them first (see step 3 of the skill). Daily notes and journals are the usual
place for private material.

## Google Drive (local copy)
Our code does not call Google. Two ways to get a local copy:
- Google Drive for desktop: the synced folder (on a Mac usually under `~/Library/CloudStorage/GoogleDrive-...`);
  pick only the subfolders that matter, not the whole drive.
- Google Takeout (takeout.google.com), Drive only: a zip; Docs are exported as `.docx`, Sheets as `.xlsx`.
Pass the folder: `--drive DIR` (repeatable). For a company brain, use the shared drive folders of the organisation:
`cb brain build --kind company --drive "<shared folder>" ...`; folders named `private/` inside stay private.

## Interview
See `interview.md`.

## Fictional personas (demos only)
`cb brain build ... --persona ID` builds a brain from a persona shipped in the project (`personas/<id>/`). On stage and in any shared
build only fictional personas are used.
