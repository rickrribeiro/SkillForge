"""Synthetic curriculum fixtures (FakeEngine only): a three-phase Go map over the test learner's
required skills (52 Golang, x-go-concurrency, x-go-http-services; 377 REST is known)."""

import copy

CONC, HTTP = "x-go-concurrency", "x-go-http-services"


def k(id, name, ref, priority="essential", treatment="teach", deps=(), comps=("C1",)):
    return {"id": id, "name": name, "description": f"{name}.", "skill_ref": ref, "priority": priority,
            "treatment": treatment, "depends_on": list(deps), "competencies": list(comps)}


def phase(id, title, teaches, receives=(), deps=(), comps=("C1",), milestones=(), increment=""):
    return {"id": id, "title": title, "objective": f"Objective of {title}.", "teaches": list(teaches),
            "receives": list(receives), "depends_on": list(deps), "competencies": list(comps),
            "out_of_scope": "Deployment.", "milestones": list(milestones), "deliverables": [f"{title} deliverable"],
            "scenario_increment": increment}


def map_draft(**over) -> dict:
    draft = {
        "title": "Go services in depth",
        "objective": {"goal": "Build and operate Go HTTP services unaided.", "context": "Backend team.",
                      "scope": "HTTP, concurrency.", "depth": "operate in production", "prior_knowledge": "Node.js.",
                      "constraints": "none stated", "outcomes": ["Ship an independent service."], "requires_autonomy": True},
        "scenario": "An orders API that grows each phase.",
        "knowledge": [
            k("K1", "Go types and errors", "52"),
            k("K2", "Goroutines and channels", CONC, deps=["K1"]),
            k("K3", "Handlers and middleware", HTTP, deps=["K1"], comps=["C2"]),
            k("K4", "Applying concurrency in handlers", CONC, treatment="apply", deps=["K2", "K3"], comps=["C2"]),
        ],
        "competencies": [
            {"id": "C1", "can_do": "Write correct concurrent Go.", "knowledge": ["K1", "K2"], "criteria": ["No races."], "evidence": "Exercise."},
            {"id": "C2", "can_do": "Ship an HTTP service.", "knowledge": ["K3", "K4"], "criteria": ["Endpoint works."], "evidence": "Deliverable."},
        ],
        "phases": [
            phase("P1", "Go foundations", ["K1"], milestones=["M1"], increment="First endpoint."),
            phase("P2", "Concurrency", ["K2"], receives=["K1"], deps=["P1"]),
            phase("P3", "Services", ["K3", "K4"], receives=["K1", "K2"], deps=["P1", "P2"], comps=["C2"], milestones=["M2"]),
        ],
        "milestones": [
            {"id": "M1", "title": "First endpoint in Go", "kind": "intermediate", "phase": "P1", "demonstrates": ["C1"]},
            {"id": "M2", "title": "Independent service", "kind": "final", "phase": "P3", "demonstrates": ["C1", "C2"]},
        ],
    }
    draft.update(over)
    return copy.deepcopy(draft)


def step(key, kind="foundation", knowledge=("K1",), prereqs=(), autonomy="", deliverables=(), criteria=("Criterion.",),
         objective=None):
    return {"key": key, "title": key.replace("-", " ").title(), "kind": kind, "central_question": f"What is {key}?",
            "objective": objective or f"Objective of {key}.", "concepts": ["A mechanism"], "scope": "Bounded.",
            "knowledge": list(knowledge), "prerequisites": list(prereqs), "autonomy": autonomy,
            "activities": "Do it.", "deliverables": list(deliverables), "completion_criteria": list(criteria),
            "effort_hours": 3.0, "rationale": "Needed."}


def expansion(phase_id: str) -> dict:
    p = phase_id.lower()
    steps = {
        "P1": [step("p1-types", knowledge=["K1"]),
               step("p1-endpoint", "workshop", ["K1"], ["p1-types"], "guided", ["A first endpoint"])],
        "P2": [step("p2-goroutines", knowledge=["K2", "K1"])],
        "P3": [step("p3-handlers", knowledge=["K3"]),
               step("p3-service", "project", ["K4", "K2", "K3"], ["p3-handlers"], "independent", ["The service"])],
    }[phase_id]
    return {"summary": f"Phase {p}.", "steps": steps}
