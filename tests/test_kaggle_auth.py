import unittest
from types import SimpleNamespace

from automation.kaggle_auth import UnauthorizedError, no_credentials_message, normalize_env, verify

LEGACY_KEY = "0123456789abcdef0123456789abcdef"
TOKEN = "KGAT_abc123"


class NormalizeEnvTests(unittest.TestCase):
    def test_legacy_key_left_alone(self):
        env = {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": LEGACY_KEY}
        self.assertEqual(normalize_env(env), [])
        self.assertEqual(env, {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": LEGACY_KEY})

    def test_empty_secrets_are_dropped(self):  # GitHub passes a secret that is not set as ""
        env = {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": LEGACY_KEY, "KAGGLE_API_TOKEN": ""}
        normalize_env(env)
        self.assertNotIn("KAGGLE_API_TOKEN", env)

    def test_whitespace_and_newline_stripped(self):
        env = {"KAGGLE_USERNAME": " alice\n", "KAGGLE_KEY": LEGACY_KEY + "\n"}
        notes = normalize_env(env)
        self.assertEqual(env, {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": LEGACY_KEY})
        self.assertTrue(any("whitespace" in n for n in notes))

    def test_new_token_in_key_moves_to_api_token(self):
        env = {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": TOKEN, "KAGGLE_API_TOKEN": ""}
        notes = normalize_env(env)
        self.assertEqual(env, {"KAGGLE_USERNAME": "alice", "KAGGLE_API_TOKEN": TOKEN})
        self.assertTrue(any("KGAT_" in n for n in notes))

    def test_explicit_api_token_wins_over_token_in_key(self):
        env = {"KAGGLE_KEY": "KGAT_other", "KAGGLE_API_TOKEN": TOKEN}
        normalize_env(env)
        self.assertEqual(env, {"KAGGLE_API_TOKEN": TOKEN})

    def test_whole_kaggle_json_pasted_into_key(self):
        env = {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": '{"username":"alice","key":"%s"}' % LEGACY_KEY}
        normalize_env(env)
        self.assertEqual(env, {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": LEGACY_KEY})

    def test_notes_never_contain_secret_values(self):
        env = {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": TOKEN + "\n"}
        for note in normalize_env(env):
            self.assertNotIn("abc123", note)


class FakeHTTPError(Exception):
    def __init__(self, status):
        super().__init__(f"{status} Client Error")
        self.response = SimpleNamespace(status_code=status)


class FakeApi:
    def __init__(self, error=None, username="alice", method="LEGACY_API_KEY"):
        self.error = error
        self.config_values = {"username": username, "auth_method": method}

    def kernels_list(self, **_):
        if self.error:
            raise self.error
        return []


class VerifyTests(unittest.TestCase):
    def test_accepts_working_credentials(self):
        verify(FakeApi(), {"KAGGLE_USERNAME": "alice"})

    def test_401_becomes_actionable_error(self):
        with self.assertRaises(UnauthorizedError) as ctx:
            verify(FakeApi(error=FakeHTTPError(401)), {"KAGGLE_USERNAME": "alice", "KAGGLE_KEY": LEGACY_KEY})
        msg = str(ctx.exception)
        self.assertIn("KAGGLE_API_TOKEN", msg)
        self.assertIn("legacy API key", msg)
        self.assertNotIn(LEGACY_KEY, msg)

    def test_401_names_the_token_when_one_is_set(self):
        # kagglesdk sends KAGGLE_API_TOKEN as Bearer even when authenticate() recorded the legacy method
        with self.assertRaisesRegex(UnauthorizedError, "when using the API token in KAGGLE_API_TOKEN"):
            verify(FakeApi(error=FakeHTTPError(401), method="LEGACY_API_KEY"),
                   {"KAGGLE_USERNAME": "alice", "KAGGLE_API_TOKEN": TOKEN})

    def test_other_http_errors_propagate(self):
        with self.assertRaises(FakeHTTPError):
            verify(FakeApi(error=FakeHTTPError(500)), {"KAGGLE_USERNAME": "alice"})

    def test_token_account_replaces_a_wrong_username(self):  # the token decides the account; the secret cannot
        env = {"KAGGLE_USERNAME": "KAGGLE_USERNAME", "KAGGLE_API_TOKEN": TOKEN}
        notes = verify(FakeApi(username="bob", method="ACCESS_TOKEN"), env)
        self.assertEqual(env["KAGGLE_USERNAME"], "bob")
        self.assertTrue(any("bob" in n for n in notes))
        self.assertFalse(any("KAGGLE_USERNAME'" in n for n in notes))  # never echo the wrong secret's value

    def test_token_account_fills_a_missing_username(self):
        env = {"KAGGLE_API_TOKEN": TOKEN}
        verify(FakeApi(username="bob", method="ACCESS_TOKEN"), env)
        self.assertEqual(env["KAGGLE_USERNAME"], "bob")

    def test_matching_username_needs_no_note(self):
        env = {"KAGGLE_USERNAME": "Bob", "KAGGLE_API_TOKEN": TOKEN}
        self.assertEqual(verify(FakeApi(username="bob", method="ACCESS_TOKEN"), env), [])
        self.assertEqual(env["KAGGLE_USERNAME"], "Bob")


class NoCredentialsMessageTests(unittest.TestCase):
    def test_invalid_token(self):
        msg = no_credentials_message({"KAGGLE_USERNAME": "alice", "KAGGLE_API_TOKEN": TOKEN})
        self.assertIn("invalid or expired", msg)
        self.assertNotIn(TOKEN, msg)

    def test_nothing_set(self):
        self.assertIn("Neither", no_credentials_message({"KAGGLE_USERNAME": "alice"}))


if __name__ == "__main__":
    unittest.main()
