import json
import tempfile
from pathlib import Path

from django.test import TestCase, override_settings
from pydantic import BaseModel

from ai import siwc
from ai.engine import FakeEngine, run_task
from ai.errors import AIError, FailureKind, ValidationFailed
from ai.models import AIRun, AISettings


class Answer(BaseModel):
    value: int


@override_settings(SKILLFORGE_AI_ENGINE="fake")
class RunTaskTests(TestCase):
    def setUp(self):
        FakeEngine.reset()

    def run_selftest(self, **kwargs):
        return run_task("selftest", input="hi", schema=Answer, **kwargs)

    def test_success_is_recorded(self):
        FakeEngine.script({"value": 3})
        self.assertEqual(self.run_selftest().value, 3)
        run = AIRun.objects.get()
        self.assertEqual((run.status, run.attempts, run.prompt_version), ("succeeded", 1, "1"))

    def test_recoverable_error_is_retried_once(self):
        FakeEngine.script(AIError(FailureKind.TIMEOUT), {"value": 1})
        self.assertEqual(self.run_selftest().value, 1)
        self.assertEqual(AIRun.objects.get().attempts, 2)

    def test_retries_are_bounded(self):
        FakeEngine.script(*[AIError(FailureKind.UNAVAILABLE)] * 5)
        with self.assertRaises(AIError):
            self.run_selftest()
        self.assertEqual(len(FakeEngine.calls), 2)
        self.assertEqual(AIRun.objects.get().failure_kind, FailureKind.UNAVAILABLE)

    def test_non_recoverable_error_is_not_retried(self):
        FakeEngine.script(AIError(FailureKind.USAGE_LIMIT), {"value": 1})
        with self.assertRaises(AIError) as ctx:
            self.run_selftest()
        self.assertEqual(ctx.exception.kind, FailureKind.USAGE_LIMIT)
        self.assertEqual(len(FakeEngine.calls), 1)

    def test_out_of_contract_answer_is_rejected(self):
        FakeEngine.script('{"value": "many"}', "not json at all")
        with self.assertRaises(AIError) as ctx:
            self.run_selftest()
        self.assertEqual(ctx.exception.kind, FailureKind.CONTRACT)

    def test_semantic_failure_gets_one_corrective_retry_with_feedback(self):
        def must_be_positive(answer):
            if answer.value <= 0:
                raise ValidationFailed(["value must be positive"])

        FakeEngine.script({"value": -1}, {"value": 2})
        self.assertEqual(self.run_selftest(validate=must_be_positive).value, 2)
        self.assertIn("value must be positive", FakeEngine.calls[1]["input"])

    def test_outage_switch_fails_without_calling_the_engine(self):
        settings = AISettings.load()
        settings.simulate_outage = True
        settings.save()
        FakeEngine.script({"value": 1})
        with self.assertRaises(AIError) as ctx:
            self.run_selftest()
        self.assertEqual(ctx.exception.kind, FailureKind.SIMULATED_OUTAGE)
        self.assertEqual(FakeEngine.calls, [])


class CredentialStoreTests(TestCase):
    def test_credentials_file_is_private_and_clear_keeps_registration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "creds.json"
            with override_settings(SKILLFORGE_OPENAI_CREDENTIALS_FILE=path):
                siwc.save_credentials({"client_id": "oaiapp_x", "host_id": "urn:uuid:1", "refresh_token": "r"})
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                siwc.clear_tokens()
                self.assertEqual(json.loads(path.read_text()), {"client_id": "oaiapp_x", "host_id": "urn:uuid:1"})
                self.assertIsNone(siwc.current_connection())

    def test_callback_rejects_state_mismatch_and_missing_registration(self):
        pending = {"state": "s", "client_id": siwc.REGISTRATION_CLIENT_ID}
        with self.assertRaises(siwc.SignInError):
            siwc.complete_authorization(pending, {"state": "other", "code": "c"})
        with self.assertRaisesMessage(siwc.SignInError, "Registration did not complete"):
            siwc.complete_authorization(pending, {"state": "s", "code": "c"})
        with self.assertRaisesMessage(siwc.SignInError, "not granted"):
            siwc.complete_authorization(pending, {"state": "s", "error": "access_denied"})


class RedactionTests(TestCase):
    def test_oauth_callback_and_tokens_are_redacted_in_log_lines(self):
        import logging

        from ai.redact import RedactFilter, redact

        line = '"GET /ai/openai/callback/?code=ac.1.SECRETCODE&state=xyz123 HTTP/1.1" 302 0'
        self.assertNotIn("SECRETCODE", redact(line))
        self.assertNotIn("xyz123", redact(line))
        self.assertIn("/ai/openai/callback/?code=[redacted]", redact(line))
        self.assertNotIn("abc.def", redact("Authorization: Bearer abc.def"))
        self.assertNotIn("r-123", redact('{"refresh_token": "r-123"}'))
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJl"
        self.assertNotIn(jwt, redact(f"id token {jwt}"))
        self.assertEqual(redact("GET /goals/4/path/ HTTP/1.1"), "GET /goals/4/path/ HTTP/1.1")

        record = logging.LogRecord("django.server", logging.INFO, "", 0, '"%s" %s %s', (line.split('"')[1], "302", "0"), None)
        RedactFilter().filter(record)
        self.assertNotIn("SECRETCODE", record.getMessage())

    def test_runserver_access_log_goes_through_the_filter(self):
        import io
        import logging

        logger = logging.getLogger("django.server")
        stream = io.StringIO()
        handler = logger.handlers[0]
        old, handler.stream = handler.stream, stream
        try:
            logger.info('"%s" %s %s', "GET /ai/openai/callback/?code=LEAKME&state=s HTTP/1.1", 302, 0, extra={"status_code": 302})
        finally:
            handler.stream = old
        self.assertNotIn("LEAKME", stream.getvalue())
        self.assertIn("[redacted]", stream.getvalue())

    def test_failure_details_never_keep_a_token(self):
        self.assertNotIn("tok", AIError(FailureKind.AUTH, "Bearer tok.en.value").detail.split("Bearer")[-1])

    def test_connected_account_email_is_masked(self):
        connection = siwc.Connection(email="someone@example.com", plan_usage=True, expires_at=0)
        self.assertEqual(connection.masked_email, "s•••@e•••.com")
        self.assertEqual(siwc.Connection(email="", plan_usage=True, expires_at=0).masked_email, "")
