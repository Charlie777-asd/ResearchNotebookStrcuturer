// Native document units are twips. Image nodes use CSS pixels.
const twips = mm => Math.round(mm * 1440 / 25.4);

export function pageGeometry({page, layout}) {
  const geometry = {
    pageWidth: twips(page.width_mm), pageHeight: twips(page.height_mm), orientation: page.orientation,
    marginTop: twips(page.margins_mm.top), marginBottom: twips(page.margins_mm.bottom),
    marginLeft: twips(page.margins_mm.left), marginRight: twips(page.margins_mm.right),
    columnCount: layout.columns === 2 ? 2 : 1,
    columnSpace: twips(layout.column_gap_mm ?? 0), equalWidth: true, columns: undefined,
  };
  if (columnWidth(geometry) <= 0 || geometry.pageHeight <= geometry.marginTop + geometry.marginBottom)
    throw new Error('The margins or column gap leave no space for text.');
  return geometry;
}

export function columnWidth(props) {
  const count = props.columnCount || 1;
  const width = (props.pageWidth - props.marginLeft - props.marginRight - (count - 1) * (props.columnSpace || 0)) / count;
  return Math.floor(props.equalWidth === false && props.columns?.length
    ? Math.min(...props.columns.map(col => col.width || width)) : width);
}

export function paragraphLayout(config, styleId, role, bodyStart) {
  const {typography:type, layout} = config;
  const heading = /^Heading\s*([1-6])$/i.exec(styleId || '');
  const title = styleId === 'Title';
  const byline = ['author','authors','affiliation','publication_metadata'].includes(role);
  const reference = !heading && role === 'references';
  const body = !heading && !title && !byline && !['abstract','keywords','references'].includes(role);
  const indent = twips(reference ? type.reference_hanging_mm || 0 : body ? type.first_line_mm || 0 : 0);
  const font = type.docx_font;
  const size = type.heading_sizes_pt?.[title ? 'h1' : heading ? 'h' + heading[1] : ''] ?? type.body_size_pt;
  return {
    spaceAfter: Math.round(type.paragraph_spacing_pt * 20),
    lineSpacing: Math.round(type.line_spacing * 240), lineSpacingRule: 'auto',
    indentFirstLine: indent, indentLeft: reference ? indent : 0, hangingIndent: reference && indent > 0,
    ...(heading || title || byline ? {
      alignment: title || byline || (config.id === 'apa' && heading?.[1] === '2') ? 'center' : 'left',
      keepNext: !title || !layout.title_page,
    } : {}),
    ...(heading && role ? {pageBreakBefore: !bodyStart && !!layout.page_break_sections?.includes(role)} : {}),
    defaultTextFormatting: {fontFamily:{ascii:font,hAnsi:font},fontSize:Math.round(size*2)},
  };
}

export function fitGrid(widths, limit) {
  const total = widths?.reduce((sum,width)=>sum+width,0);
  if (!total || total <= limit) return widths;
  return widths.map(width => Math.floor(width * limit / total));
}

// Keep section boundaries in the editable document. Only their geometry
// changes, including the start type on the section following the title.
export function sectionPlan(config, blocks, final, {
  hasTitle, titleEnd, addTitleBoundary, typography, spans = new Set(),
}) {
  const {page, layout} = config;
  const geometry = pageGeometry(config);
  const columns = geometry.columnCount;
  const firstBoundary = blocks.findIndex(block => block.sectionProperties);
  const orientation = section => section.orientation ||
    (section.pageWidth > section.pageHeight ? 'landscape' : 'portrait');
  const sectionGeometry = (section, isTitle) => {
    const source = section || final;
    const sectionOrientation = orientation(source) === orientation(final) ? page.orientation : orientation(source);
    const rotated = sectionOrientation !== page.orientation;
    const independentColumns = !typography && !isTitle && ((source.columnCount || 1) !== (final.columnCount || 1)
      || source.equalWidth === false && source.columns?.length);
    return {
      ...source, ...geometry, orientation: sectionOrientation,
      pageWidth: rotated ? geometry.pageHeight : geometry.pageWidth,
      pageHeight: rotated ? geometry.pageWidth : geometry.pageHeight,
      columnCount: isTitle ? 1 : independentColumns ? source.columnCount : columns,
      ...(independentColumns && {
        columnSpace: source.columnSpace, equalWidth: source.equalWidth, columns: source.columns,
      }),
    };
  };
  const titleGeometry = sectionGeometry(final, true);
  const bodyGeometry = sectionGeometry(final, false);
  if (hasTitle && (addTitleBoundary || firstBoundary === titleEnd))
    bodyGeometry.sectionStart = layout.title_page ? 'nextPage' : 'continuous';
  let regionStart = 0;
  let afterTitle = false;
  const content = blocks.map((block, index) => {
    if (!block.sectionProperties && !(index === titleEnd && addTitleBoundary)) return block;
    const isTitle = index <= titleEnd && hasTitle;
    const wide = spans.has(regionStart);
    const properties = index === titleEnd && addTitleBoundary
      ? {...titleGeometry} : sectionGeometry(block.sectionProperties, isTitle || wide);
    if (afterTitle) properties.sectionStart = bodyGeometry.sectionStart;
    afterTitle = isTitle;
    regionStart = index+1;
    return {...block,sectionProperties:properties};
  });
  if (regionStart < blocks.length && spans.has(regionStart)) bodyGeometry.columnCount = 1;
  if (regionStart > titleEnd+1 && hasTitle && layout.title_page) bodyGeometry.sectionStart = 'continuous';
  return {bodyGeometry,content};
}

// Only replace slots tagged by the STRUCTURA bridge. Imported headers,
// authored footers and original hyperlinks stay in their native parts.
export function runningMatter(pkg, rules, title) {
  if (!rules) return {};
  const result = {};
  for (const key of ['headers','footers']) {
    const header = key === 'headers';
    const id = header ? '5A000001' : '5A000002';
    const parts = new Map(pkg[key]);
    for (const [rid, part] of parts) {
      const p = part.content[0];
      if (part.content.length !== 1 || p?.paraId !== id ||
          p.content.some(item => item.type !== 'run' && item.fieldType !== 'PAGE')) continue;
      const numbered = rules.show_page_numbers && header === (rules.page_number_position === 'top-right');
      const text = header ? (rules.show_header && (rules.header_text || title)) : (rules.show_footer && rules.footer_text);
      const content = [];
      const run = value => ({type:'run',formatting:{fontSize:18},content:[{type:'text',text:value,preserveSpace:true}]});
      if (text) content.push(run(text + (numbered ? '  ' : '')));
      if (numbered) {
        if (!header) content.push(run('Page '));
        content.push({type:'complexField',instruction:'PAGE',fieldType:'PAGE',fieldCode:[],fieldResult:[]});
      }
      const alignment = header || rules.page_number_position === 'right' ? 'right' : 'center';
      parts.set(rid,{...part,content:[{...p,formatting:{...p.formatting,alignment},content}]});
    }
    result[key] = parts;
  }
  return result;
}
