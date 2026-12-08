"""Phase Designer: the detailed steps of one phase, from that phase's contract only.

Each expansion is persisted on its own. A failed phase does not touch the others; expanding again
resumes where it stopped. An expansion is reused when its phase contract (hash) is unchanged, for
instance after a map adjustment that did not touch that phase.
"""

import re

from django.db import transaction

from ai.engine import get_engine, load_prompt, run_task
from ai.errors import AIError, ValidationFailed
from curriculum.models import CurriculumMap, PhaseExpansion
from curriculum.schemas import PhaseExpansionDraft
from planning.graph import find_cycle
from planning.paths import MAX_STEP_HOURS, MIN_STEP_HOURS

APPLYING = ("workshop", "project", "review", "assessment")
Status = PhaseExpansion.Status


def current_expansion(cmap: CurriculumMap, phase_id: str) -> PhaseExpansion | None:
    return cmap.expansions.filter(phase_id=phase_id).exclude(status=Status.SUPERSEDED).order_by("-created_at").first()


def phase_states(cmap: CurriculumMap) -> list[dict]:
    """Per phase: generated (and whether its contract still holds), failed or pending."""
    states = []
    for p in cmap.content["phases"]:
        exp = current_expansion(cmap, p["id"])
        if exp and exp.status == Status.DONE and exp.contract_hash != cmap.contract_hash(p["id"]):
            state = "stale"
        else:
            state = exp.status if exp else "pending"
        states.append({"phase": p, "expansion": exp, "state": state})
    return states


def all_done(cmap: CurriculumMap) -> bool:
    return all(s["state"] == Status.DONE for s in phase_states(cmap))


# --- input --------------------------------------------------------------------------------


def _summary(p: dict) -> str:
    return f"{p['id']} {p['title']}: {p['objective']} (teaches {', '.join(p['teaches']) or '-'})"


def phase_input(cmap: CurriculumMap, phase_id: str, request: str = "") -> str:
    """Only what this phase needs: never the steps of other phases."""
    c = cmap.content
    contract = cmap.phase_contract(phase_id)
    p = contract["phase"]
    index = [x["id"] for x in c["phases"]].index(phase_id)
    goal = cmap.goal
    lines = [
        "## Formation",
        f"{c['title']} — {c['objective']['goal']}",
        f"Depth: {c['objective']['depth']} · Requires autonomy: {c['objective']['requires_autonomy']}",
        f"Learner: {goal.profile.current_role or 'Developer'} · {goal.profile.years_experience} years · prior: {c['objective']['prior_knowledge']}",
        f"Cumulative project: {c['scenario'] or 'none'}",
        "",
        f"## This phase ({index + 1} of {len(c['phases'])})",
        f"{p['id']} {p['title']}: {p['objective']}",
        f"Out of scope: {p['out_of_scope']}",
        f"Project increment: {p['scenario_increment'] or '-'}",
        f"Deliverables: {'; '.join(p['deliverables']) or '-'}",
        "",
        "## Knowledge this phase teaches (id | name | priority | treatment | depends on | description)",
    ]
    for k in contract["knowledge"]:
        if k["id"] in p["teaches"]:
            lines.append(f"{k['id']} | {k['name']} | {k['priority']} | {k['treatment']} | {', '.join(k['depends_on']) or '-'} | {k['description']}")
    lines += ["", "## Knowledge received from earlier phases (already taught; build on it, do not reteach)"]
    lines += [f"{k['id']} | {k['name']} | {k['description']}" for k in contract["knowledge"] if k["id"] in p["receives"]] or ["(none)"]
    lines += ["", "## Competencies developed (id | can do | criteria)"]
    lines += [f"{x['id']} | {x['can_do']} | {'; '.join(x['criteria'])}" for x in contract["competencies"]] or ["(none)"]
    lines += ["", "## Milestones reached here"]
    lines += [f"{x['id']} ({x['kind']}) {x['title']}" for x in contract["milestones"]] or ["(none)"]
    lines += ["", "## Adjacent phases (summary only)"]
    if index > 0:
        lines.append("Before: " + _summary(c["phases"][index - 1]))
    if index + 1 < len(c["phases"]):
        lines.append("After: " + _summary(c["phases"][index + 1]))
    lines.append(f"Step keys must start with '{phase_id.lower()}-'.")
    if request:
        lines += ["", "## Revision requested by the learner (change only what it requires)", request]
    return "\n".join(lines)


# --- validation ---------------------------------------------------------------------------


def phase_problems(draft: PhaseExpansionDraft, cmap: CurriculumMap, phase_id: str) -> list[str]:
    contract = cmap.phase_contract(phase_id)
    p = contract["phase"]
    K = {k["id"]: k for k in contract["knowledge"]}
    teaches, receives = set(p["teaches"]), set(p["receives"])
    prefix = phase_id.lower() + "-"
    problems: list[str] = []
    keys = [s.key for s in draft.steps]
    position = {k: i for i, k in enumerate(keys)}
    if not draft.steps:
        problems.append("The phase has no steps.")
    for dup in {k for k in keys if keys.count(k) > 1}:
        problems.append(f"Step key '{dup}' is used twice.")

    taught_before: set[str] = set(receives)
    for s in draft.steps:
        if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", s.key) or not s.key.startswith(prefix):
            problems.append(f"'{s.key}' must be kebab-case and start with '{prefix}'.")
        if not (MIN_STEP_HOURS <= s.effort_hours <= MAX_STEP_HOURS):
            problems.append(f"{s.key}: effort {s.effort_hours} h is outside {MIN_STEP_HOURS}–{MAX_STEP_HOURS} h.")
        if not s.knowledge:
            problems.append(f"{s.key}: works on no knowledge id.")
        for kid in s.knowledge:
            if kid not in teaches | receives:
                problems.append(f"{s.key}: {kid} is neither taught by nor received in {phase_id}.")
        if not s.completion_criteria:
            problems.append(f"{s.key}: has no completion criteria.")
        if not s.central_question.strip():
            problems.append(f"{s.key}: needs one bounded central question.")
        for pre in s.prerequisites:
            if pre not in position:
                problems.append(f"{s.key}: prerequisite '{pre}' is not a step of this phase.")
            elif position[pre] >= position[s.key]:
                problems.append(f"{s.key}: prerequisite '{pre}' comes later.")
        if s.kind == "foundation":
            if not s.concepts:
                problems.append(f"{s.key}: a foundation step names the concepts and mechanisms it teaches.")
            for kid in s.knowledge:
                for dep in K.get(kid, {}).get("depends_on", []):
                    if dep in teaches and dep not in taught_before and dep != kid and dep not in s.knowledge:
                        problems.append(f"{s.key} teaches {kid} before {dep}, which it depends on.")
        else:
            new = [kid for kid in s.knowledge if K.get(kid, {}).get("treatment") == "teach" and kid not in taught_before]
            if new:
                problems.append(f"{s.key}: a {s.kind} cannot be the first to teach {', '.join(new)}; teach it in an earlier foundation step.")
        if s.kind in ("workshop", "project"):
            if not s.deliverables:
                problems.append(f"{s.key}: a {s.kind} needs deliverables with acceptance criteria.")
            if not s.autonomy:
                problems.append(f"{s.key}: say how much help the learner gets (autonomy).")
        elif s.autonomy and s.kind != "assessment":
            problems.append(f"{s.key}: autonomy applies to workshops, projects and assessments only.")
        if s.kind == "foundation":
            taught_before.update(s.knowledge)
        else:
            taught_before.update(kid for kid in s.knowledge if K.get(kid, {}).get("treatment") != "teach")
    for kid in teaches:
        steps = [s for s in draft.steps if kid in s.knowledge]
        if not steps:
            problems.append(f"{kid} ({K[kid]['name']}) is assigned to {phase_id} but no step works on it.")
        elif K[kid]["treatment"] == "teach" and not any(s.kind == "foundation" for s in steps):
            problems.append(f"{kid} must be taught in depth: give it a foundation step.")
    cycle = find_cycle({s.key: [x for x in s.prerequisites if x in position] for s in draft.steps})
    if cycle:
        problems.append(f"Step cycle: {' -> '.join(cycle)}.")
    return problems


def validate_phase(cmap, phase_id):
    def validate(draft: PhaseExpansionDraft) -> None:
        problems = phase_problems(draft, cmap, phase_id)
        if problems:
            raise ValidationFailed(problems)

    return validate


# --- expansion ----------------------------------------------------------------------------


def _reusable(cmap: CurriculumMap, phase_id: str) -> PhaseExpansion | None:
    """A valid expansion with the same contract, from an earlier version of this goal's map."""
    return (PhaseExpansion.objects.filter(map__goal=cmap.goal, phase_id=phase_id, status=Status.DONE,
                                          contract_hash=cmap.contract_hash(phase_id), request="")
            .exclude(map=cmap).order_by("-created_at").first())


def expand(cmap: CurriculumMap, phase_id: str, user, request: str = "") -> PhaseExpansion:
    """Expand one phase. On AI failure a FAILED record is kept and the error re-raised; other phases are untouched."""
    if cmap.status != CurriculumMap.Status.APPROVED:
        raise ValueError("Approve the map before expanding its phases.")
    if not request and (old := _reusable(cmap, phase_id)):
        return PhaseExpansion.objects.create(
            map=cmap, phase_id=phase_id, contract_hash=old.contract_hash, status=Status.DONE, content=old.content,
            reused_from=old, model=old.model, prompt_version=old.prompt_version)
    contract_hash = cmap.contract_hash(phase_id)
    try:
        draft = run_task("phase_design", input=phase_input(cmap, phase_id, request), schema=PhaseExpansionDraft,
                         user=user, validate=validate_phase(cmap, phase_id), timeout=600)
    except AIError as exc:
        with transaction.atomic():
            cmap.expansions.filter(phase_id=phase_id, status=Status.FAILED).update(status=Status.SUPERSEDED)
            PhaseExpansion.objects.create(map=cmap, phase_id=phase_id, contract_hash=contract_hash, status=Status.FAILED,
                                          error=exc.user_message, request=request)
        raise
    with transaction.atomic():
        cmap.expansions.filter(phase_id=phase_id).exclude(status=Status.SUPERSEDED).update(status=Status.SUPERSEDED)
        return PhaseExpansion.objects.create(
            map=cmap, phase_id=phase_id, contract_hash=contract_hash, status=Status.DONE, content=draft.model_dump(),
            request=request, model=get_engine().model_name(), prompt_version=load_prompt("phase_design")[0])


def next_pending(cmap: CurriculumMap) -> str | None:
    return next((s["phase"]["id"] for s in phase_states(cmap) if s["state"] != Status.DONE), None)


def impact(cmap: CurriculumMap, phase_id: str) -> list[dict]:
    """Phases that build on knowledge taught here. They keep their own steps: links are knowledge ids,
    re-resolved at composition, so a revised phase never forces its dependants to be regenerated."""
    taught = set(cmap.phase(phase_id)["teaches"])
    out = []
    for p in cmap.content["phases"]:
        shared = sorted(taught & set(p["receives"]))
        if shared:
            out.append({"phase": p["id"], "title": p["title"], "knowledge": shared})
    return out
