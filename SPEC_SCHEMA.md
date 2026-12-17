# SpecGap schema

Specs are YAML files in the registry directory (`./specs` by default). One spec per file. The file name is the `spec_id` plus `.yaml`.

## Spec

| Field | Required | Rules |
| --- | --- | --- |
| `spec_id` | yes | Unique, immutable. Pattern: starts with a letter, then letters, digits, `.`, `_`, or `-`. |
| `agent` | yes | Who deposited the spec. |
| `feature` | yes | Short name of the behavior. |
| `intent` | yes | What the user can do, in a sentence or two. Scored and reported. It does not by itself mark feedback as specified. |
| `acceptance_criteria` | yes | One or more concrete, testable statements. A string uses the spec's `pages`. A mapping `{text, pages}` scores only on those paths. |
| `non_goals` | yes | One or more explicit exclusions. A string uses the spec's `pages`. A mapping `{text, pages}` names the paths that exclusion governs. A non-goal that outscores the criteria is out of scope, not a design gap. |
| `source_files` | no | Paths the spec is expected to touch. |
| `pages` | yes | URL paths. At least one. A pattern with no `*` is a prefix: the feedback path equals it or sits under it. `/` matches only `/`. `/**` matches every path. `*` is one segment (`/events/*/edit`). `**` is the remainder (`/events/**`). Query strings are ignored. A pattern that matches `/`, `/a`, and `/a/b` is global. |
| `implemented` | no | Omitted and `source_files` empty means the slice is not built. Omitted and `source_files` lists paths means it is built. Set the field to override. A specified match on an unbuilt spec asks for the slice to be built. |
| `created_at` | yes | ISO-8601 timestamp. |
| `updated_at` | yes | ISO-8601 timestamp, not earlier than `created_at`. |
| `supersedes` | no | `spec_id` of the spec this one replaces. |

```yaml
spec_id: FEAT-0044
agent: design-agent
feature: CSV export of event list
intent: Users can download the current filtered event list as a CSV.
acceptance_criteria:
  - Export button is visible when the user has the export permission
  - Clicking export downloads a CSV matching the current filters and sort
  - File name includes the filter summary and an ISO timestamp
non_goals:
  - Exporting the event list as a PDF file
  - Downloading the event list as an Excel .xlsx workbook
  - Sending the export on a schedule or by email
source_files:
  - src/components/EventList.tsx
  - src/api/export.ts
pages:
  - /events
created_at: 2026-12-01T00:00:00Z
updated_at: 2026-12-10T00:00:00Z
supersedes: FEAT-0042
```

## Immutability

`specgap deposit` writes the YAML file and records a sha256 in `specs/manifest.json`. `specgap validate` fails if that hash changes. Do not edit a deposited spec in place. Deposit a new `spec_id` and set `supersedes` to the old id.

Other rules:

- `supersedes` must name a deposited spec.
- A spec cannot supersede itself, and a chain cannot cycle.
- Two specs cannot supersede the same id.
- Matching uses only the active spec in a chain: a spec that no other spec supersedes. `FEAT-0042` stays on disk so the history is readable; triage uses `FEAT-0044`.

## Feedback

Stored as one JSON object per file in `./feedback`. `specgap ingest --jsonl` reads a JSONL file and writes those JSON files.

| Field | Required | Rules |
| --- | --- | --- |
| `feedback_id` | yes | Filled by ingest when omitted. Must be a single path segment. |
| `description` | yes | Free text. Embedded on its own, or with `context` when that field is set. |
| `screenshot` | no | Filesystem path or a base64 / data URL, stored on the machine that accepted the note. `specgap serve` writes a posted data URL to `feedback/screenshots/` and stores that path. The shipped examples use `feedback/screenshots/*.png`. |
| `page_url` | no | Used to pick sentences. A missing or blank URL is `needs_review` with no winning sentence. |
| `viewport` | no | For example `1440x900`. |
| `persona` | no | Role or audience tag. |
| `context` | no | Extra text embedded with the description: a feature flag, a component name, a channel. Blank becomes omitted. It does not select pages. |
| `source` | no | `human` or `agent`. Defaults to `human` when the field is omitted, so older files still load. It does not change classification. |
| `agent_id` | no | Identifier for the probing agent, such as `accessibility-persona`. Blank becomes omitted. |
| `probe_type` | no | Free label such as `sweep`, `regression`, `exploratory`, or `visual`. Blank becomes omitted. |
| `confidence` | no | The probe's own certainty, from 0.0 to 1.0. It is not the similarity score and does not change classification. |
| `timestamp` | yes | ISO-8601. Filled by ingest when omitted. |
| `status` | yes | `new`, `triaged`, or `resolved`. |
| `handoff` | no | Written by triage. |

The submitter does not say whether the issue was specified. Triage decides that from the specs. `source` puts human and agent notes on that one classification path, and it does not affect the similarity score. `agent_id`, `probe_type`, and `confidence` record who sent the note. Only `description` and `context` are embedded.

`specgap explain <feedback_id>` prints the handoff plus the top three acceptance criteria and the top three non-goals with scores. It does not change `status` or `handoff`. `specgap triage --verbose` prints the same scores and does store the handoff. `specgap resolve <feedback_id>` sets `status` to `resolved`. Triage skips resolved items. Resolve does not edit a spec.

## Handoff

| Field | Meaning |
| --- | --- |
| `classification` | `specified`, `unspecified`, `out_of_scope`, or `needs_review`. |
| `winning_spec_id` | Spec that held the winning line, or the nearest line when nothing cleared the threshold. |
| `winning_kind` | `acceptance` or `non_goal`. |
| `winning_text` | The criterion or non-goal that won, or the nearest line when the score is under the threshold. |
| `score` | Cosine of the winning line. |
| `acceptance_score` | Best acceptance criterion in the decision. |
| `non_goal_score` | Best non-goal in the decision. |
| `intent_score` | Best intent on a spec that had a scored line. Reported only. |
| `routed_to` | `coding-agent`, `design-agent`, `human-review`, or `none`. |
| `prompt` | Text an agent can run with. Under the threshold it says `Nearest sentence, not a decision`. |
| `considered_specs` | Active specs that had a sentence on this URL. |
| `attached` | Set when a non-goal clears the threshold and a page-specific criterion clears the review floor. The note stays out of scope, and `attached` names the other slice (`spec_id`, `kind`, `text`, `score`). |

## Matching

Default embedder: local `BAAI/bge-small-en-v1.5` through fastembed. The first call downloads the weights. No SpecGap service and no API key.

Also available in `specgap.yaml`:

- `embedding.provider: openai` with `embedding.model: text-embedding-3-small` and `OPENAI_API_KEY`.
- `embedding.provider: lexical` for an offline hashed bag-of-words vector. It misses paraphrases. Use it when the model cannot be downloaded.

For each feedback item SpecGap embeds the description, with `context` on the following line when it is set, and compares it with cosine similarity to every acceptance criterion, non-goal, and intent on specs that cover the page.

Page matching uses the URL path. `https://host/events?status=open` is `/events`. A comma-separated list keeps the first path. A trailing parenthetical is dropped. A bracket segment such as `[orgSlug]` is treated as `*`. A hash route such as `https://host/#/events/1` is `/`, because the route is in the fragment. Send the app route as `page_url`. A pattern with no `*` stays a prefix match. There is no regex syntax.

Defaults: `threshold` 0.72, `review_band` 0.10 (floor 0.62), `ambiguity_margin` 0.05.

1. If the best non-goal beats the best criterion and clears the threshold by more than `ambiguity_margin`, classify as `out_of_scope` and route nowhere.
2. If the non-goal leads, both scores clear the threshold, and the lead is within `ambiguity_margin`, classify as `needs_review`.
3. If the best criterion clears the threshold, classify as `specified` and route to the coding agent. A tie goes to the criterion. If a non-goal also clears the threshold and trails by at most `ambiguity_margin`, classify as `needs_review` instead.
4. Otherwise if the better of the two scores is at or above `threshold - review_band`, classify as `needs_review`.
5. Otherwise classify as `unspecified` and route to the design / spec agent.

A sentence is scored only on its own pages. A global sentence, such as one with `/**`, can still match on any URL. When a sentence matches this URL through a pattern that is not global, a global sentence stays in the decision only if it leads by more than `ambiguity_margin`.

A non-goal cannot win when the note denies it. At least half of its content words, and at least two, have to sit after a cue such as `not`, `no`, or `never` in the same clause.

When a non-goal clears the threshold and a page-specific acceptance criterion clears the review floor, the label stays `out_of_scope` and `attached` names that criterion. The prompt still says the excluded part is not a bug, and it names the other slice.

When the winning score is under the threshold, the prompt says `Nearest sentence, not a decision`. A blank `page_url` is `needs_review` with no winning sentence.

A specified match on a spec that is not built says the behavior is specified and not built. The prompt asks for that slice to be implemented.

Under the threshold, a non-goal is the nearest sentence only when it leads the best acceptance criterion by more than `ambiguity_margin`. A smaller lead stays with the acceptance, so a non-goal that only protects the current slice does not outrank the next slice.

A note that describes a 307 or other redirect to login, and that no page-specific sentence covers, says `Signed-out door`. A global exclusion does not count as coverage. The prompt does not ask for a new spec.

`out_of_scope` is not a design gap. The prompt tells the caller the exclusion was written down.

## Config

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
  code_paths: []
```

Paths in the file are relative to the directory that contains `specgap.yaml`.

## CI link check

`specgap check` looks at the git working tree (and, with `--base REF`, at `REF...HEAD` plus the working tree). It fails when a product-code path changed and the same change neither:

- touches a `specs/*.yaml` file, nor
- contains `Spec-Id: <deposited-id>` in the diff or in a commit message in the range.

These paths are not product code: `specs/`, `feedback/`, `tests/`, `docs/`, `.github/`, `specgap/static/`, and the root docs (`README.md`, `SPEC_SCHEMA.md`, `specgap.yaml`, `pyproject.toml`, `LICENSE`, `.gitignore`).

Set `ci.code_paths` to a list of prefixes when only some directories count, for example `["src", "app"]`.

Exit codes: `0` linked or no code changes, `1` unlinked code, `2` git could not be inspected.

Recommended workflow in an app repo:

1. Deposit the spec, then write the code it describes. A new behavior is a new `specs/*.yaml` with `supersedes` in the same change. Any spec-file change links the diff.
2. A refactor or a fix already covered by a deposited spec cites that id: `Spec-Id: FEAT-0044` in the commit message or the diff. `specgap check --base REF` reads commit messages between `REF` and `HEAD`.
3. Set `ci.code_paths` when only some trees should count, so docs and generated files stay quiet.

The marker is a link. The check passes when it names any deposited id, including an id that does not describe the diff. Cite a spec only when that spec already covers the change. This library does not run `specgap check` on itself.
