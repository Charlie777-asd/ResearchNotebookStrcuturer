"""Independent content contracts for the supported import and export adapters."""

import io
import base64
import re
import unittest
from zipfile import ZipFile

import fitz
from bs4 import BeautifulSoup
from docx import Document
from lxml import etree
from PIL import Image

from research_engine.extraction.text_extractor import extract_text_format
from research_engine.structuring.native_math import office_math
from server import app

TITLE = 'Estuary observation'
VALUE = '12.375'
TEXT = 'Café samples measured 12.375 mg/L.'
NS = {'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
      'm':'http://schemas.openxmlformats.org/officeDocument/2006/math'}


def fixture_docx():
    word = Document()
    word.add_heading(TITLE,0)
    word.add_heading('Introduction',1)
    word.add_paragraph(TEXT)
    word.add_heading('Methods',1)
    word.add_paragraph()._p.append(office_math(['fraction',['text','α','italic'],['text','2','plain']]))
    table = word.add_table(rows=3,cols=3)
    table.cell(0,0).merge(table.cell(0,1)).text = 'Station'
    table.cell(0,2).text = 'Reading'
    table.cell(1,0).merge(table.cell(2,0)).text = 'Bay A'
    table.cell(1,1).text = '007'
    table.cell(1,2).text = VALUE
    table.cell(2,1).text = '008'
    table.cell(2,2).text = '-3.10'
    image = io.BytesIO()
    Image.new('RGB',(48,24),'#3a6a82').save(image,'PNG')
    word.add_picture(io.BytesIO(image.getvalue()))
    word.sections[0].footer.paragraphs[0].text = 'Estuary laboratory'
    word.add_heading('Results',1)
    word.add_paragraph('The measured concentration was reported.')
    output = io.BytesIO()
    word.save(output)
    return output.getvalue()


class CrossFormatTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def upload(self, name, data):
        result = self.client.post('/api/upload-multi',data={'files':(io.BytesIO(data),name)})
        self.assertEqual(result.status_code,200,result.get_json())
        return result.get_json()['blocks']

    def structure(self, blocks, mode='auto'):
        response = self.client.post('/api/structure-research',json={'blocks':blocks,'mode':mode,'template_id':'general'})
        self.assertEqual(response.status_code,200,response.get_json())
        return response.get_json()

    def exports(self, draft, fmt):
        response = self.client.post('/api/export/'+fmt,json={'html':draft['assembled_html'],'title':TITLE,'format':'general',
                                      'options':{'include_toc':False,'include_header_footer':False,'include_page_nums':False}})
        self.assertEqual(response.status_code,200,response.get_json(silent=True))
        return response.data

    def visible(self, fmt, data):
        if fmt=='pdf':
            with fitz.open(stream=data,filetype='pdf') as document:
                return ' '.join(p.get_text() for p in document)
        if fmt=='docx':
            with ZipFile(io.BytesIO(data)) as package:
                tree = etree.fromstring(package.read('word/document.xml'))
                return ' '.join(tree.xpath('//w:t/text()',namespaces=NS))
        return extract_text_format(data,'review.rtf')['text']

    def test_import_export_matrix_recovers_independent_markers(self):
        with fitz.open() as pdf:
            page = pdf.new_page()
            for i,(value,size) in enumerate(((TITLE,20),('Introduction',14),(TEXT,10),('Methods',14),('Prepared with sterile tools.',10))):
                page.insert_text((72,80+i*30),value,fontsize=size)
            pdf_bytes = pdf.tobytes()
        inputs = {'pdf':pdf_bytes,'docx':fixture_docx(),'txt':f'Introduction\n\n{TEXT}\n\nMethods\n\nPrepared with sterile tools.'.encode(),
                  'md':f'## Introduction\n{TEXT}\n\n## Methods\nPrepared with sterile tools.'.encode(),
                  'html':f'<h2>Introduction</h2><p>{TEXT}</p><h2>Methods</h2><p>Prepared with sterile tools.</p><script>discard marker</script>'.encode(),
                  'rtf':br'{\rtf1 Introduction\par Caf\u233? samples measured 12.375 mg/L.\par Methods\par Prepared with sterile tools.}',
                  'csv':b'Station,Reading\r\n007,12.375\r\n008,-3.10\r\n'}
        for input_format, data in inputs.items():
            with self.subTest(input=input_format):
                blocks = self.upload('river.'+input_format,data)
                draft = self.structure(blocks)
                if input_format in {'docx','txt','md','html'}:
                    self.assertEqual(draft['mode_used'],'preserve')
                if input_format=='docx':
                    self.assertEqual(draft['native_docx_source'],'river.docx')
                for output_format in ('pdf','docx','rtf'):
                    with self.subTest(output=output_format):
                        text = self.visible(output_format,self.exports(draft,output_format))
                        self.assertIn(VALUE,text)
                        self.assertNotIn('discard marker',text)
                        if input_format!='csv':
                            self.assertIn('Café',text)

    def test_word_round_trip_keeps_native_cells_and_equation(self):
        original = fixture_docx()
        draft = self.structure(self.upload('paper.docx',original))
        output = self.exports(draft,'docx')
        for data in (original,output):
            with ZipFile(io.BytesIO(data)) as package:
                tree = etree.fromstring(package.read('word/document.xml'))
                self.assertEqual(len(tree.xpath('//w:tbl',namespaces=NS)),1)
                self.assertEqual(len(tree.xpath('//m:f',namespaces=NS)),1)
                self.assertEqual(len(tree.xpath('//w:drawing',namespaces=NS)),1)
                self.assertEqual(len(tree.xpath('//w:gridSpan[@w:val="2"]',namespaces=NS)),1)
                self.assertEqual(len(tree.xpath('//w:vMerge',namespaces=NS)),2)
        reconstructed = self.structure(self.upload('again.docx',output))
        self.assertEqual(reconstructed['mode_used'],'preserve')
        self.assertEqual(sum(b['content_type']=='equation' for b in reconstructed['blocks']),1)

    def test_invalid_and_mixed_uploads(self):
        with fitz.open() as pdf:
            pdf.new_page().insert_text((70,80),TEXT)
            locked = pdf.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256,user_pw='fixture',owner_pw='owner')
        for name,data in [('locked.pdf',locked),('broken.docx',b'PK\x03\x04bad'),('empty.txt',b''),('wrong.png',b'no'),('broken.csv',b'"unclosed')]:
            with self.subTest(name=name):
                response = self.client.post('/api/upload-multi',data={'files':(io.BytesIO(data),name)})
                self.assertEqual(response.status_code,400)
        result = self.client.post('/api/upload-multi',data={'files':[(io.BytesIO(TEXT.encode()),'notes.txt'),(io.BytesIO(b'Station,Value\n007,12.375'),'records.csv')]}).get_json()
        self.assertEqual(len(result['files']),2)
        self.assertEqual({b['source_index'] for b in result['blocks']},{1,2})

    def test_word_bridge_repairs_nested_text_without_changing_scientific_unicode(self):
        scientific = 'Café α + β ≤ √2 𝛼'
        for invalid in ('\x00', '\x01', '\x04', '\x0b', '\x1f', '\ud800', '\udfff', '\ufffe', '\uffff'):
            with self.subTest(code=ord(invalid)):
                result = self.client.post('/api/export/docx', json={
                    'title': f'Experiment{invalid}', 'editor_bridge': True,
                    'html': f'<h1>{scientific}</h1><p>before{invalid}after\tvalue</p>'
                            f'<table><tr><td>{invalid}{scientific}</td></tr></table>'
                            f'<p><a href="https://example.org/{invalid}">source link</a>&#x0; &#xD800;</p>',
                    'layout_config': {'header_footer': {'header_text': f'{scientific}{invalid}'}},
                })
                self.assertEqual(result.status_code, 200, result.get_json())
                data = result.get_json()
                self.assertEqual(data['text_repairs']['count'], 7)
                with ZipFile(io.BytesIO(base64.b64decode(data['docx']))) as package:
                    word = etree.fromstring(package.read('word/document.xml'))
                    self.assertIn(scientific, word.xpath('//w:t/text()', namespaces=NS))
                    self.assertIn('before�after', word.xpath('//w:t/text()', namespaces=NS))
                    self.assertTrue(word.xpath('//w:tab', namespaces=NS))
                    self.assertTrue(word.xpath('//w:tbl//w:t', namespaces=NS))
                    self.assertFalse(word.xpath('//w:hyperlink', namespaces=NS))

    def test_word_bridge_preserves_non_jfif_jpeg_as_png(self):
        source = io.BytesIO()
        Image.new('CMYK', (40, 20), (15, 30, 45, 5)).save(source, 'JPEG')
        image = base64.b64encode(source.getvalue()).decode('ascii')
        response = self.client.post('/api/export/docx', json={'editor_bridge': True,
            'html': f'<p>Before</p><img src="data:image/jpeg;base64,{image}" alt="Source chart"><p>After</p>'})
        self.assertEqual(response.status_code, 200, response.get_json())
        with ZipFile(io.BytesIO(base64.b64decode(response.get_json()['docx']))) as package:
            self.assertIn('word/media/image1.png', package.namelist())
            with Image.open(io.BytesIO(package.read('word/media/image1.png'))) as raster:
                self.assertEqual(raster.size, (40, 20))

    def test_repairs_account_for_mixed_decoding_and_source_objects(self):
        for ext, data in (('txt', 'Café α'.encode() + b'\x81\x00 second'),
                          ('html', '<p>Café α&#1; second</p>'.encode()),
                          ('rtf', br'{\rtf1 \u945? \u-10240? second}')):
            with self.subTest(ext=ext):
                blocks = self.upload('review.' + ext, data)
                self.assertTrue(all('α' in block['text'] and 'second' in block['text'] for block in blocks))
                self.assertTrue(any(block['metadata'].get('text_repairs') for block in blocks))
        blocks = self.upload('grid.csv', 'Station,Value\nA,α\x00β\n'.encode())
        result = self.structure(blocks, 'preserve')
        block = result['blocks'][0]
        self.assertEqual(block['metadata']['table_cells'][1][1]['text'], 'α�β')
        self.assertIn(block['id'], result['unassigned_ids'])
        self.assertTrue(result['all_blocks_accounted'])
        self.assertIn('α�β', result['assembled_html'])

    def test_malformed_json_xml_and_layout_are_recoverable(self):
        for route in ('analyze', 'rewrite', 'chat', 'extract-blocks', 'structure-research',
                      'assemble-document', 'validate-document', 'ai-dock/ask', 'ai-dock/plan',
                      'quality-score', 'convert-citations', 'export/docx', 'export/pdf', 'export/rtf'):
            for raw in ('[1]', '{"text": [1]}', '{', '[' * 1800):
                with self.subTest(route=route, input=raw[:9]):
                    response = self.client.post('/api/' + route, data=raw, content_type='application/json')
                    self.assertEqual(response.status_code, 400)
                    self.assertIn('error', response.get_json())
        for fmt in ('docx', 'pdf', 'rtf'):
            for layout in ({'page': []}, {'page': {'width_mm': 'Infinity'}}, {'layout': {'columns': 999}},
                           {'page': {'margins_mm': {'left': 150, 'right': 150}}}):
                with self.subTest(fmt=fmt, layout=layout):
                    self.assertEqual(self.client.post('/api/export/' + fmt, json={'html': '<p>Data</p>',
                                         'layout_config': layout}).status_code, 400)
            response = self.client.post('/api/export/' + fmt, json={'html': '<div>' * 130 + 'Nested'})
            self.assertEqual(response.status_code, 422)
            response = self.client.post('/api/export/' + fmt, json={
                'html': '<p>Before</p><img alt="Field chart" src="data:image/png;base64,AAAA"><p>After</p>'})
            self.assertEqual(response.status_code, 200)
            self.assertIn('[Image unavailable: Field chart]', self.visible(fmt, response.data))
        for bad in ({'table_cells': [[None]]}, {'source_links': [{} , None]}, {'source_lines': [{'text': 'line'}]}):
            response = self.client.post('/api/structure-research', json={'mode': 'preserve', 'blocks': [
                {'id': 'B1', 'text': 'A record', 'content_type': 'algorithm', 'metadata': bad}]})
            self.assertEqual(response.status_code, 400)
        with ZipFile(io.BytesIO(fixture_docx())) as original:
            for part in ('word/document.xml', 'word/footer1.xml', '_rels/.rels'):
                mutated = io.BytesIO()
                with ZipFile(mutated, 'w') as package:
                    for name in original.namelist():
                        data = original.read(name)
                        package.writestr(name, data[:10] + b'\x01' + data[10:] if name == part else data)
                for route, field in (('upload-multi', 'files'), ('import-document', 'file'), ('import-template', 'file')):
                    with self.subTest(part=part, route=route):
                        response = self.client.post('/api/' + route, data={field: (io.BytesIO(mutated.getvalue()), 'bad.docx')})
                        self.assertEqual(response.status_code, 400)
