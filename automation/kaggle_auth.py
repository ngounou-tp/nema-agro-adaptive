"""Kaggle credentials for the release workflow: tidy the GitHub secrets, then prove they work before any real call.

kaggle 2.x accepts two kinds of credentials and sends them differently:
  - legacy API key (the "key" in a kaggle.json, 32 hex characters): KAGGLE_USERNAME + KAGGLE_KEY, sent as HTTP Basic
  - API token (starts with KGAT_, what kaggle.com -> Settings -> API -> Create New Token gives now): KAGGLE_API_TOKEN,
    sent as a Bearer token
A KGAT_ token stored in KAGGLE_KEY is sent as Basic auth, and every call fails with 401. And KaggleApi.authenticate()
never fails by itself: wrong credentials only show up as a 401 on the first real call (kernels_push, model upload...).
So kaggle_api() fixes the usual secret mistakes, then makes one cheap authenticated call and explains any 401.
"""
from __future__ import annotations

import json
import os
from typing import MutableMapping

TOKEN_PREFIX = "KGAT_"
SECRET_NAMES = ("KAGGLE_USERNAME", "KAGGLE_KEY", "KAGGLE_API_TOKEN")
METHOD_LABELS = {"ACCESS_TOKEN": "the API token in KAGGLE_API_TOKEN",
                 "LEGACY_API_KEY": "the legacy API key in KAGGLE_USERNAME + KAGGLE_KEY",
                 "OAUTH": "OAuth credentials"}

HOW_TO_FIX = (
    "Fix the GitHub secrets (repo -> Settings -> Secrets and variables -> Actions), then run the workflow again:\n"
    "  - New-style token (kaggle.com -> Settings -> API -> Create New Token; the value starts with KGAT_): store it in a "
    "secret named KAGGLE_API_TOKEN. Keep KAGGLE_USERNAME = your Kaggle username.\n"
    "  - Legacy key (a kaggle.json with \"username\" and \"key\"): KAGGLE_USERNAME = username, KAGGLE_KEY = key. "
    "A key stops working once it is expired or replaced on the Kaggle settings page: create a new one if unsure.\n"
    "  KAGGLE_USERNAME is the name in your profile URL (kaggle.com/<name>), not your email."
)


class UnauthorizedError(RuntimeError):
    """Kaggle refused the credentials; the message says what to change."""


def normalize_env(environ: MutableMapping[str, str]) -> list[str]:
    """Repair common secret mistakes in place. Returns what was changed, never the secret values themselves."""
    notes = []
    for name in SECRET_NAMES:
        if name not in environ:
            continue
        value = environ[name].strip()
        if value and value != environ[name]:
            notes.append(f"{name}: removed surrounding whitespace or newline")
        if value:
            environ[name] = value
        else:  # GitHub passes a secret that is not set as "", which kaggle would read as a real value
            del environ[name]

    key = environ.get("KAGGLE_KEY", "")
    if key.startswith("{"):
        try:
            pasted = json.loads(key)
        except ValueError:
            pasted = None
        if isinstance(pasted, dict) and str(pasted.get("key", "")).strip():
            key = environ["KAGGLE_KEY"] = str(pasted["key"]).strip()
            if not environ.get("KAGGLE_USERNAME") and str(pasted.get("username", "")).strip():
                environ["KAGGLE_USERNAME"] = str(pasted["username"]).strip()
            notes.append('KAGGLE_KEY held a whole kaggle.json: using its "key" field')

    if key.startswith(TOKEN_PREFIX):
        del environ["KAGGLE_KEY"]
        if "KAGGLE_API_TOKEN" in environ:
            notes.append("KAGGLE_KEY holds a KGAT_ token but KAGGLE_API_TOKEN is set: using KAGGLE_API_TOKEN")
        else:
            environ["KAGGLE_API_TOKEN"] = key
            notes.append("KAGGLE_KEY holds a new-style API token (KGAT_...): using it as KAGGLE_API_TOKEN")
    return notes


def _status(error: Exception):
    return getattr(getattr(error, "response", None), "status_code", None)


def http_details(error: Exception) -> tuple:
    """(HTTP status, Kaggle's explanation) from a requests HTTPError; requests' own message drops the body."""
    response = getattr(error, "response", None)
    text = str(getattr(response, "text", "") or "").strip()
    try:
        body = json.loads(text)
        if isinstance(body, dict):
            text = str(body.get("message") or body.get("error") or text)
    except ValueError:
        pass
    return _status(error), text[:1000]


def verify(api, environ: MutableMapping[str, str]) -> list[str]:
    """One cheap authenticated call. 401/403 -> UnauthorizedError with the fix; anything else propagates.
    With an API token, the token decides the account: KAGGLE_USERNAME is set (or corrected) to it. Returns notes."""
    # kagglesdk's HTTP client sends KAGGLE_API_TOKEN as a Bearer token whenever it is set, whatever authenticate()
    # recorded (it records the legacy method when the token is invalid but a username/key is found elsewhere)
    method = "ACCESS_TOKEN" if environ.get("KAGGLE_API_TOKEN") else str(api.config_values.get("auth_method", ""))
    used = METHOD_LABELS.get(method, "no usable credentials (none of KAGGLE_API_TOKEN, KAGGLE_USERNAME + KAGGLE_KEY)")
    try:
        api.kernels_list(mine=True, page_size=1)
    except Exception as e:
        if _status(e) in (401, 403):
            raise UnauthorizedError(f"Kaggle rejected the credentials (HTTP {_status(e)}) when using {used}.\n\n"
                                    + HOW_TO_FIX) from e
        raise
    who, want = str(api.config_values.get("username", "")), environ.get("KAGGLE_USERNAME", "")
    if not who or who.lower() == want.lower():
        return []
    if str(api.config_values.get("auth_method", "")) == "ACCESS_TOKEN":
        # The notebook and models can only be created under the token's own account, so use it. The wrong value is
        # not printed: GitHub masks secrets in logs anyway, and it may be a mistyped secret.
        environ["KAGGLE_USERNAME"] = who
        return [f"using the token's account '{who}' as the Kaggle username "
                + ("(KAGGLE_USERNAME is not set)" if not want else
                   "(the KAGGLE_USERNAME secret differs: correct it or delete it, it is not needed with a token)")]
    raise UnauthorizedError(f"The Kaggle credentials ({used}) belong to the account '{who}', but KAGGLE_USERNAME "
                            "names another account. Fix whichever secret is wrong.")


def no_credentials_message(environ: MutableMapping[str, str]) -> str:
    """For KaggleApi.authenticate() giving up (it prints a generic help text and calls exit(1))."""
    if environ.get("KAGGLE_API_TOKEN"):
        why = "Kaggle does not recognise the token in KAGGLE_API_TOKEN (invalid or expired)"
        if not environ.get("KAGGLE_KEY"):
            why += ", and there is no KAGGLE_KEY to fall back on"
    else:
        why = "Neither KAGGLE_API_TOKEN nor KAGGLE_USERNAME + KAGGLE_KEY is set"
    return f"Kaggle found no usable credentials: {why}.\n\n" + HOW_TO_FIX


def kaggle_api():
    """An authenticated KaggleApi whose credentials have been checked against Kaggle; stops the run if they fail."""
    from automation.common import fail
    for note in normalize_env(os.environ):
        print("Kaggle credentials:", note)
    from kaggle.api.kaggle_api_extended import KaggleApi
    api = KaggleApi()
    try:
        api.authenticate()
    except SystemExit:
        fail(no_credentials_message(os.environ))
    try:
        for note in verify(api, os.environ):
            print("::warning::Kaggle credentials: " + note)
    except UnauthorizedError as e:
        fail(str(e))
    return api
