import re
import unittest
from pathlib import Path

from strata import cli

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "strata" / "SKILL.md"
CODE = re.compile(r"```[^\n]*\n(.*?)```|`([^`\n]+)`", re.S)
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")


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
                    tail = line[match.end():].split("|")[0]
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
