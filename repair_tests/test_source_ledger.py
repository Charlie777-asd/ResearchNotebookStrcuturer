import unittest
import importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location("source_ledger", Path(__file__).resolve().parents[1] / "research_engine/validation/source_ledger.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
audit_source_ids, exact_duplicate_ids = module.audit_source_ids, module.exact_duplicate_ids

class LedgerTests(unittest.TestCase):
    def test_exact_anchor_not_prefix(self):
        self.assertFalse(audit_source_ids([{'id':'B1'}], {'B10'})['ok'])
    def test_review(self):
        self.assertTrue(audit_source_ids([{'id':'B1'}], set(), ['B1'])['ok'])
    def test_repeated_identity(self):
        self.assertFalse(audit_source_ids([{'id':'B1'},{'id':'B1'}], {'B1'})['ok'])
    def test_near_duplicate_not_removed(self):
        blocks=[{'id':'A','text':'RMSE 2.18'},{'id':'B','text':'RMSE 3.18'}]
        self.assertEqual(exact_duplicate_ids(blocks,[{'block_id':'B','duplicate_of':'A','kind':'near_duplicate'}]),set())
    def test_exact_duplicate(self):
        blocks=[{'id':'A','text':'Same'},{'id':'B','text':'Same'}]
        self.assertTrue(audit_source_ids(blocks,{'A'},duplicates=[{'block_id':'B','duplicate_of':'A','kind':'exact'}])['ok'])
    def test_missing_id(self):
        self.assertFalse(audit_source_ids([{'text':'lost'}],set())['ok'])
