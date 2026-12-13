import unittest
from test_evidence_standalone import e,r
class BatteryRepair(unittest.TestCase):
 def setUp(self):
  self.records=e.build_evidence_index([{'id':'T','table_cells':[['Model','MAE (percentage points)','RMSE (percentage points)','R²','Latency (ms)'],['Linear Regression','3.82','4.76','.881','1.8'],['Standalone GRU','1.89','2.38','.951','19.3'],['Hybrid TCN-GRU','1.24','1.67','.972','14.6']]},{'id':'A','text':'The finalized Hybrid TCN-GRU architecture achieved an RMSE of 1.67 percentage points during independent evaluation.'},{'id':'B','text':'The finalized battery health prediction framework achieved a mean absolute error of 1.24 percentage points and an average inference latency of 14.6 milliseconds.'},{'id':'C','text':'The original dataset contained 864,000 measurement records. Following the removal of corrupted sensor readings, incomplete charging cycles and duplicate timestamps, 792,480 valid records remained.'}])
 def test_multi(self):
  found=e.lookup_evidence('What are the final model’s MAE, RMSE, R² and latency?',self.records)
  self.assertEqual({(x['metric'],x['value'],x['unit'],x['model']) for x in found},{('mae',1.24,'percentage points','Hybrid TCN-GRU'),('rmse',1.67,'percentage points','Hybrid TCN-GRU'),('r2',.972,'','Hybrid TCN-GRU'),('latency',14.6,'ms','Hybrid TCN-GRU')})
 def test_count(self):
  self.assertEqual([x['value'] for x in e.lookup_evidence('How many measurement records remained after cleaning?',self.records)],[792480])
 def test_roles(self):
  for text,role in [('Pay the hostel accommodation fee and collect the laboratory record book from the department office.','administrative'),('The extracted attributes included terminal voltage.','methodology'),('The temporal convolutional component employed 64 filters.','methodology'),('Prediction errors increased noticeably at 40°C.','discussion'),('The estimated computational energy consumption was 0.42 joules per prediction.','results'),('The findings demonstrate the feasibility of combining temporal convolutional processing with recurrent learning.','conclusion'),('Nevertheless, extensive operational validation remains necessary.','discussion'),('The finalized model was not deployed in a commercial electric vehicle.','discussion')]:
   self.assertEqual(r.explicit_role(text),role)
