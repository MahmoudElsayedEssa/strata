"""Lists that exist in two places on purpose (Python and the page, the loop and its parts) and must say the same."""
import inspect
import json
import re
import unittest
from pathlib import Path

from strata import detectors, engine
from strata.manifests import ManifestWriter
from strata.observe import Observer

SCRIPT = (Path(__file__).parent.parent / "strata" / "web" / "app.js").read_text(encoding="utf-8")


def of_the_page(name):
    return json.loads(re.search(r"const %s = (\[.*?\]);" % name, SCRIPT)[1].replace("'", '"'))


class AgreementTest(unittest.TestCase):
    def test_the_kinds_of_findings(self):
        self.assertEqual(of_the_page("KIND_ORDER"), list(detectors.KINDS))
        self.assertEqual(of_the_page("SEVERE_KINDS"), list(detectors.SEVERE))
        made = set(re.findall(r'Detection\("([a-z-]+)"', "".join(p.read_text(encoding="utf-8") for p in (
            Path(inspect.getfile(detectors)), Path(inspect.getfile(detectors)).with_name("http.py")))))
        self.assertEqual(made, set(detectors.KINDS))

    def test_the_hooks_and_the_parts_that_answer_them(self):
        other = {"on_event", "end_run"}  # a listener of the events; the end of the run, called by the runner
        for part in (Observer, ManifestWriter):
            names = {name for name, _ in inspect.getmembers(part, inspect.isfunction) if not name.startswith("_")}
            self.assertLessEqual(names - other - {"device_block"}, set(engine.HOOKS), part)


if __name__ == "__main__":
    unittest.main()
