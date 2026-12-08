from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError
from ai.locks import AlreadyRunning, running, single_flight, tell_busy
from career import interviews, jobs, readiness
from career.models import InterviewSession, JobOpportunity, JobRequirement
from catalog.models import Skill
from learning.models import Adaptation
from planning.models import GapAnalysis
from profiles.goals import goal_view, own_goal, remember
from profiles.services import get_or_create_profile


def own_job(request, pk) -> JobOpportunity:
    return get_object_or_404(JobOpportunity.objects.select_related("goal"), pk=pk, profile__user=request.user)


def own_session(request, pk) -> InterviewSession:
    session = get_object_or_404(
        InterviewSession.objects.select_related("goal__profile"), pk=pk, goal__profile__user=request.user
    )
    request.goal = session.goal
    remember(session.goal)
    return session


# --- job opportunities -------------------------------------------------------------------


@login_required
def job_new(request):
    profile = get_or_create_profile(request.user)
    if request.method == "POST":
        description = request.POST.get("description", "")  # kept exactly as pasted
        label = request.POST.get("label", "").strip()[:120]
        if len(description.strip()) < 200:
            messages.error(request, "Paste the full job description (at least a few paragraphs).")
        elif len(description) > jobs.MAX_DESCRIPTION:
            messages.error(request, f"The description is longer than {jobs.MAX_DESCRIPTION} characters; remove boilerplate first.")
        else:
            job = JobOpportunity.objects.create(profile=profile, label=label or "Job opportunity", description=description)
            _extract(request, job)
            return redirect("career_job", job.pk)
        return render(request, "career/job_new.html", {"label": label, "description": description, "ai_ready": ai_available()})
    return render(request, "career/job_new.html", {"ai_ready": ai_available()})


def _extract(request, job):
    try:
        with single_flight(f"job:{job.pk}", "Reading the job description"):
            jobs.extract(job, request.user)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
    except AIError as exc:
        messages.error(request, f"The requirements could not be extracted: {exc.user_message} "
                       "The description is saved; try again, or add the requirements yourself.")
    else:
        messages.success(request, "Requirements extracted. Review them: correct, add or remove before confirming.")


@login_required
def job_detail(request, pk):
    job = own_job(request, pk)
    reqs = list(job.requirements.select_related("skill"))
    return render(request, "career/job_detail.html", {
        "job": job,
        "groups": [(kind, label, [r for r in reqs if r.kind == kind]) for kind, label in JobRequirement.Kind.choices],
        "kinds": JobRequirement.Kind.choices,
        "overview": jobs.match_overview(job) if job.matched_at else None,
        "goals": job.profile.goals.exclude(status="archived").filter(Q(job__isnull=True) | Q(job=job)),
        "skill_names": Skill.objects.visible_to(request.user).values_list("name", flat=True),
        "ai_ready": ai_available(),
        "in_flight": running(f"job:{job.pk}"),
        "goal": job.goal,
    })


@login_required
@require_POST
def job_action(request, pk):
    job = own_job(request, pk)
    action = request.POST.get("action")
    if action == "extract":
        _extract(request, job)
    elif action in ("save", "confirm"):
        edits = {}
        for req in job.requirements.all():
            prefix = f"req-{req.pk}-"
            edits[req.pk] = {
                "text": request.POST.get(prefix + "text", req.text),
                "kind": request.POST.get(prefix + "kind", req.kind),
                "skill_name": request.POST.get(prefix + "skill", ""),
                "included": request.POST.get(prefix + "included") == "1",
            }
        added = [{"text": request.POST.get("new-text", ""), "kind": request.POST.get("new-kind", ""),
                  "skill_name": request.POST.get("new-skill", "")}]
        jobs.save_review(job, request.user, edits, added, confirm=action == "confirm")
        messages.success(request, "Requirements confirmed." if action == "confirm" else "Changes saved.")
    elif action == "match":
        if job.status != JobOpportunity.Status.CONFIRMED:
            messages.error(request, "Confirm the requirements first.")
        else:
            try:
                with single_flight(f"job:{job.pk}", "Comparing the job with your profile"):
                    jobs.match(job, request.user)
            except AlreadyRunning as exc:
                tell_busy(request, exc)
            except AIError as exc:
                messages.error(request, f"The match could not be computed: {exc.user_message} Your requirements are unchanged.")
            else:
                return redirect(reverse("career_job", args=[job.pk]) + "#match")
    elif action == "create_goal":
        goal = jobs.create_goal(job, request.user, weekly_hours=request.POST.get("weekly_hours") or 6)
        messages.success(request, f"“{goal.name}” created from the confirmed requirements. Run its gap analysis next: "
                         "the requirements are passed to it and to the planner.")
        return redirect("gap_analysis", goal.pk)
    elif action == "link_goal":
        goal = own_goal(request.user, request.POST.get("goal"))
        try:
            jobs.link_goal(job, goal)
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, f"“{goal.name}” now prepares for this opportunity. Its readiness view uses these requirements.")
            return redirect("career_home", goal.pk)
    return redirect("career_job", job.pk)


# --- goal-scoped career area -------------------------------------------------------------


@goal_view
def career_home(request, goal):
    return render(request, "career/readiness.html", {
        "goal": goal, "r": readiness.compute(goal), "tab": "readiness",
        "jobs": goal.profile.jobs.filter(goal__isnull=True),
    })


@goal_view
def interview_list(request, goal):
    return render(request, "career/interviews.html", {
        "goal": goal, "tab": "interviews", "sessions": goal.tech_interviews.filter(purpose=InterviewSession.Purpose.INTERVIEW).prefetch_related("skills"),
    })


def _skill_choices(goal):
    """Competencies an interview can cover: the goal's required skills, plus its job's skill requirements."""
    skills = {}
    analysis = GapAnalysis.objects.filter(goal=goal, is_current=True).first()
    if analysis:
        for r in analysis.required.select_related("skill"):
            skills[r.skill_id] = r.skill
    job = getattr(goal, "job", None)
    if job:
        for r in jobs.confirmed(job):
            if r.skill and r.is_skill:
                skills[r.skill_id] = r.skill
    return sorted(skills.values(), key=lambda s: s.name.lower())


@goal_view
def interview_new(request, goal):
    choices = _skill_choices(goal)
    has_job = bool(getattr(goal, "job", None))
    if request.method == "POST":
        picked = [s for s in choices if str(s.pk) in request.POST.getlist("skill")]
        objective = request.POST.get("objective")
        if not picked:
            messages.error(request, "Pick at least one competency.")
        elif len(picked) > 6:
            messages.error(request, "Pick at most six competencies: a short interview goes deeper on fewer.")
        elif objective not in InterviewSession.Objective.values or (objective == "job" and not has_job):
            messages.error(request, "Choose an objective.")
        else:
            session = InterviewSession.objects.create(
                goal=goal, objective=objective,
                interview_type=request.POST.get("interview_type") if request.POST.get("interview_type") in InterviewSession.Type.values else "mixed",
                depth="deep" if request.POST.get("depth") == "deep" else "standard",
                duration_minutes=min(max(int(request.POST.get("duration") or 20), 9), 36),
                target_seniority=request.POST.get("target_seniority", "")[:40] if objective == "seniority" else "",
            )
            session.skills.set(picked)
            _next(request, session)
            return redirect("career_interview", session.pk)
    prefill = request.GET.get("skill", "").lower()
    return render(request, "career/interview_new.html", {
        "goal": goal, "tab": "interviews", "choices": choices, "has_job": has_job,
        "prefill": {s.pk for s in choices if s.name.lower() == prefill},
        "objectives": InterviewSession.Objective.choices, "types": InterviewSession.Type.choices,
        "ai_ready": ai_available(),
    })


def _next(request, session):
    try:
        with single_flight(f"tech_interview:{session.pk}", "Preparing the next question"):
            interviews.next_move(session, request.user)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
    except AIError as exc:
        messages.error(request, f"The interviewer did not answer: {exc.user_message} Your answers are saved; try again.")


@login_required
def interview_detail(request, pk):
    session = own_session(request, pk)
    turns = list(session.turns.all())
    assessment = getattr(session, "assessment", None)
    adaptations = {a.pk: a for a in Adaptation.objects.filter(interview=session).select_related("step")}
    return render(request, "career/interview.html", {
        "goal": session.goal, "tab": "interviews", "session": session,
        "current": session.current_turn, "answered": [t for t in turns if t.answered_at],
        "assessment": assessment, "adaptations": adaptations,
        "ai_ready": ai_available(),
        "in_flight": running(f"tech_interview:{session.pk}"),
    })


@login_required
@require_POST
def interview_action(request, pk):
    session = own_session(request, pk)
    action = request.POST.get("action")
    if action in ("answer", "skip"):
        text = request.POST.get("answer", "")
        if action == "answer" and not text.strip():
            messages.error(request, "Write an answer, or skip the question.")
        elif interviews.record_answer(session, text, skipped=action == "skip"):
            _next(request, session)
        else:
            messages.warning(request, "That question was already answered (for example in another tab).")
    elif action == "retry":
        _next(request, session)
    elif action in ("end", "assess"):
        if action == "end":
            interviews.end(session, early=True)
        if not session.turns.filter(answered_at__isnull=False, skipped=False).exists():
            messages.info(request, "Interview ended. There were no answers to assess.")
            return redirect("career_interview", session.pk)
        try:
            with single_flight(f"tech_interview:{session.pk}", "Assessing the answers"):
                if session.purpose == InterviewSession.Purpose.DIAGNOSTIC:
                    from curriculum import diagnostic

                    diagnostic.assess(session, request.user)
                    return redirect("curriculum_diagnostic", session.goal_id)
                interviews.assess(session, request.user)
        except AlreadyRunning as exc:
            tell_busy(request, exc)
        except AIError as exc:
            messages.error(request, f"The assessment could not be made: {exc.user_message} The transcript is saved; try again.")
        else:
            return redirect(reverse("career_interview", args=[session.pk]) + "#results")
    return redirect("career_interview", session.pk)
