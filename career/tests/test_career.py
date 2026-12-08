"""Career intelligence: requirements with evidence, match without false mastery, adaptive interviews
assessed from quotes, and readiness that keeps every source apart. FakeEngine only."""

from django.test import TestCase, override_settings
from django.urls import reverse

from ai.engine import FakeEngine
from ai.models import AIRun
from ai.errors import AIError, FailureKind
from career import interviews, jobs, readiness
from career.models import InterviewSession, InterviewTurn, JobOpportunity, JobRequirement
from catalog.models import Skill
from learning.models import Adaptation, Attempt, Exercise
from learning.tests.helpers import learner_with_path
from planning.gaps import build_gap_input
from planning.tests.factories import go_learner

JD = """Backend Engineer (Go), mid-level.
We build the order platform for a logistics company. You will design and ship HTTP services in Go
that use PostgreSQL. You must have production experience with Go and solid SQL skills.
Experience with Kubernetes is a plus. You communicate clearly with product managers.
3+ years of backend development experience required. """ + "Benefits and culture text. " * 10


def extraction(**over):
    data = {
        "role_title": "Backend Engineer (Go)", "seniority": "mid-level",
        "seniority_evidence": "Backend Engineer (Go), mid-level.", "seniority_inferred": False,
        "context": "Order platform for a logistics company.",
        "responsibilities": [{"text": "Design and ship Go HTTP services", "evidence": "You will design and ship HTTP services in Go",
                              "inferred": False, "note": ""}],
        "requirements": [
            {"kind": "required", "text": "Go in production", "evidence": "You must have production experience with Go",
             "inferred": False, "note": "", "skill_ref": "52"},
            {"kind": "required", "text": "SQL", "evidence": "solid SQL skills", "inferred": False, "note": "", "skill_ref": "17"},
            {"kind": "desired", "text": "Kubernetes", "evidence": "Experience with Kubernetes is a plus",
             "inferred": False, "note": "", "skill_ref": "new:Kubernetes operations"},
            {"kind": "required", "text": "HTTP API design", "evidence": "", "inferred": True,
             "note": "The role designs HTTP services.", "skill_ref": "new:HTTP API design"},
            {"kind": "behavioral", "text": "Clear communication with product",
             "evidence": "You communicate clearly with product managers.", "inferred": False, "note": "", "skill_ref": ""},
        ],
        "ambiguities": ["Which Go version and frameworks are used is not stated."],
    }
    data.update(over)
    return data


def match_item(req, status, **over):
    item = {"id": req.pk, "status": status, "basis": "profile", "transfer_from": [], "to_confirm": "", "covered_by": [],
            "professional": False, "experience_ref": "", "profile_evidence": ""}
    item.update(over)
    return item


def move(action="ask", competency="Golang", question="How do goroutines get scheduled?", probe="foundations"):
    return {"action": action, "competency": competency, "question": question, "probe": probe}


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class JobTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal = go_learner()
        self.user = self.goal.user
        self.client.force_login(self.user)

    def new_job(self, *scripted):
        FakeEngine.script(*scripted)
        self.client.post(reverse("career_job_new"), {"label": "Go role", "description": JD})
        return JobOpportunity.objects.get()

    def test_requirements_keep_quotes_skills_and_the_original_text(self):
        job = self.new_job(extraction())
        self.assertEqual(job.description, JD)
        self.assertEqual(job.status, "extracted")
        go = job.requirements.get(text="Go in production")
        self.assertEqual((go.basis, go.skill.official_id), ("explicit", 52))
        inferred = job.requirements.get(text="HTTP API design")
        self.assertEqual((inferred.basis, inferred.evidence), ("inferred", ""))
        self.assertEqual(job.requirements.get(text="Kubernetes").skill.kind, Skill.Kind.EXTENDED)
        self.assertIsNone(job.requirements.get(kind="behavioral").skill)

    def test_invented_quotes_unknown_refs_and_unexplained_inferences_are_rejected(self):
        bad = extraction(requirements=[
            {"kind": "required", "text": "Rust", "evidence": "You must know Rust", "inferred": False, "note": "", "skill_ref": "52"},
            {"kind": "required", "text": "Go", "evidence": "", "inferred": True, "note": "", "skill_ref": "99999"},
        ])
        job = self.new_job(bad, extraction())
        problems = FakeEngine.calls[1]["input"]
        self.assertIn("is not in the description", problems)
        self.assertIn("does not say what the inference rests on", problems)
        self.assertIn("99999 ('Go') is not an official skill ref", problems)
        self.assertEqual(job.requirements.count(), 5)  # the corrected answer
        run = AIRun.objects.latest("created_at")  # why the retry happened stays inspectable
        self.assertEqual(run.attempts, 2)
        self.assertIn("attempt 1:", run.rejected_problems)
        self.assertIn("is not in the description", run.rejected_problems)

    def test_ai_failure_keeps_the_description_and_changes_nothing(self):
        job = self.new_job(AIError(FailureKind.TIMEOUT, "slow"))
        self.assertEqual((job.status, job.requirements.count(), job.description), ("draft", 0, JD))

    def test_learner_edits_add_and_remove_before_confirming(self):
        job = self.new_job(extraction())
        k8s = job.requirements.get(text="Kubernetes")
        go = job.requirements.get(text="Go in production")
        post = {"action": "confirm", "new-text": "gRPC", "new-kind": "desired", "new-skill": ""}
        for r in job.requirements.all():
            post.update({f"req-{r.pk}-text": r.text, f"req-{r.pk}-kind": r.kind,
                         f"req-{r.pk}-skill": r.skill.name if r.skill else "", f"req-{r.pk}-included": "1"})
        post.pop(f"req-{k8s.pk}-included")
        post[f"req-{go.pk}-text"] = "Go services in production"
        self.client.post(reverse("career_job_action", args=[job.pk]), post)
        job.refresh_from_db()
        self.assertEqual(job.status, "confirmed")
        self.assertFalse(JobRequirement.objects.get(pk=k8s.pk).included)
        self.assertTrue(JobRequirement.objects.get(pk=go.pk).edited_by_learner)
        added = job.requirements.get(text="gRPC")
        self.assertEqual((added.basis, added.skill.name), ("learner", "gRPC"))
        self.assertNotIn("Kubernetes", [r.text for r in jobs.confirmed(job)])

    def confirmed_job(self):
        job = self.new_job(extraction())
        jobs.save_review(job, self.user, {}, [], confirm=True)
        return job

    def match_for(self, job, extra=None, **statuses):
        extra = extra or {}
        reqs = list(jobs.confirmed(job))
        return {"summary": "Strong SQL, Go is new.", "preparation": ["Build one Go endpoint."],
                "requirements": [match_item(r, statuses.get(r.text, "unknown"), **extra.get(r.text, {})) for r in reqs]}

    def test_match_never_accepts_declared_without_a_declaration_and_adds_evidence_by_code(self):
        job = self.confirmed_job()
        FakeEngine.script(self.match_for(job, **{"Go in production": "declared"}), self.match_for(job, SQL="declared"))
        self.client.post(reverse("career_job_action", args=[job.pk]), {"action": "match"})
        self.assertIn("is 'declared' but the learner did not declare", FakeEngine.calls[-1]["input"])
        sql = job.requirements.get(text="SQL")
        self.assertEqual(sql.match, "declared")  # declared is not demonstrated
        overview = jobs.match_overview(job)
        self.assertEqual((len(overview["required_declared"]), len(overview["required_with_evidence"])), (1, 0))

    def test_correct_assessed_answer_makes_a_requirement_demonstrated_with_its_source(self):
        goal, path = learner_with_path(self, username="bo")
        self.user = goal.user
        step = path.steps.get(key="go-basics")
        ex = Exercise.objects.create(step=step, kind="conceptual", title="Zero values", prompt_markdown="?",
                                     criteria=["x"], reference_answer="r")
        Attempt.objects.create(exercise=ex, answer="a", condition="independent", verdict="correct", feedback="ok")
        job = self.new_job(extraction())
        jobs.save_review(job, self.user, {}, [], confirm=True)
        FakeEngine.script(self.match_for(job))
        jobs.match(job, self.user)
        go = job.requirements.get(text="Go in production")
        self.assertEqual(go.match, "demonstrated")
        self.assertIn("Zero values", go.match_basis)

    def test_professional_requirements_are_never_satisfied_by_exercises(self):
        goal, path = learner_with_path(self, username="bo")
        self.user = goal.user
        ex = Exercise.objects.create(step=path.steps.get(key="go-basics"), kind="implementation", title="Handler",
                                     prompt_markdown="?", criteria=["x"], reference_answer="r")
        Attempt.objects.create(exercise=ex, answer="a", condition="independent", verdict="correct", feedback="ok")
        job = self.new_job(extraction())
        jobs.save_review(job, self.user, {}, [], confirm=True)
        FakeEngine.script(self.match_for(job, extra={"Go in production": {"professional": True}}))
        jobs.match(job, self.user)
        go = job.requirements.get(text="Go in production")
        self.assertEqual((go.professional, go.match), (True, "unknown"))
        jobs.link_goal(job, goal)
        r = readiness.compute(goal)
        self.assertIn("Go in production", [row.name for row in r["professional"]])
        self.assertNotIn("Go in production", [row.name for row in r["rows"]])

    def test_missing_needs_the_profile_saying_so_and_years_are_compared_by_code(self):
        profile = self.goal.profile
        profile.experience_summary = "Eight years of Node.js services. No production Go experience."
        profile.save()
        job = self.new_job(extraction(requirements=extraction()["requirements"] + [
            {"kind": "experience", "text": "3+ years of backend development", "evidence": "3+ years of backend development experience required",
             "inferred": False, "note": "", "skill_ref": ""}]))
        jobs.save_review(job, self.user, {}, [], confirm=True)
        silent = self.match_for(job, **{"Go in production": "missing"})
        quoted = self.match_for(job, extra={"Go in production": {"profile_evidence": "No production Go experience."},
                                            "3+ years of backend development": {"experience_ref": "total"}},
                                **{"Go in production": "missing", "3+ years of backend development": "unknown"})
        FakeEngine.script(silent, quoted)
        jobs.match(job, self.user)
        self.assertIn("if the profile is silent, use 'unknown'", FakeEngine.calls[-1]["input"])
        years = job.requirements.get(text="3+ years of backend development")
        self.assertEqual((years.match, years.professional), ("declared", True))
        self.assertIn("Code: 8 years of professional experience in the profile against 3 asked", years.decided_by_code)
        self.assertEqual(job.requirements.get(text="Go in production").match, "missing")

    def test_goal_from_job_passes_confirmed_requirements_to_the_gap_analysis(self):
        job = self.confirmed_job()
        self.client.post(reverse("career_job_action", args=[job.pk]), {"action": "create_goal", "weekly_hours": "5"})
        job.refresh_from_db()
        text = build_gap_input(job.goal)
        self.assertIn("Job opportunity this goal prepares for", text)
        self.assertIn("Go in production", text)
        self.assertIn("do not drop one silently", text)
        self.assertEqual(job.goal.goal_type, "new_role")

    def test_another_learner_cannot_open_or_change_a_job(self):
        job = self.confirmed_job()
        other = go_learner("eve")
        self.client.force_login(other.user)
        self.assertEqual(self.client.get(reverse("career_job", args=[job.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("career_job_action", args=[job.pk]), {"action": "match"}).status_code, 404)


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class InterviewTests(TestCase):
    def setUp(self):
        FakeEngine.reset()
        self.goal, self.path = learner_with_path(self)
        self.golang = Skill.objects.get(official_id=52)
        self.conc = Skill.objects.get(key="x-go-concurrency")

    def start(self, *moves, skills=None):
        FakeEngine.script(*moves)
        skills = skills or [self.golang, self.conc]
        self.client.post(reverse("career_interview_new", args=[self.goal.pk]), {
            "objective": "stack", "interview_type": "mixed", "duration": "12", "depth": "standard",
            "skill": [s.pk for s in skills]})
        return InterviewSession.objects.latest("created_at")

    def answer(self, session, text, *moves, action="answer"):
        FakeEngine.script(*moves)
        return self.client.post(reverse("career_interview_action", args=[session.pk]), {"action": action, "answer": text})

    def test_answers_and_follow_ups_are_persisted_in_order(self):
        session = self.start(move(competency="Go concurrency", question="Two requests update one order. What do you do?"))
        self.answer(session, "I would protect the map with a sync.Mutex.",
                    move("follow_up", "Go concurrency", "Does the mutex still help with three replicas?", "process boundary"))
        turns = list(session.turns.all())
        self.assertEqual([t.kind for t in turns], ["question", "follow_up"])
        self.assertEqual(turns[0].answer, "I would protect the map with a sync.Mutex.")
        self.assertIn("sync.Mutex", FakeEngine.calls[-1]["input"])
        self.assertEqual(session.current_turn.pk, turns[1].pk)

    def test_follow_ups_must_stay_on_topic_and_stop_after_two(self):
        session = self.start(move(competency="Go concurrency"))
        self.answer(session, "Mutex.", move("follow_up", "Golang", "Off-topic?"), move("follow_up", "Go concurrency", "Replicas?"))
        self.assertIn("must stay on the last competency", FakeEngine.calls[-1]["input"])
        self.answer(session, "Use the DB.", move("follow_up", "Go concurrency", "Isolation?"))
        self.answer(session, "Row locks.", move("follow_up", "Go concurrency", "Third?"), move(competency="Golang"))
        self.assertIn("Two follow-ups already", FakeEngine.calls[-1]["input"])
        self.assertEqual(session.turns.last().competency, "Golang")

    def test_ai_failure_keeps_the_answer_and_offers_a_retry(self):
        session = self.start(move())
        self.answer(session, "M:N scheduling on Ps.", AIError(FailureKind.UNAVAILABLE, "down"),
                    AIError(FailureKind.UNAVAILABLE, "down"))
        session.refresh_from_db()
        self.assertEqual(session.status, "active")
        self.assertIsNone(session.current_turn)
        self.assertEqual(session.turns.get().answer, "M:N scheduling on Ps.")
        self.answer(session, "", move(competency="Go concurrency"), action="retry")
        self.assertEqual(session.turns.count(), 2)

    def test_budget_ends_the_interview_and_an_unanswered_question_is_dropped(self):
        session = self.start(move())
        self.assertEqual(session.max_questions, 4)
        for i in range(3):
            self.answer(session, f"Answer {i}.", move(competency="Go concurrency", question=f"Q{i}"))
        self.answer(session, "Last.")  # budget used: no call
        session.refresh_from_db()
        self.assertEqual((session.status, session.turns.count()), ("ended", 4))

    def assessed(self, competencies=None, findings=None, recommendations=None):
        return {
            "summary": "You explained locking within one process but not across replicas.",
            "competencies": competencies or [
                {"competency": "Go concurrency", "coverage": "assessed", "level": "developing",
                 "strengths": "Knows mutexes.", "gaps": "Process boundary."},
                {"competency": "Golang", "coverage": "not_assessed", "level": "not_rated", "strengths": "", "gaps": ""}],
            "findings": findings if findings is not None else [
                {"competency": "Go concurrency", "dimension": "limitations", "kind": "gap",
                 "observation": "Treats a mutex as enough across replicas.", "evidence": "protect the map with a sync.Mutex", "turn": 1}],
            "recommendations": recommendations if recommendations is not None else [
                {"kind": "extra_exercise", "competency": "Go concurrency", "reason": "Process boundary gap.", "step_key": "goroutines"}],
            "limitations": "A text interview does not show implementation.",
        }

    def interviewed(self):
        session = self.start(move(competency="Go concurrency", question="Two requests update one order?"))
        self.answer(session, "I would protect the map with a sync.Mutex.", move("finish", "Go concurrency", ""))
        return session

    def test_assessment_quotes_must_come_from_the_answers_and_coverage_must_be_honest(self):
        session = self.interviewed()
        invalid = self.assessed(
            competencies=[{"competency": "Go concurrency", "coverage": "assessed", "level": "solid", "strengths": "", "gaps": ""},
                          {"competency": "Golang", "coverage": "assessed", "level": "solid", "strengths": "", "gaps": ""}],
            findings=[{"competency": "Go concurrency", "dimension": "accuracy", "kind": "strength",
                       "observation": "Uses channels.", "evidence": "I would use channels", "turn": 1}])
        self.answer(session, "", invalid, self.assessed(), action="assess")
        problems = FakeEngine.calls[-1]["input"]
        self.assertIn("No answered question tested 'Golang'", problems)
        self.assertIn("is not in the answer of turn 1", problems)
        a = session.assessment
        self.assertTrue(a.findings[0]["evidence_found"])
        self.assertEqual(a.competencies[1]["level"], "not_rated")

    def test_interview_never_creates_evidence_and_suggestions_wait_for_the_learner(self):
        session = self.interviewed()
        self.answer(session, "", self.assessed(), action="assess")
        self.assertEqual(Attempt.objects.count(), 0)
        adaptation = Adaptation.objects.get(interview=session)
        self.assertEqual((adaptation.status, adaptation.step.key, adaptation.attempt), ("proposed", "goroutines", None))
        rows = {r.name: r for r in readiness.compute(self.goal)["rows"]}
        self.assertEqual(rows["Go concurrency"].category, "develop")  # interview gap, no exercise evidence
        self.assertEqual(rows["Go concurrency"].exercise, "")
        self.assertIn("from an interview", rows["Go concurrency"].difficulties[0])
        self.assertIn("A technical interview", readiness.compute(self.goal)["recommendation"]["why"])
        page = self.client.get(reverse("practice", args=[adaptation.step.pk]))
        self.assertContains(page, "technical interview")

    def test_a_waiting_exercise_suggestion_is_not_overridden(self):
        step = self.path.steps.get(key="goroutines")
        ex = Exercise.objects.create(step=step, kind="conceptual", title="T", prompt_markdown="?", criteria=["x"], reference_answer="r")
        attempt = Attempt.objects.create(exercise=ex, answer="a", condition="independent", verdict="partial", feedback="f")
        Adaptation.objects.create(step=step, attempt=attempt, kind="review", difficulty="d", rationale="r")
        session = self.interviewed()
        self.answer(session, "", self.assessed(), action="assess")
        self.assertFalse(Adaptation.objects.filter(interview=session).exists())
        self.assertIsNone(session.assessment.recommendations[0]["adaptation_id"])

    def test_solid_interview_alone_is_discussed_not_demonstrated(self):
        session = self.interviewed()
        solid = self.assessed(competencies=[
            {"competency": "Go concurrency", "coverage": "assessed", "level": "solid", "strengths": "s", "gaps": ""},
            {"competency": "Golang", "coverage": "not_assessed", "level": "not_rated", "strengths": "", "gaps": ""}],
            recommendations=[])
        self.answer(session, "", solid, action="assess")
        row = {r.name: r for r in readiness.compute(self.goal)["rows"]}["Go concurrency"]
        self.assertEqual(row.category, "discussed")
        self.assertIn("interview shows reasoning", row.missing)

    def test_match_links_requirements_to_goal_competencies_and_readiness_uses_them(self):
        FakeEngine.script(extraction())
        self.client.post(reverse("career_job_new"), {"label": "Go role", "description": JD})
        job = JobOpportunity.objects.get()
        jobs.save_review(job, self.goal.user, {}, [], confirm=True)
        jobs.link_goal(job, self.goal)

        def payload(covered):
            return {"summary": "s", "preparation": [], "requirements": [
                match_item(r, "unknown", covered_by=covered if r.text == "Go in production" else [])
                for r in jobs.confirmed(job)]}

        FakeEngine.script(payload(["x-not-in-goal"]), payload([self.golang.key, self.conc.key]))
        jobs.match(job, self.goal.user)
        self.assertIn("covered_by x-not-in-goal is not a skill of the linked goal", FakeEngine.calls[-1]["input"])
        self.assertIn(self.conc.key, FakeEngine.calls[-1]["input"])  # goal skills are listed for the match
        session = self.interviewed()
        self.answer(session, "", self.assessed(recommendations=[]), action="assess")
        row = {r.name: r for r in readiness.compute(self.goal)["rows"]}["Go in production"]
        self.assertEqual([s.name for s in row.via], ["Go concurrency"])
        self.assertEqual((row.category, row.interview["level"]), ("develop", "developing"))
        self.assertEqual(row.exercise, "")

    def test_reassess_suggestion_leads_to_a_new_interview_and_accepting_changes_no_evidence(self):
        session = self.interviewed()
        self.answer(session, "", self.assessed(recommendations=[
            {"kind": "reassess", "competency": "Go concurrency", "reason": "Thin evidence.", "step_key": "goroutines"}]), action="assess")
        adaptation = Adaptation.objects.get(interview=session)
        response = self.client.post(reverse("adaptation_decide", args=[adaptation.pk]), {"decision": "accept"})
        self.assertIn(reverse("career_interview_new", args=[self.goal.pk]), response["Location"])
        self.assertEqual(Attempt.objects.count(), 0)

    def test_interviews_are_isolated_per_goal_and_learner(self):
        session = self.interviewed()
        other_goal = go_learner("eve")
        self.client.force_login(other_goal.user)
        self.assertEqual(self.client.get(reverse("career_interview", args=[session.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("career_interviews", args=[self.goal.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("career_interviews", args=[other_goal.pk])), "Two requests")

    def test_skip_and_early_end_are_recorded(self):
        session = self.start(move())
        self.answer(session, "", move(competency="Go concurrency"), action="skip")
        self.assertTrue(session.turns.first().skipped)
        self.answer(session, "", action="end")  # nothing answered: no assessment call
        session.refresh_from_db()
        self.assertEqual((session.status, session.ended_early, session.turns.count()), ("ended", True, 1))
        self.assertFalse(hasattr(session, "assessment"))

    def test_pages_render(self):
        session = self.interviewed()
        self.answer(session, "", self.assessed(), action="assess")
        for url in (reverse("career_home", args=[self.goal.pk]), reverse("career_interviews", args=[self.goal.pk]),
                    reverse("career_interview_new", args=[self.goal.pk]), reverse("career_interview", args=[session.pk]),
                    reverse("career_job_new"), reverse("my_learning")):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertContains(self.client.get(reverse("career_interview", args=[session.pk])), "protect the map")
