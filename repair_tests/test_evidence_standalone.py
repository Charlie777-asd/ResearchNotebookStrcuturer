"""Dependency-free regression checks for scientific evidence and discourse signals."""
import importlib.util
import sys
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'research_engine/intelligence' / (name+'.py'))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod
e = load('evidence_index')
r = load('role_signals')
class EvidenceTests(unittest.TestCase):
    def test_table_identity(self):
        records=e.build_evidence_index([{'id':'T','content_type':'table','table_cells':[['Model','Specificity (%)','F1-score','Latency (ms)'],['Random Forest','93.6','0.927','12'],['Gradient Boosting','95.2','0.956','18']]}])
        self.assertEqual(e.lookup_evidence('specificity of Random Forest',records)[0]['value'],93.6)
        self.assertEqual(e.lookup_evidence('F1-score of Gradient Boosting',records)[0]['value'],.956)
        self.assertEqual(e.lookup_evidence('lowest latency',records)[0]['value'],12)
    def test_counts(self):
        records=e.build_evidence_index([{'id':'B','text':'The initial dataset contained 466,560 observations. After removing corrupted measurements, 438,720 observations remained.'}])
        self.assertEqual(e.lookup_evidence('observations remaining after cleaning',records)[0]['value'],438720)
        self.assertEqual(e.lookup_evidence('initial observations',records)[0]['value'],466560)
    def test_no_nearby_number(self):
        records=e.build_evidence_index([{'id':'B','text':'RMSE was evaluated using 9 samples.'}])
        self.assertFalse(e.lookup_evidence('RMSE',records))
    def test_explicit_values(self):
        records=e.build_evidence_index([{'id':'B','text':'The finalized model achieved a detection sensitivity of 96.4%, with an average processing latency of 18 milliseconds per measurement.'}])
        self.assertEqual(e.lookup_evidence('final sensitivity',records)[0]['value'],96.4)
        self.assertEqual(e.lookup_evidence('final latency',records)[0]['unit'],'ms')
    def test_percentage_points(self):
        records=e.build_evidence_index([{'id':'B','text':'The proposed approach improved classification accuracy by 8.5 percentage points relative to conventional monitoring.'}])
        self.assertTrue(any(x['unit']=='percentage points' and x['value']==8.5 for x in records))
    def test_roles(self):
        self.assertEqual(r.explicit_role('Breiman, L. (2001). Random forests. Machine Learning, 45, 5–32.'),'references')
        self.assertEqual(r.explicit_role('Subsequent investigations should examine automated recalibration.'),'conclusion')
        self.assertEqual(r.explicit_role('No experimental evidence was collected regarding reductions in costs.'),'discussion')
        self.assertEqual(r.explicit_role('Remember to submit the electricity bill before Friday.'),'administrative')
if __name__=='__main__': unittest.main()
