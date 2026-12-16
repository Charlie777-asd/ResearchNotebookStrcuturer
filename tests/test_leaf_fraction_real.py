import unittest
from pathlib import Path
import fitz
from research_engine.extraction.pdf_extractor import _text_elements, _display_equations
from research_engine.extraction.native_objects import page_glyphs

class LeafFractionRegression(unittest.TestCase):
    def test_real_pdf_fraction_bars(self):
        with fitz.open(Path(__file__).parent / 'fixtures/leaf_fraction_regression.pdf') as pdf:
            page = pdf[0]
            blocks = list(_text_elements(page, 1))
            _display_equations(page, 1, blocks, page.get_drawings(), lambda: page_glyphs(page))
            equations = [b for b in blocks if b['element_kind'] == 'equation']
            self.assertEqual([b['text'] for b in equations], ['Precision=(TP)/(TP+FP)', 'Recall=(TP)/(TP+FN)'])
            self.assertTrue(all(b.get('reconstruction') == 'native_formula' for b in equations))
