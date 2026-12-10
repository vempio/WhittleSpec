"""Run a unittest test file and also write its results as a JUnit XML file.

Usage: python3 build/junit_run.py <test file> <junit file>

unittest writes no JUnit of its own; ws-status.py reads test results only from JUnit, so WhittleSpec's
own Python tests go through this runner. Output and exit status are unittest's: verbosity 1 on stderr,
exit 1 when anything failed. Python 3 standard library only.
"""
import importlib.util
import sys
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


class Recording(unittest.TextTestResult):
    """A text result that also remembers each test's outcome and duration."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cases = []

    def startTest(self, test):
        self._began = time.monotonic()
        super().startTest(test)

    def _record(self, test, outcome, detail=""):
        self.cases.append((test, outcome, detail, time.monotonic() - self._began))

    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, "passed")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, "failure", self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self._record(test, "error", self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self._record(test, "skipped", reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._record(test, "passed")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._record(test, "failure", "unexpected success")


def junit(cases, name):
    suite = ET.Element("testsuite", name=name, tests=str(len(cases)),
                       failures=str(sum(c[1] == "failure" for c in cases)),
                       errors=str(sum(c[1] == "error" for c in cases)),
                       skipped=str(sum(c[1] == "skipped" for c in cases)))
    for test, outcome, detail, seconds in cases:
        cls = type(test)
        case = ET.SubElement(suite, "testcase", classname=f"{cls.__module__}.{cls.__qualname__}",
                             name=getattr(test, "_testMethodName", str(test)), time=f"{seconds:.3f}")
        if outcome != "passed":
            ET.SubElement(case, outcome, message=detail.strip().splitlines()[-1][:200] if detail.strip() else outcome).text = detail
    return ET.ElementTree(suite)


def main(argv):
    if len(argv) != 3:
        sys.exit(__doc__.strip().splitlines()[2])
    test_file, out = Path(argv[1]), Path(argv[2])
    sys.path.insert(0, str(test_file.parent))
    spec = importlib.util.spec_from_file_location(test_file.stem, test_file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[test_file.stem] = module
    spec.loader.exec_module(module)
    tests = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = unittest.TextTestRunner(resultclass=Recording).run(tests)
    out.parent.mkdir(parents=True, exist_ok=True)
    junit(result.cases, test_file.stem).write(out, encoding="unicode", xml_declaration=True)
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main(sys.argv)
