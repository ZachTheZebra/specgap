# SpecGap

**Feedback that routes itself.**

SpecGap is a feedback-capture and spec-matching tool for agentic coding workflows. It lets testers—you, your team, or strangers you send a link to—submit feedback with a screenshot, then automatically determines whether each issue was specified in the original build spec or not, and routes it to the right agent in your coding graph.

- **Specified but broken** → routes to your coding agent with the failing acceptance criterion attached.
- **Never specified** → routes to your design or spec agent so the spec gets reconsidered, not patched.

No more dumping feedback into a pile and hoping the model guesses what to do with it.

## The Problem

When an AI coding agent builds a feature, feedback comes back as text: “the export button is grayed out.” Was that in the spec? An edge case nobody thought of? Explicitly excluded? Today that judgment lives in the model’s head at inference time, every time, from scratch, with no evidence. SpecGap makes it a lookup.

## How It Works

```mermaid
graph TD
    A[Spec Registry<br/>YAML specs deposited by agents] --> C[SpecGap Matcher]
    B[Feedback Widget<br/>text + screenshot + context] --> C
    C -->|High similarity to acceptance criteria| D[Coding Agent<br/>Bug: it was specified]
    C -->|No match| E[Design / Spec Agent<br/>Design gap: never specified]
    C -->|Low confidence| F[Human Review]
```

1. Upstream agents deposit specs before writing code. A CI gate blocks merges without a linked spec.
2. Testers submit feedback through a tiny embeddable widget (text, screenshot, page URL, viewport, optional persona tags).
3. SpecGap embeds the feedback and scores it against every spec covering that page. High similarity to an acceptance criterion means specified (bug). No match means design gap.
4. The agent graph receives a structured handoff: classification, winning spec ID, similarity score, and a ready-to-use prompt.

## Why Non-Goals Matter

Most spec formats capture what to build. SpecGap requires agents to declare what they won’t. That turns “I want PDF export” from an ambiguous complaint into a clean answer: excluded by spec, out of scope. No agent time wasted.

## Install

```bash
pip install specgap
# or
npm install specgap
```

## Quick Start

1. Point SpecGap at your spec registry:

```yaml
# specgap.yaml
registry:
  path: ./specs
embedding:
  model: text-embedding-3-small
threshold: 0.72
```

2. Embed the widget (framework-agnostic, ~3 KB):

```html
<script src="https://cdn.specgap.dev/widget.js" data-project="your-project"></script>
```

3. Connect your agent graph via MCP server or CLI:

```bash
specgap triage --open
# classification: bug
# winning_spec: FEAT-0042
# score: 0.81
# routed_to: coding-agent
```

## Spec Format

```yaml
spec_id: FEAT-0042
agent: design-agent
feature: CSV export of event list
intent: |
  Users can download the current filtered event list as a CSV.
acceptance_criteria:
  - Export button is visible when the user has the export permission
  - Clicking export downloads a CSV matching the current filters and sort
  - File name includes the filter summary and timestamp
non_goals:
  - PDF export
  - Excel (.xlsx) format
  - Scheduled or emailed exports
source_files:
  - src/components/EventList.tsx
  - src/api/export.ts
```

See [SPEC_SCHEMA.md](SPEC_SCHEMA.md) for the full field reference and validation rules.

## Routing Rules

| Score | Classification | Routes to |
|-------|----------------|-----------|
| ≥ 0.72 | Specified | Coding agent |
| < 0.72 | Unspecified | Design / spec agent |
| Ambiguous band | Low confidence | Human review |

Threshold is tunable:

```bash
specgap tune --corpus ./feedback.jsonl
```

## Why Use It

- Agents stop guessing whether feedback is a bug or a missing requirement.
- Specs become load-bearing: if it isn’t written down, the tool treats it as a design gap.
- You learn where your spec-writing process is weakest (sections that generate the most unspecified feedback).
- Works for one agent or twenty.

## Status

Early draft. Schemas and matching logic defined; widget, MCP server, and CI gate in progress. The PTO site that inspired it is the first real-world corpus.

MIT License
