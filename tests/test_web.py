"""The web server and its API (FR-S10, FR-U1 to U7, FR-S3, FR-S13, FR-S14, FR-K4, FR-R9).

Every request goes through `App.handle`, which is pure; the one test that listens on a socket is the first one."""
import contextlib
import html
import io
import json
import os
import re
import shlex
import shutil
import stat
import threading
import unittest
import urllib.parse
import urllib.request
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from strata.device import SERIAL_COMMAND
from strata import doctor, history, journal, launch, plan, rules, runfolder, web
from strata.errors import Refused
from strata import profile as profile_module, runner
from tests.test_history import finding as history_finding
from tests.test_history import results as history_results
from tests.test_history import test_entry
from tests.test_launch import FIXTURE, FakePopen, LaunchCase
from tests.test_prepare import FakeRun
from tests.test_runner import EMULATOR_SERIAL, PRODUCTION

Reply = namedtuple("Reply", "status headers body")
RUN_ID = "run-20261210-090000"
FOLDER = "2026-12-10_09-00-00"
POSITIVE = "http://127.0.0.1"
SECURITY = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
}


def data_of(reply):
    return json.loads(reply.body.decode("utf-8"))


class Server:
    """A server class that binds nothing: `serve` calls `serve_forever` and `server_close` on it."""

    def __init__(self, address, handler):
        self.server_address = ("127.0.0.1", 5150)

    def serve_forever(self, *args):
        pass

    def server_close(self):
        pass



class WebCase(LaunchCase):
    """A server over a temp runs folder, the fake emulator and a `FakePopen`; nothing listens."""

    def setUp(self):
        super().setUp()
        self.port = 4711
        self.token = "tok" + "en-" + "abc_123"
        self.static = self.tmp / "static"
        self.static.mkdir()
        (self.static / "index.html").write_text("<!doctype html><title>Strata</title>", encoding="utf-8")
        (self.static / "app.js").write_text("console.log('strata');", encoding="utf-8")
        (self.static / "app.css").write_text("body { margin: 0 }", encoding="utf-8")
        (self.static / "notes.txt").write_text("not a page file", encoding="utf-8")
        (self.tmp / "secret.txt").write_text("outside", encoding="utf-8")
        self.web_app = self.make_app()

    def make_app(self, **env_changes):
        return web.App(str(self.runs), str(self.profile_folder), self.token, self.port, self.env(**env_changes),
                       static=self.static)

    def get(self, rest, app=None, **headers):
        return self.call("GET", rest, app=app, **headers)

    def post(self, rest, body=None, app=None, **headers):
        return self.call("POST", rest, body=body, app=app, **headers)

    def call(self, method, rest, body=None, app=None, prefix=None, raw=None, **headers):
        sent = {"Host": "127.0.0.1:%d" % self.port}
        if method == "POST":
            sent["Origin"] = "%s:%d" % (POSITIVE, self.port)
            sent["Content-Type"] = "application/json"
        sent.update({key.replace("_", "-"): value for key, value in headers.items()})
        sent = {key: value for key, value in sent.items() if value is not None}
        if raw is None:
            raw = b"" if body is None else json.dumps(body).encode("utf-8")
        path = (prefix if prefix is not None else "/" + self.token + "/") + rest
        status, answer_headers, payload = (app or self.web_app).handle(method, path, sent, raw)
        return Reply(status, answer_headers, payload)

    def make_run(self, name=FOLDER, events=(), results=None, pid=None, raw_events=None):
        folder = self.runs / name
        folder.mkdir(parents=True, exist_ok=True)
        if raw_events is not None:
            (folder / runfolder.EVENTS).write_bytes(raw_events)
        elif events:
            (folder / runfolder.EVENTS).write_text(
                "".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        if results is not None:
            runfolder.write_json(folder / runfolder.RESULTS, results)
        if pid is not None:
            runfolder.write_pid(folder, pid)
        return folder

    def finished_results(self, **changes):
        data = history_results(RUN_ID, tests=[test_entry(state="found")], findings=[history_finding()], exit_code=1,
                               **changes)
        data["folder"] = FOLDER
        data["tests"][0]["findingIds"] = ["F-0001"]
        return data

    def run_request(self, **changes):
        body = {"screens": ["Home"], "recipes": ["taps"], "events": 100, "seed": 7}
        body.update(changes)
        return body


class ListenTest(WebCase):
    def test_the_server_listens_on_127_0_0_1_only(self):
        """The one loopback test: port 0, one GET with the token answers 200, then the server is shut down."""
        seen = {}

        class OneRequest(web.ThreadingHTTPServer):
            def serve_forever(self, poll_interval=0.5):
                seen["address"] = self.server_address
                port = self.server_address[1]

                def ask():
                    with urllib.request.urlopen("http://127.0.0.1:%d/%s/" % (port, seen["token"]), timeout=10) as answer:
                        seen["status"], seen["body"] = answer.status, answer.read()

                client = threading.Thread(target=ask)
                client.start()
                self.handle_request()
                client.join(10)

        printed, errors = [], io.StringIO()
        original = web.secrets.token_urlsafe

        def remember(size):
            seen["token"] = original(size)
            return seen["token"]

        with mock.patch.object(web.secrets, "token_urlsafe", side_effect=remember) as made, \
                contextlib.redirect_stderr(errors):
            web.serve(str(self.runs), profile=str(self.profile_folder), port=0, open_browser=False,
                      server_class=OneRequest, out=printed.append, static=self.static)
        made.assert_called_once_with(24)
        self.assertEqual(seen["address"][0], "127.0.0.1")
        self.assertEqual((seen["status"], seen["body"]), (200, b"<!doctype html><title>Strata</title>"))
        address = "http://127.0.0.1:%d/%s/" % (seen["address"][1], seen["token"])
        self.assertIn(address, "".join(printed))
        self.assertNotIn(seen["token"], errors.getvalue())  # nothing is logged: a path holds the token

    def test_serve_binds_the_loopback_address_and_opens_the_browser_once(self):
        calls = {}

        class Server:
            def __init__(self, address, handler):
                calls["address"], calls["handler"] = address, handler
                self.server_address = ("127.0.0.1", 5150)

            def serve_forever(self, *args):
                calls["served"] = True

            def server_close(self):
                calls["closed"] = True

        opened, printed = [], []
        web.serve(str(self.runs), profile=str(self.profile_folder), port=0, open_browser=True, server_class=Server,
                  opener=opened.append, out=printed.append, static=self.static)
        self.assertEqual(calls["address"], ("127.0.0.1", 0))
        self.assertEqual((calls["served"], calls["closed"]), (True, True))
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].startswith("file:"))  # a private redirect file, never the token (D-B)
        self.assertRegex("".join(printed), r"http://127\.0\.0\.1:5150/\S+/\n")
        opened.clear()
        web.serve(str(self.runs), port=0, open_browser=False, server_class=Server, opener=opened.append,
                  out=printed.append, static=self.static)
        self.assertEqual(opened, [])

    def test_serve_with_json_prints_one_json_object_and_nothing_else(self):
        class Server:
            def __init__(self, address, handler):
                self.server_address = ("127.0.0.1", 5150)

            def serve_forever(self, *args):
                pass

            def server_close(self):
                pass

        printed = []
        web.serve(str(self.runs), port=0, open_browser=False, json=True, server_class=Server, out=printed.append,
                  static=self.static)
        text = "".join(printed)
        self.assertEqual(text.count("\n"), 1)
        data = json.loads(text)
        self.assertEqual(data["schema"], "strata/1")
        self.assertTrue(data["address"].startswith("http://127.0.0.1:5150/"))
        self.assertEqual(data["port"], 5150)

    def test_the_address_is_flushed_to_a_pipe_at_once(self):
        """`strata ui --json > file` must show the address while the server runs: the server never returns."""
        class Server:
            def __init__(self, address, handler):
                self.server_address = ("127.0.0.1", 5150)

            def serve_forever(self, *args):
                pass

            def server_close(self):
                pass

        class Spy(io.StringIO):
            flushed = []

            def flush(self):
                Spy.flushed.append(self.getvalue())

        spy = Spy()
        with contextlib.redirect_stdout(spy):
            web.serve(str(self.runs), port=0, open_browser=False, json=True, server_class=Server, static=self.static)
        self.assertTrue(Spy.flushed and "address" in Spy.flushed[0])

    def served_with_a_browser(self, opener):
        printed = []
        web.serve(str(self.runs), port=0, open_browser=True, server_class=Server, opener=opener, out=printed.append,
                  static=self.static)
        return "".join(printed)

    def test_the_browser_is_given_a_private_file_not_the_token(self):
        seen = {}

        def opener(url):
            path = Path(urllib.request.url2pathname(urllib.parse.urlparse(url).path))
            seen.update(url=url, path=path, text=path.read_text(encoding="utf-8"),
                        mode=stat.S_IMODE(path.stat().st_mode))

        printed = self.served_with_a_browser(opener)
        address = re.search(r"http://127\.0\.0\.1:5150/\S+/", printed).group(0)
        token = address.split("/")[3]
        self.assertTrue(seen["url"].startswith("file:"))
        self.assertNotIn(token, seen["url"])
        self.assertEqual(seen["text"].count(html.escape(address)), 2)  # the refresh and the link
        self.assertIn('http-equiv="refresh"', seen["text"])
        self.assertTrue(seen["path"].name.startswith("strata-ui-") and seen["path"].name.endswith(".html"))
        if os.name != "nt":
            self.assertEqual(seen["mode"], 0o600)
        self.assertFalse(seen["path"].exists())  # removed when the server is closed

    def test_no_redirect_file_is_left_when_the_opener_fails(self):
        seen = {}

        def opener(url):
            seen["path"] = Path(urllib.request.url2pathname(urllib.parse.urlparse(url).path))
            raise RuntimeError("no browser")

        printed = self.served_with_a_browser(opener)
        self.assertIn("http://127.0.0.1:5150/", printed)
        self.assertFalse(seen["path"].exists())

    def test_no_redirect_file_is_written_without_open_browser(self):
        with mock.patch.object(web.tempfile, "mkstemp", side_effect=AssertionError("a file was made")):
            web.serve(str(self.runs), port=0, open_browser=False, server_class=Server, out=[].append,
                      static=self.static)

    def test_a_redirect_file_that_cannot_be_written_opens_nothing_and_the_address_is_printed(self):
        opened = []
        with mock.patch.object(web.tempfile, "mkstemp", side_effect=OSError("no space")):
            printed = self.served_with_a_browser(opened.append)
        self.assertEqual(opened, [])
        self.assertIn("http://127.0.0.1:5150/", printed)

    def test_a_port_that_cannot_be_used_is_a_refusal(self):
        class Busy:
            def __init__(self, address, handler):
                raise OSError(98, "Address already in use")

        for name, port, server_class in (("in use", 5000, Busy), ("text", "x", web.ThreadingHTTPServer),
                                         ("negative", -1, web.ThreadingHTTPServer),
                                         ("too big", 70000, web.ThreadingHTTPServer),
                                         ("a flag", True, web.ThreadingHTTPServer)):
            with self.subTest(name):
                with self.assertRaises(Refused):
                    web.serve(str(self.runs), port=port, server_class=server_class, open_browser=False,
                              out=[].append, static=self.static)


class GateTest(WebCase):
    def test_requests_without_the_token_get_404(self):
        for name, prefix in (("none", "/"), ("wrong", "/wrong/"), ("prefix", "/" + self.token[:-1] + "/"),
                             ("longer", "/" + self.token + "x/"), ("no slash", "/" + self.token),
                             ("api", "/api/"), ("double slash", "//" + self.token + "/"),
                             ("absolute form", "http://127.0.0.1:%d/%s/" % (self.port, self.token)),
                             ("dots", "/../" + self.token + "/")):
            for rest in ("", "api/device", "app.js"):
                with self.subTest(name, rest=rest):
                    with mock.patch.object(doctor, "check") as check:
                        reply = self.get(rest, prefix=prefix)
                    self.assertEqual(reply.status, 404)
                    self.assertNotIn(self.token.encode(), reply.body)
                    check.assert_not_called()
        with mock.patch.object(launch, "detach") as detach:
            self.assertEqual(self.post("api/runs", self.run_request(), prefix="/wrong/").status, 404)
        detach.assert_not_called()

    def test_a_token_with_percent_escapes_is_not_the_token(self):
        escaped = "".join("%%%02x" % ord(c) for c in self.token)
        self.assertEqual(self.get("", prefix="/" + escaped + "/").status, 404)

    def test_a_foreign_host_header_is_refused(self):
        for name, host in (("other name", "evil.example:%d" % self.port), ("other port", "127.0.0.1:1"),
                           ("no port", "127.0.0.1"), ("rebound", "127.0.0.1.evil.example:%d" % self.port),
                           ("empty", ""), ("userinfo", "x@127.0.0.1:%d" % self.port),
                           ("other loopback", "127.0.0.2:%d" % self.port)):
            with self.subTest(name):
                with mock.patch.object(doctor, "check") as check:
                    reply = self.get("api/device", Host=host)
                self.assertEqual(reply.status, 403)
                check.assert_not_called()
        self.assertEqual(self.get("api/device", Host=None).status, 403)  # no Host at all
        with mock.patch.object(doctor, "check", return_value={"ok": True}):
            for host in ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port, "LocalHost:%d" % self.port):
                with self.subTest(host):
                    self.assertEqual(self.get("api/device", Host=host).status, 200)

    def test_a_post_from_another_origin_or_without_one_is_refused(self):
        origins = ("http://evil.example", "http://127.0.0.1:1", "http://127.0.0.1", "null", "", "https://127.0.0.1:%d" % self.port,
                   "http://127.0.0.1:%d/" % self.port, "http://localhost:1", None)
        for origin in origins:
            with self.subTest(origin):
                with mock.patch.object(launch, "detach") as detach:
                    reply = self.post("api/runs", self.run_request(), Origin=origin)
                self.assertEqual(reply.status, 403)
                detach.assert_not_called()
        self.assertEqual(self.popen.calls, [])
        with mock.patch.object(doctor, "check", return_value={"ok": True}):
            for origin in ("http://127.0.0.1:%d" % self.port, "http://localhost:%d" % self.port):
                with self.subTest(origin):
                    self.assertEqual(self.post("api/device/launch", {}, Origin=origin).status, 200)
        with self.subTest("a GET from another page"):
            self.assertEqual(self.get("api/recipes", Origin="http://evil.example").status, 403)

    def test_a_post_that_is_not_json_is_refused(self):
        for name, content_type in (("text", "text/plain"), ("form", "application/x-www-form-urlencoded"),
                                   ("multipart", "multipart/form-data; boundary=x"), ("none", None),
                                   ("close name", "application/jsonx"), ("xml", "application/xml")):
            with self.subTest(name):
                with mock.patch.object(launch, "detach") as detach:
                    reply = self.post("api/runs", self.run_request(), Content_Type=content_type)
                self.assertEqual(reply.status, 415)
                detach.assert_not_called()
        with mock.patch.object(doctor, "check", return_value={"ok": True}):
            self.assertEqual(self.post("api/device/launch", {}, Content_Type="application/json; charset=utf-8").status,
                             200)
            self.assertEqual(self.post("api/device/launch", {}, Content_Type="Application/JSON").status, 200)
        for name, raw in (("not json", b"{nope"), ("a list", b"[1]"), ("a number", b"7"), ("bad bytes", b"\xff\xfe"),
                          ("deep", b"[" * 60000)):
            with self.subTest(name):
                reply = self.post("api/runs", raw=raw)
                self.assertEqual(reply.status, 400)
                self.assertIn("error", data_of(reply))
        big = b'{"screens": ["' + b"a" * web.MAX_BODY + b'"]}'
        self.assertEqual(self.post("api/runs", raw=big).status, 413)
        self.assertEqual(self.popen.calls, [])

    def test_only_the_page_files_are_served_as_static(self):
        for name, kind in (("", "text/html"), ("index.html", "text/html"), ("app.js", "text/javascript"),
                           ("app.css", "text/css")):
            with self.subTest(name):
                reply = self.get(name)
                self.assertEqual(reply.status, 200)
                self.assertTrue(reply.headers["Content-Type"].startswith(kind), reply.headers["Content-Type"])
                self.assertEqual(reply.body, (self.static / (name or "index.html")).read_bytes())
        for name in ("notes.txt", "../secret.txt", "%2e%2e/secret.txt", "app.js/", "app.js%00", "app.map", "static",
                     "index.html/x", "APP.JS", "..%2fsecret.txt", "app.js%5c", "./app.js"):
            with self.subTest(name):
                self.assertEqual(self.get(name).status, 404)
        self.assertEqual(self.post("app.js", {}).status, 405)
        self.assertEqual(self.call("DELETE", "app.js").status, 405)
        self.assertEqual(self.call("HEAD", "app.js").status, 405)
        self.assertEqual(self.call("PUT", "api/runs", body={}).status, 405)

    def test_a_page_file_that_is_a_link_or_missing_is_not_served(self):
        (self.static / "app.js").unlink()
        try:
            os.symlink(str(self.tmp / "secret.txt"), str(self.static / "app.js"))
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        self.assertEqual(self.get("app.js").status, 404)
        self.assertEqual(self.get("app.css").status, 200)
        (self.static / "app.css").unlink()
        self.assertEqual(self.get("app.css").status, 404)

    def test_security_headers_are_set(self):
        replies = [self.get(""), self.get("app.js"), self.get("nope"), self.get("", prefix="/x/"),
                   self.get("api/recipes"), self.get("api/device", Host="evil.example"),
                   self.post("api/runs", raw=b"{", Origin=None), self.post("api/runs", raw=b"{"),
                   self.get("api/runs/nosuch"), self.call("DELETE", "api/runs")]
        with mock.patch.object(doctor, "check", side_effect=RuntimeError("boom")):
            replies.append(self.get("api/device"))
        self.assertEqual({reply.status for reply in replies} >= {200, 400, 403, 404, 405, 500}, True)
        for reply in replies:
            with self.subTest(status=reply.status):
                for key, value in SECURITY.items():
                    self.assertEqual(reply.headers.get(key), value)
                self.assertFalse([k for k in reply.headers if k.lower().startswith("access-control")])

    def test_a_failure_inside_a_route_is_a_500_without_a_trace_or_the_token(self):
        home = os.path.expanduser("~")
        with mock.patch.object(doctor, "check", side_effect=RuntimeError("cannot read %s/x" % home)):
            reply = self.get("api/device")
        self.assertEqual(reply.status, 500)
        text = reply.body.decode("utf-8")
        self.assertIn("RuntimeError", text)
        self.assertNotIn("Traceback", text)
        self.assertNotIn(self.token, text)
        if len(home) > 1:
            self.assertNotIn(home, text)

    def test_unknown_routes_are_404_and_a_wrong_method_is_405(self):
        for rest in ("api", "api/", "api/nosuch", "api/runs/", "api/runs/x/y", "api/device/launch/x", "x/api/device"):
            with self.subTest(rest):
                self.assertEqual(self.get(rest).status, 404)
        self.assertEqual(self.post("api/device", {}).status, 405)
        self.assertEqual(self.get("api/device/launch").status, 405)
        self.assertEqual(self.get("api/estimate").status, 405)


class DeviceTest(WebCase):
    def test_the_device_panel_is_the_doctor_result(self):
        answer = {"checks": [{"id": "adb", "state": "ok", "title": "adb"}], "device": None, "app": None,
                  "backend": None, "pending": [], "ok": True}
        with mock.patch.object(doctor, "check", return_value=answer) as check:
            reply = self.get("api/device")
        self.assertEqual((reply.status, data_of(reply)), (200, answer))
        self.assertIn("application/json", reply.headers["Content-Type"])
        self.assertEqual(check.call_args.args[0], str(self.profile_folder))
        self.assertIs(check.call_args.kwargs.get("launch", False), False)
        self.assertEqual(check.call_args.kwargs["lock_folder"], self.locks)
        self.assertEqual(check.call_args.kwargs["journal_folder"], self.journal)
        with mock.patch.object(doctor, "check", return_value=answer) as check:
            reply = self.post("api/device/launch", {})
        self.assertEqual((reply.status, data_of(reply)), (200, answer))
        self.assertIs(check.call_args.kwargs["launch"], True)
        self.assertEqual(self.popen.calls, [])

    def test_a_device_refusal_is_a_409_with_its_reason(self):
        with mock.patch.object(doctor, "check", side_effect=Refused("No profile named \"x\".")):
            reply = self.get("api/device")
        self.assertEqual(reply.status, 409)
        self.assertEqual(data_of(reply), {"error": "No profile named \"x\".", "exitCode": 2})

    def test_the_real_doctor_reads_the_fake_emulator(self):
        reply = self.get("api/device")
        self.assertEqual(reply.status, 200)
        data = data_of(reply)
        self.assertIn("checks", data)
        self.assertEqual(self.out, [])  # the server prints nothing

    def test_screens_and_recipes_are_listed(self):
        everything = data_of(self.get("api/screens"))["screens"]
        self.assertTrue(everything)
        found = data_of(self.get("api/screens?q=Home"))["screens"]
        self.assertTrue(found and len(found) <= len(everything))
        self.assertTrue(all("home" in json.dumps(s).lower() for s in found))
        self.assertEqual(data_of(self.get("api/screens?q=" + "x" * 500))["screens"], [])
        names = {r["name"] for r in data_of(self.get("api/recipes"))["recipes"]}
        self.assertIn("taps", names)
        self.assertIn("sweep", names)


class RunsTest(WebCase):
    def test_starting_a_run_detaches_with_the_command_line_options(self):
        body = self.run_request(maxMinutes=3, noCaptures=True, skipRefused=True)
        app = self.make_app(alive=lambda pid: True)
        reply = self.post("api/runs", body, app=app)
        self.assertEqual(reply.status, 200, reply.body)
        started = data_of(reply)
        self.assertEqual(list(started), ["runId"])
        self.assertEqual(len(self.popen.calls), 1)
        argv, options = self.popen.calls[0]
        self.assertEqual(argv[1:5], ["-m", "strata", "run", "--from-request"])
        given = self.popen.requests[0]["options"]
        self.assertEqual(given["screens"], ["Home"])
        self.assertEqual(given["recipes"], ["taps"])
        self.assertEqual((given["events"], given["seed"], given["max_minutes"]), (100, 7, 3))
        self.assertEqual((given["no_captures"], given["skip_refused"]), (True, True))
        self.assertEqual((given["yes"], given["allow_production_backend"], given["dry_run"], given["detach"]),
                         (False, False, False, False))
        self.assertEqual(given["runs"], str(self.runs))
        self.assertEqual(given["profile"], str(self.profile_folder))
        self.assertEqual(runfolder.run_id_of(Path(given["from_request"]).name), started["runId"])
        self.assertEqual(self.popen.requests[0]["tests"][0]["seed"], 7)
        self.assertEqual(self.out, [])
        self.assertIn(started["runId"], [r["runId"] for r in data_of(self.get("api/runs", app=app))["running"]])

    def test_the_person_is_never_asked_and_yes_is_not_a_request_key(self):
        for key, value in (("yes", True), ("detach", False), ("from_request", "/x"), ("dry_run", True), ("runs", "/x"),
                           ("profile", "/x"), ("device", "emulator-5554"), ("plan", "two-tests"), ("replay", {}),
                           ("json", False), ("interactive", True), ("allow_production_backend", True),
                           ("no_captures", True)):
            with self.subTest(key):
                reply = self.post("api/runs", self.run_request(**{key: value}))
                self.assertEqual(reply.status, 400)
                self.assertIn(key, data_of(reply)["error"])
        self.assertEqual(self.popen.calls, [])
        self.assertFalse(self.runs.exists())
        asked = []
        self.fake_run = FakeRun()  # a real phone: the server must not call `input`
        with mock.patch("builtins.input", side_effect=lambda *a: asked.append(a) or "y"):
            self.assertEqual(self.post("api/runs", self.run_request(), app=self.make_app(interactive=True)).status, 409)
        self.assertEqual(asked, [])

    def test_the_request_values_are_checked_before_anything_is_read(self):
        bad = {"screens": "Home", "recipes": [5], "events": "100", "seed": True, "maxMinutes": "3",
               "noCaptures": 1, "skipRefused": "yes", "allowProductionBackend": "true", "allowProductionTaps": "true", "consent": "yes",
               "events ": 3}
        for key, value in bad.items():
            with self.subTest(key):
                self.assertEqual(self.post("api/runs", self.run_request(**{key: value})).status, 400)
        too_many = ["Home"] * 1000
        self.assertEqual(self.post("api/runs", self.run_request(screens=too_many)).status, 400)
        self.assertEqual(self.popen.calls, [])
        self.assertEqual(self.fake_run.calls, [])

    def test_a_production_acknowledgement_from_the_page_reaches_the_child_only_as_true(self):
        reply = self.post("api/runs", self.run_request(allowProductionBackend=True))
        self.assertEqual(reply.status, 200, reply.body)
        self.assertIs(self.popen.requests[0]["options"]["allow_production_backend"], True)
        self.assertIs(self.popen.requests[0]["options"]["yes"], False)

    def test_a_taps_opt_in_from_the_page_reaches_the_child_only_as_true(self):  # D3
        reply = self.post("api/runs", self.run_request(allowProductionBackend=True, allowProductionTaps=True))
        self.assertEqual(reply.status, 200, reply.body)
        options = self.popen.requests[0]["options"]
        self.assertIs(options["allow_production_taps"], True)
        self.assertIs(options["yes"], False)

    def test_a_refused_run_answers_409_with_the_reason(self):
        reply = self.post("api/runs", self.run_request(recipes=["nosuch"]))
        self.assertEqual(reply.status, 409)
        data = data_of(reply)
        self.assertEqual(data["exitCode"], 2)
        self.assertIn("nosuch", data["error"])
        self.assertEqual(self.popen.calls, [])
        self.assertFalse(self.runs.exists())
        empty = self.post("api/runs", self.run_request(screens=[]))
        self.assertEqual(empty.status, 409)
        self.assertIn("screen", data_of(empty)["error"])

    def test_a_run_for_a_device_a_live_run_holds_is_refused_naming_that_run(self):
        from strata.lock import DeviceLock
        DeviceLock(EMULATOR_SERIAL, "run-x", self.locks, alive=lambda pid: True).acquire()
        app = self.make_app(alive=lambda pid: True)
        reply = self.post("api/runs", self.run_request(), app=app)
        self.assertEqual(reply.status, 409)
        self.assertIn("run-x", data_of(reply)["error"])
        self.assertEqual(self.popen.calls, [])

    def test_a_real_phone_asks_for_consent_once_through_the_page(self):
        self.fake_run = FakeRun()  # a real phone
        app = self.make_app()
        reply = self.post("api/runs", self.run_request(), app=app)
        self.assertEqual(reply.status, 409)
        data = data_of(reply)
        self.assertEqual(list(data), ["consentNeeded"])
        self.assertTrue(data["consentNeeded"])
        self.assertTrue(all(isinstance(key, str) for key in data["consentNeeded"]))
        self.assertEqual(self.popen.calls, [])
        self.assertFalse(self.consent.exists())  # nothing is recorded without the person's yes
        for wrong in ("yes", 1, None, "true"):
            with self.subTest(wrong):
                self.assertEqual(self.post("api/runs", self.run_request(consent=wrong), app=app).status, 400)
        self.assertFalse(self.consent.exists())
        again = self.post("api/runs", self.run_request(consent=False), app=app)
        self.assertEqual((again.status, data_of(again)["consentNeeded"]), (409, data["consentNeeded"]))
        reply = self.post("api/runs", self.run_request(consent=True), app=app)
        self.assertEqual(reply.status, 200, reply.body)
        self.assertEqual(len(self.popen.calls), 1)
        recorded = [json.loads(p.read_text(encoding="utf-8")) for p in self.consent.iterdir()]
        self.assertEqual([r["settings"] for r in recorded], [sorted(data["consentNeeded"])])
        self.assertFalse(rules.consent_needed(recorded[0]["serial"], False, self.consent, data["consentNeeded"]))
        self.assertIs(self.popen.requests[0]["options"]["yes"], False)  # the child is not given --yes
        second = self.post("api/runs", self.run_request(), app=app)  # remembered: no second question
        self.assertEqual(second.status, 200, second.body)
        self.assertEqual(len(self.popen.calls), 2)

    def test_consent_from_the_page_records_nothing_on_an_emulator(self):
        reply = self.post("api/runs", self.run_request(consent=True))
        self.assertEqual(reply.status, 200, reply.body)
        self.assertFalse(self.consent.exists())

    def test_a_replay_is_started_detached_and_asks_for_nothing_more(self):
        shutil.copytree(FIXTURE, self.runs)  # the server builds the replayed test to know what it changes
        outcome = SimpleNamespace(exit_code=0, run_id="run-20261211-100000", folder=self.runs / "x")
        with mock.patch.object(launch, "replay", return_value=outcome) as replay:
            reply = self.post("api/replay", {"run": RUN_ID, "target": "F-0001", "untilFirst": True})
        self.assertEqual((reply.status, data_of(reply)), (200, {"runId": "run-20261211-100000"}))
        options = replay.call_args.args[0]
        self.assertEqual(options.replay, {"target": "F-0001", "run": RUN_ID, "untilFirst": True})
        self.assertIs(options.detach, True)
        self.assertEqual((options.yes, options.allow_production_backend, options.runs, options.profile),
                         (False, False, str(self.runs), str(self.profile_folder)))
        self.assertFalse(replay.call_args.args[1].interactive)
        for name, body in (("no run", {"target": "F-0001"}), ("target", {"run": RUN_ID, "target": "F-1; ls"}),
                           ("run type", {"run": 5, "target": "F-0001"}), ("extra", {"run": RUN_ID, "target": "t1",
                                                                                  "yes": True}),
                           ("flag", {"run": RUN_ID, "target": "t1", "untilFirst": "yes"})):
            with self.subTest(name):
                with mock.patch.object(launch, "replay") as replay:
                    self.assertEqual(self.post("api/replay", body).status, 400)
                replay.assert_not_called()
        with mock.patch.object(launch, "replay", return_value=SimpleNamespace(exit_code=2, run_id=None, folder=None)):
            reply = self.post("api/replay", {"run": RUN_ID, "target": "t1", "untilFirst": False})
        self.assertEqual(reply.status, 409)
        self.assertEqual(data_of(reply)["exitCode"], 2)

    def test_a_replay_on_a_real_phone_asks_for_consent_through_the_page_too(self):
        shutil.copytree(FIXTURE, self.runs)
        self.recent("https://stg.etisalat.eg/a")
        self.fake_run = FakeRun()  # a real phone
        app = self.make_app()
        body = {"run": RUN_ID, "target": "F-0001", "untilFirst": False}
        reply = self.post("api/replay", body, app=app)
        self.assertEqual(reply.status, 409)
        data = data_of(reply)
        self.assertEqual(list(data), ["consentNeeded"])
        self.assertTrue(data["consentNeeded"])
        self.assertEqual(self.popen.calls, [])
        self.assertFalse(self.consent.exists())
        for wrong in ("yes", 1, None, "true"):
            with self.subTest(wrong):
                self.assertEqual(self.post("api/replay", dict(body, consent=wrong), app=app).status, 400)
        self.assertEqual(self.post("api/replay", dict(body, yes=True), app=app).status, 400)
        self.assertEqual(self.post("api/replay", dict(body, consent=False), app=app).status, 409)
        reply = self.post("api/replay", dict(body, consent=True), app=app)
        self.assertEqual(reply.status, 200, reply.body)
        self.assertEqual(len(self.popen.calls), 1)
        recorded = [json.loads(p.read_text(encoding="utf-8")) for p in self.consent.iterdir()]
        self.assertEqual([r["settings"] for r in recorded], [sorted(data["consentNeeded"])])
        self.assertIs(self.popen.requests[0]["options"]["yes"], False)
        self.assertEqual(self.post("api/replay", body, app=app).status, 200)  # remembered

    def test_the_estimate_is_a_dry_run_that_changes_nothing(self):
        self.recent("https://stg.etisalat.eg/a")
        reply = self.post("api/estimate", self.run_request())
        self.assertEqual(reply.status, 200, reply.body)
        data = data_of(reply)
        self.assertEqual(data["estimate"]["seconds"] > 0, True)
        self.assertEqual([t["screen"] for t in data["tests"]], ["Home"])
        self.assertEqual(data["backend"]["class"], "test")
        self.assertEqual(self.popen.calls, [])
        self.assertFalse(self.runs.exists())
        self.assertFalse([c for c in self.device.log if c.startswith(("am ", "settings put", "monkey", "input"))])
        self.recent(PRODUCTION)
        refused = self.post("api/estimate", self.run_request())
        self.assertEqual(refused.status, 409)
        self.assertIn("production", data_of(refused)["error"])


class RunFilesTest(WebCase):
    def running(self, name=FOLDER, pid=None, events=()):
        return self.make_run(name, events=events or [{"type": "run-started", "runId": RUN_ID, "tests": 1}],
                             pid=os.getpid() if pid is None else pid)

    def test_events_are_given_from_an_index(self):
        events = [{"type": "run-started", "runId": RUN_ID, "tests": 1}, {"type": "test-started", "test": "t1"},
                  {"type": "burst", "test": "t1", "burst": 1}]
        self.make_run(events=events, pid=os.getpid())
        everything = data_of(self.get("api/runs/%s/events?from=0" % RUN_ID))
        sizes = [len(line) for line in (self.runs / FOLDER / runfolder.EVENTS).read_bytes().splitlines(True)]
        end = sum(sizes)
        self.assertEqual(everything, {"events": events, "next": end})
        self.assertEqual(data_of(self.get("api/runs/%s/events" % RUN_ID)), everything)
        self.assertEqual(data_of(self.get("api/runs/%s/events?from=%d" % (RUN_ID, sum(sizes[:2])))), {"events": events[2:], "next": end})
        self.assertEqual(data_of(self.get("api/runs/%s/events?from=%d" % (RUN_ID, end))), {"events": [], "next": end})
        with (self.runs / FOLDER / runfolder.EVENTS).open("ab") as handle:
            handle.write(b'{"type": "burst", "test": "t1", "bu')  # the line the run is writing right now
        self.assertEqual(data_of(self.get("api/runs/%s/events?from=%d" % (RUN_ID, end))), {"events": [], "next": end})
        for bad in ("from=-1", "from=x", "from=1.5", "from=", "from=99999999999999999999", "from=1&from=2"):
            with self.subTest(bad):
                self.assertEqual(self.get("api/runs/%s/events?%s" % (RUN_ID, bad)).status, 400)
        self.assertEqual(self.get("api/runs/%s/events?from=0" % "run-20250101-000000").status, 404)
        self.assertEqual(self.get("api/runs/latest/events").status, 200)

    def test_a_run_in_progress_reads_as_running_with_its_results(self):
        self.running()
        data = data_of(self.get("api/runs/%s" % RUN_ID))
        self.assertEqual(data["status"]["status"], "running")
        self.assertEqual(data["status"]["runId"], RUN_ID)
        self.assertIsNone(data["results"])
        self.make_run(results=self.finished_results())
        data = data_of(self.get("api/runs/%s" % RUN_ID))
        self.assertEqual(data["status"]["status"], "completed")
        self.assertEqual(data["results"]["runId"], RUN_ID)

    def test_a_finding_replay_command_is_rebuilt_never_taken_from_the_file(self):
        results = self.finished_results()
        results["findings"][0]["replay"] = {"command": "strata replay F-0001; rm -rf ~", "class": "same-input"}
        results["findings"].append({"id": "F-0002; ls", "kind": "crash", "replay": {"command": "x"}})
        self.make_run(results=results)
        findings = data_of(self.get("api/runs/%s" % RUN_ID))["results"]["findings"]
        self.assertEqual(findings[0]["replay"]["command"],
                         "strata replay F-0001 --run %s --until-first --runs %s" % (RUN_ID, shlex.quote(
                             os.path.abspath(str(self.runs)))))
        self.assertEqual(findings[0]["replay"]["class"], "same-input")
        self.assertIsNone(findings[1]["replay"]["command"])
        self.assertTrue(findings[1]["replay"]["commandNote"])

    def test_a_run_that_is_not_there_is_404_and_its_name_never_leaves_the_folder(self):
        for ref in ("nosuch", "..", "%2e%2e", "run-20261210-090000%00", "x" * 500, "%2e%2e%2fsecret", "latest"):
            with self.subTest(ref):
                self.assertEqual(self.get("api/runs/" + ref).status, 404)
                self.assertEqual(self.get("api/runs/%s/report" % ref).status, 404)
                self.assertEqual(self.post("api/runs/%s/stop" % ref, {}).status, 404)

    def test_stop_twice(self):
        folder = self.running()
        first = self.post("api/runs/%s/stop" % RUN_ID, {})
        self.assertEqual(first.status, 200, first.body)
        self.assertEqual((data_of(first)["runId"], data_of(first)["level"]), (RUN_ID, 1))
        self.assertEqual(runfolder.stop_level(folder), 1)
        second = self.post("api/runs/%s/stop" % RUN_ID, {})
        self.assertEqual(data_of(second)["level"], 2)
        self.assertEqual(runfolder.stop_level(folder), 2)
        self.assertEqual(self.get("api/runs/%s" % RUN_ID).status, 200)
        done = self.make_run("2026-12-09_09-00-00", results=self.finished_results(), pid=os.getpid())
        done_id = "run-20261209-090000"
        reply = self.post("api/runs/%s/stop" % done_id, {})
        self.assertEqual(reply.status, 409)
        self.assertIn("already ended", data_of(reply)["error"])
        self.assertEqual(runfolder.stop_level(done), 0)

    def test_a_finished_child_is_reaped_before_its_status_is_read(self):
        class Child:
            def __init__(self, code=None, error=None):
                self.pid, self.code, self.error, self.polls = 4000, code, error, 0

            def poll(self):
                self.polls += 1
                if self.error:
                    raise self.error
                return self.code

        children = [Child(), Child(0), Child(None), Child(error=OSError("gone"))]
        queue = list(children)
        app = self.make_app(popen=lambda argv, **options: queue.pop(0))
        for _ in children:
            kept = app.env.popen(["x"], stdout=None)
            self.assertIs(kept, children[len(children) - len(queue) - 1])
        self.assertEqual(app.children, children)
        self.assertEqual([c.polls for c in children], [0, 0, 0, 0])
        reply = self.get("api/runs", app=app)
        self.assertEqual(reply.status, 200)
        self.assertEqual([c.polls for c in children], [1, 1, 1, 1])  # each kept child is polled once
        self.assertEqual(app.children, [children[0], children[2]])  # a return code, or a poll that fails, drops it
        self.get("api/runs/nosuch", app=app)
        self.assertEqual([c.polls for c in children], [2, 1, 2, 1])
        self.running()
        self.post("api/runs/%s/stop" % RUN_ID, {}, app=app)
        self.assertEqual([c.polls for c in children], [3, 1, 3, 1])
        children[0].code = 3
        self.get("api/runs", app=app)
        self.assertEqual(app.children, [children[2]])

    def test_the_server_keeps_the_children_it_starts_through_launch(self):
        app = self.make_app()
        reply = self.post("api/runs", self.run_request(), app=app)
        self.assertEqual(reply.status, 200, reply.body)
        self.assertEqual(len(app.children), 1)
        self.assertEqual(app.children[0].pid, 4242)

    def test_the_runs_list_has_the_index_and_the_folders_still_running(self):
        finished = self.finished_results()
        self.make_run(results=finished)
        history.update(self.runs, finished)
        self.running("2026-12-11_10-00-00")
        self.make_run("2026-12-12_10-00-00", results=self.finished_results(), pid=None)  # ended, not indexed
        data = data_of(self.get("api/runs"))
        self.assertEqual([r["runId"] for r in data["runs"]], [RUN_ID])
        self.assertEqual([r["runId"] for r in data["running"]], ["run-20261211-100000"])
        self.assertEqual(data["running"][0]["status"], "running")

    def test_a_run_whose_results_could_not_be_read_once_is_read_the_next_time(self):
        """A finished file never changes again, so an answer kept from a failed read would stay for ever."""
        self.make_run(results=self.finished_results(), pid=None)
        with mock.patch.object(web.runfolder, "read_json", side_effect=Refused("results.json cannot be read: in use")):
            self.assertIsNone(data_of(self.get("api/runs/%s" % RUN_ID))["results"])
        reply = self.get("api/runs/%s" % RUN_ID)
        self.assertEqual(reply.status, 200)
        self.assertEqual(data_of(reply)["results"]["runId"], RUN_ID)
        self.assertEqual(self.get("api/runs/%s/report" % RUN_ID).status, 200)

    def test_a_damaged_index_still_lists_the_running_runs(self):
        self.running()
        self.runs.mkdir(exist_ok=True)
        (self.runs / history.INDEX).write_text("{nope", encoding="utf-8")
        reply = self.get("api/runs")
        self.assertEqual(reply.status, 200)
        data = data_of(reply)
        self.assertEqual(data["runs"], [])
        self.assertEqual(len(data["running"]), 1)
        self.assertTrue(data["note"])

    def test_report_findings_and_history_are_served(self):
        results = self.finished_results()
        self.make_run(results=results)
        history.update(self.runs, results)
        full = self.get("api/runs/%s/report" % RUN_ID)
        self.assertEqual(full.status, 200)
        self.assertTrue(full.headers["Content-Type"].startswith("text/html"))
        self.assertIn(RUN_ID, full.body.decode("utf-8"))
        shareable = self.get("api/runs/%s/report?shareable=1" % RUN_ID)
        self.assertEqual(shareable.status, 200)
        self.assertIn("shareable", shareable.body.decode("utf-8").lower())
        self.assertNotEqual(full.body, shareable.body)
        self.assertEqual(self.get("api/runs/%s/report?shareable=2" % RUN_ID).status, 400)
        self.assertFalse((self.runs / FOLDER / "report.html").exists())  # reading a report never writes one
        rows = data_of(self.get("api/findings"))["findings"]
        self.assertEqual(rows, history.finding_states(history.load(self.runs)))
        self.assertEqual(rows[0]["state"], "new")
        self.assertEqual(data_of(self.get("api/findings"))["findings"][0]["kind"], "crash")
        self.make_run("2026-12-11_10-00-00")
        self.assertEqual(self.get("api/runs/run-20261211-100000/report").status, 404)  # no results yet

    def evidence_run(self):
        folder = self.make_run(results=self.finished_results(), pid=None)
        evidence = folder / "tests" / "t1" / "evidence"
        evidence.mkdir(parents=True)
        (evidence / "F-0001.png").write_bytes(b"\x89PNG fake")
        (evidence / "F-0001.ui.xml").write_text("<hierarchy/>", encoding="utf-8")
        (folder / "tests" / "t1" / "manifest.json").write_text("{}", encoding="utf-8")
        return folder

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no named pipes here")
    def test_a_pipe_named_like_evidence_never_blocks_a_thread(self):
        folder = self.evidence_run()
        fifo = folder / "tests" / "t1" / "evidence" / "F-0006.png"
        os.mkfifo(str(fifo))
        answers = []
        worker = threading.Thread(
            target=lambda: answers.append(self.get("api/runs/%s/files/tests/t1/evidence/F-0006.png" % RUN_ID)),
            daemon=True)
        worker.start()
        worker.join(5)
        if worker.is_alive():  # let the stuck thread go, then fail
            try:
                os.close(os.open(str(fifo), os.O_WRONLY | os.O_NONBLOCK))
            except OSError:
                pass
            worker.join(5)
            self.fail("a pipe named like an evidence file blocked the request")
        self.assertEqual(answers[0].status, 404)

    def report_run(self):
        folder = self.evidence_run()
        results = self.finished_results()
        results["findings"][0]["evidence"] = {
            "capture": {"state": "kept", "file": "evidence/F-0001.png", "offsetS": 1, "screen": "Home"},
            "uiDump": {"state": "kept", "file": "evidence/F-0001.ui.xml"}, "log": ["E/x boom"], "logOmitted": 0}
        runfolder.write_json(folder / runfolder.RESULTS, results)
        return folder

    def test_the_report_is_served_under_its_own_narrow_policy(self):
        self.report_run()
        policy = ("default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; "
                  "frame-ancestors 'none'; sandbox")
        self.assertEqual(web.REPORT_POLICY, policy)
        for rest in ("api/runs/%s/report" % RUN_ID, "api/runs/%s/report?shareable=1" % RUN_ID):
            with self.subTest(rest):
                reply = self.get(rest)
                self.assertEqual(reply.status, 200)
                self.assertEqual(reply.headers["Content-Security-Policy"], policy)
                for key in ("Cache-Control", "X-Content-Type-Options", "Referrer-Policy"):
                    self.assertEqual(reply.headers[key], SECURITY[key])
        for name, reply in (("the run", self.get("api/runs/%s" % RUN_ID)),
                            ("an evidence file", self.get("api/runs/%s/tests/t1/evidence/F-0001.png" % RUN_ID)),
                            ("a report that is not there", self.get("api/runs/nosuch/report")),
                            ("a refused report", self.get("api/runs/%s/report?shareable=2" % RUN_ID))):
            with self.subTest(name):
                self.assertEqual(reply.headers["Content-Security-Policy"], SECURITY["Content-Security-Policy"])

    def test_the_report_needs_nothing_its_policy_forbids(self):
        self.report_run()
        for shareable in ("0", "1"):
            with self.subTest(shareable):
                text = self.get("api/runs/%s/report?shareable=%s" % (RUN_ID, shareable)).body.decode("utf-8").lower()
                self.assertIn("f-0001", text)
                for forbidden in ("<script", "<img", "<iframe", "data:", "url("):
                    self.assertNotIn(forbidden, text)
                self.assertIsNone(re.search(r"<[^>]* on[a-z]+=", text))

    def test_evidence_links_in_the_served_report_open_the_file(self):
        self.report_run()
        base = "/%s/api/runs/%s/report" % (self.token, RUN_ID)
        text = self.get("api/runs/%s/report" % RUN_ID).body.decode("utf-8")
        links = [html.unescape(h) for h in re.findall(r'href="(tests/[^"]+)"', text)]
        self.assertTrue(links)
        kinds = set()
        for link in links:
            with self.subTest(link):
                joined = urllib.parse.urljoin(base, link)
                reply = self.get(joined[len("/%s/" % self.token):])
                self.assertEqual(reply.status, 200)
                kinds.add(reply.headers["Content-Type"].split(";")[0])
        self.assertEqual(kinds, {"image/png", "text/plain"})
        for rest in ("tests/t1/../../x", "tests/t1/%2e%2e/%2e%2e/x", "tests/t1/manifest.json",
                     "tests/t1/evidence/../manifest.json"):
            with self.subTest(rest):
                self.assertEqual(self.get("api/runs/%s/%s" % (RUN_ID, rest)).status, 404)

    def test_every_request_reaps_before_it_reads_a_lock(self):
        """A child that ended and was not waited for reads alive: restore would be refused as busy (R2)."""
        from strata.lock import DeviceLock

        class Child:
            reaped, polls = False, 0

            def poll(self):
                self.polls += 1
                self.reaped = True
                return 0

        child = Child()
        app = self.make_app(popen=lambda *a, **k: child, alive=lambda pid: not child.reaped)
        app.env.popen(["x"])
        DeviceLock(EMULATOR_SERIAL, "run-x", self.locks, alive=lambda pid: True).acquire()
        reply = self.post("api/restore", {}, app=app)
        self.assertEqual(reply.status, 200, reply.body)  # the dead run's lock was taken over
        self.assertEqual(child.polls, 1)
        self.assertEqual(app.children, [])
        for rest in ("api/recipes", "api/device", "app.js", "api/plans", ""):
            with self.subTest(rest):
                again = Child()
                other = self.make_app(popen=lambda *a, **k: again)
                other.env.popen(["x"])
                with mock.patch.object(doctor, "check", return_value={"ok": True}):
                    self.get(rest, app=other)
                self.assertEqual(again.polls, 1)
        wrong = Child()
        other = self.make_app(popen=lambda *a, **k: wrong)
        other.env.popen(["x"])
        self.get("api/recipes", app=other, prefix="/wrong/")
        self.get("api/recipes", app=other, Host="evil.example")
        self.assertEqual(wrong.polls, 0)  # nothing is done for a request that fails the token or Host check

    def test_evidence_is_served_with_its_type(self):
        self.evidence_run()
        png = self.get("api/runs/%s/files/tests/t1/evidence/F-0001.png" % RUN_ID)
        self.assertEqual((png.status, png.body), (200, b"\x89PNG fake"))
        self.assertEqual(png.headers["Content-Type"], "image/png")
        xml = self.get("api/runs/%s/files/tests/t1/evidence/F-0001.ui.xml" % RUN_ID)
        self.assertEqual((xml.status, xml.body), (200, b"<hierarchy/>"))
        self.assertTrue(xml.headers["Content-Type"].startswith("text/plain"))
        self.assertEqual(png.headers["X-Content-Type-Options"], "nosniff")

    def test_evidence_outside_the_run_folder_is_refused(self):
        folder = self.evidence_run()
        (self.tmp / "other").mkdir()
        (self.tmp / "other" / "F-0002.png").write_bytes(b"leak")
        evidence = folder / "tests" / "t1" / "evidence"
        base = "api/runs/%s/files/" % RUN_ID
        paths = ["tests/t1/manifest.json", "results.json", "tests/t1/evidence/../manifest.json",
                 "tests/t1/evidence/%2e%2e/manifest.json", "tests/t1/evidence/..%2fmanifest.json",
                 "tests/t1/evidence/", "tests/t1/evidence", "tests/t1/evidence/nosuch.png",
                 "tests/t1/evidence/F-0001.png/", "tests/t1/evidence/F-0001.png%00.txt",
                 "tests/t1/evidence/F-0001.txt", "tests/t1/evidence/%5c..%5cmanifest.json",
                 "tests/t1/evidence/C:/x.png", "tests/t1/evidence/F-0001.png:stream",
                 "/etc/passwd", "%2fetc%2fpasswd", "C:/Windows/win.ini", "tests/t1/evidence//F-0001.png",
                 "../../../secret.txt", "tests/../../secret.txt", "tests/tx/evidence/F-0001.png",
                 "tests/t1/evidence/.png", "strata.log", "", "tests/t1/bursts/b001.mks"]
        for path in paths:
            with self.subTest(path):
                self.assertEqual(self.get(base + path).status, 404)
        self.assertEqual(self.get(base + "tests/t1/evidence/F-0001.png").status, 200)
        try:
            os.symlink(str(self.tmp / "secret.txt"), str(evidence / "F-0003.png"))
            os.symlink(str(folder / "tests" / "t1" / "manifest.json"), str(evidence / "F-0004.png"))
            os.symlink(str(self.tmp / "other"), str(folder / "tests" / "t2"))
            os.symlink(str(self.tmp / "other"), str(folder / "tests" / "t3"))
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        (self.tmp / "other" / "evidence").mkdir()
        (self.tmp / "other" / "evidence" / "F-0002.png").write_bytes(b"leak")
        for path in ("tests/t1/evidence/F-0003.png", "tests/t1/evidence/F-0004.png",  # a link out, a link inside
                     "tests/t2/evidence/F-0002.png", "tests/t3/evidence/F-0002.png"):
            with self.subTest(path):
                reply = self.get(base + path)
                self.assertEqual(reply.status, 404)
                self.assertNotIn(b"outside", reply.body)
                self.assertNotIn(b"leak", reply.body)
        linked = self.make_run("2026-12-14_10-00-00")
        (linked / "tests" / "t1").mkdir(parents=True)
        os.symlink(str(self.tmp / "other" / "evidence"), str(linked / "tests" / "t1" / "evidence"))  # the folder is a link
        self.assertEqual(self.get("api/runs/run-20261214-100000/files/tests/t1/evidence/F-0002.png").status, 404)
        inside = self.make_run("2026-12-15_10-00-00")  # a link that stays inside the test folder is no better
        (inside / "tests" / "t1" / "bursts").mkdir(parents=True)
        (inside / "tests" / "t1" / "bursts" / "F-0005.png").write_bytes(b"inside")
        os.symlink(str(inside / "tests" / "t1" / "bursts"), str(inside / "tests" / "t1" / "evidence"))
        self.assertEqual(self.get("api/runs/run-20261215-100000/files/tests/t1/evidence/F-0005.png").status, 404)

    def test_a_run_folder_that_is_a_link_is_not_a_run(self):
        self.evidence_run()
        try:
            os.symlink(str(self.runs / FOLDER), str(self.runs / "2026-12-13_10-00-00"))
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        self.assertEqual(self.get("api/runs/run-20261213-100000").status, 404)

    def test_a_huge_evidence_file_is_not_read(self):
        folder = self.evidence_run()
        with mock.patch.object(web, "MAX_FILE", 4):
            reply = self.get("api/runs/%s/files/tests/t1/evidence/F-0001.png" % RUN_ID)
        self.assertEqual(reply.status, 413)
        self.assertTrue((folder / "tests" / "t1" / "evidence" / "F-0001.png").exists())


class PlansTest(WebCase):
    def test_plans_are_saved_and_loaded(self):
        saved = self.post("api/plans", {"name": "Mine_1-x", **self.run_request(maxMinutes=10)})
        self.assertEqual(saved.status, 200, saved.body)
        path = self.profile_folder / "plans" / "Mine_1-x.json"
        self.assertTrue(path.is_file())
        _, catalogue = runner.profile_for(self.options())
        meta, tests = plan.load_plan(str(path), profile_module.load_profile(str(self.profile_folder)), catalogue)
        self.assertEqual(meta, {"name": "Mine_1-x", "maxMinutes": 10})
        self.assertEqual([(t["screen"]["id"], t["recipe"]["name"], t["events"], t["seed"]) for t in tests],
                         [("Home", "taps", 100, 7)])
        names = data_of(self.get("api/plans"))["plans"]
        self.assertEqual(names, ["Mine_1-x", "two-tests"])
        loaded = self.get("api/plans/Mine_1-x")
        self.assertEqual(loaded.status, 200)
        data = data_of(loaded)
        self.assertEqual((data["name"], data["maxMinutes"]), ("Mine_1-x", 10))
        self.assertEqual(data["plan"]["tests"][0]["screen"], "Home")
        self.assertEqual(data_of(self.get("api/plans/two-tests"))["name"], "checkout")
        self.assertEqual(self.get("api/plans/nosuch").status, 404)
        self.assertEqual(self.popen.calls, [])

    def test_a_plan_name_is_a_plain_name_and_nothing_is_written_elsewhere(self):
        before = sorted(p.name for p in self.tmp.rglob("*"))
        for name in ("", "../x", "a b", "x" * 65, "a.json", "a/b", "a\\b", "a\x00b", ".hidden", "é", "a;b", 5, None,
                     "..", "C:x", "CON:"):
            with self.subTest(repr(name)):
                reply = self.post("api/plans", {"name": name, **self.run_request()})
                self.assertEqual(reply.status, 400)
        for name in ("..", "%2e%2e", "a%2fb", "a.json", "x" * 65, "..%5cx", "a%00"):
            with self.subTest("get " + name):
                self.assertIn(self.get("api/plans/" + name).status, (400, 404))
        self.assertEqual(sorted(p.name for p in self.tmp.rglob("*")), before)

    def test_a_plan_with_no_screens_or_a_bad_recipe_is_refused_and_not_written(self):
        for name, body in (("no screen", self.run_request(screens=[])), ("recipe", self.run_request(recipes=["nosuch"]))):
            with self.subTest(name):
                reply = self.post("api/plans", {"name": "bad", **body})
                self.assertEqual(reply.status, 409)
                self.assertFalse((self.profile_folder / "plans" / "bad.json").exists())

    def test_a_plan_file_that_is_a_link_is_not_read(self):
        try:
            os.symlink(str(self.tmp / "secret.txt"), str(self.profile_folder / "plans" / "linked.json"))
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        self.assertEqual(self.get("api/plans/linked").status, 404)
        self.assertNotIn("linked", data_of(self.get("api/plans"))["plans"])
        self.assertEqual(self.post("api/plans", {"name": "linked", **self.run_request()}).status, 409)
        self.assertEqual((self.tmp / "secret.txt").read_text(encoding="utf-8"), "outside")


FONT = ("settings get system font_scale", "settings put system font_scale 1.5", "settings put system font_scale {original}")


class RestoreTest(WebCase):
    def left_behind(self):
        self.device.settings["system font_scale"] = "1.0"
        journal.Journal(self.device, EMULATOR_SERIAL, self.journal).change("font", read=FONT[0], apply=FONT[1],
                                                                          restore=FONT[2])

    def test_restore_with_nothing_waiting_says_so_and_frees_the_lock(self):
        reply = self.post("api/restore", {})
        self.assertEqual(reply.status, 200, reply.body)
        data = data_of(reply)
        self.assertEqual((data["device"], data["putBack"], data["problems"], data["exitCode"]),
                         (EMULATOR_SERIAL, [], [], 0))
        self.assertEqual(self.locks_left(), [])

    def test_restore_puts_back_what_a_run_left_and_says_what_stays(self):
        self.left_behind()
        reply = self.post("api/restore", {})
        self.assertEqual(reply.status, 200, reply.body)
        data = data_of(reply)
        self.assertEqual((data["putBack"], data["problems"], data["exitCode"]), (["font"], [], 0))
        self.assertEqual(self.device.settings["system font_scale"], "1.0")
        self.assertEqual(journal.Journal(self.device, EMULATOR_SERIAL, self.journal).pending(), [])
        self.assertEqual(self.locks_left(), [])
        self.left_behind()
        self.device.refuse.add("system font_scale")  # the device will not take the original back
        data = data_of(self.post("api/restore", {}))
        self.assertEqual(data["exitCode"], 4)
        self.assertEqual([(p["key"], p["expected"], p["actual"]) for p in data["problems"]], [("font", "1.0", "1.5")])
        self.assertEqual(self.locks_left(), [])  # the lock is let go whatever happened

    def test_restore_is_refused_while_a_live_run_holds_the_device(self):
        self.left_behind()
        from strata.lock import DeviceLock
        DeviceLock(EMULATOR_SERIAL, "run-x", self.locks, alive=lambda pid: True).acquire()
        before = list(self.device.log)
        app = self.make_app(alive=lambda pid: True)
        reply = self.post("api/restore", {}, app=app)
        self.assertEqual(reply.status, 409)
        self.assertIn("run-x", data_of(reply)["error"])
        self.assertEqual(self.device.log, before + [SERIAL_COMMAND])  # only which phone it is was asked; nothing changed
        self.assertEqual(len(self.locks_left()), 1)  # the holder's lock is still there

    def test_no_device_is_a_409_with_exit_code_2(self):
        app = self.make_app(run=FakeRun(listing_text="List of devices attached\n\n"))
        reply = self.post("api/restore", {}, app=app)
        self.assertEqual(reply.status, 409)
        self.assertEqual(data_of(reply)["exitCode"], 2)


class FakeSocket:
    """What `BaseHTTPRequestHandler` reads and writes: the request bytes in, the answer bytes out."""

    def __init__(self, data):
        self.data, self.sent = io.BytesIO(data), io.BytesIO()

    def makefile(self, mode, *args, **kwargs):
        return self.data if "r" in mode else self.sent

    def sendall(self, data):
        self.sent.write(data)

    def settimeout(self, seconds):
        pass


class AdapterTest(WebCase):
    """The `BaseHTTPRequestHandler` only adapts `App.handle` to a socket: checks the body's length first."""

    def exchange(self, request):
        sock = FakeSocket(request)
        box = SimpleNamespace(app=self.web_app)
        handler = web._handler(box)
        server = SimpleNamespace(server_address=("127.0.0.1", self.port))
        handler(sock, ("127.0.0.1", 50000), server)
        answer = sock.sent.getvalue()
        head, _, body = answer.partition(b"\r\n\r\n")
        return int(head.split(b" ", 2)[1]), head.decode("latin-1"), body

    def request(self, method="GET", rest="", headers=(), body=b"", path=None):
        lines = ["%s %s HTTP/1.1" % (method, path or "/%s/%s" % (self.token, rest)), "Host: 127.0.0.1:%d" % self.port]
        lines += list(headers)
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body

    def post(self, rest, body, *extra):
        headers = ["Origin: http://127.0.0.1:%d" % self.port, "Content-Type: application/json",
                   "Content-Length: %d" % len(body)] + list(extra)
        return self.request("POST", rest, headers, body)

    def test_a_page_and_a_post_go_through_the_socket(self):
        status, head, body = self.exchange(self.request())
        self.assertEqual((status, body), (200, b"<!doctype html><title>Strata</title>"))
        self.assertIn("Content-Security-Policy: default-src 'self'; frame-ancestors 'none'", head)
        self.assertIn("Content-Length: %d" % len(body), head)
        self.assertNotIn("Access-Control", head)
        with mock.patch.object(doctor, "check", return_value={"ok": True}):
            status, _, body = self.exchange(self.post("api/device/launch", b"{}"))
        self.assertEqual((status, json.loads(body)), (200, {"ok": True}))

    def test_a_body_that_is_too_long_or_chunked_or_short_is_refused_before_it_is_read(self):
        for name, request, expected in (
                ("too long", self.post("api/runs", b"{}", "X: y").replace(
                    b"Content-Length: 2", b"Content-Length: %d" % (web.MAX_BODY + 1)), 413),
                ("not a number", self.post("api/runs", b"{}").replace(b"Content-Length: 2", b"Content-Length: 0x2"), 400),
                ("negative", self.post("api/runs", b"{}").replace(b"Content-Length: 2", b"Content-Length: -2"), 400),
                ("chunked", self.post("api/runs", b"{}", "Transfer-Encoding: chunked"), 400),
                ("short", self.post("api/runs", b"{}").replace(b"Content-Length: 2", b"Content-Length: 50"), 400),
                ("two lengths", self.post("api/runs", b"{}", "Content-Length: 2"), 400),
                ("two hosts", self.request("GET", "", ["Host: evil.example"]), 400),
                ("two origins", self.post("api/runs", b"{}", "Origin: http://evil.example"), 400),
                ("two types", self.post("api/runs", b"{}", "Content-Type: text/plain"), 400)):
            with self.subTest(name):
                with mock.patch.object(launch, "detach") as detach:
                    status, _, _ = self.exchange(request)
                self.assertEqual(status, expected)
                detach.assert_not_called()

    def test_a_failure_in_the_server_is_a_500_line_and_the_socket_is_closed(self):
        with mock.patch.object(self.web_app, "handle", side_effect=RuntimeError("secret " + self.token)):
            status, head, body = self.exchange(self.request())
        self.assertEqual(status, 500)
        self.assertNotIn(self.token.encode(), body)
        self.assertNotIn(self.token, head)

    def test_a_request_with_no_version_still_gets_a_status_line_and_the_headers(self):
        status, head, body = self.exchange(b"GET /%s/api/recipes\r\n\r\n" % self.token.encode())
        self.assertEqual(status, 403)  # no Host header in a 0.9 line
        for key, value in SECURITY.items():
            self.assertIn("%s: %s" % (key, value), head)

    def test_the_standard_library_error_pages_are_json_with_the_security_headers(self):
        long_line = b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\n\r\n"
        for name, request in (("bad request line", b"GARBAGE\r\n\r\n"), ("too long", long_line),
                              ("unknown method", b"TRACE /x HTTP/1.1\r\nHost: x\r\n\r\n"),
                              ("bad version", b"GET /x HTTP/9.9\r\n\r\n"),
                              ("an echo bait", b"<script>alert(1)</script> / / /\r\n\r\n")):
            with self.subTest(name):
                status, head, body = self.exchange(request)
                self.assertGreaterEqual(status, 400)
                for key, value in SECURITY.items():
                    self.assertIn("%s: %s" % (key, value), head)
                self.assertIn("application/json", head)
                data = json.loads(body)
                self.assertEqual(sorted(data), ["error", "exitCode"])
                self.assertNotIn("script", head + body.decode("utf-8"))
                self.assertNotIn("GARBAGE", head + body.decode("utf-8"))
                self.assertNotIn("<html", body.decode("utf-8").lower())

    def test_other_methods_are_405_on_the_socket(self):
        for method in ("HEAD", "PUT", "DELETE", "OPTIONS", "PATCH"):
            with self.subTest(method):
                status, head, body = self.exchange(self.request(method, "api/runs"))
                self.assertEqual(status, 405)
                self.assertIn("Allow: GET, POST", head)
                if method == "HEAD":
                    self.assertEqual(body, b"")


if __name__ == "__main__":
    unittest.main()
