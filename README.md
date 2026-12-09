# Dual Agent Code Workbench

GPT, Claude and you at one table. The models propose code and review each other;
you chair the session, choose who speaks next and make every decision.

**Status: local, human-chaired PoC.** Working Streamlit UI, a turn-based table engine,
structured model replies, mutual review, an "enough" sign-off, GitHub PR import,
optional SQLite history and JSON export. Demo output is scripted. Live adapters are
tested with mocked HTTP; real model access, quality, quotas and billing require
validation with your own accounts.

## Architecture

The table software, not the models, controls the conversation. Each button you press
starts at most the provider calls it shows; models reply with one structured object
and never get tools, write access or the power to end the session.

```mermaid
flowchart TD
  CHAIR(("You, the chair")) -->|"give the floor, notes, triage, decide"| TABLE["Table engine: turn rules, call budget, shared state"]
  GH["GitHub PR snapshot: read only"] --> TABLE
  TABLE -->|"one structured turn"| GPT["GPT adapter"]
  TABLE -->|"one structured turn"| CLAUDE["Claude adapter"]
  GPT -->|"proposal, review, answers, sign-off"| TABLE
  CLAUDE -->|"proposal, review, answers, sign-off"| TABLE
  TABLE --> UI["Streamlit: conversation and what is on the table"]
  UI --> CHAIR
  TABLE -->|"opt-in, after every turn"| DB[("SQLite table history")]
  GPT --> OAI["OpenAI Responses with a strict JSON schema"]
  CLAUDE --> ANT["Anthropic Messages with one forced reply tool"]
```

## Start locally

Python 3.11+ (CI: 3.12). From the project directory:

```bash
git clone https://github.com/JeanneBM/dual-agent-code-workbench.git
cd dual-agent-code-workbench
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# PowerShell instead: .venv\Scripts\Activate.ps1
python -m pip install -e '.[dev]'
python -m streamlit run app.py
```

Open http://127.0.0.1:8501. Demo needs no keys. Stop with Ctrl+C. UI telemetry is
disabled. Run from the repository root.

## Connect GPT and Claude

Copy `.env.example` to `.env`, then set `OPENAI_API_KEY`, `OPENAI_MODEL`,
`ANTHROPIC_API_KEY` and `ANTHROPIC_MODEL` to values available in your accounts.
`OPENAI_MODEL` can be any model your account serves through the Responses API with
structured outputs, for example a Codex model if it is available to you. No model ID
is assumed or silently substituted. Restart after changing configuration. Select
**live**, inspect the code context and explicitly consent to sending it.

These are new API sessions, not your existing ChatGPT/Claude chats. Each turn sends the
called provider the task, source context, the latest patches, findings on them, your
notes and the last messages at the table, including the other model's output.

## How a table works

1. Paste source/diff and acceptance criteria, or import one GitHub PR snapshot.
   Choose a call budget for the table (2–30).
2. Give the floor from the left panel. Nobody speaks until you press a button or mention them
   in the chat. Each answer appears at the bottom of the conversation, right above the chat
   box, with the full patch and Accept/Reject buttons for every new finding.

| Action | Who speaks | Calls |
|---|---|---|
| Propose / revise | one model writes a full patch; a revision applies only findings you accepted | 1 |
| Both propose | both write patches from the same snapshot, without seeing each other's | 2 |
| Review | one model reviews the other's latest patch; never its own | 1 |
| Cross-review | each model reviews the other's latest patch, independently | 1–2 |
| Answer findings | the author agrees with or disputes each open finding on its patch | 1 |
| Chat `@GPT`, `@Claude`, `@both` | your note goes to the table and they reply | 1–2 |
| Plain chat message, triage, accept, abandon | you | 0 |

3. Triage each finding with **Accept** or **Reject** and an optional note. The author's
   agree/dispute answer is shown next to the reviewer's finding. Rejected findings are
   shown to later reviewers so they are not raised again.
4. A model may ask you a question. The table then waits: agent turns are disabled until
   you answer in the chat.
5. Finish in one of three ways:
   - **Enough: the other model signs off.** You call time on polishing a patch. The other
     model looks for blockers only (critical/high defects that make the patch wrong,
     unsafe or fail the task); style, refactors and optional tests do not count.
     *Good enough* closes the table, accepts the patch and moves the remaining open
     findings to **deferred follow-ups**. A blocker keeps the table open; the decision
     stays yours, including accepting anyway.
   - **Accept without sign-off**, or **Abandon**.
6. Download the JSON record, or start the **next task** with the accepted patch carried
   into the context.

## Limits and failure handling

The budget is a hard cap on provider calls per table and is checked before any call;
an action that needs two calls never starts with one left. There are no automatic
retries. Output tokens are capped per call, context at 40000 characters and a turn's
prompt at 150000 characters; this limits request size and count but is not a dollar
ceiling, so configure provider budgets separately. Usage fields are shown when reported.

API errors, refusals, truncated output and replies that break the turn contract (for
example a proposal without a patch, an unknown severity, or an answer to a finding that
does not exist) add nothing to the table. The call still counts, an error appears in the
conversation, and you can give the floor again. A positive review or sign-off is a model
opinion, never a test result; the table does not decide anything on its own.

## GitHub and local history

PR import only reads `api.github.com`, checks the head/base did not move during import
and includes their SHAs. Optional `GITHUB_TOKEN` enables private repository reads; use
minimum read permissions. Large, renamed, binary or missing-patch file sets are rejected
instead of silently summarised. A diff alone cannot establish whole-repository
correctness; add source and actual test output as needed.

Saving is opt-in per table. With it on, `.local/workbench.sqlite` is updated after every
turn, so a table can be reopened and continued from the sidebar. It contains raw tasks,
supplied code and replies, not API keys. Deletion removes the logical record, not
forensic copies, backups or provider-side data. JSON exports contain the same context.
Do not commit them blindly. `.env` and `.local` are ignored.

## Boundaries

- No shell tools, repository writes, generated-code execution, automatic tests, PR
  publication, chat-history syncing or background autonomous loops.
- Prompts mark source, diffs and the other model's output as untrusted data; only the
  task and your notes are instructions. The speaker of every message is set by the
  table software. This is not a claim of prompt-injection immunity. Neither model has
  tools or credentials in its input.
- Model text is rendered as Markdown with images disabled, so a reply cannot make the
  browser load a remote URL. HTML is not rendered.
- Intended for one local operator on loopback. No hosted multiuser authentication.
- Review findings remain probabilistic; two models agreeing is not proof.
- Applying patches in an isolated worktree, sandboxed tests and approved PR creation
  are future work.

## Validation

```bash
python -m pytest -q
```

Offline tests cover turn-taking, independent proposals, cross-review, author answers,
triage-driven revisions, questions that pause the table, the enough sign-off with and
without blockers, the call budget, invalid turns, provider failures, provider request
contracts (JSON schema and forced tool), history and GitHub import. Streamlit AppTest
drives the demo table end to end. No paid calls are required by CI.

## Layout

| File | Purpose |
|---|---|
| `app.py` | Table UI: controls in the left panel, newest turn above the chat box, triage, decisions |
| `workbench/table.py` | Turn rules, budget, prompts per intent, validation of model turns |
| `workbench/providers.py` | Structured GPT and Claude turns and the labelled demo adapter |
| `workbench/github.py` | Read-only PR snapshot import |
| `workbench/store.py` | Local table history, saved after every turn |
| `tests/` | Offline contract, table and UI checks |

API references: [OpenAI structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs),
[Anthropic tool use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/overview).
