"""The single entry point for AI work: ``run_task``.

An *engine* turns (instructions, input, schema) into a validated Pydantic
object or raises ``AIError``. ``run_task`` adds what every pedagogical agent
needs: the versioned prompt, the outage switch, bounded retries for
recoverable failures, semantic validation with one corrective retry, and an
``AIRun`` record.
"""

import json
import logging
import re
import time
from collections import deque
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Protocol, TypeVar

import openai
from django.conf import settings
from openai.lib._pydantic import to_strict_json_schema
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from ai import siwc
from ai.errors import AIError, FailureKind, ValidationFailed
from ai.models import AIRun, AISettings
from ai.redact import redact

logger = logging.getLogger("skillforge.ai")
T = TypeVar("T", bound=BaseModel)
PROMPTS_DIR = Path(__file__).parent / "prompts"


class Engine(Protocol):
    name: str

    def complete(self, *, instructions: str, input: str, schema: type[T], timeout: float) -> T: ...

    def model_name(self) -> str: ...


# --- prompts ---------------------------------------------------------------


INCLUDE = re.compile(r"^\{\{include ([a-z_]+)\}\}$", re.M)


@cache
def load_prompt(task: str) -> tuple[str, str]:
    """Return (version, text). Files start with a ``version: N`` line.

    A line ``{{include name}}`` inserts another prompt file (a contract shared by
    several tasks); its version is appended: ``1+2`` is task v1 with include v2.
    """
    raw = (PROMPTS_DIR / f"{task}.md").read_text()
    first, _, body = raw.partition("\n")
    version = first.removeprefix("version:").strip() if first.startswith("version:") else "0"
    for name in INCLUDE.findall(body):
        included_version, included = load_prompt(name)
        body = body.replace(f"{{{{include {name}}}}}", included)
        version += f"+{included_version}"
    return version, body.strip()


# --- OpenAI engine (Sign in with ChatGPT) ----------------------------------


class OpenAIEngine:
    name = "openai"
    usage: dict
    # Structured outputs are not documented for plan usage; if the route rejects
    # them we fall back to schema-in-instructions and validate locally.
    _json_schema_supported = True

    def model_name(self) -> str:
        return AISettings.load().model

    def complete(self, *, instructions, input, schema, timeout):
        model = self.model_name()
        if not model:
            raise AIError(FailureKind.NOT_CONNECTED, "No model selected")
        try:
            token = siwc.access_token()
        except siwc.SessionExpired as exc:
            raise AIError(FailureKind.AUTH, f"session expired: {exc}") from exc
        if not token:
            raise AIError(FailureKind.NOT_CONNECTED, "No ChatGPT connection")
        try:
            return self._call(token, model, instructions, input, schema, timeout)
        except AIError as exc:
            if exc.kind == FailureKind.AUTH:
                # One forced refresh, then give up: an expired access token is recoverable.
                try:
                    token = siwc.access_token(force_refresh=True)
                except siwc.SessionExpired as expired:
                    raise AIError(FailureKind.AUTH, f"session expired: {expired}") from expired
                return self._call(token, model, instructions, input, schema, timeout)
            if exc.kind == FailureKind.UNSUPPORTED and type(self)._json_schema_supported:
                type(self)._json_schema_supported = False
                return self._call(token, model, instructions, input, schema, timeout)
            raise

    def _call(self, token, model, instructions, input, schema, timeout):
        self.usage = {"output_mode": "json_schema" if type(self)._json_schema_supported else "schema_in_instructions"}
        client = openai.OpenAI(
            api_key=token, base_url=siwc.API_BASE, max_retries=0, timeout=timeout
        )
        json_schema = to_strict_json_schema(schema)
        request = {
            "model": model,
            "instructions": instructions,
            "input": [{"role": "user", "content": input}],
            "store": False,
            "stream": True,
        }
        if type(self)._json_schema_supported:
            request["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": schema.__name__,
                    "schema": json_schema,
                    "strict": True,
                }
            }
        else:
            request["instructions"] = (
                f"{instructions}\n\nReturn only a JSON object (no prose, no code fences) "
                f"matching this JSON schema:\n{json.dumps(json_schema)}"
            )
        chunks: list[str] = []
        completed = False
        deadline = time.monotonic() + timeout
        try:
            with client.responses.create(**request) as stream:
                for event in stream:
                    if time.monotonic() > deadline:
                        raise AIError(FailureKind.TIMEOUT, "stream exceeded deadline")
                    if event.type == "response.output_text.delta":
                        chunks.append(event.delta)
                    elif event.type == "response.completed":
                        completed = True
                        if usage := getattr(event.response, "usage", None):
                            self.usage["input_tokens"] = getattr(usage, "input_tokens", None)
                            self.usage["output_tokens"] = getattr(usage, "output_tokens", None)
                    elif event.type in ("response.failed", "response.incomplete"):
                        error = getattr(event.response, "error", None)
                        code = getattr(error, "code", "") or ""
                        if "usage_limit" in code:
                            raise AIError(FailureKind.USAGE_LIMIT, code)
                        if code.endswith("unavailable"):
                            raise AIError(FailureKind.UNAVAILABLE, code)
                        raise AIError(FailureKind.INCOMPLETE, code or event.type)
        except openai.APITimeoutError as exc:
            raise AIError(FailureKind.TIMEOUT, "request timed out") from exc
        except openai.APIConnectionError as exc:
            raise AIError(FailureKind.UNAVAILABLE, type(exc).__name__) from exc
        except openai.APIStatusError as exc:
            raise _status_error(exc) from exc
        if not completed:
            raise AIError(FailureKind.INCOMPLETE, "stream ended before response.completed")
        return parse_output("".join(chunks), schema)


def _status_error(exc: "openai.APIStatusError") -> AIError:
    code = ""
    if isinstance(exc.body, dict):
        error = exc.body.get("error") if isinstance(exc.body.get("error"), dict) else exc.body
        code = str(error.get("code") or "")
    detail = f"HTTP {exc.status_code} {code} request_id={exc.request_id or '-'}"
    match exc.status_code, code:
        case 429, c if "usage_limit" in c:
            return AIError(FailureKind.USAGE_LIMIT, detail)
        case 429, _:
            return AIError(FailureKind.RATE_LIMITED, detail)
        case 400, c if "unsupported" in c:
            return AIError(FailureKind.UNSUPPORTED, detail)
        case 401, _:
            return AIError(FailureKind.AUTH, detail)
        case 403, c if "not_eligible" in c:
            return AIError(FailureKind.NOT_ELIGIBLE, detail)
        case 403, _:
            return AIError(FailureKind.AUTH, detail)
        case s, _ if s >= 500:
            return AIError(FailureKind.UNAVAILABLE, detail)
    return AIError(FailureKind.CONTRACT, detail)


def parse_output(text: str, schema: type[T]) -> T:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    if not text:
        raise AIError(FailureKind.INCOMPLETE, "empty answer")
    try:
        return schema.model_validate_json(text)
    except PydanticValidationError as exc:
        raise AIError(FailureKind.CONTRACT, f"{exc.error_count()} schema errors: {exc.errors()[0]['loc']}") from exc


# --- Fake engine (tests and offline runs) ----------------------------------


class FakeEngine:
    """Deterministic engine: replays scripted responses or exceptions in order.

    ``FakeEngine.script(obj_or_exception, ...)`` queues outcomes. Objects may be
    Pydantic instances, dicts, raw JSON strings or callables taking the input.
    """

    usage: dict = {}

    name = "fake"
    queue: deque = deque()
    calls: list[dict] = []

    @classmethod
    def script(cls, *outcomes) -> None:
        cls.queue.extend(outcomes)

    @classmethod
    def reset(cls) -> None:
        cls.queue.clear()
        cls.calls.clear()

    def model_name(self) -> str:
        return "fake-model"

    def complete(self, *, instructions, input, schema, timeout):
        type(self).calls.append({"instructions": instructions, "input": input, "schema": schema})
        if not self.queue:
            raise AIError(FailureKind.UNAVAILABLE, "fake engine has no scripted response")
        outcome = self.queue.popleft()
        if callable(outcome) and not isinstance(outcome, type):
            outcome = outcome(input)
        if isinstance(outcome, BaseException):
            raise outcome
        if isinstance(outcome, BaseModel):
            outcome = outcome.model_dump_json()
        if isinstance(outcome, dict):
            outcome = json.dumps(outcome)
        return parse_output(outcome, schema)


def get_engine() -> Engine:
    return FakeEngine() if settings.SKILLFORGE_AI_ENGINE == "fake" else OpenAIEngine()


def ai_available() -> bool:
    """Cheap readiness check for the UI (no network).

    The outage switch does not disable AI buttons: a real outage is not known in advance, so the
    action is attempted, run_task fails at once with a named error, and the normal recovery path runs.
    """
    if settings.SKILLFORGE_AI_ENGINE == "fake":
        return True
    return siwc.current_connection() is not None and bool(AISettings.load().model)


# --- task runner -----------------------------------------------------------


def run_task(
    task: str,
    *,
    input: str,
    schema: type[T],
    user=None,
    validate: Callable[[T], None] | None = None,
    max_attempts: int | None = None,
    timeout: float | None = None,
) -> T:
    """Run one AI task with bounded retries and record it.

    ``validate`` raises ``ValidationFailed`` for semantic problems; the model
    gets one corrective retry with the problems listed, never more than
    ``max_attempts`` calls in total. Raises ``AIError`` on final failure.
    """
    max_attempts = max_attempts or settings.SKILLFORGE_AI_MAX_ATTEMPTS
    version, instructions = load_prompt(task)
    engine = get_engine()
    started = time.monotonic()
    attempts = 0
    last_error: AIError | None = None
    prompt_input = input
    totals: dict = {}
    rejected: list[str] = []

    def collect_usage():
        usage = getattr(engine, "usage", None) or {}
        for key in ("input_tokens", "output_tokens"):
            if usage.get(key) is not None:
                totals[key] = totals.get(key, 0) + usage[key]
        if usage.get("output_mode"):
            totals["output_mode"] = usage["output_mode"]
        engine.usage = {}

    if AISettings.load().simulate_outage:
        last_error = AIError(FailureKind.SIMULATED_OUTAGE, "outage switch enabled")
    else:
        while attempts < max_attempts:
            attempts += 1
            try:
                result = engine.complete(
                    instructions=instructions,
                    input=prompt_input,
                    schema=schema,
                    timeout=timeout or settings.SKILLFORGE_AI_TIMEOUT_SECONDS,
                )
                collect_usage()
                if validate:
                    validate(result)
            except ValidationFailed as exc:
                last_error = AIError(FailureKind.SEMANTIC, str(exc))
                rejected += [f"attempt {attempts}: {p}" for p in exc.problems[:15]]
                prompt_input = (
                    f"{input}\n\n## Your previous answer was rejected\n"
                    + "\n".join(f"- {p}" for p in exc.problems[:15])
                    + "\nReturn a corrected answer."
                )
            except AIError as exc:
                collect_usage()
                last_error = exc
                logger.warning("AI task %s attempt %s failed: %s", task, attempts, exc.kind)
                if not exc.recoverable:
                    break
                if exc.kind in (FailureKind.UNAVAILABLE, FailureKind.RATE_LIMITED):
                    time.sleep(min(2**attempts, 8) if engine.name != "fake" else 0)
            else:
                _record(task, engine, version, user, AIRun.Status.SUCCEEDED, attempts, started, usage=totals,
                        rejected=rejected)
                return result

    _record(task, engine, version, user, AIRun.Status.FAILED, attempts, started, last_error, usage=totals,
            rejected=rejected)
    raise last_error


def _record(task, engine, version, user, status, attempts, started, error: AIError | None = None, usage=None,
            rejected=()):
    usage = usage or {}
    AIRun.objects.create(
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        output_mode=usage.get("output_mode", ""),
        user=user if user and user.is_authenticated else None,
        task=task,
        engine=engine.name,
        model=engine.model_name() if not error or error.kind != FailureKind.SIMULATED_OUTAGE else "",
        prompt_version=version,
        status=status,
        attempts=attempts,
        duration_ms=int((time.monotonic() - started) * 1000),
        failure_kind=error.kind if error else "",
        failure_detail=error.detail if error else "",
        rejected_problems=redact("\n".join(rejected))[:4000],
    )
