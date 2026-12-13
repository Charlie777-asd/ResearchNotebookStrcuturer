import unittest
from test_evidence_standalone import e, r
class CyberEvidence(unittest.TestCase):
    def setUp(self):
        self.blocks=[{'id':'table','table_cells':[['Model','Accuracy (%)','Macro F1','FPR (%)','Latency (ms)','Memory (MB)'],['Signature-based','89.4','0.871','6.4','2.1','42'],['Random Forest','94.8','0.931','3.9','5.8','126'],['Standalone CNN','96.1','0.949','2.7','11.2','184'],['Hybrid CNN-GB','97.2','0.963','1.8','7.4','148']]}]
        texts=['The finalized Hybrid CNN-GB architecture achieved a false positive rate of 1.8% during independent evaluation.','The finalized network intrusion detection framework achieved a macro-averaged F1-score of 0.963 while maintaining an average processing latency of 7.4 milliseconds per network flow.','The original dataset contained 2,480,000 network flows. Following duplicate removal, invalid timestamp correction and exclusion of incomplete records, 2,136,400 flows remained.','An initial experimental configuration employed 84 input attributes. Subsequent feature selection reduced the finalized representation to 32 attributes.','Earlier development records specified a training duration of 80 epochs. The finalized neural feature extractor instead terminated after 46 epochs using early stopping.','The neural feature extractor was optimized using Adam with a learning rate of 0.0003 and a batch size of 64.','The finalized model required 148 MB of peak memory during inference. Its serialized model artifact occupied 12.6 MB of disk storage.','The final framework reduced the false positive rate by 4.6 percentage points relative to the signature-based baseline.','The relative reduction in false positive rate was approximately 71.9%.']
        self.blocks += [{'id':str(i),'text':t} for i,t in enumerate(texts)]
        self.records=e.build_evidence_index(self.blocks)
    def check(self,q,values):
        self.assertEqual({x['value'] for x in e.lookup_evidence(q,self.records)},set(values))
    def test_multi(self): self.check('final accuracy F1 and latency',[97.2,.963,7.4])
    def test_min(self): self.check('lowest latency',[2.1])
    def test_model(self): self.check('Random Forest false positive rate',[3.9])
    def test_count(self): self.check('cleaned network flows',[2136400])
    def test_attributes(self): self.check('final attributes',[32])
    def test_epochs(self): self.check('final epochs',[46])
    def test_training(self): self.check('learning rate and batch size',[.0003,64])
    def test_resources(self): self.check('final memory and disk size',[148,12.6])
    def test_absolute(self): self.check('absolute reduction in false positive rate',[4.6])
    def test_relative(self): self.check('relative reduction in false positive rate',[71.9])
    def test_edit(self):
        self.blocks[0]['table_cells'][2][3]='4.2'
        self.records=e.build_evidence_index(self.blocks)
        self.check('Random Forest FPR',[4.2])
    def test_roles(self):
        self.assertEqual(r.explicit_role('Network flows originating from the same communication session were assigned to the same partition to prevent information leakage.'),'methodology')
        self.assertEqual(r.explicit_role('Collect the semester examination hall ticket and renew the mobile internet subscription before Monday.'),'administrative')
        self.assertEqual(r.explicit_role('The findings demonstrate the potential of combining neural feature extraction with ensemble classification.'),'conclusion')
if __name__=='__main__': unittest.main()
