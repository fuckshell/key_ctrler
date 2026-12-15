"""Read-only fixtures: the adapter must not silently discard model-read rows."""
import sys,json,unittest
from pathlib import Path
from unittest.mock import patch
R=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(R/'wechat-antigravity'),str(R/'wechat-media')]
import vision_pipeline as v
import repair_backlog_2489 as b

class LosslessTranscriptionTests(unittest.TestCase):
 def value(self):
  return {'summary':'完整教学资料','content_type':'table','confidence':0.95,
    'evidence':['原图逐行读取'],'readable_text':[f'条款{i}'for i in range(35)],
    'table_rows':['编号 | 内容']+[f'{i} | 项目{i}'for i in range(1,101)],
    'screening_decision':'summary_complete','screening_reason':'完整读取'}
 def test_primary_keeps_last_notice_and_last_table_row(self):
  data=self.value()
  with patch.object(v,'_flash_structured',return_value=(data,'gemini','gemini-flash')):
   result=v._ollama_structured_summary(Path('/fixture.jpg'),'fixture')
  self.assertTrue(result['ok'])
  self.assertEqual(result['readable_text'],data['readable_text'])
  self.assertEqual(result['table_rows'],data['table_rows'])
  self.assertIn('100 | 项目100',result['answer'])
 def test_detail_and_api_keep_complete_saved_output(self):
  for api_only in (False,True):
   with self.subTest(api_only=api_only):
    data=self.value();response={'ok':True,'answer':json.dumps(data,ensure_ascii=False),'provider':'gemini','model':'gemini-flash'}
    with patch.object(v,'_gemini',return_value=response.copy()),patch.object(v,'_gemini_api',return_value=response.copy()):
     result=v._gemini_structured_summary(Path('/fixture.jpg'),'fixture',api_only=api_only,detail_required=True)
    self.assertTrue(result['ok'])
    self.assertEqual(result['readable_text'],data['readable_text'])
    self.assertEqual(result['table_rows'],data['table_rows'])
    self.assertIn('条款34',result['answer']);self.assertIn('100 | 项目100',result['answer'])
 def test_lossless_serialization_does_not_invent_two_read_proof(self):
  data=self.value()
  with patch.object(v,'_flash_structured',return_value=(data,'gemini','gemini-flash')):
   result=v._ollama_structured_summary(Path('/fixture.jpg'),'fixture')
  self.assertNotEqual(result.get('confidence_source'),'program-two-pass-table-consensus')
  self.assertNotIn('input_provenance',result)
  partial={**result,'accepted':True,'summary':'完整表格','readable_text':'A | B\nx | ',
   'evidence':['fixture'],'file':'/fixture.jpg','file_sha':'a'*64,'screening_decision':'summary_complete',
   'content_type':'table','confidence':0.95,'table_rows':['A | B','x | ']}
  self.assertTrue(b.valid_result(partial))
  for failure in ({'ok':False},{'error':'provider-failed'},{'result_unknown':True},{'bytes_verified':False}):
   with self.subTest(failure=failure):
    self.assertFalse(b.valid_result({**partial,**failure}))

if __name__=='__main__':
 with patch('requests.sessions.Session.request',side_effect=AssertionError('network forbidden')),patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('network forbidden')):
  unittest.main()
