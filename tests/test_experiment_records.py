import copy
import unittest

from research_engine.intelligence.experiment_records import extract_experiment_records
from research_engine.validation.experiment_records import (
    experiment_evolution, reproducibility_report, validate_experiment_records,
)


def notes(block_id, text, filename='trial.txt', **extra):
    return {'id': block_id, 'text': text, 'filename': filename, 'page': 2, 'source_index': 1, **extra}


RUNS = """Experiment ID: Optical-stability
Hypothesis: Increased integration time improves measurement stability.
Run 01: preliminary
Procedure: Collect independent readings using the same detector.
Parameters:
Epochs: 20
Optimizer: Adam
Learning rate: 0.001
Batch size: 16
Sampling interval was a 5 minute interval.
Validation accuracy was 91.8%.
Conclusion: A repeat measurement is required.
Run 02: final
Procedure: Repeat the same detector protocol on the held-out set.
Parameters:
Epochs: 30
Optimizer: SGD
Learning rate: 0.0005
Sampling interval was a 5 minute interval.
Dropout probability of 0.2.
Validation accuracy was 93.4%.
Conclusion: The observed change requires independent replication."""


class ExperimentRecordTests(unittest.TestCase):
    def test_identified_runs_and_separate_studies(self):
        first = notes('a', RUNS)
        second = notes('b', 'Experiment: Humidity study\nRun 01\nResults: Accuracy was 85%.', 'other.md')
        snapshot = extract_experiment_records([first, second])
        self.assertEqual(len(snapshot['experiments']), 2)
        study = snapshot['experiments'][0]
        self.assertEqual([r['label'] for r in study['runs']], ['01', '02'])
        reports = validate_experiment_records(snapshot)
        old, new = (reports[run['id']] for run in study['runs'])
        self.assertEqual({p['name']:p['value'] for p in old['fields']['parameters']},
                         {'epochs':'20', 'optimizer':'Adam', 'learning_rate':'0.001', 'batch_size':'16', 'sampling_interval':'5'})
        self.assertTrue(any(p['value'] == '93.4' for p in new['fields']['results']))
        self.assertEqual(old['fields']['hypothesis'][0]['evidence'][0]['block_id'], 'a')
        self.assertNotEqual(study['runs'][0]['id'], snapshot['experiments'][1]['runs'][0]['id'])
        again = extract_experiment_records([first, second])
        self.assertEqual(snapshot, again)

        changes, = experiment_evolution(snapshot, reports)
        by_name = {item['name']:item['status'] for item in changes['changes']}
        for name in ('epochs','optimizer','learning_rate','accuracy'):
            self.assertEqual(by_name[name], 'modified')
        self.assertEqual(by_name['batch_size'], 'removed')
        self.assertEqual(by_name['sampling_interval'], 'unchanged')
        self.assertEqual(by_name['dropout'], 'added')
        self.assertEqual(by_name['hypothesis'], 'unchanged')
        self.assertFalse(new['conflicts'])

    def test_conflicts_and_missing_are_validation_results(self):
        source = notes('a', 'Experiment: Two sensors\nRun 08\nResults: Accuracy was 91.8%.\nAccuracy was 93.4%.')
        snapshot = extract_experiment_records([source])
        before = copy.deepcopy(snapshot)
        run = snapshot['experiments'][0]['runs'][0]
        report = validate_experiment_records(snapshot)[run['id']]
        self.assertEqual(snapshot, before)
        self.assertEqual({finding['field'] for finding in report['missing']}, {'hypothesis','procedure','parameters','conclusions'})
        self.assertEqual({entry['value'] for entry in report['conflicts'][0]['candidates']}, {'91.8','93.4'})
        evidence = report['conflicts'][0]['candidates'][0]['evidence'][0]
        self.assertEqual((evidence['block_id'], evidence['page']), ('a', 2))
        self.assertIn('Accuracy was', evidence['excerpt'])

    def test_copy_aliases_and_manual_version_trail(self):
        text = 'Experiment: Humidity\nRun A\nHypothesis: Added capacity reduces residual noise.\nOptimizer: Adam\nAccuracy was 92%.'
        snapshot = extract_experiment_records([notes('T',text),notes('D',text,'copy.docx')])
        exp, = snapshot['experiments']
        run, = exp['runs']
        hypothesis, = run['fields']['hypothesis']
        self.assertEqual({ref['block_id'] for ref in hypothesis['evidence']}, {'T','D'})
        revision = copy.deepcopy(snapshot)
        key = ':'.join([exp['id'],run['id'],'hypothesis'])
        revision['edits'][key] = [{'target':hypothesis['id'], 'name':'hypothesis', 'value':'Edited hypothesis.',
                                    'unit':'','at':'2026-12-12T02:00:00Z'}]
        reviewed = validate_experiment_records(revision)
        field, = reviewed[run['id']]['fields']['hypothesis']
        self.assertEqual(field['origin'], 'manual')
        self.assertFalse(field['evidence'])
        self.assertEqual(field['prior_evidence'], hypothesis['evidence'])
        diffs = experiment_evolution(revision, reviewed, snapshot)
        self.assertTrue(any(d['name'] == 'hypothesis' and d['status'] == 'modified' for d in diffs[0]['changes']))
        report = reproducibility_report(revision, reviewed, diffs)
        for marker in ['Edited hypothesis.', 'Prior value evidence', 'copy.docx', 'Unspecified.', 'independent review']:
            self.assertIn(marker, report)

    def test_reports_have_actual_unit_changes(self):
        snapshot = extract_experiment_records([notes('u', 'Experiment: Timing\nRun 1\nLatency was 2 ms.\nRun 2\nLatency was 2 seconds.')])
        runs = validate_experiment_records(snapshot)
        changed = experiment_evolution(snapshot, runs)[0]['changes']
        latency = next(item for item in changed if item['name'] == 'latency')
        self.assertEqual(latency['status'], 'modified')
        self.assertNotEqual(latency['before'][0]['unit'], latency['after'][0]['unit'])


if __name__ == '__main__':
    unittest.main()
