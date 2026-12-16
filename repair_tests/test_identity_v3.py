import unittest
from test_evidence_standalone import e

class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.blocks = [{'id':'T','table_cells':[['Model','MAE (percentage points)','RMSE (percentage points)','R²','Latency (ms)'],['Linear Regression','3.82','4.76','0.881','1.8'],['Hybrid TCN-GRU','1.24','1.67','0.972','14.6']]}, {'id':'A','text':'The finalized framework achieved a coefficient of determination of 0.972, compared with 0.881 for the conventional linear regression baseline.'}, {'id':'B','text':'The finalized Hybrid TCN-GRU architecture achieved an RMSE of 1.67 percentage points during independent evaluation.'}]
    def query(self,q): return e.lookup_evidence(q,e.build_evidence_index(self.blocks))
    def test_baseline_contamination(self):
        self.assertEqual({(r['model'],r['value']) for r in self.query('final model MAE RMSE R² latency')},{('Hybrid TCN-GRU',v) for v in (1.24,1.67,.972,14.6)})
    def test_identity(self):
        self.assertIn('Final model: Hybrid TCN-GRU',e.format_evidence_answer(self.query('Which model is the finalized proposed architecture?')))
    def test_minimum(self):
        r=self.query('Which model achieved the lowest latency?')[0]
        self.assertEqual((r['model'],r['value'],r['status']),('Linear Regression',1.8,'unspecified'))
    def test_order(self):
        self.blocks[0]['table_cells'][1:]=reversed(self.blocks[0]['table_cells'][1:])
        self.test_baseline_contamination()
    def test_ambiguous(self):
        self.blocks.append({'id':'C','text':'The finalized Linear Regression model achieved an MAE of 3.82 percentage points.'})
        self.assertFalse(self.query('Which model is the finalized architecture?'))
        self.assertFalse(any(r['table_row'] is not None for r in self.query('final model MAE RMSE latency')))
    def test_no_identity(self):
        self.blocks=self.blocks[:1]
        self.assertFalse(self.query('final model MAE RMSE latency'))
