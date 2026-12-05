import os, sys, unittest
from unittest.mock import patch

import bounded_command


class BoundedCommandTests(unittest.TestCase):
    def test_finishes_normally(self):
        self.assertEqual(bounded_command.run([sys.executable, "-c", "pass"], 10), 0)

    def test_slow_command_is_stopped_and_reported_as_timeout(self):
        self.assertEqual(bounded_command.run([sys.executable, "-c", "import time; time.sleep(30)"], 0.2), 124)

    def test_permission_error_while_stopping_does_not_crash_the_run(self):
        real = os.killpg
        def refuse(pid, sig):
            raise PermissionError(1, "Operation not permitted")
        with patch.object(bounded_command.os, "killpg", side_effect=refuse):
            code = bounded_command.run([sys.executable, "-c", "import time; time.sleep(30)"], 0.2)
        self.assertEqual(code, 124)


if __name__ == "__main__":
    unittest.main()
