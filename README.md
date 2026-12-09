# SkillForge

**An AI-powered learning platform that turns your existing skills and career goals into an adaptive learning journey.**

Built for the Proxify hackathon *Go beyond your stack* — **stack: Python** (Django). The original challenge brief is in [docs/CHALLENGE.md](docs/CHALLENGE.md); decisions are in [.worklog/README.md](.worklog/README.md).

SkillForge does not just list topics. It maps your goal onto the official skill graph, separates what you already know from what only *looks* related, builds a plan whose steps have objectives, practice and verifiable criteria, tracks progress, and adapts the plan without losing valid progress — with explicit, labelled behaviour when the AI fails.

> SkillForge doesn't just generate a learning path. It adapts to what you can prove you know, preserves what you've learned, and keeps working even when AI fails.

**How the work is split**

| | Responsible for |
|---|---|
| **AI** (specialised agents, versioned prompts, Pydantic contracts) | Diagnosis (planning interview, gap analysis, adaptive diagnostic), assessment (exercise answers, technical interviews, lesson and curriculum reviews) and planning (learning path, curriculum map and phases, masterclasses). |
| **Deterministic code** | Consistency (validation against the skill graph, prerequisites, cycles), evidence (only an independent, correct answer counts), composition of phases into one plan, progress (diffs, kept or re-check), effort and duration arithmetic, and the labelled fallback when the AI fails. |
| **You** | Approval: every analysis can be corrected, and every plan change — AI, fallback or evidence-driven — is shown as a diff and applied only when you confirm. Reviewers propose; they never edit. |

## The five core capabilities

| Capability | Where | What it does |
|---|---|---|
| Skill profile | *Developer profile*, *My Learning* | The developer profile holds declared skills (from `skills.json` or your own), levels, years, experience and general preferences. Each **learning goal** has its own goal type (stack, role, project, specialization), target skills, weekly hours and constraints. Declared ≠ demonstrated. |
| Gap analysis | *Gap analysis* | The Gap Analyst maps the goal onto official skills (original ids), adds finer goal-specific knowledge as *extended* skills, and classifies each as **covered**, **transferable** (what carries over and what does not) or **gap**, with contextual prerequisites. You reclassify, add, remove and confirm. |
| Learning path | *Learning path* | The Learning Planner proposes modules and steps (objective, rationale, prerequisites, effort, outcome, practice, completion criteria). Code validates it and computes effort and a duration range from your weekly hours. |
| Progress check | *Learning path*, *Dashboard* | Start / done / reset, next step (respecting prerequisites), difficulties, plan updates shown as a diff (kept / changed / added / removed) and applied only on confirmation; equivalent steps keep their progress, changed ones need a re-check. |
| Agent feature | everywhere | AI agents do the analysis and planning; deterministic code validates, persists atomically and does all arithmetic. Failures are named, never stored, and a labelled skill-graph fallback is offered. |

## Learning extensions

Each learning goal is an independent journey (its own interview, analysis, plan versions, lessons, exercises, evidence, tutor and flashcards) on top of one shared developer profile; manage them in **My Learning**.

| Extension | What it does |
|---|---|
| Planning interview | Optional, recommended by rules; one question at a time; produces an editable briefing per goal. |
| Masterclasses | On-demand lesson per step with a fixed pedagogical arc, diagrams next to the concepts they explain (architecture, sequence, flow, states, timelines, hierarchies; Mermaid, restricted for safety) and collapsed answers. It sees what you have really done on earlier steps and keeps the libraries earlier lessons chose. *Explain this differently* adds a short complementary explanation instead of rewriting the lesson. |
| Lesson review center | Six specialist reviewers (technical, pedagogical, visual, examples; accessibility and content freshness optional) run only when you ask. Each returns localized proposals on one shared contract. Code checks anchors, safety and conflicts, and you choose what to apply: every applied set is a new lesson version, with undo. Exercises, answers and progress are never touched. |
| Practice and assessment | Exercises with criteria; the server decides the attempt's condition (unaided, with hint, retry, after the solution); feedback per criterion. |
| Adaptation | One evidence-linked suggestion per difficulty; plan changes go through the reviewed-diff path. |
| Learning state and knowledge map | Evidence stages per skill with their basis; the goal's subgraph with prerequisites and transfer sources. |
| Tutor | Per-step chat grounded in the lesson and your results; never sees hidden answers. |
| Flashcards | Cards suggested from the lesson or written by you, scheduled by a deterministic spaced-repetition rule. |
| Job opportunity | Paste a job description (kept verbatim): requirements are extracted with a quote from the text or marked inferred, mapped to the skill graph, and reviewed by you. The match says, per requirement, declared, transferable, partial gap, missing or unknown; only a correct assessed exercise makes one demonstrated. A goal created from or linked to the job passes the requirements to the gap analysis and the plan. No scraping, no employability score. |
| Technical interviews | Adaptive interview per goal (fundamentals, system design, code reasoning, debugging or mixed): one question at a time, follow-ups that test the limits of your last answer, no answers given, end any time. A separate assessor quotes your answers for every finding. Suggestions go through the normal adaptation flow; interviews never count as exercise evidence. |
| Career readiness | Per goal, with or without a job: what is demonstrated in exercises, only discussed in an interview, only declared, not assessed, or needs development, what evidence is missing, and the next action. Never a hiring prediction. |
| Diagnostic before planning | Optional, recommended only when the plan would build on declared or transferable skills nobody checked. Pick the topics and the minutes, skip or stop any time; questions adapt to each answer. The result separates declared, observed, gaps and remaining uncertainty, quotes your answers, and you confirm or correct each starting point before the gap analysis and the planner read it. It never raises mastery. |
| Hierarchical planning | For broad formations, *How to plan* recommends (with reasons) planning in phases instead of one direct plan. The Curriculum Architect drafts a map: knowledge with priority and treatment, competencies, phases, milestones, a cumulative project with growing autonomy. You approve it or ask for an adjustment; your current plan stays active. Each phase is then designed separately (failures are isolated, resume continues, unchanged phases are reused, one phase can be redesigned). Code composes the phases into an ordinary plan proposal with the usual diff; progress carries only to identical steps. |
| Curriculum review | An independent reviewer reports findings on the map and the designed phases, each with exact references and a quote or an identified absence, checked by code. Zero findings is valid. Accepting a finding starts one phase redesign or a new map version; nothing is applied automatically. |

Slow generations run once per target: a second submit, reload or tab is told what is already running, and the page refreshes when it is done.

## Run it locally

Requirements: Python 3.13 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run python manage.py migrate        # also imports skills.json (100 official skills)
uv run python manage.py seed_demo      # optional: synthetic demo learner demo / skillforge-demo
uv run python manage.py runserver 127.0.0.1:8000
```

Open **http://127.0.0.1:8000** (use `127.0.0.1`, not `localhost`: the ChatGPT sign-in only redirects to a loopback IP).

### Connect the AI (your own ChatGPT plan)

1. Sign in to SkillForge, open **Settings**.
2. Click **Sign in with ChatGPT** and approve. SkillForge registers itself as a local app on first sign-in (OpenAI's open-source / locally hosted flow), no API key needed.
3. Pick a model from the list (read from your account) and save.

Tokens are stored only in `var/openai_credentials.json` (mode 0600, git-ignored) — never in the database, logs or the repo. **Disconnect** revokes them.

Without a connection everything still runs: every AI action offers a deterministic, clearly labelled *fallback* built from the skill graph.

### Try failure handling

In **Settings**, turn on **Simulate AI outage**. AI buttons stay enabled, but every AI call then fails immediately (no model is called, credentials untouched) and a banner says what still works. Run the gap analysis or a plan update: the current data stays as it was, the error is named, and the fallback is offered. Turn the switch off and retry to recover. Every AI task, attempt count and failure kind is listed under *Recent AI runs*.

### Tests

```bash
uv run python manage.py test
```

Tests use a scripted fake engine; they never call a model or the network.

## Architecture

```
config/    settings, URLs
catalog/   Skill graph: official skills (original ids) + extended skills (x- keys)
profiles/  LearnerProfile, DeclaredSkill, LearningGoal, interview, demo seed
planning/  GapAnalysis, LearningPath versions, Steps, proposals/diffs, estimates, validation
ai/        run_task(), Sign in with ChatGPT client, fake engine, prompts/, AIRun log
learning/  lessons, exercises, tutor, flashcards (extensions)
career/    job requirements and match, technical interviews and their assessment, readiness
curriculum/ diagnostic, curriculum map, phase design, deterministic composition, curriculum review
```

- **AI proposes, code decides.** Each agent call is `ai.engine.run_task(task, input, schema, validate)`: a versioned prompt (`ai/prompts/<task>.md`), a Pydantic contract, a timeout, retries only for recoverable failures (max 2 calls), one corrective retry when semantic validation fails, and an `AIRun` record.
- **Validation** rejects unknown skill refs, "known" for undeclared skills, unknown transfer sources, duplicates, prerequisite cycles and forward references, invalid effort and uncovered core gaps.
- **Persistence** happens in `transaction.atomic()` only after validation. Plans are immutable versions; a replan is a stored proposal with a diff.
- Stack: Django 6, SQLite, server-rendered templates + HTMX, Tailwind CSS (compiled file committed; rebuild with `uv run tailwindcss -i assets/app.css -o static/css/app.css --minify`), Pydantic, the official `openai` SDK.

## Data and privacy

All demo data is synthetic. `var/` (database, secret key, OAuth credentials, validation exports) is git-ignored. The demo login `demo / skillforge-demo` exists only in your local database after `seed_demo`.

SkillForge is meant to run locally over `http://127.0.0.1` (`DEBUG` defaults to on; `manage.py check --deploy` warns about HTTPS settings, as expected). Logs redact OAuth codes, tokens and secrets (including the `runserver` access log), and Settings shows the connected account's email masked.

## Agent files

- `AGENTS.md` holds the instructions for coding agents. `CLAUDE.md` points Claude Code to it.
- `.worklog/README.md` is the decision log.
- `agent-logs/` holds sanitized copies of the Claude Code session logs, including the subagent logs. Local paths, e-mails, account and organization IDs, OAuth values, screenshots and quotes from an unrelated private project are replaced with placeholders such as `<path>` or `<email>`.

## Validation

`uv run python manage.py validate_scenario` runs one synthetic learner against the real AI and exports every artifact; `--until-plan` stops after the interview, gap analysis and plan. `benchmark_reviews` runs each lesson reviewer once on fixed fixtures. Both write to `var/validation/` and are never run by tests.

## Roadmap (not implemented)

- **Re-evaluate earlier reviewer findings**: after a localized redesign, re-run the Curriculum Reviewer on the changed phase and mark earlier findings resolved or still open.
- **Career pivot / what-if**: compare two target roles from the same profile and show which gaps and finished steps carry over before switching.
- **Spaced review from demonstrated gaps**: schedule flashcards and short re-checks from assessed answers that showed a gap, not only from lesson content.
- **Socratic tutor during practice**: guiding questions while an exercise is open, recorded as `with_hint` so it never counts as independent evidence.
- **Competency map over time**: show how each skill moved from gap or bridge to demonstrated, citing the assessed answers behind each change.
- **Deeper evidence → curriculum adaptation**: let accumulated practice evidence trigger a localized phase redesign in hierarchical plans, through the same reviewed-proposal flow.
