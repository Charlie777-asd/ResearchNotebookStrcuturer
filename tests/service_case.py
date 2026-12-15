"""Run service integration tests with the same process boundary as Gunicorn.

Earlier direct-engine tests import the full scientific stack into the test host.
A production web worker never runs that stack in-process. Run the entire case
(including setUp and tearDown) in a clean interpreter when discovery mixed them.
"""
import os
import subprocess
import sys
import unittest


class ServiceCase(unittest.TestCase):
    def run(self, result=None):
        if "sklearn" not in sys.modules or os.environ.get("STRUCTURA_TEST_CHILD"):
            return super().run(result)
        result = result or self.defaultTestResult()
        result.startTest(self)
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "-v", self.id()],
                env=dict(os.environ, STRUCTURA_TEST_CHILD="1",
                         PYTHONPATH=os.pathsep.join(sys.path)),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=200,
                text=True, errors="replace")
            if proc.returncode or "Ran 1 test in " not in proc.stdout or "OK" not in proc.stdout.splitlines():
                self.fail(proc.stdout)
            for line in proc.stdout.splitlines():
                if "MEASURE " in line:
                    print(line[line.index("MEASURE "):], flush=True)
        except AssertionError:
            result.addFailure(self, sys.exc_info())
        except Exception:
            result.addError(self, sys.exc_info())
        else:
            result.addSuccess(self)
        finally:
            result.stopTest(self)
        return result
