"""Parent-owned deployment contracts, independent of mocked model results."""
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class DeploymentContracts(unittest.TestCase):
    def test_workflow_declares_every_trusted_interpreter_path_dependency(self):
        document = yaml.load((ROOT / '.github/workflows/p5-ft-d01.yml').read_text(
            encoding='utf-8'), Loader=yaml.BaseLoader)
        for job in document['jobs'].values():
            for step in job['steps']:
                if '$env:BATLAB_REPO_PATH' in step.get('run', ''):
                    environment = dict(document.get('env', {}))
                    environment.update(job.get('env', {}))
                    environment.update(step.get('env', {}))
                    self.assertEqual(environment.get('BATLAB_REPO_PATH'),
                        '${{ vars.BATLAB_REPO_PATH }}',
                        'The production step references BATLAB_REPO_PATH without exporting '
                        'the trusted repository variable; runner startup would fail.')

    def test_exported_snapshots_account_for_cli_git_repository_requirement(self):
        # SourceWorker's actual CLI contract is independent of fake workers:
        # `codex exec --help` defines --skip-git-repo-check as necessary outside
        # Git. The existing base generate method does not supply that option.
        # The deployment must therefore explicitly handle this boundary. The
        # full implementation and tests for that handling are independently
        # reviewed; this sentinel rejects silently assuming a stripped export
        # is already a repository.
        code = '\n'.join(path.read_text(encoding='utf-8') for path in
                         (ROOT / 'scripts').glob('p5_ft_d01*.py'))
        self.assertTrue('.git' in code or '--skip-git-repo-check' in code,
            'SourceWorker.generate invokes codex exec without --skip-git-repo-check. '
            'A fresh exported snapshot is outside Git. Explicitly prepare a trusted '
            'empty/source-only repository, or adapt SourceWorker without relaxing MXC, '
            'and add a direct regression for the production launch contract.')


if __name__ == '__main__':
    unittest.main()
