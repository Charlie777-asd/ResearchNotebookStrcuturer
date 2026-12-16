// Compatibility fixes for @casualoffice/docs 1.4.2. Apply at build time so the
// editor, print surface and node layout tests share the same SDK paginator.
// Fail closed on dependency drift instead of shipping a partially patched layout.
export function patchPagination(source) {
  function change(before, after, count = 1) {
    if (source.split(before).length !== count + 1)
      throw new Error('Recheck the pinned document SDK before building: ' + before);
    source = source.replaceAll(before, after);
  }
  if (source.includes('layoutParagraph: expected paragraph measure')) {
    // p(index) already resolves both equal and explicit columns. d() is the
    // whole page body and must never be used as a two-column fragment width.
    change('r.count>1&&r.columnWidths&&r.columnWidths.length===r.count?p(y().columnIndex):d()',
      'p(y().columnIndex)');
    // Automatic breaks advance one column. Explicit page breaks still start a page.
    change('n.forcePageBreak();continue', 'n.columns.count>1?n.forceColumnBreak():n.forcePageBreak();continue', 2);
    change('z<=I&&z>B&&F.page.fragments.length>0&&p.forcePageBreak()',
      'z<=I&&z+F.trailingSpacing>B&&F.page.fragments.length>0&&p.ensureFits(z+F.trailingSpacing)');
    // The widow rule requires two lines (all three for a 3-line paragraph).
    change('a.lines.length>0&&(r+=a.lines[0].lineHeight)',
      'r+=(t[e.anchorIndex].attrs?.spacing?.before??0)+a.lines.slice(0,a.lines.length===3?3:2).reduce((sum,line)=>sum+line.lineHeight,0)');
    // Reserve both paragraph spacings before counting lines. Otherwise addFragment
    // moves an entire nearly-full fragment, leaving an empty column behind.
    change('u=n.getAvailableHeight(),c=0,d=0;for(let y=s;', 'u=n.getAvailableHeight()-l.trailingSpacing-(s===0?a:0),c=0,d=0;for(let y=s;');
    change('(s===0&&y===s?S+a:S)<=u', 'S<=u');
    // Never strand a continuous title above an empty page by preflighting
    // the combined height of all paragraphs as one indivisible block.
    change('p.ensureColumnRegionFits(I);', 'if(e[S+1]?.kind==="columnBreak")p.ensureColumnRegionFits(I);');
    // The first row can move to a different column inside addFragment.
    change('y.y=x.y,y.x=h,i+=m', 'y.y=x.y,y.x=x.x+Math.max(0,Math.min(h-originX,n.columnWidth-t.totalWidth)),i+=m');
    change('let p=f+g,b=i+m>=r.length,h=n.getColumnX(s.columnIndex);',
      'let p=f+g,b=i+m>=r.length,h=n.getColumnX(s.columnIndex),originX=h;');
  }
  if (source.includes('function qT(e,t){let r=e.columnWidths')) {
    // Constrain the grid before measuring cells, including pasted/resized tables.
    change('i=Da(e.width,e.widthType,t),a=Ea(e),c=i??t;',
      'i=Math.min(t,Da(e.width,e.widthType,t)||t),a=Ea(e),c=i;');
    change('function YT(e,t,n,o){switch(e.kind)', `function YT(e,t,n,o){
      const fitImage = run => {
        if (run.kind !== "image" || run.anchor || !(run.width > t)) return;
        run.height = (run.height || 100) * t / run.width;
        run.width = t;
      };
      fitImage(e);
      if (e.kind === "paragraph") e.runs.forEach(fitImage);
      switch(e.kind)`);
  }
  return source;
}
