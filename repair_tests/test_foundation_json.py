import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('request_validation', Path(__file__).resolve().parents[1] / 'research_engine/request_validation.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class RequestValidationTests(unittest.TestCase):
    def test_invalid_json(self):
        for raw in (b'[1]', b'{', b'null', b'{"text":[1]}', b'['*1800, b'\xff'):
            with self.subTest(raw=raw[:20]), self.assertRaises(ValueError):
                module.parse_json_object(raw)
    def test_valid(self):
        self.assertEqual(module.parse_json_object(b'{"text":"notes","blocks":[{"id":"B1"}]}')['text'], 'notes')
    def test_depth(self):
        with self.assertRaises(ValueError):
            module.parse_json_object('{"blocks":'+ '['*70+'0'+']'*70+'}')
