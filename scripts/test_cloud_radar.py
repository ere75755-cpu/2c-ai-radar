import os,sys,tempfile,json,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
import cloud_radar as c
class CloudTests(unittest.TestCase):
 def setUp(self):
  root=c.BASE/'.test_runs';root.mkdir(exist_ok=True)
  self.tmp=tempfile.TemporaryDirectory(dir=root);self.original=c.STATE;c.STATE=Path(self.tmp.name)
 def tearDown(self):c.STATE=self.original;self.tmp.cleanup()
 def test_budget_disabled_and_zero_cap_never_calls_api(self):
  with patch.dict(os.environ,{'RADAR_ENABLE_MODELS':'false'},clear=False),patch('openai.OpenAI') as api:
   with self.assertRaises(c.BudgetStop):c.model_json('system','input')
   api.assert_not_called()
  with patch.dict(os.environ,{'RADAR_ENABLE_MODELS':'true','RADAR_DAILY_RMB':'0','RADAR_MONTHLY_RMB':'100'},clear=False),patch('openai.OpenAI') as api:
   with self.assertRaises(c.BudgetStop):c.model_json('system','input')
   api.assert_not_called()
 def test_reservation_failure_prevents_spend(self):
  with patch.dict(os.environ,{'RADAR_ENABLE_MODELS':'true','RADAR_DAILY_RMB':'5','RADAR_MONTHLY_RMB':'100'},clear=False),patch('openai.OpenAI') as api,patch.object(c,'persist_budget',side_effect=c.ModelFailure('offline')):
   with self.assertRaises(c.ModelFailure):c.model_json('system','input')
   api.assert_not_called()
 def test_timeout_keeps_reservation(self):
  client=MagicMock();client.chat.completions.create.side_effect=TimeoutError()
  with patch.dict(os.environ,{'RADAR_ENABLE_MODELS':'true','RADAR_DAILY_RMB':'5','RADAR_MONTHLY_RMB':'100','GITHUB_ACTIONS':'false','LITELLM_API_KEY':'offline-test-only','LITELLM_BASE_URL':'https://example.invalid/v1'},clear=False),patch('openai.OpenAI',return_value=client):
   with self.assertRaises(c.ModelFailure):c.model_json('system','input')
  ledger=c.load(c.STATE/'budget.json',{});self.assertGreater(ledger['days'][c.today()],0);self.assertEqual(ledger['requests'],1)
 def test_fetch_checkpoint_does_not_skip_failed_page(self):
  response=MagicMock();response.status_code=200;response.headers={};response.json.return_value={'data':{'posts':{'edges':[{'node':{'id':'1'}}],'pageInfo':{'hasNextPage':True,'endCursor':'page-one'}}}}
  import fetch_producthunt
  with patch.dict(os.environ,{'PRODUCTHUNT_TOKEN':'offline-test-only'},clear=False),patch.object(fetch_producthunt,'normalize_product',side_effect=lambda node,date:{'source_product_id':node['id']}),patch('requests.post',side_effect=[response,c.requests.Timeout()]),patch('time.sleep'):
   with self.assertRaises(RuntimeError):c.fetch([],{'completeThrough':'2026-11-25T16:00:00+00:00'})
  self.assertEqual(c.load(c.STATE/'fetch_cursor.json',{})['after'],'page-one');self.assertEqual(len(c.load(c.STATE/'raw.json.gz',[])),1)
 def test_merge_retains_non_ai_and_manual_annotations(self):
  import classify_products
  rows=[{'source_product_id':'1'},{'source_product_id':'2'}]
  with patch.object(classify_products,'rule_classify',return_value={}),patch.object(classify_products,'to_dashboard',side_effect=lambda r,c:{'sourceProductId':r['source_product_id'],'isAI':False,'name':'Record'}):
   pool=c.merge(rows,[{'id':1,'sourceProductId':'1','teamNote':'preserve'}],[])
  self.assertEqual(len(pool),2);self.assertEqual(pool[0]['teamNote'],'preserve');self.assertFalse(pool[1]['isAI'])
if __name__=='__main__':unittest.main()
