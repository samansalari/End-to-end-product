import hashlib
import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, call, patch

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
import juice

SECRET = "dummy-juice-test-credential"
JOB = "gen_local-123"
BRIEF = {"prompt": "صفحه محصول", "private": "omit from request"}
HTML = "<!DOCTYPE html>\r\n<p>صفحه</p>\r\n".encode()


def response(data, status=200, mime="application/json; charset=utf-8"):
    reply = Mock(status=status)
    reply.getheader.return_value = mime
    reply.read.return_value = (
        data if isinstance(data, bytes) else json.dumps(data).encode()
    )
    return reply


def completed():
    return [
        response({"id": JOB, "status": "completed"}),
        response(HTML, mime="text/html; charset=utf-8"),
    ]


class Juice(unittest.TestCase):
    def setUp(self):
        self.output = Path(self.enterContext(tempfile.TemporaryDirectory())) / "design"
        self.enterContext(patch.dict(os.environ, {"JUICE_API_KEY": SECRET}, clear=True))
        self.https = self.enterContext(
            patch.object(juice.http.client, "HTTPSConnection")
        )
        self.conn = self.https.return_value
        self.sleep = self.enterContext(patch.object(juice.time, "sleep"))

    def test_offline(self):
        del os.environ["JUICE_API_KEY"]
        self.assertEqual(
            juice.generate(BRIEF, self.output),
            {"preview": True, "prompt": BRIEF["prompt"], "creates": 1},
        )
        with self.assertRaises(ValueError):
            juice.generate(BRIEF, self.output, resume=True)
        self.assertFalse(self.output.exists())
        with self.assertRaisesRegex(ValueError, "JUICE_API_KEY"):
            juice.generate(BRIEF, self.output, live=True)
        self.assertFalse(self.output.exists())
        self.https.assert_not_called()

    def test_recover_submission_after_timeout(self):
        self.conn.getresponse.side_effect = [
            TimeoutError(),
            response({"id": JOB}, status=200),
            response({"id": JOB, "status": "processing"}),
            *completed(),
        ]
        with self.assertRaises(TimeoutError):
            juice.generate(BRIEF, self.output, live=True)
        intent = json.loads((self.output / "intent.json").read_bytes())
        self.assertEqual(intent["token"], str(uuid.UUID(intent["token"])))
        self.assertFalse((self.output / "generation.json").exists())
        with self.assertRaisesRegex(ValueError, "brief changed"):
            juice.generate({"prompt": "different"}, self.output, live=True, resume=True)
        result = juice.generate(BRIEF, self.output, live=True, resume=True)
        self.assertEqual(result["sha256"], hashlib.sha256(HTML).hexdigest())
        self.assertEqual((self.output / "juice.html").read_bytes(), HTML)
        self.assertNotIn(SECRET, json.dumps(result))
        for artifact in self.output.iterdir():
            self.assertNotIn(SECRET.encode(), artifact.read_bytes())
        calls = self.conn.request.call_args_list
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(
            [c.args[0] for c in calls], ["POST", "POST", "GET", "GET", "GET"]
        )
        self.assertEqual(calls[0].args[1], "/v1/generations")
        self.assertEqual(json.loads(calls[0].args[2]), {"prompt": BRIEF["prompt"]})
        self.assertEqual(calls[0].args[3]["Idempotency-Key"], intent["token"])
        self.assertEqual(calls[-1].args[1], f"/v1/generations/{JOB}/html")
        for method, path, body, headers in (c.args for c in calls):
            self.assertEqual(headers["Authorization"], "Bearer " + SECRET)
            self.assertNotIn(SECRET, path)
            self.assertNotIn(SECRET.encode(), body or b"")
            if method == "GET":
                self.assertNotIn("Idempotency-Key", headers)
        self.assertEqual(
            self.https.call_args_list, [call("api.tryjuice.ai", timeout=30)] * 5
        )
        self.assertEqual(self.conn.close.call_count, 5)
        self.sleep.assert_called_once_with(5)
        with self.assertRaisesRegex(ValueError, "already downloaded"):
            juice.generate(BRIEF, self.output, live=True, resume=True)

    def test_resume_polling_does_not_resubmit(self):
        self.conn.getresponse.side_effect = [
            response({"id": JOB}, status=201),
            *[response({"id": JOB, "status": "pending"}) for _ in range(60)],
            *completed(),
        ]
        with self.assertRaises(TimeoutError):
            juice.generate(BRIEF, self.output, live=True)
        self.assertEqual(self.sleep.call_count, 59)
        self.assertFalse((self.output / "juice.html").exists())
        self.conn.request.reset_mock()
        juice.generate(BRIEF, self.output, live=True, resume=True)
        self.assertEqual(
            [c.args[0] for c in self.conn.request.call_args_list], ["GET", "GET"]
        )

    def test_reject_redirect_and_unexpected_content(self):
        for reply in [
            response(SECRET.encode(), status=307),
            response(b"<html>", mime="text/html"),
            response(b""),
        ]:
            with self.subTest(reply=reply), self.assertRaises(ValueError) as error:
                self.conn.getresponse.return_value = reply
                juice.request()
            self.assertNotIn(SECRET, str(error.exception))
        self.assertEqual(self.https.call_count, 3)
        self.assertEqual(self.conn.close.call_count, 3)

    def test_reject_untrusted_id_and_wrong_job(self):
        for i, replies in enumerate(
            [
                [response({"id": "gen_../wrong"})],
                [
                    response({"id": JOB}),
                    response({"id": "gen_other", "status": "completed"}),
                ],
                [response({"id": JOB}), response({"id": JOB, "status": "failed"})],
                [
                    response({"id": JOB}),
                    response({"id": JOB, "status": "completed"}),
                    response({"error": "unexpected JSON"}),
                ],
            ]
        ):
            dest = self.output.with_name(str(i))
            self.conn.getresponse.side_effect = replies
            with self.subTest(i=i), self.assertRaises(ValueError):
                juice.generate(BRIEF, dest, live=True)
            self.assertFalse((dest / "juice.html").exists())

    def test_no_symlink_destination(self):
        self.output.mkdir()
        (self.output / "intent.json").symlink_to(self.output / "other")
        with self.assertRaises(ValueError):
            juice.generate(BRIEF, self.output, live=True, resume=True)
        self.https.assert_not_called()
