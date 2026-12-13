import unittest
from test_evidence_standalone import e
class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.records=e.build_evidence_index([{'id':'a','text':'The finalized QRoute-Hybrid architecture achieved an optimality gap of 4.6%.'},{'id':'b','text':'The preliminary configuration achieved an average route distance of 132.7 kilometers.'},{'id':'t','table_cells':[['Model','Distance (km)','Feasible Solutions (%)','Optimality Gap (%)','Execution Time (s)','Fracture toughness (MPa√m)'],['Nearest Neighbor','156.8','88.2','28.4','0.4','7'],['QRoute-Hybrid','118.4','96.8','4.6','4.8','9'],['Genetic Algorithm','134.6','92.4','15.2','3.6','8']]}])
    def test_unknown_header(self):
        r=e.lookup_evidence('Genetic Algorithm fracture toughness',self.records)
        self.assertEqual([(x['value'],x['unit']) for x in r],[(8,'MPa√m')])
    def test_quantum_metrics(self):
        r=e.lookup_evidence('final route distance, feasible solution rate, optimality gap and execution time',self.records)
        self.assertEqual([x['value'] for x in r],[118.4,96.8,4.6,4.8])
    def test_shortest(self):
        self.assertEqual(e.lookup_evidence('shortest execution time',self.records)[0]['value'],.4)
    def test_preliminary(self):
        self.assertEqual(e.lookup_evidence('preliminary route distance',self.records)[0]['value'],132.7)
    def test_absolute(self):
        r=e.lookup_evidence('absolute reduction in route distance',e.build_evidence_index([{'id':'x','text':'The finalized framework reduced average route distance by 38.4 kilometers relative to the nearest-neighbor baseline.'}]))
        self.assertEqual([x['value'] for x in r],[38.4])
