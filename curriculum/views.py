from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError
from ai.locks import AlreadyRunning, running, single_flight, tell_busy, touch
from career.models import InterviewSession
from career.views import _next
from curriculum import architect, compose, diagnostic, phases, review
from curriculum.models import CurriculumMap, composed_proposals
from planning.gaps import current_analysis
from planning.paths import active_path
from profiles.goals import goal_view, remember


def own_map(request, pk) -> CurriculumMap:
    cmap = get_object_or_404(CurriculumMap.objects.select_related("goal__profile", "analysis"), pk=pk,
                             goal__profile__user=request.user)
    request.goal = cmap.goal
    remember(cmap.goal)
    return cmap


def _lock(goal) -> str:
    return f"curriculum:{goal.pk}"


# --- planning mode and map generation ------------------------------------------------------


@goal_view
def curriculum_home(request, goal):
    if request.method == "POST":
        try:
            with single_flight(_lock(goal), "Designing the curriculum map"):
                cmap = architect.propose_map(goal, request.user)
        except AlreadyRunning as exc:
            tell_busy(request, exc)
        except (AIError, ValueError) as exc:
            messages.error(request, f"The map could not be designed: {getattr(exc, 'user_message', exc)} Your current plan is unchanged.")
        else:
            return redirect("curriculum_map", cmap.pk)
        return redirect("curriculum_home", goal.pk)
    mode, reasons = architect.recommend_mode(goal)
    recommended, why = diagnostic.recommendation(goal)
    return render(request, "curriculum/home.html", {
        "goal": goal, "tab": "planning", "mode": mode, "reasons": reasons, "analysis": current_analysis(goal),
        "path": active_path(goal), "maps": goal.curriculum_maps.all()[:5], "current": architect.current_map(goal),
        "diagnostic_recommended": recommended, "diagnostic_why": why, "diagnostic": diagnostic.latest(goal),
        "ai_ready": ai_available(), "in_flight": running(_lock(goal)),
    })


# --- diagnostic ------------------------------------------------------------------------------


@goal_view
def diagnostic_view(request, goal):
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "plan":
            try:
                with single_flight(_lock(goal), "Choosing what to check"):
                    session = diagnostic.propose(goal, request.user)
            except AlreadyRunning as exc:
                tell_busy(request, exc)
            except AIError as exc:
                messages.error(request, f"The diagnostic could not be prepared: {exc.user_message}")
            else:
                if not session.plan:
                    messages.info(request, session.plan_reason)
        elif action == "start":
            session = get_object_or_404(diagnostic.diagnostics(goal), pk=request.POST.get("session"),
                                        status=InterviewSession.Status.PLANNED)
            chosen = [int(i) for i in request.POST.getlist("topic") if i.isdigit()]
            try:
                diagnostic.start(session, request.user, chosen, int(request.POST.get("minutes") or 12))
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                _next(request, session)
                return redirect("career_interview", session.pk)
        elif action == "confirm":
            session = get_object_or_404(diagnostic.diagnostics(goal), pk=request.POST.get("session"),
                                        status=InterviewSession.Status.ASSESSED)
            edits = {t["competency"]: {"recommendation": request.POST.get(f"rec-{i}", ""), "note": request.POST.get(f"note-{i}", "")}
                     for i, t in enumerate(session.assessment.competencies)}
            for name, edit in edits.items():
                original = next(t["recommendation"] for t in session.assessment.competencies if t["competency"] == name)
                if edit["recommendation"] == original:
                    edit["recommendation"] = ""
            diagnostic.confirm(session.assessment, edits)
            messages.success(request, "Diagnostic confirmed. The gap analysis, the planner and the curriculum map now read it.")
            return redirect("curriculum_home", goal.pk)
        return redirect("curriculum_diagnostic", goal.pk)
    recommended, why = diagnostic.recommendation(goal)
    session = diagnostic.latest(goal)
    topics = []
    if session and session.status == InterviewSession.Status.ASSESSED:
        a = session.assessment
        topics = [{**t, "final": a.learner_edits.get(t["competency"], {}).get("recommendation") or t["recommendation"],
                   "note": a.learner_edits.get(t["competency"], {}).get("note", "")} for t in a.competencies]
    return render(request, "curriculum/diagnostic.html", {
        "goal": goal, "tab": "diagnostic", "session": session, "recommended": recommended, "why": why, "topics": topics,
        "recommendations": diagnostic.RECOMMENDATIONS, "ai_ready": ai_available(), "in_flight": running(_lock(goal)),
    })


# --- the map -------------------------------------------------------------------------------


@login_required
def map_detail(request, pk):
    cmap = own_map(request, pk)
    c = cmap.content
    states = phases.phase_states(cmap)
    knowledge = {k["id"]: k for k in c["knowledge"]}
    taught_in = {kid: p["id"] for p in c["phases"] for kid in p["teaches"]}
    latest_review = cmap.reviews.first()
    proposal = composed_proposals(cmap.goal).filter(curriculum_map=cmap).first()
    return render(request, "curriculum/map.html", {
        "goal": cmap.goal, "tab": "planning", "map": cmap, "c": c, "states": states,
        "knowledge": knowledge, "taught_in": taught_in,
        "done": sum(1 for s in states if s["state"] == "done"), "all_done": all(s["state"] == "done" for s in states),
        "review": latest_review, "proposal": proposal, "versions": cmap.goal.curriculum_maps.all()[:6],
        "ai_ready": ai_available(), "in_flight": running(_lock(cmap.goal)),
    })


def _expand(request, cmap, phase_id, revision=""):
    try:
        phases.expand(cmap, phase_id, request.user, revision)
    except AIError as exc:
        messages.error(request, f"{phase_id} could not be designed: {exc.user_message} The other phases are kept; try again.")
        return False
    except ValueError as exc:
        messages.error(request, str(exc))
        return False
    return True


@login_required
@require_POST
def map_action(request, pk):
    cmap = own_map(request, pk)
    action = request.POST.get("action")
    goal = cmap.goal
    anchor = ""
    try:
        with single_flight(_lock(goal), "Working on the curriculum"):
            if action == "approve":
                architect.approve(cmap)
                messages.success(request, "Map approved. Expand its phases next; your current plan stays active until you apply the composed plan.")
            elif action == "adjust":
                request_text = request.POST.get("request", "").strip()[:2000]
                if not request_text:
                    messages.error(request, "Describe the adjustment.")
                else:
                    new = architect.propose_map(goal, request.user, base=cmap, request=request_text)
                    reused = sum(1 for p in new.content["phases"] if phases._reusable(new, p["id"]))
                    messages.success(request, f"Map v{new.version} proposed. {reused} phase(s) keep their steps if you approve it.")
                    return redirect("curriculum_map", new.pk)
            elif action in ("expand_next", "expand_all"):
                while (phase_id := phases.next_pending(cmap)) and _expand(request, cmap, phase_id):
                    touch(_lock(goal))
                    if action == "expand_next":
                        break
                anchor = "#phases"
            elif action == "regenerate":
                phase_id = request.POST.get("phase", "")
                if _expand(request, cmap, phase_id, request.POST.get("request", "").strip()[:2000]):
                    affected = phases.impact(cmap, phase_id)
                    note = (" Phases that build on it keep their steps; their links are re-resolved when you compose: "
                            + ", ".join(a["phase"] for a in affected)) if affected else ""
                    messages.success(request, f"{phase_id} redesigned.{note}")
                anchor = f"#phase-{phase_id}"
            elif action == "compose":
                try:
                    proposal = compose.compose(cmap)
                except compose.CompositionError as exc:
                    messages.error(request, "The plan could not be composed: " + " ".join(exc.problems[:6]))
                else:
                    return redirect("path_proposal", proposal.pk)
            elif action in ("review", "review_again"):
                review.review(cmap, request.user, again=action == "review_again")
                anchor = "#review"
            elif action == "finding":
                rv = get_object_or_404(cmap.reviews, pk=request.POST.get("review"))
                index = int(request.POST.get("index", -1))
                finding = rv.findings[index]
                decision = request.POST.get("decision")
                if decision == "dismiss":
                    finding["decision"] = "dismissed"
                elif decision == "accept":
                    request_text = review.adjustment_from(finding)
                    phase_id = review.target_phase(cmap, finding)
                    if phase_id and cmap.status == CurriculumMap.Status.APPROVED:
                        if _expand(request, cmap, phase_id, request_text):
                            finding["decision"] = f"applied: {phase_id} redesigned"
                    else:
                        new = architect.propose_map(goal, request.user, base=cmap, request=request_text)
                        finding["decision"] = f"applied: map v{new.version} proposed"
                rv.save(update_fields=["findings"])
                anchor = "#review"
    except AlreadyRunning as exc:
        tell_busy(request, exc)
    except AIError as exc:
        messages.error(request, f"The AI did not answer: {exc.user_message} Nothing was changed.")
    return redirect(reverse("curriculum_map", args=[cmap.pk]) + anchor)
