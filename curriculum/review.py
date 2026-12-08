"""Independent curriculum review: findings with exact references, never changes.

The reviewer sees the map and whichever phases are expanded, plus the learner's pedagogical
profile. Code checks that every reference exists and every quote is in the curriculum text. A
finding the learner accepts becomes the request of a localized adjustment (one phase regenerated
or the map revised), which goes through the normal validation and approval.
"""

from ai.engine import get_engine, load_prompt, run_task
from ai.errors import ValidationFailed
from career.jobs import quoted_in
from curriculum.models import CurriculumMap, CurriculumReview, digest
from curriculum.phases import current_expansion
from curriculum.schemas import CurriculumReviewDraft


def render(content: dict, expansions: dict[str, dict]) -> str:
    """The curriculum as the reviewer reads it (and as quotes are checked against)."""
    o = content["objective"]
    lines = [
        f"# {content['title']}",
        f"Goal: {o['goal']}", f"Context: {o['context']}", f"Scope: {o['scope']}", f"Depth: {o['depth']}",
        f"Prior knowledge: {o['prior_knowledge']}", f"Constraints: {o['constraints']}",
        "Outcomes: " + "; ".join(o["outcomes"]), f"Requires autonomy: {o['requires_autonomy']}",
        f"Cumulative project: {content['scenario'] or 'none'}", "", "## Knowledge (id | name | priority | treatment | depends on | competencies | description)",
    ]
    lines += [f"{k['id']} | {k['name']} | {k['priority']} | {k['treatment']} | {', '.join(k['depends_on']) or '-'} | "
              f"{', '.join(k['competencies']) or '-'} | {k['description']}" for k in content["knowledge"]]
    lines += ["", "## Competencies (id | can do | knowledge | criteria | evidence)"]
    lines += [f"{c['id']} | {c['can_do']} | {', '.join(c['knowledge'])} | {'; '.join(c['criteria'])} | {c['evidence']}"
              for c in content["competencies"]]
    lines += ["", "## Milestones (id | kind | phase | demonstrates | title)"]
    lines += [f"{m['id']} | {m['kind']} | {m['phase']} | {', '.join(m['demonstrates'])} | {m['title']}" for m in content["milestones"]]
    for p in content["phases"]:
        lines += ["", f"## {p['id']} {p['title']}", f"Objective: {p['objective']}",
                  f"Teaches: {', '.join(p['teaches']) or '-'} · Receives: {', '.join(p['receives']) or '-'} · "
                  f"Depends on: {', '.join(p['depends_on']) or '-'} · Competencies: {', '.join(p['competencies']) or '-'} · "
                  f"Milestones: {', '.join(p['milestones']) or '-'}",
                  f"Out of scope: {p['out_of_scope']}", "Deliverables: " + "; ".join(p["deliverables"]),
                  f"Project increment: {p['scenario_increment'] or '-'}"]
        exp = expansions.get(p["id"])
        if not exp:
            lines.append("(steps not expanded yet: review the phase contract only)")
            continue
        for s in exp["steps"]:
            lines.append(f"- step {s['key']} [{s['kind']}{'/' + s['autonomy'] if s['autonomy'] else ''}] {s['title']} — "
                         f"question: {s['central_question']} — knowledge: {', '.join(s['knowledge'])} — "
                         f"after: {', '.join(s['prerequisites']) or '-'} — concepts: {'; '.join(s['concepts'])} — "
                         f"criteria: {'; '.join(s['completion_criteria'])}"
                         + (f" — deliverables: {'; '.join(s['deliverables'])}" if s["deliverables"] else ""))
    return "\n".join(lines)


def review_input(content: dict, expansions: dict[str, dict], profile_lines: list[str]) -> str:
    return "\n".join(["## Learner and pedagogical profile", *profile_lines, "", "## Curriculum", render(content, expansions)])


def known_refs(content: dict, expansions: dict[str, dict]) -> set[str]:
    refs = {x["id"] for key in ("knowledge", "competencies", "phases", "milestones") for x in content[key]}
    refs |= {s["key"] for e in expansions.values() for s in e["steps"]}
    return refs


def validate_review(content: dict, expansions: dict[str, dict]):
    refs, text = known_refs(content, expansions), render(content, expansions)

    def validate(result: CurriculumReviewDraft) -> None:
        problems = []
        for f in result.findings:
            unknown = [r for r in f.refs if r not in refs]
            if not f.refs or unknown:
                problems.append(f"Finding '{f.consequence[:50]}': refs {unknown or '[]'} must be existing ids or step keys.")
            if not f.evidence.lower().startswith("absent:") and not quoted_in(f.evidence, text):
                problems.append(f"Finding '{f.consequence[:50]}': quote the curriculum exactly, or write 'absent: …'.")
        if problems:
            raise ValidationFailed(problems)

    return validate


def run_review(content: dict, expansions: dict[str, dict], profile_lines: list[str], user) -> CurriculumReviewDraft:
    return run_task("curriculum_review", input=review_input(content, expansions, profile_lines),
                    schema=CurriculumReviewDraft, user=user, validate=validate_review(content, expansions), timeout=600)


def profile_lines(goal) -> list[str]:
    from curriculum.diagnostic import diagnostic_block

    p = goal.profile
    lines = [f"{p.current_role or 'Developer'} · {p.years_experience} years · goal: {goal.goal}",
             f"Experience: {p.experience_summary or 'not given'}",
             "Declared: " + ", ".join(f"{d.skill.name} ({d.get_level_display().lower()})" for d in p.skills.select_related("skill"))]
    if goal.briefing:
        lines += ["Briefing:", goal.briefing]
    return lines + diagnostic_block(goal)


def review(cmap: CurriculumMap, user, again: bool = False) -> CurriculumReview:
    """Reuses the last review when the map, the expanded phases and the profile are unchanged."""
    expansions = {}
    for p in cmap.content["phases"]:
        exp = current_expansion(cmap, p["id"])
        if exp and exp.status == "done":
            expansions[p["id"]] = exp.content
    lines = profile_lines(cmap.goal)
    input_hash = digest([cmap.content, expansions, lines, load_prompt("curriculum_review")[0]])
    if not again and (cached := cmap.reviews.filter(input_hash=input_hash).first()):
        return cached
    result = run_review(cmap.content, expansions, lines, user)
    text = render(cmap.content, expansions)
    return CurriculumReview.objects.create(
        map=cmap, input_hash=input_hash, summary=result.summary,
        findings=[{**f.model_dump(), "decision": "",
                   "evidence_found": f.evidence.lower().startswith("absent:") or quoted_in(f.evidence, text)}
                  for f in result.findings],
        model=get_engine().model_name(), prompt_version=load_prompt("curriculum_review")[0],
    )


def adjustment_from(finding: dict) -> str:
    return (f"Reviewer finding ({finding['severity']}, {finding['category'].replace('_', ' ')}) on "
            f"{', '.join(finding['refs'])}: {finding['consequence']} Proposed correction: {finding['proposal']}")


def target_phase(cmap: CurriculumMap, finding: dict) -> str | None:
    """A finding on one phase's steps only is fixed by regenerating that phase; otherwise the map changes."""
    phases = set()
    for ref in finding["refs"]:
        if ref.startswith("P") and ref in {p["id"] for p in cmap.content["phases"]}:
            phases.add(ref)
        elif "-" in ref:
            phases.add(ref.split("-")[0].upper())
        else:
            return None  # knowledge, competencies or milestones: a map adjustment
    return phases.pop() if len(phases) == 1 else None
