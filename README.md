# SpecGap

**Feedback that routes itself.**

SpecGap is a feedback-capture and spec-matching tool for agentic coding workflows. Testers submit feedback with a screenshot. SpecGap reads the specs your agents deposited and decides whether the issue was specified, explicitly excluded, or never written down, then hands the result to the right agent.

- **Specified but broken** routes to the coding agent with the failing acceptance criterion attached.
- **Never specified** routes to the design or spec agent so the spec gets reconsidered, not patched.
- **Explicitly out of scope** matches a non-goal. It is not a bug and not a design gap.
- **Low confidence** waits for a person.

No more dumping feedback into a pile and hoping the model guesses what to do with it.

## The Problem

When an AI coding agent builds a feature, feedback comes back as text: "the export button is grayed out." Was that in the spec? An edge case nobody thought of? Explicitly excluded? Today that judgment lives in the model's head at inference time, every time, from scratch, with no evidence. SpecGap makes it a lookup.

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

1. Upstream agents deposit specs before writing code. `specgap check` fails a diff that changes product code without a spec file or a `Spec-Id:` marker.
2. Testers submit feedback through the local widget, the CLI, or a JSON file.
3. SpecGap embeds the feedback and scores it against every active spec covering that page.
4. The agent graph receives a structured handoff: classification, winning spec id, similarity score, and a prompt.

## Why Non-Goals Matter

Most spec formats capture what to build. SpecGap requires agents to declare what they will not build. "Please add PDF export" then matches a non-goal instead of becoming a design gap. No agent time wasted.

## Install

Python 3.11 or newer.

```bash
pip install -e ".[dev]"
```

The default embedder is local (`BAAI/bge-small-en-v1.5` via fastembed). The first triage downloads the model into the Hugging Face cache. No API key and no SpecGap service.

To use OpenAI instead:

```yaml
embedding:
  provider: openai
  model: text-embedding-3-small
```

Set `OPENAI_API_KEY`. `embedding.provider: lexical` is an offline bag-of-words fallback that misses paraphrases.

## Quick Start

From this repo:

```bash
specgap validate
specgap triage --open
```

`validate` checks the YAML, the supersedes links, and the deposit hashes. `triage` classifies every feedback item with status `new`, prints the handoff, and stores it on the item. Two of the shipped notes come out like this:

```text
FB-export-grayed
  classification: specified
  winning_spec: FEAT-0044
  match: Export button is visible when the user has the export permission
  score: 0.810
  routed_to: coding-agent

FB-pdf-export
  classification: out_of_scope
  winning_spec: FEAT-0044
  match: Exporting the event list as a PDF file
  score: 0.801
  routed_to: none
```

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

Ingest one note:

```bash
specgap ingest --text "the export button is grayed out" \
  --url https://pto.example.com/events \
  --viewport 1440x900 \
  --persona qa
```

Or a JSON object, a JSONL file, or a folder of JSON files:

```bash
specgap ingest --file note.json
specgap ingest --jsonl batch.jsonl
specgap ingest --watch ./inbox
```

Deposit a new spec. The id is frozen after this; amendments are a new file with `supersedes`.

```bash
specgap deposit specs/FEAT-0099.yaml
```

The widget posts to a local server and shows the classification:

```bash
specgap serve
# http://127.0.0.1:8765
```

`specgap tune` prints the current threshold. Fitting a threshold from a labeled corpus is not implemented.

## Example corpus

The specs in `specs/` and the notes in `feedback/` are enough to see every route. `FEAT-0044` replaces `FEAT-0042`, so the old export spec is on disk and is not scored. Filters and export both cover `/events`. Notification settings cover `/settings` only.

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

## Routing rules

Scores are cosine similarity against the lines of the specs that cover the page. Intent is embedded and reported. Only acceptance criteria and non-goals choose the label.

| Situation | Classification | Routes to |
| --- | --- | --- |
| Best criterion ≥ 0.72, and it wins or ties | specified | coding agent |
| Best non-goal ≥ 0.72 and leads by more than 0.05 | out of scope | nobody |
| Both ≥ 0.72 and the lead is ≤ 0.05 | needs review | human review |
| Best score in [0.62, 0.72) | needs review | human review |
| Best score < 0.62 | unspecified | design / spec agent |

Change `threshold`, `review_band`, and `ambiguity_margin` in `specgap.yaml`. Re-run `specgap triage --all` after you do.

## MCP

```bash
specgap mcp
```

Tools: `list_open_feedback`, `classify_feedback`, `triage`, `get_spec`, `deposit_spec`.

`classify_feedback` takes either `feedback_id` (loads the item, stores the handoff) or `description` (returns a handoff and does not write a file).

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

## CI

```bash
specgap validate
specgap check
```

`specgap check` fails when product code changed and the diff has no `specs/*.yaml` change and no `Spec-Id: FEAT-...` marker pointing at a deposited spec. Feedback, tests, and docs do not count as product code. See [SPEC_SCHEMA.md](SPEC_SCHEMA.md).

```yaml
# .github/workflows/specgap.yml in the app repo, not required for this library
- run: specgap validate
- run: specgap check --base origin/main
```

## Spec format

See [SPEC_SCHEMA.md](SPEC_SCHEMA.md) for the field reference, immutability rules, and the handoff object.

## Status

Library, CLI, local matcher, deposit hashes, CI link check, stdio MCP server, and a small widget are in the tree. Threshold fitting (`specgap tune`) is a placeholder. The widget is a local form, not a hosted embed.

MIT License
