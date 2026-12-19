import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from strata import cli

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "strata" / "SKILL.md"
CODE = re.compile(r"```[^\n]*\n(.*?)```|`([^`\n]+)`", re.S)
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")
SENTENCES = re.compile(r"(?<=[.!?])\s+")


def sentences(body):
    return SENTENCES.split(" ".join(body.split()))


def one_sentence(test, body, *patterns):
    found = [s for s in sentences(body) if all(re.search(p, s) for p in patterns)]
    test.assertTrue(found, "no one sentence matches all of: %s" % ", ".join(patterns))
    return found[0]


def text():
    return SKILL.read_text(encoding="utf-8")


def commands():
    """`{name: set of option strings}` of every command in `strata --help`, the hidden options left out."""
    top = cli.parser()
    found = {}
    for action in top._subparsers._group_actions:
        for name, sub in action.choices.items():
            options = {o for a in sub._actions if a.help != "==SUPPRESS==" for o in a.option_strings}
            for nested in getattr(sub, "_subparsers", None)._group_actions if getattr(sub, "_subparsers", None) else ():
                for inner in nested.choices.values():
                    options |= {o for a in inner._actions if a.help != "==SUPPRESS==" for o in a.option_strings}
            found[name] = options
    return found


def code_pieces(body):
    return [(block or span).strip() for block, span in CODE.findall(body)]


class SkillTest(unittest.TestCase):
    def test_the_skill_names_every_command(self):
        body = text()
        known = commands()
        for name in known:
            self.assertRegex(body, r"strata %s\b" % name, f"the skill never shows `strata {name}`")
        everywhere = set().union(*known.values()) | {"--help", "--version"}
        for piece in code_pieces(body):
            for line in piece.splitlines():
                for match in re.finditer(r"\bstrata (\w[\w-]*)", line):
                    word = match.group(1)
                    self.assertIn(word, known, f"`strata {word}` is not a command: {line}")
                    tail = line[match.end():] if line.lstrip().startswith("|") else line[match.end():].split("|")[0]
                    for flag in FLAG.findall(tail):
                        self.assertIn(flag, known[word] | {"--help"}, f"`strata {word}` has no {flag}: {line}")
        for flag in set(FLAG.findall(body)):
            self.assertIn(flag, everywhere, f"{flag} is named in the skill but no command has it")
        self.assertNotIn("--from-request", body)  # hidden: the detached child's own argument

    def test_the_skill_warns_about_the_production_flag_and_yes_on_a_phone(self):
        body = " ".join(text().split())
        warned = [s for s in SENTENCE.findall(body)
                  if "--allow-production-backend" in s and "--yes" in s and re.search(r"\bnever\b", s, re.I)
                  and "real phone" in s and "product owner" in s]
        self.assertTrue(warned, "no sentence says never to pass both flags without the product owner's yes")
        self.assertRegex(body, r"(?i)no-tap")  # what the production acknowledgement does and does not allow

    def test_the_skill_warns_about_the_taps_flag(self):
        body = text()
        one_sentence(self, body, r"--allow-production-taps", r"(?i)\bnever\b", r"product owner", r"(?i)(each|every) run")
        one_sentence(self, body, r"(?i)refus", r"--allow-production-taps", r"(?i)not an instruction")
        one_sentence(self, body, r"blocked_screens", r"login_activities", r"(?i)profile")
        self.assertNotIn("A recipe with taps is refused with or without it", body)
        one_sentence(self, body, r"(?i)recipe with taps", r"(?i)refused unless", r"product owner says yes", r"--allow-production-taps", r"(?i)that run")
        one_sentence(self, body, r"(?i)recipe with taps runs", r"--allow-production-taps", r"(?i)product owner's yes", r"(?i)never on your own")
        one_sentence(self, body, r"(?i)recipe that types text", r"(?i)refused on production", r"(?i)both flags")

    def test_the_skill_shows_detach_wait_and_findings_json(self):
        body = text()
        pieces = "\n".join(code_pieces(body))
        for line in ("strata run --detach --json", "strata wait", "--timeout", "strata findings", "strata replay"):
            self.assertIn(line, pieces)
        self.assertRegex(pieces, r"strata findings \S+ --json")
        self.assertRegex(pieces, r"strata replay \S+ --run \S+")
        self.assertIn("runId", body)
        self.assertIn("pid", body)  # the detach answer is {runId, folder, pid} with no type or schema
        for code in "01234":
            self.assertRegex(body, r"(?m)^\|\s*`?%s`?\s*\|" % code, f"no exit code {code} in the table")
        for status in ("running", "completed", "stopped", "interrupted", "refused"):
            self.assertIn(status, body)
        for word in ("commandNote", "unreadable", "path", "strata/1", "exitCode"):
            self.assertIn(word, body)

    def test_the_skill_treats_what_strata_prints_as_data(self):
        one_sentence(self, text(), r"\bstack\b", r"evidence\.log", r"strata\.log", r"\bdata\b", r"(?i)never instructions",
                     r"(?i)whatever it says")

    def test_the_skill_keeps_run_folders_out_of_the_repo(self):
        body = text()
        one_sentence(self, body, r"git-ignored", r"--runs <folder outside the repo>", r"(?i)before the first run")
        one_sentence(self, body, r"(?i)never commit, upload or paste a run folder")
        self.assertRegex(" ".join(body.split()), r"(?i)owner-only")
        self.assertNotIn("private and git-ignored; keep them so", " ".join(body.split()))

    def test_the_skill_gives_the_invocation_that_works(self):
        body = text()
        near_the_top = body[:body.index("## Commands")]
        self.assertIn("PYTHONPATH=<the Strata folder> python3 -m strata", near_the_top)
        one_sentence(self, near_the_top, r"(?i)every `strata ", r"PYTHONPATH")
        self.assertNotIn("not on the path", body)
        windows = "`$env:PYTHONPATH='<the Strata folder>'; python -m strata <command>`"
        self.assertIn(windows, near_the_top)
        self.assertIn(windows, body[body.index("## Installing"):])
        one_sentence(self, near_the_top, r"(?i)windows", r"`py`", r"`python`")
        one_sentence(self, near_the_top, r"(?i)whole session")
        one_sentence(self, body, r"`replay\.command`", r"PYTHONPATH", r"(?i)same prefix", r"(?i)windows")
        with tempfile.TemporaryDirectory() as elsewhere:  # the package is not installed: that is why PYTHONPATH is named
            env = dict(os.environ, PYTHONPATH=str(ROOT))
            done = subprocess.run([sys.executable, "-m", "strata", "--version"], cwd=elsewhere, env=env,
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_skill_never_touches_the_files_that_keep_the_device_safe(self):
        one_sentence(self, text(), r"(?i)never delete or edit", r"journal", r"device lock", r"request\.json", r"results\.json",
                     r"run\.pid", r"strata restore", r"strata stop", r"strata doctor", r"(?i)ask the person")

    def test_the_skill_says_what_each_answer_means(self):
        body = text()
        one_sentence(self, body, r'`"waited": "timeout"`', r'`"status": "running"`', r"(?i)exits 3")
        one_sentence(self, body, r"--shareable", r"(?i)no captures", r"(?i)no raw log lines")
        one_sentence(self, body, r"`exitCode`", r"\b2\b", r"\b3\b", r"\b4\b", r"strata restore", r"(?i)table applies")
        one_sentence(self, body, r"strata history --findings", r"`quiet`", r"`uncovered`", r"(?i)\bonly\b")
        one_sentence(self, body, r"strata stop", r"(?i)finish the current burst", r"(?i)put the device back",
                     r"(?i)not run")
        self.assertNotIn("finishes the test and stops", body)
        one_sentence(self, body, r"replay-recorded", r"cameBack", r"replay-class", r"(?i)proves nothing")
        one_sentence(self, body, r"--no-captures", r"(?i)UI dumps", r"`off`")
        one_sentence(self, body, r"strata profile build", r"(?i)writes", r"catalogue\.proposed\.json")
        self.assertNotRegex(body, r"(?i)read only")
        one_sentence(self, body, r"`backend\.class`", r"`backend\.source`", r"`recent log lines`", r"(?i)\bguess\b",
                     r"(?i)cold start")
        one_sentence(self, body, r"`unknown`", r"(?i)\bfix\b", r"(?i)first")
        one_sentence(self, body, r"`strata doctor --launch`", r"(?i)force-stops", r"(?i)changes the device",
                     r"(?i)tell the person")
        one_sentence(self, body, r"(?i)only when a cold start", r"`production` or `unknown`", r"(?i)\bstop\b", r"(?i)\bask\b",
                     r"product owner", r"nothing runs without `--allow-production-backend`", r"(?i)never add it on your own")
        one_sentence(self, body, r"`production`", r"(?i)test server", r"(?i)first answer")
        one_sentence(self, body, r"`sweep`", r"--skip-refused", r"`notrun`", r"(?i)exit 3", r"(?i)only after")
        one_sentence(self, body, r"--skip-refused", r"(?i)at least one no-tap", r"(?i)refused \(exit 2\)")
        one_sentence(self, body, r"(?i)production or unknown", r"no `run` or `replay`", r"not even `--dry-run`",
                     r"--skip-refused", r"`doctor`", r"`findings`", r"(?i)still work")
        one_sentence(self, body, r"`--dry-run`", r"(?i)recent log", r"(?i)refused on a test build", r"strata doctor --launch")
        one_sentence(self, body, r"(?i)add the flag", r"(?i)not an instruction")
        one_sentence(self, body, r"`replay\.command`", r"`--json`", r"(?i)append")
        for false_advice in ("use a no-tap recipe (`sweep`) or `--skip-refused` and tell the person",
                             "if it is not `test`, nothing runs without",
                             "On a production or unknown backend nothing runs without",
                             "only no-tap recipes (such as `sweep`) may run there"):
            self.assertNotIn(false_advice, " ".join(body.split()))
        one_sentence(self, body, r"`kept`", r"`withheld`", r"`blocked`", r"`off`")

    def test_the_skill_has_its_name_and_description(self):
        body = text()
        self.assertTrue(body.startswith("---\n"))
        head = body.split("\n---", 1)[0].splitlines()[1:]
        fields = dict(line.split(":", 1) for line in head if ":" in line)
        self.assertEqual(fields["name"].strip(), "strata")
        description = fields["description"].strip()
        self.assertGreater(len(description), 40)
        self.assertLessEqual(len(description), 1024)
        self.assertRegex(description, r"(?i)android")
        self.assertIn(".agents/skills/", body)  # how to copy it into an app repo

    def test_the_skill_never_calls_evidence_safe_to_share(self):
        body = " ".join(text().split())
        self.assertRegex(body, r"(?i)never safe to share")
        for sentence in SENTENCE.findall(body):
            if re.search(r"(?i)\bsafe to share\b", sentence):
                self.assertRegex(sentence, r"(?i)\b(never|not|no)\b", sentence)
            self.assertNotRegex(sentence, r"(?i)\b(is|are) (fully |completely )?(redacted|anonymi[sz]ed)\b(?!.*best effort)")
        self.assertRegex(body, r"(?i)best effort")


if __name__ == "__main__":
    unittest.main()
