import inspect
import re
import time
import unittest
from pathlib import Path

from strata import elements, redact

FIXTURES = Path(__file__).parent / "fixtures" / "device" / "xiaomi-25080RABDG-api37"
PKG = "com.etisalat"
PATTERNS = redact.DEFAULT_HTTP_PATTERNS


def line(pid, tag, message, level="I"):
    return f"12-16 17:08:48.691 {pid:5d} 23644 {level} {tag}: {message}"


def evidence_line(text, app_pids, package, patterns, extra_patterns=(), http_tags=redact.HTTP_TAGS):
    """What is stored of one raw line: nothing of another app's, else its evidence text."""
    return redact.evidence_text(text, patterns, extra_patterns, http_tags) if redact.keep_line(text, app_pids, package) else None


class RedactTest(unittest.TestCase):
    def test_only_the_apps_own_lines_are_kept(self):
        own = line(23414, "MyTag", "hello")
        other = line(999, "MyTag", "hello")
        self.assertTrue(redact.keep_line(own, {23414}, PKG))
        self.assertFalse(redact.keep_line(other, {23414}, PKG))
        self.assertFalse(redact.keep_line("not a logcat line", {23414}, PKG))

    def test_system_lines_about_the_app_are_kept(self):
        fixture = (FIXTURES / "screen-open-lines-cold-start.txt").read_text().splitlines()
        self.assertTrue(fixture)
        for text in fixture:
            self.assertTrue(redact.keep_line(text, {23414}, PKG), text)
            self.assertFalse(redact.keep_line(text.replace(PKG, "com.other.app"), {23414}, PKG))
        anr = line(2259, "ActivityManager", f"ANR in {PKG} ({PKG}/.Main)", "E")
        crash = line(2259, "AndroidRuntime", f"Process: {PKG}, PID: 23414", "E")
        self.assertTrue(redact.keep_line(anr, {23414}, PKG))
        self.assertTrue(redact.keep_line(crash, {23414}, PKG))
        self.assertFalse(redact.keep_line(anr.replace(PKG, "com.other.app"), {23414}, PKG))
        longer = line(2259, "ActivityManager", f"ANR in {PKG}.lite ({PKG}.lite/.Main)", "E")
        self.assertFalse(redact.keep_line(longer, {23414}, PKG))
        wrong_tag = line(2259, "SomethingElse", f"mentions {PKG}")
        self.assertFalse(redact.keep_line(wrong_tag, {23414}, PKG))

    def test_http_request_and_response_are_reduced(self):
        request = line(23414, "okhttp.OkHttpClient",
                       "--> GET https://mab.example.com:11003/rest/profile?msisdn=1&token=2 http/1.1")
        got = redact.reduce_http(request, PATTERNS)
        self.assertEqual(got["method"], "GET")
        self.assertEqual(got["host"], "mab.example.com")
        self.assertEqual(got["path"], "/rest/profile?msisdn&token")
        self.assertIsNone(got["status"])
        response = line(23414, "okhttp.OkHttpClient",
                        "<-- 200 OK https://mab.example.com:11003/rest/profile?msisdn=1 (1151ms)")
        got = redact.reduce_http(response, PATTERNS)
        self.assertEqual(got["status"], 200)
        self.assertEqual(got["ms"], 1151)
        self.assertEqual(got["path"], "/rest/profile?msisdn")
        self.assertNotIn("=1", redact.format_http(got))
        lines = (FIXTURES / "http-lines-cold-start.txt").read_text().splitlines()
        reduced = [redact.reduce_http(x, PATTERNS) for x in lines]
        self.assertTrue(any(r and r["status"] == 200 and r["ms"] == 142 for r in reduced))
        self.assertTrue(any(r and r["method"] == "POST" for r in reduced))

    def test_http_headers_and_bodies_are_never_kept(self):
        tag = "okhttp.OkHttpClient"
        secret = "abc" + "def123"
        for message in (
            "Authorization: Bearer " + secret,
            "Cookie: JSESSIONID=" + secret,
            '{"token":"' + secret + '","balance":12}',
            "Content-Type: application/json",
        ):
            self.assertIsNone(redact.reduce_http(line(23414, tag, message), PATTERNS), message)
            self.assertIsNone(evidence_line(line(23414, tag, message), {23414}, PKG, PATTERNS))

    def test_evidence_line_reduces_http_and_redacts_the_rest(self):
        tag = "okhttp.OkHttpClient"
        got = evidence_line(
            line(23414, tag, "--> GET https://h.example.com/p?a=1 http/1.1"), {23414}, PKG, PATTERNS)
        self.assertIn("GET", got)
        self.assertNotIn("a=1", got)
        got = evidence_line(line(23414, "App", "token=" + "x" * 12), {23414}, PKG, PATTERNS)
        self.assertIn("<redacted>", got)
        self.assertIsNone(evidence_line(line(1, "App", "hi"), {23414}, PKG, PATTERNS))

    def test_tokens_cookies_jwts_sessions_and_phone_numbers_are_redacted(self):
        jwt = "eyJ" + "hbGciOiJIUzI1NiJ9" + "." + "eyJ" + "zdWIiOiIxMjM0In0" + "." + "c2lnbmF0dXJl"
        cases = {
            "bearer": ("sent Bearer " + "q1w2e3r4t5y6u7i8", "q1w2e3r4t5y6u7i8"),
            "token": ("access_token=" + "zzTop99secret", "zzTop99secret"),
            "cookie": ("Set-Cookie: sid=" + "cookieval123; Path=/", "cookieval123"),
            "jwt": ("id " + jwt + " end", jwt),
            "session": ("JSESSIONID=" + "sess0123456789", "sess0123456789"),
            "phone": ("user +20 " + "100 123 4567 called", "123 4567"),
            "fcm": ("fcmToken=" + "fcmval12345", "fcmval12345"),
            "session_token": ("sessionToken: " + "sesstok999", "sesstok999"),
            "api_token": ("apiToken=" + "apival4567", "apival4567"),
            "device": ("deviceToken=" + "devval7890", "devval7890"),
            "new_password": ("newPassword=" + "pw0rdvalue", "pw0rdvalue"),
            "csrf": ("csrftoken=" + "csrfval321", "csrfval321"),
            "phone_local": ("msisdn 0" + "1012345678 x", "1012345678"),
        }
        for name, (text, secret) in cases.items():
            out = redact.redact(text)
            self.assertIn("<redacted>", out, name)
            self.assertNotIn(secret, out, name)
        self.assertEqual(redact.redact("12-16 17:08:48.691 23414 23644 I Tag: plain"),
                         "12-16 17:08:48.691 23414 23644 I Tag: plain")

    def test_ordinary_words_that_contain_a_key_word_are_left_alone(self):
        for text in ("the tokenizer ran", "passwordless login ok", "inside=1 outside: 2",
                     "tokenizer: fast", "secretary: Ann"):
            self.assertEqual(redact.redact(text), text)

    def test_secrets_are_redacted_on_every_line_of_a_block(self):
        value = "blockval" + "123456"
        for head in ("Cookie: s=", "Authorization: Bearer ", "token="):
            out = redact.redact(f"first\n{head}{value}\nlast")
            self.assertNotIn(value, out, head)
            self.assertTrue(out.startswith("first\n") and out.endswith("\nlast"), out)
        self.assertEqual(redact.redact("token:\nnext line"), "token:\nnext line")

    def test_profile_patterns_are_added_to_the_built_in_ones(self):
        text = "account ACC-" + "99887766 opened token=" + "abcdef123456"
        out = redact.redact(text, [r"ACC-\d+"])
        self.assertNotIn("99887766", out)
        self.assertNotIn("abcdef123456", out)
        self.assertIn("99887766", redact.redact(text))

    def test_redaction_note_never_calls_evidence_safe(self):
        note = redact.redaction_note().lower()
        self.assertIn("best effort", note)
        start = 0
        while True:
            at = note.find("safe to share", start)
            if at < 0:
                break
            self.assertIn("not", note[max(0, at - 8):at])
            start = at + 1

    def test_authorization_headers_are_redacted_with_their_scheme(self):
        value = "q1w2e3r4" + "t5y6"
        for text in ("Authorization: Bearer " + value, "Authorization: Basic " + value,
                     "token: Bearer " + value, "authorization=Bearer " + value,
                     "{Authorization=[Bearer " + value + "]}",
                     '"Authorization": ["Basic ' + value + '"]'):
            out = redact.redact(text)
            self.assertNotIn(value, out, text)
            self.assertIn("<redacted>", out, text)

    def test_whole_cookie_header_is_redacted_to_the_end_of_the_line(self):
        for text in ("Cookie: theme=dark; session=abc; auth=xyz",
                     "Set-Cookie: theme=dark; Path=/; auth=xyz"):
            out = redact.redact(text)
            for part in ("dark", "abc", "xyz"):
                self.assertNotIn(part, out, text)

    def test_more_phone_forms_are_redacted(self):
        for text, digits in (("call 00" + "201001234567 now", "201001234567"),
                             ("call 010-" + "1234-5678 now", "1234-5678"),
                             ("call 010 " + "1234 5678 now", "1234 5678")):
            out = redact.redact(text)
            self.assertNotIn(digits, out, text)
            self.assertIn("<redacted>", out, text)

    def test_stored_http_lines_are_redacted_too(self):
        tag = "okhttp.OkHttpClient"
        phone = "0" + "1012345678"
        got = evidence_line(
            line(23414, tag, f"--> GET https://h.example.com/users/{phone}/bills;jsessionid=ABC123 http/1.1"),
            {23414}, PKG, PATTERNS)
        self.assertNotIn(phone, got)
        self.assertNotIn("ABC123", got)
        got = evidence_line(
            line(23414, tag, "--> GET https://h.example.com/p http/1.1"), {23414}, PKG, PATTERNS,
            [r"/p\b"])
        self.assertNotIn("/p ", got + " ")

    def test_a_query_part_without_a_name_is_a_value(self):
        phone = "0" + "1012345678"
        got = redact.reduce_http(
            line(23414, "okhttp.OkHttpClient", f"--> GET https://h.example.com/p?{phone}&a=1 http/1.1"),
            PATTERNS)
        self.assertEqual(got["path"], "/p?a")

    def test_user_info_in_the_url_is_never_stored(self):
        pw = "hunter" + "2pass"
        got = redact.reduce_http(
            line(23414, "okhttp.OkHttpClient", f"--> GET https://user:{pw}@h.example.com/p http/1.1"),
            PATTERNS)
        self.assertEqual(got["host"], "h.example.com")
        self.assertEqual(got["path"], "/p")
        got = redact.reduce_http(
            line(23414, "okhttp.OkHttpClient", f"--> GET https://h.example.com?next=a@b#x@y http/1.1"),
            PATTERNS)
        self.assertEqual(got["host"], "h.example.com")
        self.assertEqual(got["path"], "/?next")


    def test_escaped_json_keys_are_redacted(self):
        value = "abc" + "123xyz"
        for text in ('{\\"token\\":\\"' + value + '\\"}',
                     'body={\\"access_token\\": \\"' + value + '\\", \\"n\\": 1}'):
            out = redact.redact(text)
            self.assertNotIn(value, out, text)
            self.assertIn("<redacted>", out, text)

    def test_more_secret_key_names_are_redacted(self):
        value = "v4lue" + "9876"
        for text in ("secret_key=" + value, "privateKey: " + value, "pwd=" + value, "pass=" + value,
                     "SECRET-KEY=" + value, "private_key=" + value):
            out = redact.redact(text)
            self.assertNotIn(value, out, text)
            self.assertIn("<redacted>", out, text)
        for text in ("passenger=x", "compass=y"):
            self.assertEqual(redact.redact(text), text)

    def test_quoted_value_with_spaces_is_redacted_whole(self):
        out = redact.redact('login password: "my long pass" done')
        for word in ("my", "long", "pass\""):
            self.assertNotIn(word, out.replace("password", ""), out)
        self.assertIn("<redacted>", out)
        self.assertIn("done", out)
        out = redact.redact("secret='two words' ok")
        self.assertNotIn("two", out)
        self.assertNotIn("words", out)

    def test_cookies_header_is_redacted(self):
        out = redact.redact("cookies: a=1; b=2")
        self.assertNotIn("a=1", out)
        self.assertNotIn("b=2", out)
        self.assertIn("<redacted>", out)

    def test_digest_credentials_are_redacted(self):
        text = 'Authorization: Digest username="u1", realm="r", nonce="n1", response="ab12"'
        out = redact.redact(text)
        for part in ("u1", "n1", "ab12"):
            self.assertNotIn(part, out)

    def test_bracketed_basic_with_a_space_is_redacted(self):
        value = "dXNlcjpw" + "YXNz"
        for text in ('Authorization: [ "Basic ' + value + '" ]',
                     '{Authorization=[ Basic ' + value + ' ]}'):
            out = redact.redact(text)
            self.assertNotIn(value, out, text)
            self.assertIn("<redacted>", out, text)

    def test_user_info_with_at_sign_in_password_is_stripped(self):
        got = redact.reduce_http(
            line(23414, "okhttp.OkHttpClient", "--> GET https://user:p@ss@host.example.test/a http/1.1"),
            PATTERNS)
        self.assertEqual(got["host"], "host.example.test")
        self.assertEqual(got["path"], "/a")
        text = redact.format_http(got)
        self.assertNotIn("user", text)
        self.assertNotIn("ss@", text)

    def test_jwt_is_replaced_whole_and_only_as_a_token(self):
        sig = "c2ln-bat_ure9"
        jwt = "eyJ" + "hbGciOiJIUzI1NiJ9" + "." + "eyJ" + "zdWIiOiIxMjM0In0" + "." + sig
        for before in ("=", ": ", '"', "'"):
            out = redact.redact("x" + before + jwt + " end")
            self.assertNotIn("bat_ure9", out, before)
            self.assertNotIn("c2ln", out, before)
            self.assertIn("<redacted>", out, before)
        middle = "word" + "eyJ" + "hbGci.abcdefg.hijklmn"
        self.assertEqual(redact.redact("see " + middle + " ok"), "see " + middle + " ok")

    def test_jwt_after_url_encoding_or_a_hyphen_is_replaced(self):
        jwt = "eyJ" + "hbGciOiJIUzI1NiJ9" + "." + "eyJ" + "zdWIiOiIxIn0" + "." + "sig-sig_9"
        for text in ("cb?id_token%3D" + jwt, "data %22" + jwt + "%22", "u=x-" + jwt):
            out = redact.redact(text)
            self.assertNotIn("zdWIiOiIxIn0", out, text)
            self.assertNotIn("sig-sig_9", out, text)
            self.assertIn("<redacted>", out, text)
        frame = "at com.app.KeyJsonParser.parseValue.inner(Parser.java:9)"
        self.assertEqual(redact.redact(frame), frame)

    def test_a_backslash_inside_an_unquoted_value_does_not_end_it(self):
        out = redact.redact("token=ab\\/cdEFgh next")
        self.assertNotIn("cdEFgh", out)
        self.assertNotIn("ab", out.replace("<redacted>", "").replace("token", ""))
        out = redact.redact('{"url":"https://h.example.test/a?token=ab\\/cdEFgh&x=1"}')
        self.assertNotIn("cdEFgh", out)
        self.assertIn("x=1", out)

    def test_escaped_inner_quote_does_not_end_a_quoted_value(self):
        out = redact.redact('password: "my \\"long\\" pass" end')
        for word in ("my", "long", "pass\""):
            self.assertNotIn(word, out.replace("password", ""), out)
        self.assertIn("end", out)
        out = redact.redact('{"password":"p@ss\\"w0rd tail"}')
        self.assertNotIn("w0rd", out)
        self.assertNotIn("tail", out)
        out = redact.redact('{\\"password\\":\\"p@ss\\\\\\"w0rd tail\\"}')
        self.assertNotIn("w0rd", out)
        self.assertNotIn("tail", out)

    def test_unterminated_quote_is_redacted_to_the_end_of_the_line(self):
        out = redact.redact('login password: "my long pas')
        self.assertNotIn("long", out)
        self.assertNotIn("pas", out.replace("password", ""))
        out = redact.redact("secret='two words\nnext line stays")
        self.assertNotIn("words", out)
        self.assertIn("next line stays", out)

    def test_pass_followed_by_a_count_or_a_flag_is_left_alone(self):
        for text in ("pass: 3 of 5 tests", "pass: true", "pass: false"):
            self.assertEqual(redact.redact(text), text)
        self.assertNotIn("hunter22", redact.redact("pass=hunter22"))
        self.assertNotIn("hunter22", redact.redact("pass: hunter22"))

    def test_http_tags_come_from_the_caller(self):
        header = line(23414, "MyHttp", "Content-Type: application/json; token=" + "q" * 10)
        self.assertIsNone(evidence_line(header, {23414}, PKG, PATTERNS, http_tags=("myhttp",)))
        got = evidence_line(header, {23414}, PKG, PATTERNS)
        self.assertIsNotNone(got)
        self.assertNotIn("q" * 10, got)
        self.assertEqual(
            inspect.signature(evidence_line).parameters["http_tags"].default, redact.HTTP_TAGS)

    def test_device_paths_under_the_app_folder_are_masked(self):
        roots = ["/data/user/0/com.etisalat/", "/data/data/com.etisalat/", "/data/user_de/10/com.etisalat/",
                 "/storage/emulated/0/", "/sdcard/"]
        for root in roots:
            with self.subTest(root=root):
                text = "open failed: %scache/user_201234.json (No such file)" % root
                got = redact.redact(text)
                self.assertIn(root + "<path>", got)
                self.assertNotIn("user_201234", got)
                self.assertNotIn("cache", got)
                self.assertTrue(got.endswith(" (No such file)"))
        got = redact.redact("path=/data/user/0/com.etisalat/files/Ahmed Salem/a.txt")
        self.assertNotIn("files", got)

    def test_system_and_install_paths_are_left_alone(self):
        for text in ("#00 pc 0001 /system/lib64/libc.so (abort+168)",
                     "#01 pc 0002 /data/app/~~x==/com.x-1/lib/arm64/libfoo.so"):
            with self.subTest(text=text):
                self.assertEqual(redact.redact(text), text)

    def test_a_path_in_an_evidence_line_is_masked(self):
        got = evidence_line(
            line(23414, "App", "read /data/user/0/%s/cache/a.json: failed" % PKG), {23414}, PKG, PATTERNS)
        self.assertIn("/data/user/0/%s/<path>" % PKG, got)
        self.assertNotIn("a.json", got)
        self.assertTrue(got.endswith(": failed"))

    def test_a_path_with_spaces_is_masked_to_its_end(self):
        """FR-S7: a name with spaces is masked whole; the mask ends at `: `, ` (`, a quote, a comma or the line's end."""
        got = redact.redact("open /sdcard/Download/Ahmed Salem CV.pdf")
        self.assertEqual(got, "open /sdcard/<path>")
        got = redact.redact("open /sdcard/Download/Ahmed Salem CV.pdf: open failed: ENOENT")
        self.assertEqual(got, "open /sdcard/<path>: open failed: ENOENT")
        got = redact.redact("open /sdcard/Download/Ahmed Salem CV.pdf (No such file)")
        self.assertEqual(got, "open /sdcard/<path> (No such file)")
        got = evidence_line(
            line(23414, "App", "open /sdcard/Download/Ahmed Salem CV.pdf"), {23414}, PKG, PATTERNS)
        self.assertNotIn("Salem", got)
        self.assertNotIn("CV", got)

    def test_more_shared_storage_roots_are_masked(self):
        roots = ["/mnt/sdcard/", "/storage/self/primary/", "/data/media/0/", "/data/media/10/",
                 "/storage/1A2B-3C4D/"]
        for root in roots:
            with self.subTest(root=root):
                got = redact.redact("open failed: %sDCIM/Ahmed Salem.jpg (No such file)" % root)
                self.assertEqual(got, "open failed: %s<path> (No such file)" % root)
        for text in ("/storage/zzzz-1111/a.txt", "/storage/1a2b-3c4d/a.txt", "/data/media/x/a.txt"):
            with self.subTest(text=text):
                self.assertEqual(redact.redact(text), text)

    def test_a_masked_path_ends_at_a_quote_or_comma(self):
        for text, want in (
                ('{"file":"/sdcard/Download/Ahmed Salem.pdf","size":3}', '{"file":"/sdcard/<path>","size":3}'),
                ("name='/sdcard/Download/Ahmed Salem.pdf' size=3", "name='/sdcard/<path>' size=3"),
                ("files /sdcard/a b.txt, /sdcard/c d.txt", "files /sdcard/<path>, /sdcard/<path>")):
            with self.subTest(text=text):
                self.assertEqual(redact.redact(text), want)

    def test_a_secret_after_a_path_is_still_redacted(self):
        """The path mask runs last: it must not eat the key name of a `key: value` that follows."""
        for text, secret in (
                ('upload /data/user/0/com.x/files/Ahmed Salem.txt token: "abcdef123"', "abcdef123"),
                ("/sdcard/x.log password: hunter22", "hunter22"),
                ('/sdcard/x token="abc12345"', "abc12345"),
                ("/sdcard/x Cookie: session=abc12345", "abc12345")):
            with self.subTest(text=text):
                got = redact.redact(text)
                self.assertNotIn(secret, got)
                self.assertNotIn("Salem", got)
                self.assertNotIn("x.log", got)
                self.assertIn("<path>", got)

    def test_a_secret_key_whose_value_is_a_path_with_spaces_is_redacted_whole(self):
        """FR-S7: the value of a secret key is redacted to the end of the path, not to its first space."""
        for text, want in (
                ("token: /sdcard/Download/Ahmed Salem CV.pdf", "token: <redacted>"),
                ("pwd: /data/user/0/com.x/files/Ahmed Salem", "pwd: <redacted>"),
                ("token=/sdcard/a b.pdf: open failed: ENOENT", "token=<redacted>: open failed: ENOENT"),
                ("token: /sdcard/a b.pdf password: hunter22", "token: <redacted> password: <redacted>")):
            with self.subTest(text=text):
                got = redact.redact(text)
                self.assertEqual(got, want)
                for leaked in ("Salem", "CV", "a b", "hunter22"):
                    self.assertNotIn(leaked, got)

    def test_a_secret_key_after_a_path_is_never_swallowed_by_it(self):
        """FR-S7: a path value stops before the next `key:` of any shape; that key's value is redacted too."""
        for text, want in (
                ("token: /sdcard/a b user.authToken: SECRET9", None),
                ("token: /sdcard/a b app.secret: hunter22", None),
                ("token: /sdcard/a b x.password: hunter22", None),
                ("token: /sdcard/a b [token: SECRET9]", "token: <redacted> token: <redacted>]"),
                ("token: /sdcard/a b {password: hunter22}", None),
                ("token: /sdcard/a b -api_key: SECRET9", None),
                ("token: /sdcard/a b/password: hunter22", "token: <redacted> password: <redacted>"),
                ("token: /sdcard/a b|password: hunter22", None),
                ("token: /sdcard/a b <password: hunter22>", None),
                ("token: /sdcard/a b password : hunter22", "token: <redacted> password : <redacted>"),
                ("token: /sdcard/a b password=hunter22", "token: <redacted> password=<redacted>"),
                ('token: /sdcard/a b "password": hunter22', 'token: <redacted> "password": <redacted>'),
                ("token: /sdcard/a b password: hunter22", "token: <redacted> password: <redacted>")):
            with self.subTest(text=text):
                got = redact.redact(text)
                if want is not None:
                    self.assertEqual(got, want)
                for leaked in ("SECRET9", "hunter22", "a b"):
                    self.assertNotIn(leaked, got)
                self.assertEqual(redact.redact(got), got)

    def test_a_secret_key_after_a_plain_value_is_never_swallowed_by_it(self):
        """FR-S7: a plain value ends before the next `key:` too, whatever joins them."""
        for text, want in (
                ("token: abc{password: SECRET9", "token: <redacted> password: <redacted>"),
                ("token: abc|password: SECRET9", "token: <redacted> password: <redacted>"),
                ("token: abc/password: SECRET9", "token: <redacted> password: <redacted>"),
                ("token: abc.password: SECRET9", "token: <redacted> password: <redacted>"),
                ("token: Bearer abcdefgh{password: SECRET9", "token: Bearer <redacted> password: <redacted>"),
                ("pass = /sdcard/x{private-key: Bearer SECRET1x{session_id\": SECRET2x",
                 'pass = <redacted> private-key: Bearer <redacted> session_id": <redacted>'),
                ("token=mytoken:rest", "token=<redacted>")):
            with self.subTest(text=text):
                got = redact.redact(text)
                self.assertEqual(got, want)
                self.assertEqual(redact.redact(got), got)

    def test_keys_joined_to_values_in_every_shape_leave_no_secret(self):
        keys = ("token", "password", "api_key", "authToken", "session_id")
        firsts = ("abc", "Bearer abcdefgh", "/sdcard/a b", "/data/user/0/com.x/files/Ahmed Salem", "", "password: ",
                  '"correct horse"', "'a, b & c'", '"x\\"y horse"', '"secret"', "'mytoken'")
        seps = (": ", "=", " : ")
        joiners = (" ", "{", "|", "/", ".", "[", "<", "-", "(", ";x ", ":", "=", " : ", "' ")
        seconds = ("password: ", "x.token=", 'secret": ', "api_key : ", "pwd=")
        for key in keys:
            for sep in seps:
                for first in firsts:
                    for joiner in joiners:
                        for second in seconds:
                            text = "%s%s%s%s%sSECRET9 hunter22" % (key, sep, first, joiner, second)
                            with self.subTest(text=text):
                                got = redact.redact(text)
                                for leaked in ("SECRET9", "Salem", "abcdefgh", "horse"):
                                    self.assertNotIn(leaked, got)
                                self.assertIsNone(re.search(r"\bb\b", got))
                                self.assertEqual(redact.redact(got), got)

    def test_an_empty_value_followed_by_a_key_does_not_hide_that_secret(self):
        for text, want in (
                ("token: password: hunter22", "token: <redacted>"),
                ("token:  password: hunter22", "token:  <redacted>"),
                ("token=password=hunter22", "token=<redacted>"),
                ("token=mytoken:rest", "token=<redacted>"),
                ("token: abc{password: SECRET9", "token: <redacted> password: <redacted>"),
                ("Authorization: Bearer <redacted>.", "Authorization: Bearer <redacted>.")):
            with self.subTest(text=text):
                got = redact.redact(text)
                self.assertEqual(got, want)
                self.assertEqual(redact.redact(got), got)

    def test_a_quoted_key_after_a_secret_key_is_not_its_value(self):
        got = redact.redact('token:  "secret": hunter22')
        self.assertNotIn("hunter22", got)
        self.assertEqual(redact.redact(got), got)
        got = redact.redact('{"token": "a1b2c3", "password": "d4e5f6"}')
        self.assertEqual(got, '{"token": "<redacted>", "password": "<redacted>"}')

    def test_a_quoted_secret_followed_by_a_colon_or_equals_sign_is_redacted_whole(self):
        """Only a quoted text that is itself a key name (`"secret"`) is left to the value pass."""
        for text, want in (
                ('password="correct horse battery": rejected', 'password="<redacted>": rejected'),
                ('password: "Ahmed Salem 1990": too weak', 'password: "<redacted>": too weak'),
                ('token: "/sdcard/Ahmed Salem.pdf": open failed', 'token: "<redacted>": open failed'),
                ('token: "Bearer abc def": x', 'token: "<redacted>": x'),
                ('api_key="AKIA123 XYZ456" : invalid', 'api_key="<redacted>" : invalid'),
                ('token: "a\\"b c": x', 'token: "<redacted>": x'),
                ("token='abc def'=x", "token='<redacted>'=x"),
                ('password="p@ss w&rd": rejected', 'password="<redacted>": rejected'),
                ('password="a, b":', 'password="<redacted>":'),
                ('token: "it\'s here": x', 'token: "<redacted>": x'),
                ("token: 'say \"hi\" now'= x", "token: '<redacted>'= x")):
            with self.subTest(text=text):
                got = redact.redact(text)
                self.assertEqual(got, want)
                self.assertEqual(redact.redact(got), got)

    def test_a_quoted_key_name_as_a_value_keeps_its_closing_quote(self):
        """Redaction is idempotent here: the closing quote of a swallowed key name is put back."""
        for text, want in (
                ('token: "secret": hunter22, password: abc', 'token: "<redacted>", password: <redacted>'),
                ('password="Token": x more', 'password="<redacted>" more'),
                ("token: 'pass': 1234", "token: '<redacted>'"),
                ('password: "mypassword": SEKA, user: ahmed', 'password: "<redacted>", user: ahmed')):
            with self.subTest(text=text):
                got = redact.redact(text)
                self.assertEqual(got, want)
                self.assertEqual(redact.redact(got), got)

    def test_a_long_run_of_blanks_after_a_key_finishes(self):
        start = time.monotonic()
        got = redact.redact("token:" + " \t" * 20000)
        self.assertLess(time.monotonic() - start, 2)
        self.assertTrue(got.startswith("token:"))

    def test_a_secret_key_whose_value_is_a_path_in_brackets_is_redacted_whole(self):
        for text, want in (("token=(/sdcard/Ahmed Salem.pdf)", "token=<redacted>"),
                           ("token: [/sdcard/Ahmed Salem.pdf]", "token: <redacted>")):
            with self.subTest(text=text):
                got = redact.redact(text)
                self.assertEqual(got, want)
                self.assertNotIn("Salem", got)
                self.assertEqual(redact.redact(got), got)

    def test_a_value_already_redacted_is_left_alone_after_any_blanks(self):
        for text, want in (
                ("token: /sdcard/a b.pdf: open failed: ENOENT", "token: <redacted>: open failed: ENOENT"),
                ("token: <redacted>: x", "token: <redacted>: x"),
                ("Authorization: Bearer <redacted>.", "Authorization: Bearer <redacted>."),
                ("token:<redacted>: x", "token:<redacted>: x"),
                ("token:   <redacted> x", "token:   <redacted> x")):
            with self.subTest(text=text):
                self.assertEqual(redact.redact(text), want)

    def test_redaction_is_idempotent(self):
        for text in ("Authorization: Bearer abcdefghij", "token: /sdcard/a b.pdf password: hunter22",
                     "token=/sdcard/a b.pdf: open failed: ENOENT", "token=abc123def more",
                     "Authorization: Basic dXNlcjpwYXNz", "password: hunter22."):
            with self.subTest(text=text):
                once = redact.redact(text)
                self.assertEqual(redact.redact(once), once)
        self.assertEqual(redact.redact("Authorization: Bearer abcdefghij"), "Authorization: Bearer <redacted>")

    def test_a_redacted_marker_with_more_after_it_is_still_redacted(self):
        for text in ("token=<redacted>-SECRET", "token=<redacted>/SECRET", "token=<redacted>SECRET"):
            with self.subTest(text=text):
                got = redact.redact(text)
                self.assertNotIn("SECRET", got)
        self.assertEqual(redact.redact("token=<redacted>: open failed"), "token=<redacted>: open failed")

    def test_a_secret_key_with_a_plain_value_is_unchanged(self):
        self.assertEqual(redact.redact("token=abc123def more"), "token=<redacted> more")

    def test_extra_patterns_run_before_the_path_mask(self):
        got = redact.redact("open /sdcard/x.pdf", extra_patterns=[r"/sdcard/x"])
        self.assertEqual(got, "open <redacted>.pdf")

    def test_a_masked_path_ends_at_a_tab_or_a_carriage_return(self):
        self.assertEqual(redact.redact("open /sdcard/a b.txt\tmore"), "open /sdcard/<path>\tmore")
        self.assertEqual(redact.redact("open /sdcard/a b.txt\r\nnext"), "open /sdcard/<path>\r\nnext")

    def test_a_name_with_an_apostrophe_comma_or_parenthesis_leaves_a_tail(self):
        """Accepted gaps (best effort): the mask ends at the first terminator inside such a name."""
        for text, want in (
                ("/sdcard/Download/Ahmed's CV.pdf", "/sdcard/<path>'s CV.pdf"),
                ("/sdcard/Download/Salem, Ahmed.pdf", "/sdcard/<path>, Ahmed.pdf"),
                ("/sdcard/Download/CV (Ahmed Salem).pdf", "/sdcard/<path> (Ahmed Salem).pdf")):
            with self.subTest(text=text):
                self.assertEqual(redact.redact(text), want)



class MoreSecretsTest(unittest.TestCase):
    def assertRedacted(self, cases):
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(redact.redact(text), expected)
                self.assertEqual(redact.redact(expected), expected)  # a second pass changes nothing

    def test_email_addresses(self):
        self.assertRedacted((("mail ahmed.salem@example.com sent", "mail <redacted> sent"), ("user+tag@mail.co.ae,", "<redacted>,"),
                             ("GET /u/john%40example.com/x", "GET /u/<redacted>/x")))

    def test_numbers_of_the_emirates_without_a_plus(self):
        self.assertRedacted((("call 971501234567 now", "call <redacted> now"), ("97142345678", "<redacted>"), ("msisdn=971501234567", "msisdn=<redacted>")))

    def test_card_numbers_only_when_the_check_digit_is_right(self):
        self.assertRedacted((("card 4111111111111111 ok", "card <redacted> ok"), ("4111 1111 1111 1111", "<redacted>"), ("4111-1111-1111-1111", "<redacted>"),
                             ("378282246310005", "<redacted>"), ("3782 822463 10005", "<redacted>"), ("Paid with 4111 1111 1111 1111.", "Paid with <redacted>."),
                             ("4111 1111 1111 1111 12/27", "<redacted> 12/27"), ("4111111111111111-ok", "<redacted>-ok"),
                             ("4111111111111112", "4111111111111112"), ("ratio 0.4111111111111111", "ratio 0.4111111111111111")))

    def test_one_time_codes_and_pins(self):
        self.assertRedacted((("otp: 482913", "otp: <redacted>"), ("pin: 1234", "pin: <redacted>"), ("cvv=123", "cvv=<redacted>"),
                             ('{"otp":"482913"}', '{"otp":"<redacted>"}'), ("Your verification code is 482913.", "Your verification code is <redacted>."),
                             ("رمز التحقق 482913", "رمز التحقق <redacted>")))

    def test_an_empty_value_does_not_take_the_word_before_a_token_for_the_secret(self):
        for text in ("msisdn= token=Bearer Zq7xK9aBqW4d", "pin: token: Bearer Zq7xK9aBqW4d", "sid: Authorization: Bearer Zq7xK9aBqW4d", "otp= Authorization=Basic Zq7xK9aBqW4d"):
            with self.subTest(text):
                self.assertNotIn("Zq7xK9aBqW4d", redact.redact(text))

    def test_a_key_in_turkish_letters_is_a_key(self):  # `re` takes them for `i`, so the gates must too
        for text in ("ap\u0131_key=Zq7xK9aBqW4d", "author\u0131zation: Basic Zq7xK9aBqW4d", "SESS\u0130ONID=Zq7xK9aBqW4d", "set-cook\u0131e: a=Zq7xK9aBqW4d"):
            with self.subTest(text):
                self.assertNotIn("Zq7xK9aBqW4d", redact.redact(text))

    def test_what_a_report_needs_is_left_alone(self):
        for text in ("12-19 18:16:34.123  4321  4350 E AndroidRuntime: x", "2026-12-19_18-16-34", "run-20261219-181634", "F-0004", "bounds=[0,0][1280,2772]", "(123ms)",
                     "1734628594123", "1734628594", "versionCode=1000234", "Object@4f2a1b", "192.168.1.5:5555", "0.0 EGP", "error code 1001", "spinner: 5", "mapping: ok",
                     "200 GET api.example.com/v1/x?id (35ms)", "at com.example.app.Home$load$1.invokeSuspend(Home.kt:1234)"):
            with self.subTest(text=text):
                self.assertEqual(redact.redact(text), text)

    def test_long_hostile_text_takes_no_time_to_speak_of(self):
        for text in ("a" * 40000 + "@", "1 " * 20000, "token" * 8000, "a.b" * 15000 + "@x", "pass" * 9000 + ":", "\\\"" * 15000 + "token:"):
            started = time.perf_counter()
            redact.redact(text)
            self.assertLess(time.perf_counter() - started, 2.0, text[:12])


class TreeTest(unittest.TestCase):
    TREE = ('<?xml version="1.0"?><hierarchy rotation="0"><node index="0" text="Hi Ahmed, mail a.b@example.com" resource-id="com.x:id/token" class="android.widget.EditText" '
            'package="com.x" content-desc="Call 01012345678" hint="otp: 482913" checkable="false" password="false" bounds="[0,0][1080,2400]">'
            '<node index="1" text="hunter2" class="android.widget.EditText" password="true" bounds="[0,10][20,30]" /></node></hierarchy>')

    def test_a_redacted_tree_can_still_be_read_with_every_node(self):
        text = redact.redact_tree(self.TREE, ("Ahmed",))
        before, after = elements.parse(self.TREE), elements.parse(text)
        self.assertEqual([(e.bounds, e.resource_id, e.clickable) for e in after], [(e.bounds, e.resource_id, e.clickable) for e in before])
        self.assertEqual([e.text for e in after], ["Hi <redacted>, mail <redacted>", "<redacted>"])  # a password field whole
        for secret in ("Ahmed", "a.b@example.com", "01012345678", "482913", "hunter2"):
            self.assertNotIn(secret, text)
        self.assertIn('password="false"', text)

    def test_a_name_an_app_makes_of_a_phone_number_is_redacted(self):  # a Compose test tag is shown as the resource id
        text = redact.redact_tree('<hierarchy><node resource-id="contact_+971501234567" /><node resource-id="com.x:id/total" /></hierarchy>')
        self.assertEqual([e.resource_id for e in elements.parse(text)], ["contact_<redacted>", "com.x:id/total"])

    def test_the_dumps_of_the_fixtures_keep_their_nodes(self):
        for path in sorted((Path(__file__).parent / "fixtures" / "device" / "written" / "screens").glob("*.xml")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(path.name):
                self.assertEqual(len(elements.parse(redact.redact_tree(text))), len(elements.parse(text)))

    def test_what_is_not_a_tree_gives_nothing(self):
        for text in ("", None, "UI hierarchy could not be dumped", "<hierarchy><node", "<a>\ud800</a>"):
            self.assertIsNone(redact.redact_tree(text))


if __name__ == "__main__":
    unittest.main()
