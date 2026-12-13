"""Compare local CMDS exports with independent Word XML and PDF inventories."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from zipfile import ZipFile

import fitz
from lxml import etree
from PIL import Image, ImageDraw

NS = {'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
      'm':'http://schemas.openxmlformats.org/officeDocument/2006/math'}


def word(path):
    with ZipFile(path) as archive:
        xml = etree.fromstring(archive.read('word/document.xml'))
        run_text = lambda node: ''.join(node.xpath('.//w:t/text()',namespaces=NS))
        paragraphs = [run_text(node) for node in xml.xpath('//w:body/w:p',namespaces=NS)]
        return {'paragraphs':paragraphs,'tables':[[[run_text(cell) for cell in row.xpath('./w:tc',namespaces=NS)]
                    for row in table.xpath('./w:tr',namespaces=NS)] for table in xml.xpath('//w:tbl',namespaces=NS)],
                'math_nodes':len(xml.xpath('//m:oMath',namespaces=NS)),
                'algorithm_titles':[p for p in paragraphs if re.match(r'^Algorithm \d+\s',p)],
                'references':sum(bool(re.match(r'^\[\d+\]\s+[A-Z]',p)) for p in paragraphs),
                'images':Counter(hashlib.sha256(archive.read(name)).hexdigest() for name in archive.namelist() if name.startswith('word/media/')),
                'external_footer_links':[entry.get('Target') for name in archive.namelist()
                    if re.match(r'^word/_rels/footer\d+\.xml\.rels$',name) for entry in etree.fromstring(archive.read(name))
                    if (entry.get('Type') or '').endswith('/hyperlink')],
                'body_links':len(xml.xpath('//w:body//w:hyperlink',namespaces=NS))}


def pdf(path, sheet=None):
    with fitz.open(path) as doc:
        if sheet:
            canvas = Image.new('RGB',(925,325*((len(doc)+3)//4)),'#eee')
            draw = ImageDraw.Draw(canvas)
            for i,p in enumerate(doc):
                image = p.get_pixmap(matrix=fitz.Matrix(.34,.34),alpha=False)
                x,y = (i%4)*231+12,(i//4)*325+8
                canvas.paste(Image.frombytes('RGB',(image.width,image.height),image.samples),(x,y))
                draw.text((x,y+287),f'Page {i+1}',fill='black')
            canvas.save(sheet)
        text = '\n'.join(page.get_text() for page in doc)
        return {'pages':len(doc),'characters':len(text),'images':[(i['width'],i['height']) for p in doc for i in p.get_image_info()],
                'links':dict(Counter(l['kind'] for p in doc for l in p.get_links())),
                'scientific_markers':{key:key in text for key in ['Erdős–Rényi','0.955','1.2502','∑','√','Exact CMDS Computation']}}


def comparable(value):
    return ''.join(unicodedata.normalize('NFKC',value).split())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--word',type=Path,required=True)
    parser.add_argument('--pdf',type=Path,required=True)
    parser.add_argument('--prior',type=Path,nargs='*',default=[])
    parser.add_argument('--output',type=Path,default=Path('output/stabilization'))
    args = parser.parse_args()
    root = args.output
    baseline = word(args.word)
    reference_pdf = pdf(args.pdf)
    results = {'baseline_pdf':reference_pdf,'prior_pdfs':{p.name:pdf(p) for p in args.prior}}
    for name in ('word-roundtrip','word-edited','pdf-roundtrip'):
        path = root/f'{name}.docx'
        if not path.is_file():
            continue
        data = word(path)
        results[name] = {k:v for k,v in data.items() if k not in ('paragraphs','tables')}
        results[name]['original_paragraph_count'] = len(baseline['paragraphs'])
        results[name]['paragraph_count'] = len(data['paragraphs'])
        if name=='word-roundtrip':
            results[name]['byte_identical'] = path.read_bytes()==args.word.read_bytes()
        expected = [(t,r,c,value) for t,table in enumerate(baseline['tables'],1) for r,row in enumerate(table,1)
                    for c,value in enumerate(row,1) if value]
        observed = {(t,r,c):value for t,table in enumerate(data['tables'],1) for r,row in enumerate(table,1)
                    for c,value in enumerate(row,1) if value}
        results[name]['cell_differences'] = [{'table':t,'row':r,'column':c,'original':value,'output':observed.get((t,r,c),'')}
            for t,r,c,value in expected if comparable(value)!=comparable(observed.get((t,r,c),''))]
        results[name]['table_count'] = len(data['tables'])
        results[name]['populated_cells'] = sum(bool(text.strip()) for text in observed.values())
        results[name]['empty_cells'] = sum(not text.strip() for text in observed.values())
        pdf_path = root/f'{name}.pdf'
        if pdf_path.is_file():
            results[name]['pdf'] = pdf(pdf_path,root/f'{name}-pages.png')
    (root/'integrity.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':
    main()
