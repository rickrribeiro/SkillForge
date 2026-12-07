# Work log

Decisions that shaped SkillForge, each traceable to its commits through a `Decision: Dn` line (`git log --grep="Decision: D4" --oneline`). The organizers' original template and instructions: `git show c9fb29a:.worklog/README.md`.

## About your build

| | |
|---|---|
| Stack you built in | Python (Django 6, SQLite, HTMX, Tailwind CSS, Pydantic) |
| Interface (API, CLI, UI, other) | Web UI (server-rendered Django + HTMX) |
| Coding agent(s) and model(s) | Claude Code, Claude Opus 5.5 |
| LLM used in the agent feature | OpenAI models via Sign in with ChatGPT (user's ChatGPT plan) |
| Extensions built, if any | E1 interview, masterclasses, exercises and assessment, adaptation, learning state, knowledge map, tutor, flashcards with spaced repetition, lesson review center with six specialist reviewers; multiple learning goals per user |

## Decisions

### D1. One Django monolith with server-rendered templates, HTMX and SQLite
- **When:** day 5 · **Area:** architecture · **Commits:** `3a3a2df`
- **Context:** five capabilities plus learning extensions must work end to end through a UI before the deadline, built solo in Python, a non-home stack (home: TypeScript/Node.js).
- **Options considered:** Django vs FastAPI + a separate frontend; server templates + HTMX vs a React SPA; SQLite vs PostgreSQL; a modular monolith vs separate services.
- **Choice:** one Django project split into domain apps (`catalog`, `profiles`, `planning`, `ai`, `learning`), Django templates + HTMX for partial updates, SQLite, `uv` for dependencies.
- **Why:** Django gives ORM, migrations, forms, auth, CSRF and admin out of the box, so time goes to the product instead of plumbing. HTMX keeps one codebase and one language. SQLite makes `git clone` + `migrate` enough for judges. Trade-off: no concurrent writers at scale and less client-side interactivity, which a local learning app does not need.
- **Agent's role:** the brief I gave the agent preferred this stack and excluded microservices, queues and an SPA; the agent checked it against the official rules and the deadline, scaffolded the project and wrote `AGENTS.md`.
- **Looking back:** A fresh `git clone` + `uv sync` + `migrate` ran the full suite (120 tests) with nothing else installed; `check --deploy` only warns about HTTPS and DEBUG, expected for a local app.
### D2. Keep the official skill graph intact; add goal-specific knowledge as separate, contextual nodes
- **When:** day 5 · **Area:** data · **Commits:** `77835c5`
- **Context:** `skills.json` is a 100-node taxonomy where `parent_id` is a category (Kotlin sits under Android), not a learning dependency. Gap analysis must start from it, but "learn Go" needs finer knowledge (goroutines, error handling) that the graph does not have.
- **Options considered:** treat `parent_id` as prerequisites; build a general ontology on top of the graph; keep the graph as-is and add extended skills plus prerequisite/transfer links only for the learner's goal.
- **Choice:** official skills are imported with their original ids (`key` = id) by a data migration; extended skills get `x-` keys and an origin (learner or AI); prerequisite and transfer links are stored per gap analysis, not globally.
- **Why:** misreading categories as prerequisites would produce wrong paths, and a universal ontology is not buildable or checkable in a hackathon. Contextual links stay small, are justified for one goal and can be validated. Trade-off: links are not reused across learners.
- **Agent's role:** the brief set the rule (preserve ids, `parent_id` is not a prerequisite); the agent designed the `Skill` model and key scheme, wrote the validating importer (duplicates, unknown parents, cycles) and its tests.
- **Looking back:** No observation beyond the tests yet.
### D3. Use the learner's ChatGPT plan through the official Sign in with ChatGPT open-source flow
- **When:** day 5 · **Area:** agent setup, security · **Commits:** `6bb43d8`
- **Context:** the agent feature needs a real LLM. I wanted to use a ChatGPT subscription rather than a paid API key, without reusing credentials from other tools.
- **Options considered:** OpenAI API key from an environment variable; reusing Codex CLI credentials; the documented Sign in with ChatGPT flow for open-source, locally hosted apps.
- **Choice:** the documented flow: OAuth 2.0 + PKCE on a `127.0.0.1` loopback callback, per-install client registration (`dynamic_agent_client` → issued `client_id`), ID-token verification against JWKS, rotating refresh, revocation on disconnect, models listed from `/v1/models`, calls to `POST /v1/responses` with `stream` and `store=false`.
- **Why:** it is the officially supported path for this kind of app, needs no secret in the repo, and judges can connect their own account. Tokens live in `var/openai_credentials.json` (0600), outside the product DB and logs. Structured outputs are not documented for this route, so the engine asks for a strict JSON schema and, if the route answers `unsupported`, retries with the schema in the instructions; Pydantic validates both. Trade-off: the app must be opened at `127.0.0.1`, and the flow is a preview that may change. No automatic fallback to a paid API.
- **Agent's role:** I asked the agent to read the current official docs before implementing; it had a sub-agent read them, fetched the OIDC discovery document, implemented `ai/siwc.py` and the settings page, and flagged what the docs leave open (structured outputs, port rules).
- **Looking back:** The 13 real calls of the final validation round (6 planning tasks, 7 reviews) went through the learner's plan with no API key and all answered on the first attempt with strict structured output.
### D4. One task runner: versioned prompt, Pydantic contract, bounded retries, deterministic validation, run log
- **When:** day 5 · **Area:** agent setup, reliability · **Commits:** `6bb43d8`
- **Context:** judges check behaviour when the LLM fails. Several agents (gap analyst, planner, lesson author, assessor) need the same guarantees.
- **Options considered:** trust and store the model's answer directly; an agent framework; a small in-house runner every task goes through.
- **Choice:** `ai.engine.run_task(task, input, schema, validate)`: loads `ai/prompts/<task>.md` (one current version each), honours an explicit *simulated outage* switch, retries only recoverable failures (timeout, unavailable, rate limit, incomplete, off-contract) up to 2 calls, gives one corrective retry listing semantic validation problems, never retries usage-limit/auth/eligibility errors, and records an `AIRun`. A `FakeEngine` replays scripted answers for tests.
- **Why:** in a previous personal project I found that letting the model propose and deterministic code validate and persist was what kept plans trustworthy; this applies that lesson with a fraction of the machinery. An agent framework would add dependencies without adding these guarantees. Trade-off: no streaming to the UI; calls block a request until done.
- **Agent's role:** the agent proposed the failure taxonomy and the runner and wrote tests for retries, bounds, contract and semantic failures and the outage switch.
- **Looking back:** In that round every task passed its contract and validation on attempt 1. The planner took 151.7 s, over the 120 s timeout then in force, so gap and plan calls now allow 300 s (D20).
### D5. Classify required skills as known / transferable / gap, with the rules enforced in code
- **When:** day 5 · **Area:** data, agent setup · **Commits:** `9d6b8cb`
- **Context:** a Node.js developer learning Go should not relearn REST, yet Node experience proves nothing about goroutines. The classification has to say both things and stay honest.
- **Options considered:** a numeric match score per skill; a binary has/missing split; three statuses with the carried-over part spelled out.
- **Choice:** each required skill is `known`, `transferable` (with `transfers_from` declared skills and a note on what does and does not carry over) or `gap`. The validator rejects `known` for anything the learner did not declare, `transferable` without a declared source, unknown refs, duplicates and prerequisite cycles. Learners can reclassify, add and remove skills; edits are flagged.
- **Why:** scores invite false precision from a model's impression; three statuses with a written reason are checkable by the learner and by code. Trade-off: no gradation inside "transferable".
- **Agent's role:** the brief stated the principle ("adjacent knowledge is not mastery"); the agent turned it into validation rules, wrote the Gap Analyst prompt and the tests for each rule.
- **Looking back:** In the real Go run: 25 skills, 5 known (all declared), 15 transferable each with a transfer note, 5 gaps; no undeclared skill was marked known.
### D6. When the AI fails, keep the last valid result and offer a labelled skill-graph fallback
- **When:** day 5 · **Area:** reliability, interface · **Commits:** `9d6b8cb`
- **Context:** an AI failure must not wipe a good analysis or path, and the learner should still be able to move on.
- **Options considered:** show an error only; silently switch to a deterministic result; keep the current result and offer the deterministic one explicitly.
- **Choice:** results are written in one transaction only after validation, so failures leave the current data untouched. The UI names the failure (timeout, usage limit, outage switch…) and offers a "skill graph only" alternative built from target skills, declared skills and graph categories, always shown with a FALLBACK label.
- **Why:** silent substitution would hide that personalization is missing; an error alone strands the learner. Trade-off: the fallback is coarse (no finer knowledge, no prerequisites).
- **Agent's role:** the agent proposed offering rather than auto-applying the fallback and wrote the tests that a failed run keeps the previous analysis and persists nothing partial.
- **Looking back:** No real outage happened; observed only through the outage switch and the tests.
### D7. Plans are versioned snapshots; every change is a reviewed proposal; progress follows stable step keys
- **When:** day 5 · **Area:** data, architecture · **Commits:** `8eab2c9`
- **Context:** replanning must not erase valid progress, must not carry it into a step whose meaning changed, and a failed generation must not touch the current plan.
- **Options considered:** edit the plan in place; event sourcing of plan changes; immutable plan versions plus a stored proposal with a diff.
- **Choice:** `LearningPath` versions (one active), steps with a stable `key`. A replan stores a `PathProposal` with a computed diff (kept / changed / added / removed); nothing changes until the learner applies it in one transaction. A reused key keeps its status if objective and criteria are equal, or if the planner says the meaning is the same *and* the taught skills are unchanged; otherwise a finished step becomes "needs re-check". Old versions and notes stay as history.
- **Why:** snapshots plus keys give "reordering keeps progress" and "changed competence needs a new check" with plain tables. Event sourcing would be heavier than the problem. Trade-off: the "same meaning" flag partly trusts the model, so code also requires identical skills.
- **Agent's role:** the brief set the rules (diff, confirm, preserve compatible progress); the agent designed the key-based matching, the proposal model and the tests (reorder, substantive change, stale proposal, failure keeps the plan).
- **Looking back:** No observation beyond the tests yet.
### D8. The code computes all effort and duration figures; durations are ranges
- **When:** day 5 · **Area:** data, interface · **Commits:** `8eab2c9`
- **Context:** the plan needs total and remaining effort and a duration that follows weekly availability.
- **Options considered:** ask the model for a duration; compute a single number from the model's per-step hours; compute a range.
- **Choice:** the planner only estimates hours per step (validated 0.5–40 h, total ≤ 400 h). Code sums total and remaining effort and shows a week range (−15% / +35% around remaining ÷ weekly hours), recomputed live, so changing availability never regenerates the plan.
- **Why:** models are unreliable at arithmetic and the result must react instantly to availability changes. A range is more honest than a single date. Trade-off: the margins are a fixed rule of thumb, not calibrated.
- **Agent's role:** the agent wrote `planning.paths.estimate` and its tests; the brief asked for ranges and for no arithmetic by the model.
- **Looking back:** The real plan came out at 64 h, 10–15 weeks at 6 h/week, all computed by code. About 2 h per foundation step may be optimistic; not measured yet.
### D9. Encode pedagogical sequencing rules as deterministic validation, not only as prompt text
- **When:** day 5 · **Area:** agent setup, pedagogy · **Commits:** `5f29265`
- **Context:** in experiments on a previous personal project, generated curricula were often correct but let workshops require concepts no earlier unit had taught, and packed too many mechanisms into one unit; prompt wording alone reduced but did not remove this.
- **Options considered:** rely on the planner prompt; add an AI reviewer pass on every plan; check the rule in code and let the existing corrective retry fix it.
- **Choice:** the path validator rejects workshop, project and review steps that teach a skill not covered by an earlier step (or already known); the problems go back to the planner in its one corrective retry.
- **Why:** the rule is mechanical given skill refs, so code enforces it for free on every plan, while an extra reviewer call per plan would cost tokens and latency. Trade-off: it checks skills, not finer concepts inside a skill.
- **Agent's role:** I asked the agent to read the previous project's study notes (read-only, no code or prompts copied) and pick conclusions relevant to the next features; it proposed this rule and wrote its test.
- **Looking back:** The real 24-step plan passed validation on the first attempt; no rejection was observed in a real run.
### D10. Optional adaptive interview: deterministic recommendation, one question per call, editable briefing
- **When:** day 5 · **Area:** agent setup, interface · **Commits:** `1eb028a`
- **Context:** a profile form cannot capture scope ("learn Go" for what?), real autonomy in the target vs adjacent experience, or context. Mandatory diagnostics annoy learners who already know what they want.
- **Options considered:** a fixed questionnaire; one call that generates all questions upfront; an adaptive interviewer that asks one question per call and decides when to stop.
- **Choice:** the interviewer asks one question at a time with a "why it matters" line and quick answers, stops when more answers would not change the plan (hard cap of 6), and writes a Markdown briefing that separates starting point from adjacent experience and lists assumptions. Skipping, finishing early and writing the briefing by hand are always possible. A rule-based gate only *recommends* it (short goal, role/project goals, no targets, no experience). Only the briefing the learner saves reaches the gap analyst and planner.
- **Why:** in the previous project, mandatory diagnostics were the friction point, and calibration results were only trustworthy when kept as declarations and hypotheses that the learner confirmed; that is why the briefing is editable and never counts as evidence. Upfront question lists cannot adapt to answers. Trade-off: one call per question (bounded by the cap).
- **Agent's role:** the agent designed the flow, the contract and prompt (written new for this project), the failure path (answers kept, retry or manual briefing) and the tests.
- **Looking back:** In the real run the interviewer stopped after 3 questions; the briefing kept the overall goal and the first milestone apart and recorded the deadline trade-off.
### D11. Masterclasses on demand: one Markdown field, a fixed pedagogical arc, sliced context, restricted rendering
- **When:** day 5 · **Area:** agent setup, pedagogy, security · **Commits:** `20b0bf9`
- **Context:** lessons are the core of learning in the product; they must teach (motivation, model, mechanism, failures, trade-offs), not summarize, and AI-written content must be safe to render.
- **Options considered:** a structured lesson schema with many fields (sections, examples, quiz items); a minimal envelope with the whole lesson in Markdown. Pre-generating all lessons vs on demand. Sending previous lessons as context vs a slice of the plan.
- **Choice:** `{central_question, content_markdown}` generated when the learner opens a step and asks for it, persisted with version history and "explain differently" regeneration. The Lesson Author gets the learner summary, the step, transfer notes for its skills, earlier steps as "already taught", later steps by title only, and reported difficulties. Code checks depth (length, sections, code, answer callouts) and gives one corrective retry. Rendering: Markdown + Pygments, raw HTML stripped by nh3, Mermaid limited to five diagram types without directives/links/styles and run in strict mode, callouts and collapsed answers.
- **Why:** in the previous project's evaluations, lessons squeezed into many JSON fields came out short and shallow, while a minimal JSON envelope around Markdown did not degrade quality; scoping lessons with direct prerequisites and later topics kept them from re-teaching or jumping ahead. On-demand generation avoids paying for lessons never read. Trade-off: the learner waits 1–3 minutes per lesson.
- **Agent's role:** the agent wrote the prompt from scratch for this project, the context slicing, the renderer and its security tests; I set the pedagogical bar in the brief.
- **Looking back:** The reviewers found the main weakness of a real lesson: a 230-line test was the only route to two mechanisms. That led to D21 and Example Designer v2.
### D12. Evidence comes from assessed attempts whose condition the server decides
- **When:** day 5 · **Area:** data, pedagogy · **Commits:** `c967b49`
- **Context:** "step done" and "lesson read" say nothing about whether the learner can do the thing. Exercises must produce evidence that distinguishes understanding, application and autonomy, without letting a model's impression become a mastery score.
- **Options considered:** a mastery percentage from the model; self-assessment; criterion-based assessment with conditions recorded by the server.
- **Choice:** exercises carry explicit criteria and a hidden reference answer (sent to the page only after an explicit, confirmed reveal). Each attempt stores the answer, a per-criterion result with evidence, a verdict (correct / partial / gap / insufficient) and a condition set by the server: independent only for a first try without hint or solution; otherwise with hint, retry or solution seen. Validation rejects verdicts inconsistent with the criteria. Code is read, never executed, and the assessor is told not to claim otherwise.
- **Why:** the previous project showed that completion, reading and self-reports inflate perceived mastery; only unaided, criterion-checked answers are trustworthy evidence, and the server, not the model, knows what the learner saw. Trade-off: a learner who peeks once loses independent evidence on that exercise.
- **Agent's role:** the agent designed models, prompts (new), condition rules, validators and tests (hidden answer key, conditions, inconsistent verdicts, injection delimiting).
- **Looking back:** No new observation in this round beyond the tests.
### D13. Adaptations are single, evidence-linked suggestions; plan changes reuse the reviewed-proposal path
- **When:** day 5 · **Area:** pedagogy, architecture · **Commits:** `c967b49`
- **Context:** when an answer shows a difficulty, the journey should adapt, but small and understandable, without silently rewriting the plan.
- **Options considered:** regenerate the whole plan after each assessment; a separate adaptation agent call; let the assessor recommend one action in the same call and apply it through existing mechanisms.
- **Choice:** the assessor recommends at most one action (review, alternative explanation, extra targeted exercise, revisit prerequisite, or a short remedial step). It is shown with its evidence (verdict, unmet criteria, misconception) and only happens if the learner accepts. A remedial step becomes an ordinary plan proposal (current plan plus one step after the current one) and goes through the same diff and confirmation, so progress is preserved by construction.
- **Why:** no extra call, every suggestion is traceable to an answer, and plan integrity rules stay in one place. Trade-off: one suggestion at a time; a new one supersedes an unanswered older one.
- **Agent's role:** the agent proposed reusing `PathProposal` for remedial steps instead of a second mutation path and wrote the end-to-end test (gap → suggestion → diff → apply → progress kept).
- **Looking back:** No new observation in this round beyond the tests.
### D14. Learning state as a ladder of evidence stages with their basis; the map shows only the goal subgraph
- **When:** day 5 · **Area:** pedagogy, interface · **Commits:** `2fad42b`
- **Context:** learners and judges need to see where each skill stands and why the app recommends the next action, without invented mastery percentages.
- **Options considered:** a per-skill mastery percentage; a single status per step; six separate stages (declared, studied, completed, understanding, application, autonomy) each backed by a concrete record. For the map: render the whole taxonomy; Mermaid; a small custom SVG of the goal's subgraph.
- **Choice:** `learning/state.py` computes stages per required skill from profile, lessons, step status and assessed attempts, keeps the sentence that justifies each stage, lists difficulties (misconceptions, waiting suggestions) and answers given with help separately, and derives the recommended next action with its reason. Counts are shown against their denominator. The knowledge map draws required skills, their contextual prerequisites and transfer sources with a layered SVG (about 120 lines of JS, text set via `textContent`), colours from the same state, and a detail panel with rationale and linked steps.
- **Why:** in the previous project, reporting completion, study and demonstrated mastery as separate measures was what kept progress honest. A full taxonomy or Mermaid would either show hundreds of irrelevant nodes or not support selection safely in strict mode. Trade-off: the layout is simple (layers by prerequisite depth), fine for a dozen nodes, not for large graphs.
- **Agent's role:** the agent designed the stage rules and the SVG map, and wrote tests that reading and completion never count as demonstration and that only unaided correct application shows autonomy.
- **Looking back:** With 25 skills the browser showed transfer lines hiding the structure and a clipped last column; transfers now appear only for the selected skill and the map fits its panel.
### D15. Multiple independent learning goals sharing one developer profile
- **When:** day 5 · **Area:** data, interface · **Commits:** `471edff`, `025b94d`, `00f0b3d`
- **Context:** the goal lived on the profile, so a learner could only ever have one roadmap. The product should be a permanent learning workspace: several journeys (e.g. Go now, Rust later) on top of the same skills and experience.
- **Options considered:** keep one goal on the profile and let a new goal overwrite it; one goal per profile but keep old plans as history; a `LearningGoal` model that owns the interview, briefing, analysis, plan versions and, through them, lessons, attempts and adaptations, with the profile shared.
- **Choice:** `LearningGoal` with name, status (planning, in progress, paused, completed, archived), goal fields, hours, preferences, granularity and briefing. Analyses, paths, proposals and interviews point to the goal. Goal pages carry the goal id in the URL (`/goals/<id>/...`) behind one ownership-checking decorator; objects reached by their own id are checked through `goal__profile__user`. Hand-written migrations turn each existing goal into the first learning goal and keep every analysis, plan, lesson and attempt. Profile changes only flag a goal's analysis as outdated; re-analysis stays manual. No evidence is shared between goals yet.
- **Why:** isolation by construction is simpler to trust than filtering by a session "current goal", and an id in the URL stays correct across tabs. Cost: one more level in every query and URL, a goal selector in the navigation, and a migration that had to be tested against the old schema.
- **Agent's role:** I identified the limitation and set the boundaries (no automatic evidence transfer, no regeneration on profile change). The agent inspected the models, chose URL-scoped goals over a session switch, wrote the data migrations with a test that runs them on old-schema data, and added isolation and ownership tests.
- **Looking back:** In the browser, switching to a second goal showed its own empty states and none of the first goal's data.
### D16. "Explain differently" adds a focused complement instead of rewriting the masterclass
- **When:** day 5 · **Area:** pedagogy, agent setup · **Commits:** `949808f`, `366376e`
- **Context:** in the real validation run, accepting an alternative explanation regenerated the whole lesson: 142 s and about 7,000 output tokens, and the new version switched PostgreSQL driver (pgx to lib/pq), so v1 and v2 contradicted each other.
- **Options considered:** keep full regeneration with a "focus" hint; edit the lesson in place; a separate, short explanation stored next to the lesson, with full regeneration as a distinct explicit action.
- **Choice:** an `Explanation` record linked to the step and the lesson version it complements, produced by a new prompt that receives the full original lesson, the learner's request (delimited as data) and, from an adaptation, the assessor's misconception. It must keep the lesson's technologies and decisions, change the angle, stay within 300–900 words and end with one check question. Accepting an adaptation now creates one of these; "Rewrite masterclass" remains a separate, explicit form.
- **Why:** the difficulty is usually one idea, so a targeted complement is cheaper and cannot drift from the lesson's choices. Reading it is not evidence: the study page and the learning state keep asking for a new answer until one is correct. Trade-off: two kinds of explanatory content to display, and an explanation can outlive the lesson version it was written for (it is labelled).
- **Agent's role:** I specified the behaviour after reviewing the run. The agent wrote the prompt, the validation and the UI, and tests that the lesson is untouched, failures store nothing, and acceptance adds no evidence.
- **Looking back:** No observation beyond the tests yet.
### D17. Slow AI work runs once per target, guarded by a database row, with honest progress feedback
- **When:** day 5 · **Area:** reliability, interface · **Commits:** `38abff7`, `5d1c50d`
- **Context:** lessons take 140–160 s on the real model. The button was disabled only on the page that submitted it, so a reload, the back button or a second tab started a duplicate generation; a repeated interview answer raised a server error.
- **Options considered:** a task queue (Celery/RQ with Redis) and polling; an in-process lock; a unique row per running job in the existing database.
- **Choice:** `InFlight(key unique)` rows (`lesson:<step>`, `gap:<goal>`, `assess:<exercise>`...) taken in a savepoint around each AI call and released in `finally`; rows older than 10 minutes count as abandoned. A refused request says what is already running. Pages for a running job show a status banner and refresh themselves; the submit button shows elapsed seconds. Adaptation decisions use a conditional update so they cannot be applied twice.
- **Why:** it works across processes with no new infrastructure and keeps the request-per-generation model already in place. Trade-off: the request still blocks a worker thread for the duration, which is fine for a single-user local app but not for scale.
- **Agent's role:** I asked for clear feedback, duplicate protection and no new infrastructure. The agent audited the flows, found the interview error, and wrote tests for refusal, release after failure and idempotent decisions.
- **Looking back:** An age-only guard would block a target for 10 minutes after a crash. Guards now record the owner's PID; a live check showed the guard in two tabs and its removal once the owner was killed.
### D18. A tutor scoped to one step, grounded in its lesson and the learner's results
- **When:** day 5 · **Area:** agent setup, pedagogy · **Commits:** `2bc4c8e`, `fe03883`
- **Context:** learners get stuck between reading and practising, and a general chatbot would drift from the lesson's choices or hand out exercise answers.
- **Options considered:** one global chat per goal; a chat per step that receives the step, the current lesson, the exercises with the learner's latest verdicts and misconceptions, and recent history.
- **Choice:** a per-step conversation (`TutorMessage`). The prompt keeps to the lesson's technologies, answers briefly, guides instead of solving unanswered exercises (reference answers are never in its input), and returns a structured `suggestion` (practice, explanation, earlier or later step) that the UI turns into a link. The question is stored only together with a reply; on failure it stays in the box.
- **Why:** narrow context gives precise answers and lets the server, not the model, decide what the model may see. Conversation never changes the learning state. Trade-off: questions spanning several steps get less context.
- **Agent's role:** the agent designed the context and wrote tests that hidden answers never reach the prompt, history is carried, failures keep the question, and chatting adds no evidence.
- **Looking back:** No observation beyond the tests yet.
### D19. Flashcards: the model suggests cards, code schedules them
- **When:** day 5 · **Area:** pedagogy, data · **Commits:** `728e257`, `7fe2b2d`
- **Context:** understanding shown in an exercise fades without recall practice; the plan has no mechanism for it.
- **Options considered:** let the model decide review dates; a third-party SRS library; a small SM-2 variant in our own code, with cards suggested from the lesson or written by the learner.
- **Choice:** `Flashcard` and `Review` models and a pure `srs.schedule()` (Again → 10 minutes and lower ease; Good → 1, 3, then interval × ease days; Hard and Easy adjust). Card suggestions come from the current lesson, must test reasoning rather than trivia, and are rejected if they duplicate existing cards. A per-goal review page shows one due card at a time; the goal navigation shows the due count. Reviews never count as evidence.
- **Why:** scheduling must be predictable and testable, which a model is not; SM-2 is well understood and fits in 40 lines. Trade-off: no per-learner tuning of the algorithm.
- **Agent's role:** the agent implemented the scheduler with table-style tests and the review flow, and kept cards isolated per goal.
- **Looking back:** No observation beyond the tests yet.
### D20. Curriculum scope comes from the knowledge the goal needs, not from count targets or available time
- **When:** day 5 · **Area:** agent setup, pedagogy · **Commits:** `03b5e5a`
- **Context:** an independent review of the real run (Node.js → Go persona) scored the gap analysis 72/100 and the plan 76/100, mainly for compressed coverage. The prompts asked for "6–14 skills", "2–5 modules" and "6–14 steps", and the interviewer equated *focused* with little time.
- **Options considered:** raise the numbers; add a hierarchical curriculum model (goal → competencies → units) as in my previous project; remove the targets and state how scope, depth and availability differ.
- **Choice:** gap analysis v3, planner v3 and interview v3 drop every count target. Scope = what the goal needs; depth = granularity; availability only changes the computed duration. A first milestone orders the plan but never ends it; a stated deadline yields a full plan with the trade-off written in its overview. Gap and planner calls get a 300 s timeout because longer plans take longer to write.
- **Why:** any new number would be another arbitrary cap. The cheapest test is whether the existing flat planner covers a broad goal once the caps are gone; a hierarchy stays the next step only if it does not. Trade-off: plan length is now the model's judgement, bounded only by the per-step (0.5–40 h) and total (400 h) checks.
- **Agent's role:** the review that found the caps and set the constraints was mine (with ChatGPT); the agent located the instructions, rewrote them without new numbers, found the 120 s timeout as a technical limit, and ran the targeted validation.
- **Looking back:** Same persona as before: 11 → 25 skills, 9 → 24 steps, 16 → 64 h; the first endpoint is step 18 of 24 and the plan covers every gap and transferable skill.
### D21. Lessons see the learner's real progress on earlier steps and the libraries earlier lessons chose
- **When:** day 5 · **Area:** pedagogy, agent setup · **Commits:** `df55250`
- **Context:** the Lesson Author was told that every earlier step was "already taught", so a lesson could rely on a step the learner had never opened. The review also found a 230-line integration test as the only full example of a mechanism, and the rewritten lesson had switched PostgreSQL driver.
- **Options considered:** send earlier lessons in full; send each earlier step with its real state (status, lesson, assessed answers) plus the import paths earlier lessons used; leave the prompt as is and rely on adaptation.
- **Choice:** lesson prompt v2. Each earlier step carries `[status, lesson generated or not, correct / unaided / assessed answers]`; the prompt says position in the plan is not mastery and asks for an explicit dependency plus a short recap when a needed step has no evidence. Import paths from earlier current lessons are listed to keep. Examples are built up from minimal to realistic, long references come after their parts are explained, and the diagram cap is gone. The structure is unchanged.
- **Why:** the state is already in the database and costs a few lines of input, while full earlier lessons would cost thousands of tokens. Trade-off: only quoted import paths are detected, not other technical choices.
- **Agent's role:** the agent wrote the state and library extraction and their test; the review findings and the "do not impose more words or diagrams" constraint were mine.
- **Looking back:** Not yet observed in a real lesson: the masterclass was deliberately not regenerated in this round.
### D22. Specialist lesson reviews return localized proposals on one shared contract; code checks anchors and conflicts; the learner applies them
- **When:** day 5 · **Area:** agent setup, pedagogy, architecture · **Commits:** `168cedf`, `6c48016`
- **Context:** to raise masterclass quality (visual, technical, pedagogical, examples, accessibility, freshness) without replacing the Lesson Author or regenerating lessons, which cost about 150 s and 7,000 output tokens each and had drifted technically when rewritten.
- **Options considered:** a multi-agent framework or a reviewer chain where each agent rewrites the previous output; six separate subsystems; one review contract, one model pair (`LessonReview`, `ReviewFinding`), one runner and six prompts that each return findings with a localized operation.
- **Choice:** each specialist reads one exact lesson version once (only the context it needs) and returns zero or more findings: severity, exact evidence, problem, rationale, and an operation (insert before/after a section by its heading, replace or remove an exact unique passage, or recommend). Code marks findings with missing, ambiguous or unsafe anchors and content as not applicable, flags overlapping edits as conflicts, and composes the selected ones into a new lesson version `based_on` the reviewed one (undo restores it). Removal needs explicit confirmation; a lesson regenerated by the author makes old proposals stale. Freshness may only add notes or recommend, since there is no web access. A full review runs the chosen specialists sequentially under one heartbeat-refreshed guard; a failed specialist is recorded without affecting the others; results for the same version are reused unless the learner asks again.
- **Why:** proposals keep the learner in control and cost a fraction of a rewrite, and deterministic composition cannot invent content. No extra agent consolidates results, because code can group them. Trade-off: anchors must match exactly, so a reviewer's slightly misquoted passage is unusable rather than fuzzily applied.
- **Agent's role:** I specified the suite, its limits and the benchmark plan (with ChatGPT); the agent chose the shared-contract design over per-specialist code, wrote the prompts, the anchor, conflict and composition logic and their tests.
- **Looking back:** On fixtures: all 4 planted technical errors and all 5 accessibility problems were found, the freshness reviewer cited no source, and there were 0 false positives on the technical controls. The runs exposed a checker bug (fixed) and a missed example gap (Example Designer v2). Grades are preliminary, from one run each.

## Anything else

All decisions date from day 5 (Dec 7), as the commit dates show. Validation exports live only in git-ignored `var/validation/`; nothing from them, and no credential or real data, is committed.
