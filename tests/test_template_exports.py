"""Structural and bounding-box checks, independent of browser and Office."""
import html
import io
import json
from pathlib import Path
import re
import unittest

from docx import Document
from docx.oxml.ns import qn
import fitz

import server
from templates_library import list_templates


class LayoutExports(unittest.TestCase):
    def test_ieee_long_identifiers_cross_columns_and_pages(self):
        cfg = list_templates()[0]
        url = 'https://example.org/'+'x'*255+'ZZZ'
        body = '<h1>LongTitle</h1><p><a href="'+url+'">'+url+'</a></p>'
        body += '<p>'+' '.join(f'item{i:04d}' for i in range(1550))+'</p>'
        raw = server._build_pdf_bytes('LongTitle','IEEE',body,{'include_toc':False},cfg,True)
        with fitz.open(stream=raw,filetype='pdf') as pdf:
            self.assertGreater(len(pdf),1)
            text = ''.join(p.get_text() for p in pdf)
            self.assertEqual(text.count('x'),256)
            self.assertEqual(re.findall(r'item\d{4}',text),[f'item{i:04d}' for i in range(1550)])
            self.assertTrue(any(link.get('uri')==url for link in pdf[0].get_links()))
            for p in pdf:
                for x,y,right,bottom,word,*_ in p.get_text('words'):
                    if word.startswith('item') or 'xxx' in word:
                        self.assertTrue(right<=301 or x>=311)
                        self.assertLessEqual(right,568)
                        self.assertLessEqual(bottom,724)

    def test_registered_manuscripts(self):
        text = (Path(__file__).parent / "fixtures/heldout_scientific_manuscript.txt").read_text(encoding="utf-8")
        paragraphs = [html.escape(line) for line in text.splitlines() if line.strip()]
        formula = html.escape(json.dumps(["fraction",["text","4","plain"],["text","7","plain"]]))
        for tpl in list_templates():
            with self.subTest(template=tpl["id"]):
                parts = ['<h1 data-document-title="1">StudyTitle</h1><p data-author="1">Byline</p>']
                sections = tpl["sections"]
                for i, sec in enumerate(sections):
                    parts.append(f'<h2 data-section-id="{sec["id"]}">SEC{i:02d} {html.escape(sec["label"])}</h2>')
                    for j in range(i*len(paragraphs)//len(sections),(i+1)*len(paragraphs)//len(sections)):
                        parts.append(f'<p>ROW{j:03d} {paragraphs[j]}</p>')
                parts.extend(['<table><tr>'+''.join(f'<td>{n}.15</td>' for n in range(6))+'</tr></table>',
                              f'<div data-formula="{formula}">4/7</div>','<p>LastToken</p>'])
                body = ''.join(parts)
                opts = dict(include_toc=False, include_page_nums=False, include_header_footer=False)
                raw = server._build_docx_bytes("StudyTitle", tpl["id"], body, opts, tpl, editor_bridge=True)
                doc = Document(io.BytesIO(raw))
                xml = doc._element.xml
                self.assertIn('<m:oMath>',xml)
                s = doc.sections[-1]
                page, layout = tpl["page"],tpl["layout"]
                cols = layout["columns"]
                self.assertAlmostEqual(s.page_width.mm,page["width_mm"],delta=.025)
                self.assertAlmostEqual(s.page_height.mm,page["height_mm"],delta=.025)
                for side, size in page["margins_mm"].items():
                    self.assertAlmostEqual(getattr(s,side+'_margin').mm,size,delta=.025)
                self.assertEqual(int(s._sectPr.find(qn('w:cols')).get(qn('w:num'),'1')),cols)
                if cols==2:
                    self.assertGreater(len(doc.sections),1)
                    self.assertEqual(int(doc.sections[0]._sectPr.find(qn('w:cols')).get(qn('w:num'),'1')),1)
                self.assertLessEqual(sum(c.width.mm for c in doc.tables[0].columns),
                    (s.page_width.mm-s.left_margin.mm-s.right_margin.mm-layout["column_gap_mm"])/cols+.12)
                rtf = server._build_rtf_bytes("StudyTitle",body,tpl).decode("ascii")
                self.assertIn(r'\cols'+str(cols),rtf)
                pdf = server._build_pdf_bytes("StudyTitle",tpl["id"],body,opts,tpl)
                with fitz.open(stream=pdf,filetype="pdf") as opened:
                    pages = [p.get_text() for p in opened]
                    self.assertTrue(all(p.strip() for p in pages))
                    if tpl['id']=='apa':
                        self.assertNotIn('SEC00',pages[0])
                    for p in opened:
                        self.assertAlmostEqual(p.rect.width,page["width_mm"]*72/25.4,delta=.1)
                        for x,y,right,bottom,*_ in p.get_text('words'):
                            self.assertGreaterEqual(x, s.left_margin.pt-2)
                            self.assertLessEqual(right, p.rect.width-s.right_margin.pt+2)
                            self.assertGreaterEqual(y,s.top_margin.pt-4)
                            self.assertLessEqual(bottom,p.rect.height-s.bottom_margin.pt+4)
                for content in (xml,rtf,''.join(pages)):
                    self.assertEqual(re.findall(r'SEC\d\d',content),[f'SEC{i:02d}' for i in range(len(sections))])
                    self.assertEqual(re.findall(r'ROW\d{3}',content),[f'ROW{i:03d}' for i in range(len(paragraphs))])
                    self.assertEqual(content.count('LastToken'),1)
