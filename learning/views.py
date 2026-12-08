from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ai.engine import ai_available
from ai.errors import AIError, ValidationFailed
from ai.locks import AlreadyRunning, running, single_flight, tell_busy, touch
from learning import cards, practice, review, services, state
from learning.models import (
    Adaptation,
    Exercise,
    Explanation,
    Flashcard,
    Lesson,
    LessonReview,
    Review,
    ReviewFinding,
)
from learning.rendering import render_markdown
from planning import paths
from planning.gaps import current_analysis
from planning.models import Step
from profiles.goals import goal_view


def own_step(request, pk) -> Step:
    step = get_object_or_404(
        Step.objects.select_related("path__goal__profile", "module"), pk=pk, path__goal__profile__user=request.user
    )
    request.goal = step.path.goal
    return step


def state_retry_exercise(step):
    """The latest exercise on this step whose last answer is not correct yet, if any."""
    for exercise in practice.exercises_for(step).prefetch_related("attempts").order_by("-order"):
        latest = exercise.attempts.first()
        if latest and latest.verdict != "correct":
            return exercise
    return None


@login_required
def study(request, pk):
    step = own_step(request, pk)
    lesson = services.current_lesson(step)
    path = step.path
    steps = list(path.steps.all())
    position = steps.index(step)
    return render(
        request,
        "learning/study.html",
        {
            "goal": path.goal,
            "step": step,
            "path": path,
            "lesson": lesson,
            "lesson_html": render_markdown(lesson.content_markdown) if lesson else "",
            "previous_step": steps[position - 1] if position > 0 else None,
            "following_step": steps[position + 1] if position + 1 < len(steps) else None,
            "next_step": paths.next_step(path) if path.is_active else None,
            "ai_ready": ai_available(),
            "notes": [n for s in step.lineage() for n in s.notes.all()],
            "explanations": [
                (e, render_markdown(e.content_markdown))
                for e in Explanation.objects.filter(step__in=step.lineage()).order_by("created_at")
            ],
            "explain_draft": request.session.pop(f"explain-draft-{step.pk}", ""),
            "in_flight": running(f"lesson:{step.pk}", f"explain:{step.pk}", f"cards:{step.pk}"),
            "step_cards": cards.cards_for_step(step).count(),
            "retry_exercise": state_retry_exercise(step),
        },
    )


@login_required
@require_POST
def lesson_generate(request, pk):
    step = own_step(request, pk)
    focus = request.POST.get("focus", "").strip()[:500]
    try:
        with single_flight(f"lesson:{step.pk}", "Writing this masterclass"):
            services.generate_lesson(step, focus=focus)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
        return redirect("study", pk=step.pk)
    except AIError as exc:
        messages.error(request, f"The lesson could not be generated: {exc.user_message}"
                       + (" The previous version is still here." if services.current_lesson(step) else ""))
    else:
        if step.status == Step.Status.TODO and step.path.is_active:
            paths.set_status(step, Step.Status.IN_PROGRESS)
        messages.success(request, "Your masterclass is ready." if not focus else "New explanation ready. The previous version is kept.")
    return redirect("study", pk=step.pk)


@login_required
@require_POST
def explanation_generate(request, pk):
    step = own_step(request, pk)
    ask = request.POST.get("request", "").strip()[:2000]
    if not ask:
        messages.error(request, "Say what is unclear: a concept, a passage you paste, or a question.")
        return redirect("study", pk=step.pk)
    try:
        with single_flight(f"explain:{step.pk}", "An explanation for this step"):
            explanation = services.generate_explanation(step, ask)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
        request.session[f"explain-draft-{step.pk}"] = ask
        return redirect(reverse("study", args=[step.pk]) + "#explain")
    except AIError as exc:
        messages.error(request, f"The explanation could not be generated: {exc.user_message} Your question is kept below.")
        request.session[f"explain-draft-{step.pk}"] = ask
        return redirect(reverse("study", args=[step.pk]) + "#explain")
    messages.success(request, "Explanation added next to the lesson. The lesson itself did not change.")
    return redirect(reverse("study", args=[step.pk]) + f"#explanation-{explanation.pk}")


# --- contextual tutor (E6) -----------------------------------------------------------

SUGGESTIONS = {
    "practice": "An exercise would now show whether this is clear.",
    "explanation": "A longer complementary explanation could help: ask for one on the masterclass tab.",
    "earlier_step": "This builds on an earlier step; revisiting it may help.",
    "later_step": "A later step covers this in depth.",
}


@login_required
def tutor_page(request, pk):
    step = own_step(request, pk)
    conversation = [(m, render_markdown(m.text) if m.role == "tutor" else "") for m in services.tutor_messages(step)]
    return render(
        request,
        "learning/tutor.html",
        {
            "goal": step.path.goal,
            "step": step,
            "path": step.path,
            "conversation": conversation,
            "lesson": services.current_lesson(step),
            "suggestion": SUGGESTIONS.get(request.session.pop(f"tutor-suggestion-{step.pk}", "")),
            "draft": request.session.pop(f"tutor-draft-{step.pk}", ""),
            "ai_ready": ai_available(),
            "in_flight": running(f"tutor:{step.pk}"),
        },
    )


@login_required
@require_POST
def tutor_ask(request, pk):
    step = own_step(request, pk)
    question = request.POST.get("question", "").strip()[:3000]
    if not question:
        return redirect("tutor", pk=step.pk)
    try:
        with single_flight(f"tutor:{step.pk}", "The tutor's reply"):
            reply, suggestion = services.ask_tutor(step, question)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
        request.session[f"tutor-draft-{step.pk}"] = question
    except AIError as exc:
        messages.error(request, f"The tutor could not answer: {exc.user_message} Your question is kept below.")
        request.session[f"tutor-draft-{step.pk}"] = question
    else:
        request.session[f"tutor-suggestion-{step.pk}"] = suggestion
        return redirect(reverse("tutor", args=[step.pk]) + f"#message-{reply.pk}")
    return redirect(reverse("tutor", args=[step.pk]) + "#ask")


# --- practice and assessment (E4, E5) -------------------------------------------


def _practice_context(request, step):
    exercises = list(practice.exercises_for(step).prefetch_related("attempts"))
    for ex in exercises:
        ex.prompt_html = render_markdown(ex.prompt_markdown)
        # Criteria and hints use inline Markdown (`code`); render them like the rest of the exercise.
        ex.criteria_html = [render_markdown(c) for c in ex.criteria]
        ex.hint_html = render_markdown(ex.hint) if ex.hint_revealed_at else ""
        ex.latest = ex.attempts.first()
        if ex.latest:
            ex.latest.feedback_html = render_markdown(ex.latest.feedback)
        ex.solution_html = render_markdown(ex.reference_answer) if ex.solution_revealed_at else ""
        ex.draft = request.session.pop(f"draft-{ex.pk}", "")
    adaptation = Adaptation.objects.filter(
        step__in=step.lineage(), status=Adaptation.Status.PROPOSED
    ).select_related("attempt", "attempt__exercise").first()
    return {
        "goal": step.path.goal,
        "step": step,
        "path": step.path,
        "exercises": exercises,
        "adaptation": adaptation,
        "ai_ready": ai_available(),
        "in_flight": running(f"practice:{step.pk}", *(f"assess:{ex.pk}" for ex in exercises)),
    }


@login_required
def practice_page(request, pk):
    step = own_step(request, pk)
    return render(request, "learning/practice.html", _practice_context(request, step))


@login_required
@require_POST
def practice_generate(request, pk):
    step = own_step(request, pk)
    try:
        with single_flight(f"practice:{step.pk}", "Designing exercises for this step"):
            practice.generate_exercises(step)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
    except AIError as exc:
        messages.error(request, f"Exercises could not be generated: {exc.user_message}")
    return redirect("practice", pk=step.pk)


def _own_exercise(request, pk) -> Exercise:
    exercise = get_object_or_404(
        Exercise.objects.select_related("step__path__goal__profile"), pk=pk, step__path__goal__profile__user=request.user
    )
    request.goal = exercise.step.path.goal
    return exercise


@login_required
@require_POST
def exercise_answer(request, pk):
    exercise = _own_exercise(request, pk)
    answer = request.POST.get("answer", "").strip()[:8000]
    if not answer:
        messages.error(request, "Write an answer first.")
    else:
        try:
            with single_flight(f"assess:{exercise.pk}", "Assessing your answer to this exercise"):
                attempt = practice.assess(exercise, answer)
        except AlreadyRunning as exc:
            tell_busy(request, exc)
        except AIError as exc:
            messages.error(request, f"Your answer could not be assessed: {exc.user_message} Nothing was recorded; your text is below.")
            request.session[f"draft-{exercise.pk}"] = answer
        else:
            messages.success(request, f"Assessed: {attempt.get_verdict_display()}.")
    return redirect(reverse("practice", args=[exercise.step_id]) + f"#exercise-{exercise.pk}")


@login_required
@require_POST
def exercise_reveal(request, pk):
    exercise = _own_exercise(request, pk)
    practice.reveal(exercise, request.POST.get("what", "hint"))
    return redirect(reverse("practice", args=[exercise.step_id]) + f"#exercise-{exercise.pk}")


@login_required
@require_POST
def adaptation_decide(request, pk):
    adaptation = get_object_or_404(Adaptation, pk=pk, step__path__goal__profile__user=request.user)
    step = adaptation.step
    request.goal = step.path.goal
    try:
        outcome = practice.decide(adaptation, accept=request.POST.get("decision") == "accept")
    except practice.AlreadyDecided:
        messages.warning(request, "This suggestion was already decided (for example in another tab).")
        return redirect("practice", pk=step.pk)
    except ValidationFailed as exc:
        messages.error(request, f"The plan change could not be built: {exc}")
        return redirect("practice", pk=step.pk)
    if outcome is None:
        messages.success(request, "Suggestion dismissed.")
        return redirect("practice", pk=step.pk)
    kind, value = outcome
    try:
        if kind == "explanation":
            ask, misconception = value
            explanation = services.generate_explanation(
                step, ask, source=Explanation.Source.ADAPTATION, misconception=misconception
            )
            messages.success(request, "A focused explanation was added next to the lesson. "
                             "Answer the exercise again afterwards: reading it is not evidence on its own.")
            return redirect(reverse("study", args=[step.pk]) + f"#explanation-{explanation.pk}")
        if kind == "exercise":
            practice.generate_exercises(step, focus=value, count=1)
            messages.success(request, "A new exercise targeting your difficulty was added.")
            return redirect("practice", pk=step.pk)
    except AIError as exc:
        messages.error(request, f"The suggestion was accepted but generation failed: {exc.user_message} Try again from the page.")
        return redirect("practice", pk=step.pk)
    if kind == "proposal":
        return redirect("path_proposal", pk=value.pk)
    if kind == "reassess":
        messages.success(request, f"Start a short interview on {value.difficulty} when you are ready.")
        return redirect(reverse("career_interview_new", args=[step.path.goal_id]) + f"?skill={value.difficulty}")
    return redirect("study", pk=value.pk)


# --- flashcards and spaced repetition (E7) ---------------------------------------------


@goal_view
def flashcards(request, goal):
    due = list(cards.due_cards(goal)[:1])
    card = due[0] if due else None
    all_cards = cards.cards_for_goal(goal).select_related("step").order_by("step__order", "created_at")
    return render(
        request,
        "learning/flashcards.html",
        {
            "goal": goal,
            "card": card,
            "front_html": render_markdown(card.front) if card else "",
            "back_html": render_markdown(card.back) if card else "",
            "stats": cards.stats(goal),
            "all_cards": all_cards,
            "next_due": cards.cards_for_goal(goal).order_by("due_at").first(),
            "grades": Review.Grade.choices,
        },
    )


def _own_card(request, pk) -> Flashcard:
    card = get_object_or_404(
        Flashcard.objects.select_related("step__path__goal__profile"), pk=pk, step__path__goal__profile__user=request.user
    )
    request.goal = card.step.path.goal
    return card


@login_required
@require_POST
def card_review(request, pk):
    card = _own_card(request, pk)
    try:
        cards.review(card, request.POST.get("grade", ""))
    except ValueError:
        messages.error(request, "Pick one of the grades.")
    return redirect("flashcards", card.step.path.goal_id)


@login_required
@require_POST
def card_delete(request, pk):
    card = _own_card(request, pk)
    card.delete()
    messages.success(request, "Card deleted.")
    return redirect("flashcards", card.step.path.goal_id)


@login_required
@require_POST
def cards_generate(request, pk):
    step = own_step(request, pk)
    try:
        with single_flight(f"cards:{step.pk}", "Writing flashcards for this step"):
            made = cards.generate_cards(step)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
    except ValueError as exc:
        messages.error(request, str(exc))
    except AIError as exc:
        messages.error(request, f"Flashcards could not be generated: {exc.user_message}")
    else:
        messages.success(request, f"{len(made)} flashcards added. They are due for a first review now.")
    return redirect(reverse("study", args=[step.pk]) + "#cards")


@login_required
@require_POST
def card_add(request, pk):
    step = own_step(request, pk)
    front, back = request.POST.get("front", "").strip()[:2000], request.POST.get("back", "").strip()[:2000]
    if front and back:
        cards.add_card(step, front, back)
        messages.success(request, "Card added.")
    else:
        messages.error(request, "A card needs a question and an answer.")
    return redirect(reverse("study", args=[step.pk]) + "#cards")


# --- learning state (E8) and knowledge map (E2) ---------------------------------


@goal_view
def learning_state(request, goal):
    analysis, path = current_analysis(goal), paths.active_path(goal)
    states = state.compute(analysis, path) if analysis else []
    return render(
        request,
        "learning/state.html",
        {
            "goal": goal,
            "analysis": analysis,
            "states": states,
            "summary": state.summary(states),
            "recommendation": state.recommendation(states, path),
            "stages": state.STAGES,
        },
    )


@goal_view
def knowledge_map(request, goal):
    analysis, path = current_analysis(goal), paths.active_path(goal)
    graph = knowledge_graph(analysis, path) if analysis else None
    return render(request, "learning/map.html", {"goal": goal, "analysis": analysis, "graph": graph})


def knowledge_graph(analysis, path) -> dict:
    """Only the goal's subgraph: required skills, their contextual prerequisites and transfer sources."""
    states = {s.required.skill_id: s for s in state.compute(analysis, path)}
    nodes, edges = {}, []
    for skill_id, s in states.items():
        r = s.required
        if s.stage in ("autonomy", "application", "understanding"):
            status = "demonstrated"
        elif any(st.status == Step.Status.IN_PROGRESS for st in s.steps) or "studied" in s.evidence:
            status = "learning"
        else:
            status = r.status
        nodes[skill_id] = {
            "id": skill_id, "name": r.skill.name, "status": status, "classification": r.get_status_display(),
            "official": r.skill.is_official, "rationale": r.rationale, "transfer": r.transfer_note,
            "stage": s.stage_label,
            "steps": [{"title": st.title, "url": reverse("study", args=[st.pk]), "status": st.get_status_display()} for st in s.steps],
        }
        for source in r.transfers_from.all():
            if source.pk == skill_id:
                continue
            nodes.setdefault(source.pk, {
                "id": source.pk, "name": source.name, "status": "source", "classification": "Your current skill",
                "official": source.is_official, "rationale": "Declared in your profile; used as a bridge.",
                "transfer": "", "stage": "Declared", "steps": [],
            })
            edges.append({"from": source.pk, "to": skill_id, "kind": "transfer"})
    for p in analysis.prerequisites.all():
        if p.skill_id in nodes and p.requires_id in nodes:
            edges.append({"from": p.requires_id, "to": p.skill_id, "kind": "prerequisite"})
    return {"nodes": list(nodes.values()), "edges": edges}


# --- lesson review center -----------------------------------------------------------


def _review_context(request, step):
    lesson = services.current_lesson(step)
    reviews = list(
        LessonReview.objects.filter(lesson__step__in=step.lineage())
        .select_related("lesson")
        .prefetch_related("findings")
    )
    open_findings = [
        f for r in reviews for f in r.findings.all()
        if f.status == ReviewFinding.Status.OPEN and lesson and review.is_current_for(f, lesson)
    ]
    clashes = review.conflicts(open_findings, lesson.content_markdown) if lesson else {}
    rows = []
    for r in reviews:
        findings = []
        for f in r.findings.all():
            applicable = bool(lesson) and review.is_current_for(f, lesson)
            findings.append({
                "f": f,
                "applicable": applicable,
                "conflicts": clashes.get(f.pk, []),
                "preview": render_markdown(f.content_markdown) if f.content_markdown else "",
            })
        rows.append({"review": r, "specialist": review.SPECIALISTS.get(r.specialist), "findings": findings,
                     "current": bool(lesson) and r.lesson_id in {v.pk for v in review.lineage_of(lesson)}})
    return {
        "goal": step.path.goal,
        "step": step,
        "lesson": lesson,
        "rows": rows,
        "specialists": review.SPECIALISTS.values(),
        "ai_ready": ai_available(),
        "in_flight": running(f"review:{step.pk}"),
        "versions": list(Lesson.objects.filter(step__in=step.lineage()).order_by("-version")),
    }


@login_required
def review_center(request, pk):
    step = own_step(request, pk)
    return render(request, "learning/review.html", _review_context(request, step))


@login_required
@require_POST
def review_run(request, pk):
    step = own_step(request, pk)
    lesson = services.current_lesson(step)
    chosen = [k for k in request.POST.getlist("specialist") if k in review.SPECIALISTS]
    if not lesson or not chosen:
        messages.error(request, "Generate the masterclass and choose at least one specialist.")
        return redirect("review_center", pk=step.pk)
    rerun = request.POST.get("rerun") == "1"
    done, reused, failed = [], [], []
    key = f"review:{step.pk}"
    try:
        with single_flight(key, f"Reviewing this masterclass ({', '.join(chosen)})"):
            for name in chosen:  # sequential and independent: every specialist reads the same version
                label = review.SPECIALISTS[name].label
                if not rerun and review.latest_review(lesson, name):
                    reused.append(label)
                    continue
                try:
                    review.run_review(lesson, name, user=request.user)
                    done.append(label)
                except AIError as exc:
                    review.record_failure(lesson, name, exc)
                    failed.append(f"{label} ({exc.user_message})")
                touch(key)
    except AlreadyRunning as exc:
        tell_busy(request, exc)
        return redirect("review_center", pk=step.pk)
    if done:
        messages.success(request, f"Review finished: {', '.join(done)}. Nothing in the lesson changes until you apply a proposal.")
    if reused:
        messages.info(request, f"Already reviewed this version, results reused: {', '.join(reused)}. Tick “Run again” for a fresh review.")
    if failed:
        messages.error(request, "Some reviews failed and were not stored as results: " + "; ".join(failed)
                       + ". The lesson and the other reviews are unchanged.")
    return redirect("review_center", pk=step.pk)


@login_required
@require_POST
def review_decide(request, pk):
    step = own_step(request, pk)
    ids = [int(i) for i in request.POST.getlist("finding") if i.isdigit()]
    action = request.POST.get("action")
    if action == "reject":
        count = review.reject(step, ids)
        messages.info(request, f"{count} proposal(s) rejected. The lesson is unchanged.")
        return redirect("review_center", pk=step.pk)
    try:
        new = review.apply(step, ids, confirm_remove=request.POST.get("confirm_remove") == "1")
    except review.CannotApply as exc:
        messages.error(request, f"Nothing was applied: {exc}")
        return redirect("review_center", pk=step.pk)
    messages.success(request, f"Lesson v{new.version} created from v{new.based_on.version} with {new.focus.removeprefix('Review edits: ')}. "
                     "The previous version is kept and can be restored. Exercises, answers and progress are unchanged.")
    if ReviewFinding.objects.filter(applied_to=new, affects_exercises=True).exists():
        messages.warning(request, "At least one applied change may affect this step's exercises or criteria: check them in Practice.")
    return redirect("review_center", pk=step.pk)


@login_required
@require_POST
def review_undo(request, pk):
    step = own_step(request, pk)
    try:
        restored = review.undo(step)
    except review.CannotApply as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Lesson v{restored.version} is current again; its proposals are open again.")
    return redirect("review_center", pk=step.pk)
