import unittest
from test_evidence_standalone import e,r
class RepairV4(unittest.TestCase):
    def test_delta(self):
        blocks=[{'id':'a','text':'The finalized framework reduced RMSE by 3.46 volumetric percentage points relative to the persistence baseline.'},{'id':'b','text':'The final model achieved RMSE of 2.18 percentage points.'}]
        result=e.lookup_evidence('What is the absolute reduction in RMSE?',e.build_evidence_index(blocks))
        self.assertEqual([(x['value'],x['unit']) for x in result],[(3.46,'volumetric percentage points')])
    def test_missing_delta(self):
        self.assertFalse(e.lookup_evidence('absolute reduction in RMSE',e.build_evidence_index([{'id':'b','text':'The final model achieved RMSE of 2.18 percentage points.'}])))
    def test_preliminary_unit(self):
        result=e.lookup_evidence('preliminary RMSE',e.build_evidence_index([{'id':'a','text':'The preliminary neural network achieved an RMSE of 3.46 volumetric percentage points during validation.'}]))
        self.assertEqual(result[0]['unit'],'volumetric percentage points')
    def test_roles(self):
        for text,role in [('R² = 1 − [Σ(yᵢ − ŷᵢ)² / Σ(yᵢ − ȳ)²]','methodology'),('In these equations, n denotes the number of observations.','methodology'),('The evaluation utilized mean absolute error.','methodology'),('The gradient-boosting component utilized 250 estimators with a maximum tree depth of 5.','methodology'),('Previous agricultural investigations have demonstrated that soil moisture forecasting can benefit.','related_work'),('The comparative experimental evaluation produced the following measurements:','results'),('The experimental findings demonstrate the feasibility of combining techniques.','conclusion'),('The proposed framework establishes a foundation for monitoring.','conclusion'),('The available dataset did not contain measurements from desert regions.','discussion'),('Prediction errors increased during periods of heavy rainfall.','discussion')]:
            with self.subTest(text=text): self.assertEqual(r.explicit_role(text),role)
