# SpecGap

**Feedback that routes itself.**

SpecGap is a feedback-capture and spec-matching tool for agentic coding workflows. Human testers and agent probes submit into the same system, usually with a screenshot or a short note. SpecGap reads the specs your agents deposited and decides whether the issue was specified, explicitly excluded, or never written down, then hands the result to the right agent.

- **Specified but broken** routes to the coding agent with the failing acceptance criterion attached.
- **Never specified** routes to the design or spec agent so the spec gets reconsidered, not patched.
- **Explicitly out of scope** matches a non-goal. It is not a bug and not a design gap.
- **Low confidence** waits for a person.

No more dumping feedback into a pile and hoping the model guesses what to do with it.

## The Problem

When an AI coding agent builds a feature, feedback comes back as text: "the export button is grayed out." Was that in the spec? An edge case nobody thought of? Explicitly excluded? Today that judgment lives in the model's head at inference time, every time, from scratch, with no evidence. SpecGap makes it a lookup.

The same gap shows up across sessions. Agents treat the code in front of them as the documentation. The next session rewrites a feature, tramples an earlier decision, or picks up work the last spec excluded. A deposited spec stays put. Changing the contract means depositing a new spec with `supersedes`. Later notes, from a person or from a probe, are scored against that record.

## How It Works

```mermaid
graph TD
    A[Spec Registry<br/>YAML specs deposited by agents] --> C[SpecGap Matcher]
    B[Feedback Widget<br/>text + screenshot + context] --> C
    C -->|High similarity to an acceptance criterion| D[Coding Agent<br/>Bug: it was specified]
    C -->|Matches a non-goal| G[Out of scope<br/>Do not route]
    C -->|No match| E[Design / Spec Agent<br/>Design gap: never specified]
    C -->|Low confidence| F[Human Review]
```

Human notes and agent probes both enter the matcher above. A probe does not get its own queue.

1. Upstream agents deposit specs before writing code. `specgap check` fails a diff that changes product code without a spec file or a `Spec-Id:` marker.
2. People and agent probes submit feedback through the local widget, the CLI, a JSON file, or MCP.
3. SpecGap embeds the feedback and scores it against every active spec covering that page.
4. The agent graph receives a structured handoff: classification, winning spec id, similarity score, and a prompt.
5. The agent acts on `routed_to`, then a person or the agent marks the item resolved or deposits an amended spec.

## Why this matters

The deposited spec is the contract later sessions are judged against, after the code has moved on. Acceptance criteria send a broken implementation to the coding agent. Non-goals keep excluded work out of scope, whether a tester or a sweep asks for it again. Anything that matches neither is unspecified, so it goes to the design agent instead of becoming an automatic code edit. "Was this supposed to be here?" is a lookup on those deposited lines.

## Why Non-Goals Matter

Most spec formats capture what to build. SpecGap requires agents to declare what they will not build. "Please add PDF export" then matches a non-goal instead of becoming a design gap. A sweep that asks for the same thing takes that route too. No agent time wasted.

## Install

Python 3.11 or newer.

```bash
pip install -e ".[dev]"
specgap demo
```

`specgap demo` is the one-command look. It uses an offline lexical embedder, downloads nothing, and writes no files. Lexical matching misses paraphrases. The shipped notes in this repo are scored by the local model.

The default embedder is local (`BAAI/bge-small-en-v1.5` via fastembed, about 70 MB). The first `specgap triage` or `specgap explain` downloads it. On a typical connection that is under a minute, and the weights stay cached after that. No API key and no SpecGap service.

To use OpenAI instead:

```yaml
embedding:
  provider: openai
  model: text-embedding-3-small
```

Set `OPENAI_API_KEY`. `embedding.provider: lexical` is the same bag-of-words embedder the demo uses.

## Use it in a project

SpecGap is not on PyPI. Install it into the app, keep the specs in that app, and run the commands from the app root. SpecGap walks up from the working directory until it finds `specgap.yaml`, and paths in that file are relative to the file.

### 1. Install

Python 3.11 or newer. Pin the commit in CI so a later SpecGap change does not move the check under you.

```bash
python3.11 -m venv .venv
.venv/bin/pip install "specgap @ git+https://github.com/ZachTheZebra/specgap.git"
.venv/bin/specgap demo
```

### 2. Point it at the app

Add `specgap.yaml` at the app root. `ci.code_paths` is the product tree. With it empty, every changed file outside a small denylist counts as product code, including `package.json`.

```yaml
registry:
  path: ./specs
feedback:
  path: ./feedback
embedding:
  provider: fastembed
  model: BAAI/bge-small-en-v1.5
threshold: 0.72
review_band: 0.10
ambiguity_margin: 0.05
ci:
  code_paths:
    - src
    - app
```

Commit `specs/` and `specs/manifest.json`. Feedback can stay on the machine that captured it. Add `feedback/` to `.gitignore` when the notes are not part of the repo.

### 3. Deposit the first spec

Write the draft outside `specs/`. `specgap deposit` copies it to `specs/<spec_id>.yaml` and records a sha256 in `specs/manifest.json`. A file you drop into `specs/` yourself is not deposited, and `specgap validate` fails. Deposit also refuses a path that is already the registry file, so the draft has to live somewhere else.

```yaml
# drafts/FEAT-0001.yaml
spec_id: FEAT-0001
agent: design-agent
feature: CSV export of event list
intent: Users can download the current filtered event list as a CSV.
acceptance_criteria:
  - Export button is visible when the user has the export permission
non_goals:
  - Exporting the event list as a PDF file
source_files:
  - src/components/EventList.tsx
pages:
  - /events
created_at: 2026-12-22T00:00:00Z
updated_at: 2026-12-22T00:00:00Z
```

```bash
.venv/bin/specgap deposit drafts/FEAT-0001.yaml
.venv/bin/specgap validate
```

Commit the file deposit wrote and the manifest. Do not edit either after that. A behavior change is a new `spec_id` with `supersedes: FEAT-0001`, deposited the same way. The id it replaces has to already be in the manifest. Field rules are in [SPEC_SCHEMA.md](SPEC_SCHEMA.md).

Leave `source_files` empty, or set `implemented: false`, when the slice is specified and not built yet. A match then asks for the slice instead of a bug fix.

### 4. Link code to that spec

`specgap check` fails a product diff that neither changes a `specs/*.yaml` file nor cites a deposited id. The citation is a line in the commit message or the diff:

```text
Spec-Id: FEAT-0001
```

Use that only when the named spec already covers the change. A new behavior is a new deposited spec in the same change, which links the diff by itself.

```bash
.venv/bin/specgap check --base origin/main
```

### 5. Take feedback and triage

```bash
.venv/bin/specgap ingest --text "the export button is grayed out" \
  --url https://app.example.com/events \
  --persona qa
.venv/bin/specgap triage --open
.venv/bin/specgap explain FB-...
```

The first triage downloads the local model, about 70 MB. Read `routed_to` and the prompt. The loop after that is [Agent workflow](#agent-workflow). To capture from the running app, use [Widget](#widget). To let an agent call the same tools, use [MCP](#mcp) with the venv's `specgap` on `PATH`.

### 6. Run the check in CI

`actions/checkout` needs full history. `specgap check` diffs against the pull request base, or against the commit before a push.

```yaml
# .github/workflows/specgap.yml in the app repo
name: specgap
on:
  pull_request:
  push:
    branches: [main]
jobs:
  specgap:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install "specgap @ git+https://github.com/ZachTheZebra/specgap.git@<commit>"
      - run: specgap validate
      - name: Link product code to a deposited spec
        env:
          EVENT: ${{ github.event_name }}
          BASE_REF: ${{ github.base_ref }}
          BEFORE: ${{ github.event.before }}
        run: |
          if [ "$EVENT" = "pull_request" ]; then
            git fetch origin "$BASE_REF"
            specgap check --base "origin/$BASE_REF"
          elif [ "$BEFORE" = "0000000000000000000000000000000000000000" ]; then
            echo "no parent commit; skipping link check"
          else
            specgap check --base "$BEFORE"
          fi
```

Replace `<commit>` with the SpecGap SHA you installed. `specgap validate` fails when a spec file has no manifest hash, or when a deposited file was edited in place.

## Quick Start

From this repo, after install:

```bash
specgap demo
```

That prints three handoffs, including the prompt an agent would run:

```text
DEMO-specified
  classification: specified
  winning_spec: DEMO-1
  match: Export button is visible when the user has the export permission
  score: 0.905
  routed_to: coding-agent
  considered: DEMO-1
  prompt: |
    Bug against DEMO-1 (CSV export).
    The feedback matches this acceptance criterion:
    Export button is visible when the user has the export permission

    Feedback (https://example.com/events, persona unspecified): The export button is not visible when the user has the export permission
    Screenshot: none

    Fix the implementation so this criterion holds. Do not expand scope beyond the spec.
  scores: acceptance 0.905, non-goal 0.252, intent 0.000
  rule: threshold 0.72, review floor 0.62, ambiguity margin 0.05
  top acceptance:
    0.905  DEMO-1  Export button is visible when the user has the export permission
  top non-goals:
    0.252  DEMO-1  PDF export

DEMO-excluded
  classification: out_of_scope
  winning_spec: DEMO-1
  match: PDF export
  score: 0.775
  routed_to: none
  considered: DEMO-1
  prompt: |
    Out of scope for DEMO-1 (CSV export).
    The feedback matches this non-goal:
    PDF export

    Feedback (https://example.com/events, persona unspecified): I want PDF export
    Screenshot: none

    Do not treat this as a bug or a design gap. The spec explicitly excludes it.
  scores: acceptance 0.195, non-goal 0.775, intent 0.000
  rule: threshold 0.72, review floor 0.62, ambiguity margin 0.05
  top acceptance:
    0.195  DEMO-1  Export button is visible when the user has the export permission
  top non-goals:
    0.775  DEMO-1  PDF export

DEMO-gap
  classification: unspecified
  winning_spec: DEMO-1
  match: Export button is visible when the user has the export permission
  score: 0.000
  routed_to: design-agent
  considered: DEMO-1
  prompt: |
    Design gap. No acceptance criterion or non-goal covers this feedback.
    Nearest spec DEMO-1 (CSV export), acceptance: Export button is visible when the user has the export permission
    Feedback (https://example.com/events, persona unspecified): The columns look odd
    Screenshot: none

    Reconsider the spec. Do not patch the code as if this were a bug.
  scores: acceptance 0.000, non-goal 0.000, intent 0.000
  rule: threshold 0.72, review floor 0.62, ambiguity margin 0.05
  top acceptance:
    0.000  DEMO-1  Export button is visible when the user has the export permission
  top non-goals:
    0.000  DEMO-1  PDF export

Demo used the lexical embedder. No model was downloaded.
Lexical matching misses paraphrases. The shipped corpus uses specgap triage.
```

The shipped corpus uses the local model. `specgap explain` prints the same shape and does not write the handoff back:

```bash
specgap validate
specgap explain FB-export-grayed
```

```text
FB-export-grayed
  classification: specified
  winning_spec: FEAT-0044
  match: Export button is visible when the user has the export permission
  score: 0.810
  routed_to: coding-agent
  considered: FEAT-0043, FEAT-0044
  prompt: |
    Bug against FEAT-0044 (CSV export of event list).
    The feedback matches this acceptance criterion:
    Export button is visible when the user has the export permission

    Feedback (https://app.example.com/events, persona qa): the export button is grayed out
    Screenshot: feedback/screenshots/export-button.png

    Fix the implementation so this criterion holds. Do not expand scope beyond the spec.
  scores: acceptance 0.810, non-goal 0.675, intent 0.573
  rule: threshold 0.72, review floor 0.62, ambiguity margin 0.05
  top acceptance:
    0.810  FEAT-0044  Export button is visible when the user has the export permission
    0.720  FEAT-0044  Clicking export downloads a CSV matching the current filters and sort
    0.597  FEAT-0044  File name includes the filter summary and an ISO timestamp
  top non-goals:
    0.675  FEAT-0044  Sending the export on a schedule or by email
    0.665  FEAT-0044  Exporting the event list as a PDF file
    0.600  FEAT-0044  Downloading the event list as an Excel .xlsx workbook
```

`specgap explain FB-agent-export` is that same grayed-out report from `accessibility-persona`. The label is still specified at 0.810. The prompt line reads `Feedback from agent accessibility-persona (https://app.example.com/events, persona accessibility-persona): the export button is grayed out`.

`specgap explain FB-pdf-export` is the out-of-scope twin. The winning line is the PDF non-goal at 0.801, `routed_to` is `none`, and the prompt says the spec explicitly excludes it. The screenshot on that note is `feedback/screenshots/pdf-request.png`.

`specgap triage --open` classifies every item with status `new`, prints the handoff, and stores it. Add `--verbose` for the same top-three scores `explain` prints. `specgap triage --all` reclassifies items that are already triaged. Resolved items are skipped.

Config lives in `specgap.yaml`:

```yaml
registry:
  path: ./specs
feedback:
  path: ./feedback
embedding:
  provider: fastembed
  model: BAAI/bge-small-en-v1.5
threshold: 0.72
review_band: 0.10
ambiguity_margin: 0.05
```

Ingest one note. `--context` is extra text embedded with the description (a feature flag, a component name). It does not pick which specs are considered.

```bash
specgap ingest --text "the export button is grayed out" \
  --url https://app.example.com/events \
  --viewport 1440x900 \
  --persona qa \
  --context "component=ExportButton flag=export_v2"
```

Or a JSON object, a JSONL file, or a folder of JSON files:

```bash
specgap ingest --file note.json
specgap ingest --jsonl batch.jsonl
specgap ingest --watch ./inbox
```

Deposit a new spec. The id is frozen after this; amendments are a new file with `supersedes`.

```bash
specgap deposit drafts/FEAT-0099.yaml
```

The capture widget is under [Widget](#widget). `specgap serve` hosts it at http://127.0.0.1:8765.

`specgap tune` prints the current threshold. Fitting a threshold from a labeled corpus is not implemented.

## Agent workflow

This is the loop a team wires up. SpecGap stops at the handoff object. The agent graph owns what happens after `routed_to`.

1. **Deposit the spec** before the code. The draft stays outside `specs/`: `specgap deposit drafts/FEAT-0099.yaml`.
2. **Write the code** the spec names. Commit the spec file with the code. When the deposited spec already covers the change, a `Spec-Id: FEAT-0099` line in the commit message is enough for `specgap check`.
3. **Feedback arrives** from the widget, `specgap ingest`, or a JSON file. Status stays `new`.
4. **Triage.** `specgap triage` stores a handoff on each open item. `specgap explain FB-...` shows why, including the top three acceptance criteria and non-goals, and leaves the file alone.
5. **Hand off.** Read `routed_to` and run `prompt`:
   - `coding-agent` — the behavior was specified. The prompt names the criterion. A built spec asks for a fix. A spec with no `source_files`, or with `implemented: false`, asks for the slice to be built.
   - `design-agent` — nothing in the active specs covers it. Reconsider the spec. Deposit a new `spec_id` if the behavior should exist.
   - `none` — a non-goal won. Leave the code and the spec as they are.
   - `human-review` — the score is near the threshold, or a criterion and a non-goal are too close. A person decides before any agent edits.
6. **Close the loop.** `specgap resolve FB-...` sets status to `resolved` after the fix or the decision lands. Resolve does not edit a spec. A behavior change is a new spec with `supersedes`, then `specgap deposit`.

### Agent sweeps

Human testers and agent probes submit through the same ingest paths and are triaged the same way. `source` is `human` or `agent` and defaults to `human`. It does not change the similarity score or the label. `confidence` is the probe's own certainty, for filtering later. It is not the cosine score.

Probes belong here so their findings are held to the original contract, including the non-goals. A sweep that files a real miss takes the coding route. A sweep that asks for excluded work stays out of scope. An idea that was never specified goes to the design agent, not straight into a code change.

```bash
specgap ingest --text "the export button is grayed out" \
  --url https://app.example.com/events \
  --source agent \
  --agent-id accessibility-persona \
  --probe-type visual \
  --confidence 0.9
```

A JSON file, JSONL, the local widget, and MCP `classify_feedback` accept `source`, `agent_id`, `probe_type`, and `confidence`. When the source is `agent`, the handoff names that agent and the prompt starts with `Feedback from agent <agent_id>`.

The same object is `specgap.classify_feedback` in process, and the MCP tool `classify_feedback` (pass `feedback_id` to store the handoff, or `description` for a one-off). Both accept `context` and the provenance fields.

## Example corpus

The specs in `specs/` and the notes in `feedback/` are enough to see every route. `FEAT-0044` replaces `FEAT-0042`, so the old export spec is on disk and is not scored. Filters and export both cover `/events`. Notification settings cover `/settings` only.

`FB-export-grayed` and `FB-pdf-export` point at placeholder screenshots under `feedback/screenshots/` so the widget path shows up in the prompt. Those notes stay `status: new` in the repo.

| Feedback | Classification | Routes to |
| --- | --- | --- |
| "the export button is grayed out" | specified (`FEAT-0044`, visibility criterion) | coding agent |
| "The status filter is missing the Closed option" | specified (`FEAT-0043`) | coding agent |
| "The downloaded file name should include an ISO timestamp" | specified (`FEAT-0044`, the amended criterion) | coding agent |
| "I can't turn email notifications off" on `/settings` | specified (`FEAT-0050`) | coding agent |
| "Please add PDF export" | out of scope | nobody |
| "Can you email me the export every Monday" | out of scope | nobody |
| "The columns look odd" | unspecified | design / spec agent |
| "The filter area is confusing" | needs review | human review |
| "the export button is grayed out" from `accessibility-persona` | specified (`FEAT-0044`) | coding agent |
| "Please add PDF export" from `edge-case-sweeper` | out of scope | nobody |

## Routing rules

Scores are cosine similarity against the lines of the specs that cover the page. Intent is embedded and reported. Only acceptance criteria and non-goals choose the label.

| Situation | Classification | Routes to |
| --- | --- | --- |
| Best criterion ≥ 0.72, and it wins or ties | specified | coding agent |
| Best non-goal ≥ 0.72 and leads by more than 0.05 | out of scope | nobody |
| Both ≥ 0.72 and the lead is ≤ 0.05 | needs review | human review |
| Best score in [0.62, 0.72) | needs review | human review |
| Best score < 0.62 | unspecified | design / spec agent |

A note that clears a non-goal at 0.72 and a page-specific criterion at 0.62 stays out of scope, and the handoff names the other spec on an `also:` line. A non-goal with `pages: ["/**"]` competes on every URL, and the rest of that spec stays on its own pages. Under 0.72, the handoff prints `nearest:` and says that sentence is not a decision. A non-goal is that nearest sentence only when it leads the best criterion by more than 0.05. A blank page URL comes back needs review with no sentence. A 307 to login that no page-specific spec covers says signed-out door. A product-wide exclusion does not count as that coverage. A specified match on a spec that is not built says the behavior is specified and not built.

Change `threshold`, `review_band`, and `ambiguity_margin` in `specgap.yaml`. Re-run `specgap triage --all` after you do. When a label looks wrong, `specgap explain <feedback_id>` prints the acceptance score, the non-goal score, the review floor (`threshold - review_band`), and the top three lines of each kind.

## Pages and extra context

Page matching uses the URL path. The query string is dropped, so `https://app.example.com/events?status=open` is `/events`. A comma-separated list keeps the first path. A trailing parenthetical is dropped. A bracket segment such as `[orgSlug]` is treated as `*`.

A page with no `*` is a prefix. `/events` matches `/events` and `/events/123`. `/` matches only `/`. `/**` matches every path. A missing or blank `page_url` comes back needs review with no winning sentence.

A sentence is a string, and it uses the spec's pages. A mapping `{text, pages}` limits that sentence. A pattern that matches `/`, `/a`, and `/a/b` is global. When the open page has its own sentence, a global sentence wins only if it leads by more than 0.05.

```yaml
non_goals:
  - text: A discussion board, comments, or chat.
    pages: ["/**"]
```

A page that contains `*` is a glob. `*` is one path segment, and `**` is the rest:

```yaml
pages:
  - /events/*/edit    # /events/123/edit
  - /events/**        # /events/123/edit/extra
```

A hash route such as `https://app.example.com/#/events/1` has path `/`, because the route lives in the fragment. Send the app route as `page_url` (`/events/1` or the full URL whose path is that route).

`context` is for the rest: a feature flag, a component name, a build channel. It is appended to the description before embedding, and the prompt includes it. It does not choose specs. Set it on ingest with `--context`, as `data-context` on the widget script, or as `context` in the JSON.

## MCP

```bash
specgap mcp
```

Tools: `list_open_feedback`, `classify_feedback`, `triage`, `get_spec`, `deposit_spec`.

`classify_feedback` takes either `feedback_id` (loads the item, stores the handoff) or `description` (returns a handoff and does not write a file). Optional `context` is embedded with the description.

```json
{
  "mcpServers": {
    "specgap": {
      "command": "specgap",
      "args": ["mcp"]
    }
  }
}
```

The same classification function is `specgap.classify_feedback` for an in-process agent.

## Widget

Run the app and SpecGap on the same machine, mark a spot, then triage.

```bash
specgap serve
# http://127.0.0.1:8765
```

Add this to the app you are building:

```html
<script
  src="http://127.0.0.1:8765/widget.js"
  data-endpoint="http://127.0.0.1:8765/feedback"
  data-persona="qa"
></script>
```

`data-endpoint` defaults to the origin of `widget.js` plus `/feedback`. `data-persona` and `data-context` are optional. A React mount is the same script:

```jsx
useEffect(() => {
  const node = document.createElement("script");
  node.src = "http://127.0.0.1:8765/widget.js";
  node.dataset.endpoint = "http://127.0.0.1:8765/feedback";
  document.body.appendChild(node);
  return () => {
    node.remove();
    document.querySelector("[data-specgap-chrome]")?.remove();
  };
}, []);
```

Click **Feedback**. The button stays out of the picture. SpecGap takes a snapshot of the viewport, then opens a tab named `specgap-feedback`. Drag one rectangle on the snapshot, write a short note, and send. The note is required. If the snapshot fails, the note still sends. `POST /feedback` writes `feedback/<id>.json` with status `new` and, when there is an image, a PNG under `feedback/screenshots/`. Then:

```bash
specgap triage
```

The snapshot is transferred to the composer with a `BroadcastChannel`, a two-minute `localStorage` entry, and `postMessage` to the opener. If the browser blocks the new tab, the same tab navigates to the composer.

This is local only. `specgap serve` binds `127.0.0.1` and has no login. Do not expose it on a public host or send the link to outside testers. Screenshots stay on the machine running serve. Request bodies are capped at 8 MB. CORS is open so the app on that machine can post.

There is no element picker. A rectangle on the snapshot is the mark. A CSS selector or a dumped DOM rarely matches the component name the matcher uses, and a second clickable copy of the page is a larger widget. The stored note and the marked image are what triage sees.

## CI

```bash
specgap validate
specgap check --base origin/main
```

Run this in the app repo, on the diff that contains product code. Install and the workflow are in [Use it in a project](#use-it-in-a-project). This library does not run `specgap check` on itself: editing the matcher would fail the link check.

Recommended workflow:

1. The agent deposits the spec, then writes the code the spec describes.
2. A behavior change lands as a new deposited spec with `supersedes` in the same change. Commit the YAML deposit wrote and `specs/manifest.json`. A `specs/*.yaml` change links the diff. `specgap validate` still fails if that file has no manifest hash.
3. A pure refactor, or a fix already covered by a deposited spec, cites that id. Put `Spec-Id: FEAT-0044` in the commit message or in the diff. `specgap check --base` reads commit messages in the range.
4. Set `ci.code_paths` (for example `["src", "app"]`) so docs, generated files, and unrelated trees stay quiet. The built-in denylist already skips `specs/`, `feedback/`, `tests/`, `docs/`, `.github/`, and the root docs.

The marker is a link, and the spec text is the contract. The check passes when the marker names any deposited id, including one that does not describe the diff. Use the marker only when that spec already covers the change.

Feedback, tests, and docs do not count as product code. See [SPEC_SCHEMA.md](SPEC_SCHEMA.md).

The workflow to paste into the app repo is in [Use it in a project](#use-it-in-a-project). Checkout needs `fetch-depth: 0`, and the install should pin a SpecGap commit.

## Spec format

See [SPEC_SCHEMA.md](SPEC_SCHEMA.md) for the field reference, immutability rules, and the handoff object.

## Status

Library, CLI, local matcher, deposit hashes, CI link check, stdio MCP server, and an embeddable capture widget are in the tree. Human notes and agent probes share one triage path. `specgap explain` and `specgap triage --verbose` show the top scoring lines. `specgap demo` runs offline. `specgap resolve` closes an item. Page patterns accept a glob. Threshold fitting (`specgap tune`) is a placeholder.

MIT License
