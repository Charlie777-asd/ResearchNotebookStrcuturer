import io
import unittest
from zipfile import ZipFile

import fitz
from docx import Document
from docx.shared import Mm, Pt

from research_engine.structuring.source_prose import source_prose_html
from server import app


class ResearchToolsTests(unittest.TestCase):
    def test_scientific_notation_merged_cells_and_bookmarks_round_trip(self):
        from lxml import etree

        html = ('<h1>Measurement study</h1><p>See <a href="#assay">Table 1</a>. '
                'H<sub>2</sub>O and α<sup>2</sup></p><h2 id="assay">Table 1. Assay results</h2>'
                '<table><tr><th colspan="2">Concentration (µg/L)</th><th>Control</th></tr>'
                '<tr><td rowspan="2">NaCl</td><td>4</td><td>2</td></tr><tr><td>5</td><td>2</td></tr></table>'
                '<p>Table note: unrounded source measurements.</p>')
        client = app.test_client()
        payload = {'title':'Measurement study','html':html,'options':{'include_toc':False}}
        result = client.post('/api/export/docx',json=payload)
        self.assertEqual(result.status_code,200)
        with ZipFile(io.BytesIO(result.data)) as doc:
            root = etree.fromstring(doc.read('word/document.xml'))
            ns = {'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            self.assertEqual(root.xpath('//w:bookmarkStart/@w:name',namespaces=ns),root.xpath('//w:hyperlink/@w:anchor',namespaces=ns))
            self.assertEqual(root.xpath('//w:vertAlign/@w:val',namespaces=ns),['subscript','superscript'])
            self.assertEqual(root.xpath('//w:gridSpan/@w:val',namespaces=ns),['2'])
            self.assertEqual(len(root.xpath('//w:vMerge',namespaces=ns)),2)
        imported = client.post('/api/import-document',data={'file':(io.BytesIO(result.data),'science.docx')})
        self.assertEqual(imported.status_code,200)
        self.assertIn('colspan="2"',imported.json['html'])
        self.assertIn('rowspan="2"',imported.json['html'])
        self.assertEqual(imported.json['html'].count('NaCl'),1)
        result = client.post('/api/export/pdf',json=payload)
        self.assertEqual(result.status_code,200)
        with fitz.open(stream=result.data,filetype='pdf') as pdf:
            self.assertTrue(any(link['kind']==fitz.LINK_GOTO for page in pdf for link in page.get_links()))
            self.assertIn('Table note: unrounded source measurements.',pdf[0].get_text())

    def test_pdf_and_docx_source_typography_link_and_clean_header(self):
        text = 'R2 was rele-\nvant. Details at https://example.org/data?a=\nvalue'
        body = source_prose_html(text, {'inline_marks': [(1,2,'sup','2')],
                                       'discretionary_hyphens': [text.index('-')]})
        self.assertIn('R<sup>2</sup> was relevant.', body)
        self.assertIn('href="https://example.org/data?a=value"', body)
        options = {'include_toc':False}
        client = app.test_client()
        for fmt in ('pdf', 'docx'):
            response = client.post('/api/export/'+fmt, json={'title':'Study','format':'general','html':f'<h2>Findings</h2><p>{body}</p>','options':options})
            self.assertEqual(response.status_code, 200)
            if fmt == 'pdf':
                with fitz.open(stream=response.data, filetype='pdf') as pdf:
                    self.assertTrue(any(link.get('uri')=='https://example.org/data?a=value' for page in pdf for link in page.get_links()))
                    self.assertNotIn('GENERAL',pdf[0].get_text())
            else:
                with ZipFile(io.BytesIO(response.data)) as word:
                    self.assertIn(b'w:val="superscript"',word.read('word/document.xml'))
                    self.assertIn(b'w:keepNext',word.read('word/document.xml'))
                    self.assertNotIn(b'GENERAL',word.read('word/header1.xml'))

    def test_template_import_reads_docx_and_dotx_without_copying_content(self):
        doc = Document()
        doc.sections[0].page_width = Mm(210)
        doc.sections[0].page_height = Mm(297)
        doc.styles['Normal'].font.name = 'Georgia'
        doc.styles['Normal'].font.size = Pt(12)
        doc.add_paragraph('Template boilerplate stays in the file.')
        raw = io.BytesIO()
        doc.save(raw)
        dotx = io.BytesIO()
        with ZipFile(raw) as original, ZipFile(dotx, 'w') as template:
            for name in original.namelist():
                data = original.read(name)
                if name == '[Content_Types].xml':
                    data = data.replace(b'wordprocessingml.document.main+xml',b'wordprocessingml.template.main+xml')
                template.writestr(name, data)
        client = app.test_client()
        for name, file in (('style.docx', raw), ('style.dotx', dotx)):
            response = client.post('/api/import-template', data={'file':(io.BytesIO(file.getvalue()),name)})
            self.assertEqual(response.status_code, 200)
            self.assertAlmostEqual(response.json['page']['width_mm'],210,places=1)
            self.assertEqual(response.json['typography']['body_size_pt'],12)
            self.assertNotIn(b'boilerplate',response.data)
        bad = client.post('/api/import-template', data={'file':(io.BytesIO(b'invalid'),'bad.dotx')})
        self.assertEqual(bad.status_code,400)
