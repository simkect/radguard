# Legacy CETI / KBC batch import

`backend/radguard/legacy_import.py` imports the laboratory's legacy Word
reports (the KBC Podgorica / CETI dosimetry reports) into the RadGuard fact log.
It is a **trusted operator tool**, not a public ingestion endpoint: `.doc`
conversion happens on the host, and only the resulting structured rows are sent
through the same `receive_reading` kernel as the cockpit.

## What the importer reads

The reports contain a metadata table followed by seven department tables
(RADIOTERAPIJA, ORTOPEDIJA, NUKLEARNA MEDICINA, KARDIOLOGIJA, OPERACIONI BLOK,
GRUDNA HIRURGIJA, ANGIO SALA). Each table has five columns:

| Report column | RadGuard field |
|---|---|
| `Br.` | row index (evidence) |
| `Ime i Prezime` | `person_ref` (suffix `– Spoljašnji` / `– Unutrašnji` removed) |
| `Br. Protokola CETI` | `badge_id` (`CETI-<protocol>`) and `evidence.dosimeter_serial` |
| `Lični ekvivalent doze Hp(10) (mSv)` | `value` (`quantity = Hp(10)`, `unit = mSv`) |
| `Kumulativna doza u toku godine (mSv)` | `evidence.cumulative_dose_mSv` |

Metadata stored in evidence on every imported reading: report number, report
date, institution, contract, responsible person, exposure period, method,
instrument, measurement uncertainty, department, protocol, position
(external/internal), internal protocol/dose, `Procjena` estimate, source file,
row index and the source document SHA-256.

### Edge cases handled

- **External/internal pairs** — the external row becomes the reading; the
  internal row and its estimate are preserved as evidence, so the person is not
  double-counted.
- **`Procjena: 0.09`** — attached as `evidence.estimate_mSv`.
- **`/`, `Porodiljsko`, `Specijalizacija`** — no numeric dose; the row is counted
  as skipped, not invented.
- **`014`** — legacy dropped decimal point, normalised to `0.14`.
- **Merged cells** — HTML tables are parsed structurally, not by line order, so
  blank leading cells and merged estimate rows do not shift the columns.
- **Exposure period** — taken from `Vrijeme izlaganja dozimetara`; a one-year
  typo (e.g. `09.01.2017` → `09.02.2018`) is corrected to the end year when the
  corrected span is plausible, otherwise the file-name months are used.
- **Duplicate imports** — a stable `provider_event_id` derived from report,
  department, person, protocol and period means re-running a file emits
  `dedup.duplicate_suppressed` instead of double-counting.

## Upload from the cockpit (no CLI)

RSO/Admin accounts can upload a `.doc` directly on **Unos podataka → Ingestion**:

1. drop the `.doc` on the "Select or drop a .docx or .doc report" panel;
2. the client checks the OLE2 magic byte and 25 MiB ceiling;
3. the server converts it in a sandboxed subprocess, imports every department
   row through the same fenced kernel, and returns a summary (period,
   departments, imported/skipped/duplicate/error counts);
4. **Open first scope** jumps to the first imported reading.

Physicians/auditors cannot see the ingestion screen at all. The `.doc` path is
separate from the hardened `.docx` ZIP gate and the 5 MiB `.docx` ceiling.

## Run it

```bash
cd backend
../.venv/bin/python -m radguard.legacy_import \
  --path "/Users/ga-23/Downloads/1 KBC PODGORICA kategorija A januar 2018 do februar 2018.doc" \
  --dry-run

../.venv/bin/python -m radguard.legacy_import \
  --path "/path/to/reports" --glob "*.doc" --actor import.ceti
```

Options:

| Option | Meaning |
|---|---|
| `--path` | a file, a directory, or a glob |
| `--glob` | pattern used for a directory (default `*.doc`) |
| `--limit N` | stop after N files (useful for a trial batch) |
| `--dry-run` | parse and report without writing |
| `--actor` | audit actor (default `import.ceti`) |
| `--quiet` | only the final summary |

`.doc`/`.docx` conversion uses **textutil** on macOS or **LibreOffice**
(`soffice --headless`) elsewhere. Install one of them on the import host.

The importer is sequential because each reading is a fenced transaction. For a
large archive, run it in batches (`--limit`) and restart the backend afterwards.

## After the import

Restart the backend so its in-memory projection is rebuilt from the new facts:

```bash
cd backend && ../.venv/bin/python -m radguard.run
```

Then refresh the cockpit (Cmd-Shift-R). The scope list, Physician Cockpit,
eligibility, calculation and audit chain will include the imported readings.

## Forecast behaviour

- **1–2 validated readings** — visible as a **limited-history fallback**: the
  last observation is carried forward, labelled `Ograničena istorija`, with an
  explicit “not a validated model / C-06 open” notice.
- **3+ validated readings** — `ml-dose-v1` (gradient-boosted history model with a
  90% split-conformal interval) is used when its artifact is available. If the
  artifact is unavailable, the deterministic fallback uses a recency-weighted
  mean of the last three readings (0.5 newest, 0.3 middle, 0.2 oldest) plus the
  observed range (`det-fallback-v1`).
- **Governed validation study active** — the hierarchical log-normal study path
  (`hln-v1`) is used; `validation_study` remains false in the reference demo.
- None of these paths is a determination, and C-06 remains open.

The sample KBC report (January–February 2018) imported **52 readings across 7
departments**; 39 rows have no numeric dose (maternity leave, specialisation, or
`/`) and are reported as skipped.

## Internal dosimeter readings

The KBC tables carry a second, internal dosimeter row for each person
(`Unutrašnji`). The importer now creates it as a separate scope, not as a
hidden field on the external row:

- badge `CETI-INT-<protocol>`
- placement `internal` / **interni dozimetar**
- evidence keeps both protocols (`protocol` and `internal_protocol`)
- the internal scope is visible in the Command Deck, the person scope list and
  the scope drawer, with its own limit comparison
- internal readings are **excluded** from the person's cumulative dose and from
  the forecast history, so they cannot be double-counted
- forecast for an internal scope returns `unavailable` (not applicable)

Re-importing the same file is idempotent: external and internal provider-event
IDs are stable and suppress duplicates independently.

## Limits

- Parsing is format-specific (CETI/KBC tables). A new provider layout needs its
  own parser or a mapping layer.
- Names and CETI protocols are the identity keys; spelling variants become
  separate people/badges.
- The importer does not infer corrections/supersession between files. If a
  corrected report is issued, use the cockpit's correction workflow explicitly.
- `.doc` conversion depends on the host converter; malformed documents fail the
  file, not the batch.
