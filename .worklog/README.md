# Work log

Record the decisions that shaped your solution, and why you made them. Pick real choices you had to weigh, not every small step. Judges and reviewers read this alongside your code, demo and agent files.

Keep it short: a few lines per field is enough. Don't put your name or other personal details in this file.

## Linking decisions to your git history

Every decision must be traceable in your commits. Follow these three rules:

1. **Give each decision an ID**: `D1`, `D2`, `D3`, and so on, in the order you make them.
2. **Log it when you make it.** Add the entry to this file in the same commit as the first code that carries the decision out, or in an earlier commit. Don't write the log at the end.
3. **Tag every commit that carries the decision out** with a trailer on the last line of the commit message:

   ```
   Add retry wrapper for outbound HTTP calls

   Decision: D4
   ```

   A commit that carries out more than one decision gets one trailer line per decision.

Don't squash, rebase or force-push your history, because that removes the link between this log and your code.

Check your links before you submit:

```
git log --grep="Decision: D4" --oneline
git log --oneline -- .worklog/README.md
```

The first command should list the commits for that decision. The second should show this file growing over the five days, not appearing in one commit at the end.

## About your build

| | |
|---|---|
| Stack you built in | Python (Django 6, SQLite, HTMX, Tailwind CSS, Pydantic) |
| Interface (API, CLI, UI, other) | Web UI (server-rendered Django + HTMX) |
| Coding agent(s) and model(s) | Claude Code, Claude Opus 5.5 |
| LLM used in the agent feature | OpenAI models via Sign in with ChatGPT (user's ChatGPT plan) |
| Extensions built, if any | _in progress_ |

## Decisions

### D1. One Django monolith with server-rendered templates, HTMX and SQLite

- **When:** Dec 7
- **Area:** architecture
- **Context:** five capabilities plus learning extensions must work end to end through a UI before the deadline, built solo in Python, a non-home stack (home: TypeScript/Node.js).
- **Options considered:** Django vs FastAPI + a separate frontend; server templates + HTMX vs a React SPA; SQLite vs PostgreSQL; a modular monolith vs separate services.
- **Choice:** one Django project split into domain apps (`catalog`, `profiles`, `planning`, `ai`, `learning`), Django templates + HTMX for partial updates, SQLite, `uv` for dependencies.
- **Why:** Django gives ORM, migrations, forms, auth, CSRF and admin out of the box, so time goes to the product instead of plumbing. HTMX keeps one codebase and one language. SQLite makes `git clone` + `migrate` enough for judges. Trade-off: no concurrent writers at scale and less client-side interactivity, which a local learning app does not need.
- **Agent's role:** the brief I gave the agent preferred this stack and excluded microservices, queues and an SPA; the agent checked it against the official rules and the deadline, scaffolded the project and wrote `AGENTS.md`.
- **Commits:** _pending_
- **Looking back:** _pending_

### D2. Keep the official skill graph intact; add goal-specific knowledge as separate, contextual nodes

- **When:** Dec 7
- **Area:** data
- **Context:** `skills.json` is a 100-node taxonomy where `parent_id` is a category (Kotlin sits under Android), not a learning dependency. Gap analysis must start from it, but "learn Go" needs finer knowledge (goroutines, error handling) that the graph does not have.
- **Options considered:** treat `parent_id` as prerequisites; build a general ontology on top of the graph; keep the graph as-is and add extended skills plus prerequisite/transfer links only for the learner's goal.
- **Choice:** official skills are imported with their original ids (`key` = id) by a data migration; extended skills get `x-` keys and an origin (learner or AI); prerequisite and transfer links are stored per gap analysis, not globally.
- **Why:** misreading categories as prerequisites would produce wrong paths, and a universal ontology is not buildable or checkable in a hackathon. Contextual links stay small, are justified for one goal and can be validated. Trade-off: links are not reused across learners.
- **Agent's role:** the brief set the rule (preserve ids, `parent_id` is not a prerequisite); the agent designed the `Skill` model and key scheme, wrote the validating importer (duplicates, unknown parents, cycles) and its tests.
- **Commits:** _pending_
- **Looking back:** _pending_

## Anything else

Optional: known limitations, shortcuts you took because of the five-day window, or what you'd build next.
