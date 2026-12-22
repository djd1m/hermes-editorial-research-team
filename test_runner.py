import unittest
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).parent/'scripts'))

class TeamRunnerTests(unittest.TestCase):
 def test_command_pins_model_effort_without_changing_user_config(self):
  from team_runner import build_command
  cmd=build_command({'provider':'openai-codex','model':'gpt-6.2-sol','reasoning':'high'},Path('/a prompt.md'),90)
  self.assertEqual(cmd[0:2],['hermes','chat'])
  self.assertEqual(cmd[cmd.index('--model')+1],'gpt-6.2-sol')
  self.assertEqual(cmd[cmd.index('--reasoning')+1],'high')
  self.assertIn('--ignore-user-config',cmd)
  self.assertNotIn('--yolo',cmd)
  self.assertEqual(cmd[cmd.index('--query-file')+1],'/a prompt.md')

 def test_missing_result_cannot_be_reported_completed(self):
  from team_runner import completed_ok
  self.assertFalse(completed_ok({'model':'gpt-6.3-astra'},0,{'model':'gpt-6.3-astra'},{}))

 def test_wrong_model_is_rejected(self):
  from team_runner import completed_ok
  self.assertFalse(completed_ok({'model':'gpt-6.3-astra'},0,{'model':'other'},{'exit_code':0,'text':'done'}))

 def test_failed_process_is_rejected(self):
  from team_runner import completed_ok
  self.assertFalse(completed_ok({'model':'gpt-6.3-astra'},1,{'model':'gpt-6.3-astra'},{'exit_code':0,'text':'done'}))

 def test_matching_completed_result_is_accepted(self):
  from team_runner import completed_ok
  self.assertTrue(completed_ok({'model':'gpt-6.3-astra'},0,{'model':'gpt-6.3-astra'},{'exit_code':0,'text':'done'}))

if __name__=='__main__':unittest.main()
