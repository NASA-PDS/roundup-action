# encoding: utf-8

'''Tests that the requirements step names the upcoming release for stable roundups (#194).'''

import unittest
from unittest import mock

from pds.roundup import step
from pds.roundup.step import RequirementsStep


def _run(stable, future_release):
    '''Run the step with everything external stubbed; return the ``requirement-report`` argv.'''
    assembly = mock.Mock()
    assembly.isStable.return_value = stable
    requirementsStep = RequirementsStep(assembly)
    with mock.patch.object(RequirementsStep, 'getToken', return_value='token'), \
            mock.patch.object(RequirementsStep, 'getOwner', return_value='NASA-PDS'), \
            mock.patch.object(RequirementsStep, 'getRepository', return_value='repo'), \
            mock.patch.object(RequirementsStep, 'pull_branch'), \
            mock.patch.object(RequirementsStep, 'get_branch_ref', return_value='main'), \
            mock.patch.object(RequirementsStep, '_determineFutureRelease', return_value=future_release), \
            mock.patch.object(step, 'commit'), \
            mock.patch.object(step, 'invoke', return_value='docs/requirements/v1.2.3/REQUIREMENTS.md') as invoke:
        requirementsStep.execute()
    return invoke.call_args[0][0]


class RequirementsStepTest(unittest.TestCase):
    def test_stable_passes_upcoming_release(self):
        argv = _run(True, '1.2.3')
        self.assertEqual('v1.2.3', argv[argv.index('--release') + 1])
        self.assertNotIn('--dev', argv)

    def test_stable_with_unknown_release_omits_option(self):
        self.assertNotIn('--release', _run(True, '«unknown»'))

    def test_unstable_uses_dev_and_no_release(self):
        argv = _run(False, '1.2.3')
        self.assertIn('--dev', argv)
        self.assertNotIn('--release', argv)


if __name__ == '__main__':
    unittest.main()
