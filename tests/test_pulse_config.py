import os
import unittest
from unittest.mock import patch

from server import app


class PulseConfigTests(unittest.TestCase):
    def test_configuration_defaults_off_and_does_not_cache(self):
        with patch.dict(os.environ, {'STRUCTURA_PULSE_ENABLED':'0'}):
            response = app.test_client().get('/api/pulse/config')
        self.assertEqual(response.get_json(), {'enabled':False})
        self.assertEqual(response.headers['Cache-Control'], 'no-store')

    settings = {
        'STRUCTURA_PULSE_ENABLED': '1',
        'STRUCTURA_PULSE_URL': 'https://qa-pulse-project.supabase.co',
        'STRUCTURA_PULSE_SERVICE_ROLE_KEY': 'sb_secret_server_only_fixture',
    }
    payload = {'name': 'Reader', 'rating': 4, 'comment': 'A useful workflow.'}

    def test_only_availability_is_exposed(self):
        with patch.dict(os.environ, self.settings):
            self.assertEqual(app.test_client().get('/api/pulse/config').get_json(), {'enabled': True})
        with patch.dict(os.environ, {**self.settings, 'STRUCTURA_PULSE_SERVICE_ROLE_KEY': ''}):
            response = app.test_client().post('/api/pulse/feedback', json=self.payload)
            self.assertEqual(response.status_code, 503)

    def test_validation_precedes_storage(self):
        for field, value in [('name', '  '), ('name', 'x'*49), ('rating', True), ('rating', 0),
                             ('rating', 6), ('comment', 'short'), ('comment', 'x'*2001), ('extra', 1)]:
            response = app.test_client().post('/api/pulse/feedback', json={**self.payload, field: value})
            self.assertEqual(response.status_code, 400, field)

    @patch('pulse_api.HTTPSConnection')
    def test_private_insert_duplicate_failure_and_rate_limit(self, connection):
        from pulse_api import _attempts
        db = connection.return_value
        response = db.getresponse.return_value
        response.status = 200
        entry = '19ad7a4a-1197-41a2-b106-6fd1383a6b17'
        response.read.side_effect = [('"'+entry+'"').encode(), b'null', b'{}', TimeoutError()]
        with patch.dict(os.environ, self.settings), patch.dict(_attempts, clear=True):
            client = app.test_client()
            def submit():
                return client.post('/api/pulse/feedback', json=self.payload)
            first = submit()
            self.assertEqual((first.status_code, first.get_json()), (201, {'id':entry}))
            self.assertEqual(db.request.call_args.args[1], '/rest/v1/rpc/structura_pulse_private_submit')
            self.assertEqual(submit().status_code, 409)
            self.assertEqual(submit().status_code, 502)
            self.assertEqual(submit().status_code, 502)
            response.status = 401
            self.assertEqual(submit().status_code, 502)
            self.assertEqual(submit().status_code, 429)
            self.assertEqual(db.request.call_count, 5)

    def test_research_endpoint_is_independent_of_pulse(self):
        with patch.dict(os.environ, {'STRUCTURA_PULSE_ENABLED':'1','STRUCTURA_PULSE_URL':'https://not-a-project.example/'}):
            client = app.test_client()
            self.assertEqual(client.get('/api/pulse/config').get_json(), {'enabled':False})
            self.assertEqual(client.get('/api/health').status_code, 200)
            with client.get('/workspace') as response:
                self.assertEqual(response.status_code, 200)
