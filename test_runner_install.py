import tempfile, unittest
from pathlib import Path
from install_intake_runner import install_runner

class RunnerInstallTests(unittest.TestCase):
    def test_atomic_install_preserves_prior_version_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source.py';target=root/'deployed'/'runner.py'
            source.write_text('version=1\n')
            self.assertTrue(install_runner(source,target))
            self.assertFalse(install_runner(source,target))
            source.write_text('version=2\n');install_runner(source,target)
            self.assertEqual(target.read_text(),'version=2\n')
            self.assertEqual(next((target.parent/'runner-history').glob('*.py')).read_text(),'version=1\n')
            source.write_text('not valid python!')
            with self.assertRaises(SyntaxError):install_runner(source,target)
            self.assertEqual(target.read_text(),'version=2\n')
