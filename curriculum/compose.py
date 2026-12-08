"""Deterministic composition: approved map + one valid expansion per phase → an ordinary PathProposal.

No AI. Cross-phase prerequisites are resolved from knowledge ids (a step that uses K received
from an earlier phase depends on the last step there that works on K). The result is checked with
the direct planner's own validation plus the knowledge rules, shown as the usual diff and applied
only when the learner confirms, so lessons, exercises, tutor, flashcards, progress, learning state
and readiness work unchanged. Progress carries over only for steps whose objective and criteria are
unchanged (the existing diff rule): evidence never moves to different criteria.
"""

from ai.errors import ValidationFailed
from curriculum.models import CurriculumMap
from curriculum.phases import current_expansion, phase_states
from planning.models import Source
from planning.paths import active_path, store_proposal, validate_path_proposal
from planning.schemas import ComposedPath

MAX_COMPOSED_HOURS = 2000  # weekly hours change the duration, never the scope


class CompositionError(Exception):
    def __init__(self, problems):
        self.problems = problems
        super().__init__("; ".join(problems[:5]))


def compose_payload(cmap: CurriculumMap) -> tuple[dict, dict]:
    c = cmap.content
    K = {k["id"]: k for k in c["knowledge"]}
    states = phase_states(cmap)
    not_ready = [s["phase"]["id"] for s in states if s["state"] != "done"]
    if not_ready:
        raise CompositionError([f"Phase {p} is not generated (or its contract changed)." for p in not_ready])

    modules, manifest_k, links, problems = [], {}, [], []
    last_step_for: dict[str, str] = {}  # K → last step (so far) that works on it
    taught: set[str] = set()  # K ids taught in depth by a foundation step so far
    seen_keys: set[str] = set()
    phases_manifest = []
    for p in c["phases"]:
        exp = current_expansion(cmap, p["id"])
        from_earlier = dict(last_step_for)  # received knowledge resolves to earlier phases only
        steps = []
        for s in exp.content["steps"]:
            if s["key"] in seen_keys:
                problems.append(f"Step key {s['key']} appears in two phases.")
            seen_keys.add(s["key"])
            prereqs = list(s["prerequisites"])
            for kid in s["knowledge"]:
                if kid in p["receives"]:
                    src = from_earlier.get(kid)
                    if src is None:
                        problems.append(f"{s['key']} uses {kid}, received by {p['id']}, but no earlier step works on it.")
                    elif src not in prereqs:
                        prereqs.append(src)
                        links.append({"step": s["key"], "knowledge": kid, "requires": src})
                    if K[kid]["treatment"] == "teach" and kid not in taught:
                        problems.append(f"{s['key']} relies on {kid}, which no earlier foundation step teaches in depth.")
            if s["kind"] != "foundation":
                untaught = [k for k in s["knowledge"] if K[k]["treatment"] == "teach" and k not in taught]
                if untaught:
                    problems.append(f"{s['key']}: a {s['kind']} requires {', '.join(untaught)} before it is taught.")
            for kid in s["knowledge"]:
                last_step_for[kid] = s["key"]
                manifest_k.setdefault(kid, []).append(s["key"])
                if s["kind"] == "foundation":
                    taught.add(kid)
            skills = sorted({K[kid]["skill_ref"] for kid in s["knowledge"]})
            steps.append({
                "key": s["key"], "title": s["title"], "kind": s["kind"], "objective": s["objective"],
                "skills": skills, "rationale": s["rationale"], "prerequisites": prereqs,
                "effort_hours": s["effort_hours"],
                "outcome": "; ".join(s["deliverables"]) or s["objective"],
                "practice": s["activities"], "completion_criteria": s["completion_criteria"],
                "same_meaning_as_current": False,  # progress follows only identical objective and criteria
                "central_question": s["central_question"], "autonomy": s["autonomy"],
                "deliverables": s["deliverables"], "phase": p["id"],
            })
        modules.append({"title": f"{p['id']} · {p['title']}", "objective": p["objective"], "steps": steps})
        phases_manifest.append({"phase": p["id"], "expansion": exp.pk, "contract_hash": exp.contract_hash,
                                "reused_from": exp.reused_from_id, "steps": len(steps)})

    if c["objective"]["requires_autonomy"]:
        last = modules[-1]["steps"] if modules else []
        if not any(s["autonomy"] == "independent" for s in last):
            problems.append("The goal requires autonomy, but the last phase has no independent activity.")
    for kid in K:
        if kid not in manifest_k:
            problems.append(f"{kid} ({K[kid]['name']}) is not worked on by any step.")
    payload = {"title": c["title"], "overview": c["objective"]["goal"], "modules": modules}
    manifest = {
        "map": {"id": cmap.pk, "version": cmap.version},
        "phases": phases_manifest,
        "knowledge_to_steps": manifest_k,
        "cross_phase_links": links,
        "milestones": [{**m, "last_step": modules[[p["id"] for p in c["phases"]].index(m["phase"])]["steps"][-1]["key"]}
                       for m in c["milestones"]],
        "competencies_to_steps": {
            comp["id"]: sorted({st for kid in comp["knowledge"] for st in manifest_k.get(kid, [])})
            for comp in c["competencies"]
        },
    }
    if problems:
        raise CompositionError(problems)
    return payload, manifest


def compose(cmap: CurriculumMap):
    """Validate and store the composed plan as a proposal. The active plan stays until it is applied."""
    payload, manifest = compose_payload(cmap)
    schema = ComposedPath.model_validate(payload)
    try:
        validate_path_proposal(schema, cmap.analysis, max_total_hours=MAX_COMPOSED_HOURS)
    except ValidationFailed as exc:
        raise CompositionError(exc.problems) from exc
    goal = cmap.goal
    proposal = store_proposal(goal, cmap.analysis, active_path(goal), schema, Source.AI,
                              f"Hierarchical plan from curriculum map v{cmap.version}.")
    proposal.curriculum_map, proposal.manifest = cmap, manifest
    proposal.save(update_fields=["curriculum_map", "manifest"])
    return proposal
