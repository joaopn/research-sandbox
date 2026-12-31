"""A project's tab session: who gets one, and what it opens.

`POST /session/<project>` on the web interface answers with the cookie that the
project's tab addresses check. These tests send it real HTTPS requests, as the
page does, and hold that a session of a project is given for a sign-in to that
project's own container and for nothing else.

Two `sandbox` projects without agent and editor, shared by all tests. Such a
project has no web tab of its own, so one port of the first is registered as a
tab. Nothing listens on that port: a request the tab address lets through ends
in the web interface's 502, one it refuses in 401.
"""
from __future__ import annotations

import http.client
import json
import secrets
import ssl
from dataclasses import dataclass
from urllib.parse import urlsplit

import pytest

from test_lifecycle import NAME_TOKEN_BYTES, destroy, ok, research, rscore

# Where the web interface answers in the environment (.env.example's defaults).
WEBUI = f"127.0.0.1:{rscore.read_env_value('WEBUI_PORT') or '7777'}"
# The user name of every project's sign-in.
USERNAME = "research"
# The port registered as a tab: any port RS does not reserve.
TAB_PORT = 8000


@dataclass
class Answer:
    status: int
    body: bytes
    cookie: str     # the `name=value` the answer sets, "" when it sets none


@dataclass
class SignIn:
    """A project and what signs in to it."""
    name: str
    host: str
    password: str


def https(method: str, address: str, path: str, body: dict | None = None,
          headers: dict | None = None) -> Answer:
    """One request; the web interface's certificate is self-signed."""
    conn = http.client.HTTPSConnection(address, context=ssl._create_unverified_context())
    try:
        conn.request(method, path, body=None if body is None else json.dumps(body),
                     headers=headers or {})
        r = conn.getresponse()
        return Answer(r.status, r.read(),
                      (r.getheader("Set-Cookie") or "").partition(";")[0])
    finally:
        conn.close()


def ask_session(project: str, host: str, password: str) -> Answer:
    return https("POST", WEBUI, f"/session/{project}",
                 body={"host": host, "username": USERNAME, "password": password},
                 headers={"Origin": f"https://{WEBUI}", "Content-Type": "application/json"})


def assert_no_session(a: Answer) -> None:
    assert a.status != 200 and not a.cookie, f"a session was given: {a.status} {a.body!r}"


@pytest.fixture(scope="module")
def projects():
    """Two running projects, the first with one port registered as a tab."""
    names = [f"lc-tab-{which}-{secrets.token_hex(NAME_TOKEN_BYTES)}" for which in "ab"]
    try:
        for name in names:
            ok(research("project", "create", name, "--workflow", "sandbox",
                        "--disable", "code-server"), f"creating {name}")
        rscore.port_add(rscore.PortAddRequest.from_kwargs(
            project=names[0], port=TAB_PORT, label="test"))
        yield [SignIn(name, rscore.container_name_for(name), rscore.read_ssh_password(name))
               for name in names]
    finally:
        for name in names:
            destroy(name)


@pytest.fixture
def a(projects) -> SignIn:
    return projects[0]


@pytest.fixture
def b(projects) -> SignIn:
    return projects[1]


def test_own_sign_in_opens_the_projects_tabs(a):
    got = ask_session(a.name, a.host, a.password)
    assert got.status == 200 and got.cookie, f"no session: {got.status} {got.body!r}"

    tabs = json.loads(https("GET", WEBUI, f"/services/{a.name}").body)
    tab = urlsplit(tabs[f"port-{TAB_PORT}"]["origin_url"]).netloc
    assert https("GET", tab, "/").status == 401
    assert https("GET", tab, "/", headers={"Cookie": got.cookie}).status == 502


def test_another_projects_password_gives_no_session(a, b):
    assert_no_session(ask_session(a.name, a.host, b.password))


def test_another_projects_host_and_password_give_no_session(a, b):
    assert_no_session(ask_session(a.name, b.host, b.password))


def test_the_requests_host_is_not_used(a, b):
    got = ask_session(a.name, b.host, a.password)
    assert got.status == 200 and got.cookie, f"no session: {got.status} {got.body!r}"


def test_a_name_that_is_no_project_gets_no_session(a):
    assert_no_session(ask_session(f"lc-none-{secrets.token_hex(NAME_TOKEN_BYTES)}",
                                  a.host, a.password))
    # Docker finds a container under its name in any letter case; RS's project
    # names are exact.
    assert_no_session(ask_session(a.name.upper(), a.host, a.password))
