import unittest
from types import SimpleNamespace

from automation.kaggle_eval import push_refused_message
from automation.kaggle_auth import http_details


class FakeHTTPError(Exception):
    def __init__(self, status, text):
        super().__init__(f"{status} Client Error")
        self.response = SimpleNamespace(status_code=status, text=text)


class HttpDetailsTests(unittest.TestCase):
    def test_reads_kaggle_json_message(self):
        e = FakeHTTPError(403, '{"code": 403, "message": "Phone verification is required to enable GPU"}')
        self.assertEqual(http_details(e), (403, "Phone verification is required to enable GPU"))

    def test_plain_text_body(self):
        self.assertEqual(http_details(FakeHTTPError(403, "Forbidden")), (403, "Forbidden"))

    def test_no_response(self):
        self.assertEqual(http_details(ValueError("boom")), (None, ""))


class PushRefusedMessageTests(unittest.TestCase):
    def test_403_lists_fixes_and_quotes_kaggle(self):
        msg = push_refused_message("alice/nema-agro-eval", "alice", 403, "Permission denied")
        for part in ("alice/nema-agro-eval", "HTTP 403", "Permission denied", "Phone verification", "KAGGLE_API_TOKEN"):
            self.assertIn(part, msg)

    def test_phone_message_leads_with_phone_fix(self):
        msg = push_refused_message("alice/x", "alice", 403, "You must verify your phone number to use GPU")
        self.assertIn("**Fix:**", msg)
        self.assertIn("Phone verification", msg.split("**Fix:**", 1)[1].splitlines()[0])

    def test_owner_mismatch_is_called_out(self):
        msg = push_refused_message("bob/nema-agro-eval", "alice", 403, "")
        self.assertIn("belongs to 'bob'", msg)


if __name__ == "__main__":
    unittest.main()
