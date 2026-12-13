import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {patchPagination} from '../frontend/casual-docs/pagination-fixes.mjs';
import {execFileSync} from "node:child_process";
import {fileURLToPath} from "node:url";
import {parseDocx,repackDocx} from "../frontend/casual-docs/node_modules/@casualoffice/docs/dist/core-reexport.mjs";
import {pageGeometry, columnWidth, paragraphLayout, fitGrid, sectionPlan, runningMatter} from '../frontend/casual-docs/template-layout.mjs';

// Exercise the pinned SDK's real flow algorithm without the DOM or a browser.
const sdk = patchPagination(readFileSync(new URL('../frontend/casual-docs/node_modules/@casualoffice/docs/dist/chunk-L6A7PAX6.mjs', import.meta.url),'utf8'));
const start = sdk.indexOf('function en(');
const paginate = runInNewContext(sdk.slice(start,sdk.indexOf('function On(',start)) + ';Lp');
const options = {pageSize:{w:600,h:800},margins:{left:50,right:50,top:50,bottom:50},
  bodyBreakType:'continuous',columns:{count:2,gap:20}};
const para = (id,attrs={}) => ({kind:'paragraph',id,attrs,runs:[]});
const measure = n => ({kind:'paragraph',lines:Array.from({length:n},()=>({lineHeight:14})),totalHeight:n*14});

test('IEEE title, then uninterrupted two-column paragraphs and table rows',()=>{
  const table = {id:'table',kind:'table',rows:Array.from({length:42},()=>({}))};
  const blocks = [para('title'), {kind:'sectionBreak',type:'continuous',columns:{count:1,gap:0}},
    para('body',{spacing:{before:6,after:8}}), table];
  const result = paginate(blocks,[measure(2),{},measure(143),
    {kind:'table',totalWidth:240,totalHeight:840,rows:table.rows.map(()=>({height:20}))}],options);
  const fragments = Array.from(result.pages).flatMap(page=>Array.from(page.fragments));
  assert.equal(fragments.shift().width,500);
  assert.deepEqual(fragments.slice(0,3).map(f=>f.x),[50,310,50]);
  let lines=0,rows=0;
  for(const f of fragments){
    assert.equal(f.width,240);
    assert.ok([50,310].includes(f.x) && f.y>=50 && f.y+f.height<=750);
    if(f.blockId==='body'){assert.equal(f.fromLine,lines); lines=f.toLine;}
    else {assert.equal(f.fromRow,rows); rows=f.toRow;}
  }
  assert.equal(lines,143);
  assert.equal(rows,42);
  for(const page of result.pages){
    const bottom = new Map();
    for(const f of page.fragments){
      assert.ok(f.y >= (bottom.get(f.x) || 50));
      bottom.set(f.x,f.y+f.height);
    }
  }
});

test('keep-next moves a heading with the start of its paragraph to the right column',()=>{
  const layout = paginate([para('p'),para('h',{keepNext:true}),para('next')],
    [measure(48),measure(1),measure(5)],options);
  assert.equal(layout.pages.length,1);
  assert.equal(layout.pages[0].fragments[1].x,310);
  assert.equal(layout.pages[0].fragments[2].x,310);
});

test('IEEE → APA → ACM → Thesis → IEEE survives native DOCX serialization',async()=>{
  const script = String.raw`
import base64,html,json,os
os.environ["LOG_LEVEL"]="CRITICAL"
from server import _build_docx_bytes
from templates_library import list_templates
templates = {t['id']:t for t in list_templates()}
sources={}
formula=html.escape(json.dumps(["fraction",["text","4","plain"],["text","7","plain"]]))
body = ('<h1 data-document-title="1">Study</h1><p data-author="1">Authors</p>'
        '<h2 data-section-id="introduction">Introduction</h2><p data-block-id="b12" data-section="introduction">Manual edit [1] 4.56</p>'
        '<table><tr><td>Cell</td></tr></table><div data-formula="'+formula+'">4/7</div>'
        '<h2 data-section-id="unsupported">Additional section</h2><p>Unplaced passage</p>')
doc = _build_docx_bytes('Study','IEEE',body,{},templates["ieee"],True,sources)
print(json.dumps([templates, sources, base64.b64encode(doc).decode()]))
`;
  const [templates,sources,encoded] = JSON.parse(execFileSync('python',['-X','utf8','-c',script],
    {cwd:fileURLToPath(new URL('../',import.meta.url)),encoding:'utf8'}));
  let doc = await parseDocx(Uint8Array.from(Buffer.from(encoded,'base64')).buffer);
  const identity = blocks => blocks.map(b=>[b.type,b.paraId,JSON.stringify(b.content || b.rows).match(/"text":"[^"]*"/g)]);
  const original = identity(doc.package.document.content);
  for(const id of ['ieee','apa','acm','thesis','ieee']){
    const cfg = templates[id];
    const pkg = doc.package;
    const d = pkg.document;
    const {content,bodyGeometry} = sectionPlan(cfg,d.content,d.finalSectionProperties,
      {hasTitle:true,titleEnd:1,typography:true,addTitleBoundary:false});
    const sections = [{properties:content[1].sectionProperties,content:content.slice(0,2)},
      {properties:bodyGeometry,content:content.slice(2)}];
    const changed = {...doc,package:{...pkg,...runningMatter(pkg,cfg.header_footer,'Study'),
      document:{...d,sections,content,finalSectionProperties:bodyGeometry}}};
    doc = await parseDocx(await repackDocx(changed));
    const reopened = doc.package.document;
    assert.deepEqual(identity(reopened.content),original);
    assert.equal(sources[reopened.content[3].paraId]['data-block-id'],'b12');
    assert.equal(reopened.sections.length,2);
    assert.equal(reopened.content[1].sectionProperties.columnCount ?? 1,1);
    assert.equal(reopened.finalSectionProperties.columnCount ?? 1,cfg.layout.columns);
    assert.equal(reopened.finalSectionProperties.marginLeft,pageGeometry(cfg).marginLeft);
    assert.equal(reopened.finalSectionProperties.sectionStart || 'nextPage',id==='apa'?'nextPage':'continuous');
    const hasPage = map => JSON.stringify(Array.from(map.values())).includes('"PAGE"');
    assert.equal(hasPage(doc.package.headers),id==='apa');
    assert.equal(hasPage(doc.package.footers),['acm','thesis'].includes(id));
    const ref = paragraphLayout(cfg,'Normal','references');
    assert.equal(ref.hangingIndent,id==='apa');
    const width = columnWidth(bodyGeometry);
    assert.ok(fitGrid([4110,6200],width).reduce((a,b)=>a+b,0) <= width);
  }
});
