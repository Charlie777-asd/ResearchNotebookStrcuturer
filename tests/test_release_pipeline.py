import base64
import io
import unittest
from unittest.mock import patch

import fitz
from bs4 import BeautifulSoup

from research_engine.extraction.pdf_extractor import _join_body_fragments, _preserve_overlapping_inline_math
from research_engine.structuring.document_builder import is_structured_pdf, preserve_document
from research_jobs import ParseJobs
from server import app
from templates_library import get_template


class ReleasePipelineTests(unittest.TestCase):
    def test_word_source_keeps_assets_mixed_evidence_and_review(self):
        from io import BytesIO
        from docx import Document
        from PIL import Image

        doc = Document()
        doc.add_heading('Unsorted lab notes',2)
        doc.add_paragraph('The objective is to measure recovery. We collected 60 samples in the first trial.')
        doc.add_paragraph('Validation accuracy was 85%.')
        doc.add_paragraph('Validation accuracy was 85%.')
        doc.add_paragraph('A batch size of 8 was used for 10 epochs. Old message says 14 epochs.')
        doc.add_paragraph('Lunch receipt attached by mistake.')
        image = BytesIO()
        Image.new('RGB',(20,10),'blue').save(image,'PNG')
        doc.add_picture(BytesIO(image.getvalue()))
        content = BytesIO()
        doc.save(content)
        client = app.test_client()
        uploaded = client.post('/api/upload-multi',data={'files':(BytesIO(content.getvalue()),'notes.docx')}).get_json()
        result = client.post('/api/structure-research',json={'blocks':uploaded['blocks'],'template_id':'general'}).get_json()
        self.assertTrue(result['assignments']['introduction'])
        self.assertTrue(result['assignments']['methodology'])
        self.assertEqual(result['assembled_html'].count('Validation accuracy was 85%.'),1)
        self.assertNotIn('Lunch receipt',result['assembled_html'])
        image_block = next(b for b in result['blocks'] if b['content_type']=='figure')
        self.assertTrue(image_block['image_data'].startswith('data:image/png;base64,'))
        self.assertIn(image_block['id'],result['source_only_ids'])
        self.assertTrue(any('10 versus 14' in b.get('metadata',{}).get('readiness_issue','') for b in result['blocks']))

    def test_job_token_busy_cancel_and_cleanup(self):
        jobs = ParseJobs()
        with patch('server.PARSE_JOBS', jobs), patch.object(jobs, 'start'):
            client = app.test_client()
            start = client.post('/api/jobs/upload', data={'files': (io.BytesIO(b'source'), 'source.txt')})
            self.assertEqual(start.status_code, 202)
            job = jobs.active
            self.assertEqual((job.path/'source-0').read_bytes(), b'source')
            url = f'/api/jobs/{start.json["id"]}/status'
            self.assertEqual(client.get(url, headers={'X-Job-Token': 'other'}).status_code, 404)
            self.assertEqual(client.post('/api/jobs/structure', json={'text': 'notes'}).status_code, 429)
            self.assertEqual(client.delete(url, headers={'X-Job-Token': start.json['token']}).status_code, 200)
            self.assertTrue(job.cancel.is_set())
            jobs.abandon(job)
            self.assertFalse(job.path.exists())
            invalid = client.post('/api/jobs/upload', data={'files': (io.BytesIO(b'invalid'), 'source.exe')})
            self.assertEqual(invalid.status_code, 400)
            self.assertIsNone(jobs.active)

    def test_preserve_retains_unmapped_content_and_flags_outside_manuscript(self):
        def block(pos, kind, text, **extra):
            return {'id':f'B{pos}', 'filename':'paper.pdf', 'position':pos, 'content_type':kind,
                    'text':text, 'metadata':{'pdf_layout':True}, 'page':1, **extra}

        result = preserve_document(get_template('ieee'), [
            block(1,'document_title','Published paper'),
            block(2,'heading','Original analysis', heading_level=1),
            block(3,'paragraph','Source evidence', review_reason='Verify region'),
            block(4,'heading','References', heading_level=1, source_heading_role='references'),
            block(5,'paragraph','[1] Published data.'),
            block(6,'page_footer','Publisher footer'),
        ])
        html = BeautifulSoup(result['assembled_html'], 'html.parser')
        self.assertEqual([n['data-block-id'] for n in html.select('[data-block-id]')], ['B1','B2','B3','B4','B5'])
        self.assertEqual(result['unassigned_ids'], ['B3'])
        self.assertEqual(result['source_only_ids'], ['B6'])
        self.assertNotIn('Verify region', html.get_text())
        self.assertFalse(html.select_one('.missing-placeholder'))

    def test_paper_without_marked_sections_defaults_to_source_order(self):
        blocks = [
            {'filename':'paper.pdf','content_type':kind,'metadata':{'pdf_layout':True}}
            for kind in ('document_title','document_front','paragraph','table')
        ]
        self.assertTrue(is_structured_pdf(blocks))

    def test_pdf_batch_limit_and_damaged_docx_import(self):
        with fitz.open() as source:
            source.new_page().insert_text((30, 40), 'Research evidence and observations.')
            pdf = source.tobytes()
        client = app.test_client()
        with patch.dict('os.environ', {'RESEARCH_JOB_WORKER':'1', 'RESEARCH_MAX_PDF_PAGES':'1'}):
            result = client.post('/api/upload-multi', data={'files': [
                (io.BytesIO(pdf), 'first.pdf'), (io.BytesIO(pdf), 'second.pdf'),
            ]})
        self.assertEqual(result.status_code, 200)
        first, second = result.json['files']
        self.assertEqual((first['filename'], first['status']), ('first.pdf', 'ok'))
        self.assertEqual((second['filename'], second['status']), ('second.pdf', 'error'))
        self.assertIn('page limit', second['error'])
        result = client.post('/api/import-document', data={'file': (io.BytesIO(b'broken'), 'paper.docx')})
        self.assertEqual(result.status_code, 400)
        self.assertIn('DOCX package is damaged', result.json['error'])

    def test_unverified_overlapping_math_preserves_editable_transcripts(self):
        paragraph = 'The inputs in this mathematical description are all verified graph observations.'
        blocks = [{'element_kind':'text','bbox':(10,10,480,80),'text':paragraph},
                  {'element_kind':'text','bbox':(350,60,370,77),'text':'v∈S'}]
        with fitz.open() as source:
            page = source.new_page()
            page.insert_text((14,40), paragraph)
            _preserve_overlapping_inline_math(blocks, lambda: [])
        self.assertEqual(len(blocks),2)
        self.assertFalse(any(block.get('image_data') for block in blocks))
        self.assertEqual([block['text'] for block in blocks],[paragraph,'v∈S'])
        self.assertIn('original paragraph',blocks[0]['review_reason'])

    def test_source_math_and_footer_use_native_word_elements(self):
        from io import BytesIO
        from zipfile import ZipFile
        import html
        import json

        tree = ['fraction',['text','1','plain'],['root',['script',['text','x','italic'],None,['text','2','plain']]]]
        expression = html.escape(json.dumps(tree),quote=True)
        target = 'https://example.org/scientific-appendix'
        body = (f'<div data-formula="{expression}">(1)/(√(x^2))</div>'
                f'<p data-source-footer="true"><a href="{target}">Appendix</a></p>')
        response = app.test_client().post('/api/export/docx',json={'html':body,'options':{'include_refs':False}})
        self.assertEqual(response.status_code,200)
        with ZipFile(BytesIO(response.data)) as package:
            document = package.read('word/document.xml')
            for element in (b'<m:oMath>',b'<m:f>',b'<m:rad>',b'<m:sSup>'):
                self.assertIn(element,document)
            self.assertNotIn(b'<w:drawing>',document)
            self.assertIn(target.encode(),package.read('word/_rels/footer1.xml.rels'))

    def test_figure_and_caption_share_native_word_paragraph_and_pdf_page(self):
        from io import BytesIO
        from zipfile import ZipFile
        from lxml import etree

        with fitz.open() as source:
            page=source.new_page(width=300,height=155)
            page.draw_rect(page.rect,fill=(.3,.4,.5))
            data=base64.b64encode(page.get_pixmap().tobytes('png')).decode()
        lead='<p>Water readings were collected at the field station.</p>'*32
        html=lead+f'<div><img width="400" height="206" src="data:image/png;base64,{data}"></div>'
        html+='<p data-figure-caption="true">Figure 1: Seasonal water samples.</p>'
        client=app.test_client()
        opts={'include_toc':False,'include_page_nums':False,'include_header_footer':False}
        word=client.post('/api/export/docx',json={'html':html,'options':opts})
        self.assertEqual(word.status_code,200)
        with ZipFile(BytesIO(word.data)) as package:
            doc=etree.fromstring(package.read('word/document.xml'))
            ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            self.assertEqual(doc.xpath('string(//w:p[.//w:drawing]/w:r[last()]/w:t)',namespaces=ns),'Figure 1: Seasonal water samples.')
            self.assertTrue(doc.xpath('//w:p[.//w:drawing]/w:pPr/w:keepLines',namespaces=ns))
        result=client.post('/api/export/pdf',json={'html':html,'options':opts})
        self.assertEqual(result.status_code,200,result.get_json(silent=True))
        with fitz.open(stream=result.data,filetype='pdf') as pdf:
            images=[p.number for p in pdf if p.get_image_info()]
            captions=[p.number for p in pdf if 'Seasonal water samples' in p.get_text()]
        self.assertEqual(images,captions)
        self.assertEqual(len(images),1)

    def test_unknown_math_and_complex_page_budget(self):
        import os
        from research_engine.extraction.native_objects import Glyph
        from research_engine.extraction.pdf_formula import display_formula
        glyphs=[Glyph('∫',12,20,12,10,'Math'),Glyph('x',23,28,12,10,'Math')]
        self.assertIsNone(display_formula(glyphs,fitz.Rect(0,0,42,30),[]))
        from research_engine.extraction.pdf_extractor import extract_pdf
        with fitz.open() as pdf:
            pdf.new_page(width=1200,height=1200).insert_text((50,50),'Station measurements')
            with patch.dict(os.environ,{'RESEARCH_PDF_WORK_UNITS':'1'}):
                result=extract_pdf(pdf.tobytes())
                self.assertFalse(result['ok'])
                self.assertIn('processing budget',result['error'])

    def test_reference_hanging_indent_joins_the_previous_entry(self):
        blocks = [
            {'element_kind':'heading','heading_level':1,'heading_role':'references'},
            {'element_kind':'text','page':1,'bbox':(72,20,523,30),'text':'[1] A title spanning'},
            {'element_kind':'text','page':1,'bbox':(94,32,200,42),'text':'two printed lines.'},
            {'element_kind':'text','page':1,'bbox':(72,46,400,56),'text':'[2] The next entry.'},
        ]
        result = _join_body_fragments(blocks, 10)
        self.assertEqual([b['text'] for b in result[1:]], ['[1] A title spanning\ntwo printed lines.', '[2] The next entry.'])
        self.assertEqual(len(result[1]['source_rects']), 2)

    def test_source_crop_keeps_readable_pdf_size_at_page_boundary(self):
        with fitz.open() as source:
            page = source.new_page(width=300,height=155)
            page.insert_text((22,25),'Readable data')
            png = base64.b64encode(page.get_pixmap().tobytes('png')).decode()
        lead = '<p>Investigation continued in the research archive.</p>'*38
        source = f'<div data-source-crop="true"><img width="400" height="207" src="data:image/png;base64,{png}"></div>'
        html = lead+'<p data-keep-next="true">Table 1: archival measurements.</p>'+source+'<p>Review complete.</p>'
        response = app.test_client().post('/api/export/pdf',json={'html': html,'title':'Source crop','format':'general'})
        self.assertEqual(response.status_code,200)
        with fitz.open(stream=response.data,filetype='pdf') as pdf:
            images = [fitz.Rect(image['bbox']) for page in pdf for image in page.get_image_info()]
            self.assertEqual(len(images),1)
            self.assertAlmostEqual(images[0].width,300, delta=2)
            self.assertLessEqual(images[0].y1,pdf[0].rect.height)
            image_page = next(page for page in pdf if page.get_image_info())
            self.assertIn('Table 1: archival measurements.', image_page.get_text())


if __name__ == '__main__':
    unittest.main()
