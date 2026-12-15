/**
 * export.js — Document Export Engine
 * AI Research Workspace
 */

const EXPORT = (() => {

  function getDocTitle() {
    return document.getElementById('docName')?.textContent?.trim() || 'Research Paper';
  }

  function getEditorHTML() { return EDITOR.getCleanHTML(); }

  function getLayoutConfig() {
    if (window.APP && typeof APP.getLayoutConfig === 'function') {
      return APP.getLayoutConfig();
    }
    return null;
  }

  function getEditorText() {
    return EDITOR.getText();
  }

  function getFormat() {
    return getLayoutConfig()?.id?.toUpperCase() || document.getElementById('formatSelect')?.value?.toUpperCase() || 'IEEE';
  }

  function includeTOC()          { return document.getElementById('exportTOC')?.checked ?? true; }
  function includeRefs()         { return document.getElementById('exportRefs')?.checked ?? true; }
  function includePageNums()     { return document.getElementById('exportPgNums')?.checked ?? true; }
  function includeHeaderFooter() { return document.getElementById('exportHdrFtr')?.checked ?? true; }

  function getOptions() {
    return {
      include_toc: includeTOC(),
      include_refs: includeRefs(),
      include_page_nums: includePageNums(),
      include_header_footer: includeHeaderFooter()
    };
  }

  function isRefsHeading(text) {
    return /^(?:\d+\.?\s*)?(?:references|bibliography|works cited)\b/i.test((text || '').trim());
  }

  /**
   * Collect top-level DOM nodes from the editor, optionally filtering out
   * the References/Bibliography section when includeRefs() is unchecked.
   */
  function getFilteredNodes() {
    const clone = document.createElement('div');
    clone.innerHTML = getEditorHTML();
    clone.querySelectorAll('mark.find-highlight').forEach(mark => {
      mark.replaceWith(document.createTextNode(mark.textContent || ''));
    });
    clone.querySelectorAll('.ui-only, .source-badge, button, .page-break-label').forEach(el => el.remove());
    clone.normalize();

    const nodes = Array.from(clone.childNodes).filter(n => n.nodeType !== Node.TEXT_NODE || n.nodeValue.trim());
    if (includeRefs()) return nodes;

    const out = [];
    let skippingRefs = false;
    for (const n of nodes) {
      if (n.nodeType === Node.ELEMENT_NODE && /^H[1-4]$/i.test(n.tagName)) {
        if (isRefsHeading(n.textContent)) {
          skippingRefs = true;
          continue;
        } else if (skippingRefs && /^H[1-2]$/i.test(n.tagName)) {
          skippingRefs = false;
        }
      }
      if (!skippingRefs) out.push(n);
    }
    return out;
  }

  function collectHeadings(nodes) {
    const headings = [];
    for (const n of nodes) {
      if (n.nodeType === Node.ELEMENT_NODE && /^H[1-3]$/i.test(n.tagName)) {
        const text = (n.textContent || '').trim();
        if (text) headings.push({ level: parseInt(n.tagName[1], 10), text });
      }
    }
    return headings;
  }

  // ── Genuine PDF Export ─────
  async function toPDF() {
    showToast('⏳ Generating PDF…', 'info');
    const title = getDocTitle();
    const html = getEditorHTML();
    const format = getFormat();
    const options = getOptions();
    const layout_config = getLayoutConfig();

    try {
      const resp = await (window.RESEARCH_WORKFLOW?.processRequest || fetch)('/api/export/pdf', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title, format, html, options, layout_config })
      }, (_,message)=>{ if (message) setStatus(message,'working'); });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
        throw new Error(err.error || 'PDF generation failed');
      }
      const blob = await resp.blob();
      downloadBlob(blob, `${sanitizeFilename(title)}.pdf`);
      showToast('✅ PDF downloaded!', 'success');
      return true;
    } catch (err) {
      showToast('PDF export failed: ' + err.message, 'error');
      return false;
    }
  }

  // ── Genuine DOCX Export (via python-docx backend) ────────────
  async function toNativeDOCX() {
    try {
      const bytes = await window.CASUAL_DOCS.documentBytes(true);
      if (!bytes) throw new Error('No document data');
      const blob = new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
      downloadBlob(blob, `${sanitizeFilename(getDocTitle())}.docx`);
      showToast('DOCX downloaded', 'success');
      return true;
    } catch (error) {
      showToast('DOCX export failed: ' + error.message, 'error');
      return false;
    }
  }

  async function toDOCX() {
    showToast('⏳ Generating DOCX…', 'info');
    const title = getDocTitle();
    const html = getEditorHTML();
    const format = getFormat();
    const options = getOptions();
    const layout_config = getLayoutConfig();

    try {
      const resp = await (window.RESEARCH_WORKFLOW?.processRequest || fetch)('/api/export/docx', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title, format, html, options, layout_config })
      }, (_,message)=>{ if (message) setStatus(message,'working'); });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
        throw new Error(err.error || 'DOCX generation failed');
      }
      const blob = await resp.blob();
      downloadBlob(blob, `${sanitizeFilename(title)}.docx`);
      showToast('✅ DOCX downloaded!', 'success');
      return true;
    } catch (err) {
      showToast('❌ DOCX export failed: ' + err.message, 'error');
      return false;
    }
  }

  // ── DOM-based Markdown Serializer ────────────────────────────
  const blockTags = new Set(['P', 'DIV', 'TABLE', 'FIGURE', 'FIGCAPTION', 'UL', 'OL', 'BLOCKQUOTE', 'PRE', 'HR', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6']);

  function serializeContainer(node, blockSerializer, inlineSerializer) {
    const parts = [];
    let inline = '';
    for (const child of node.childNodes) {
      if (blockTags.has(child.tagName)) {
        if (inline.trim()) parts.push(inline.trim());
        inline = '';
        parts.push(blockSerializer(child));
      } else {
        inline += inlineSerializer(child);
      }
    }
    if (inline.trim()) parts.push(inline.trim());
    return parts.filter(Boolean).join('\n\n');
  }

  function serializeInlineMarkdown(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (tag === 'BR') return '\n';
    if (tag === 'IMG') {
      const alt = (node.getAttribute('alt') || 'Figure').replace(/[\[\]]/g, '\\$&');
      const src = node.getAttribute('src') || '';
      return src ? '![' + alt + '](<' + src + '>)' : alt;
    }
    const inner = Array.from(node.childNodes).map(serializeInlineMarkdown).join('');
    if (tag === 'STRONG' || tag === 'B') return `**${inner}**`;
    if (tag === 'EM' || tag === 'I') return `*${inner}*`;
    if (tag === 'CODE') return `\`${inner}\``;
    if (tag === 'S' || tag === 'STRIKE') return `~~${inner}~~`;
    if (tag === 'A') {
      const href = node.getAttribute('href') || '';
      return href ? `[${inner}](${href})` : inner;
    }
    if (tag === 'SPAN' && node.classList.contains('equation')) {
      return `$${inner.trim()}$`;
    }
    if (tag === 'SUB' || tag === 'SUP') return '<' + tag.toLowerCase() + '>' + inner + '</' + tag.toLowerCase() + '>';
    return inner;
  }

  function nodeToMarkdown(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      return (node.nodeValue || '').trim();
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (tag === 'DIV' && node.classList?.contains('page-break')) return '---';
    if (tag === 'HR') return '---';
    if (tag === 'IMG') return serializeInlineMarkdown(node);
    if (node.classList?.contains('equation-block')) return '$$\n' + (node.textContent || '').trim() + '\n$$';
    if (/^H[1-6]$/.test(tag)) {
      const level = parseInt(tag[1], 10);
      return `${'#'.repeat(level)} ${(node.textContent || '').trim()}`;
    }
    if (tag === 'PRE') {
      return '```\n' + (node.textContent || '').trimEnd() + '\n```';
    }
    if (tag === 'BLOCKQUOTE') {
      return '> ' + serializeInlineMarkdown(node).trim();
    }
    if (tag === 'UL') {
      return Array.from(node.children)
        .filter(c => c.tagName === 'LI')
        .map(li => `- ${serializeInlineMarkdown(li).trim()}`)
        .join('\n');
    }
    if (tag === 'OL') {
      return Array.from(node.children)
        .filter(c => c.tagName === 'LI')
        .map((li, i) => `${i + 1}. ${serializeInlineMarkdown(li).trim()}`)
        .join('\n');
    }
    if (tag === 'TABLE') {
      const rows = Array.from(node.querySelectorAll('tr'));
      if (rows.length === 0) return '';
      const mdRows = rows.map(tr =>
        '| ' + Array.from(tr.children).map(c => (c.textContent || '').trim().replace(/\|/g, '\\|')).join(' | ') + ' |'
      );
      if (rows[0].children.length > 0) {
        const sep = '| ' + Array.from(rows[0].children).map(() => '---').join(' | ') + ' |';
        mdRows.splice(1, 0, sep);
      }
      const caption = node.querySelector('caption');
      return [caption ? serializeInlineMarkdown(caption).trim() : '', mdRows.join('\n')].filter(Boolean).join('\n\n');
    }
    if (tag === 'DIV' || tag === 'FIGURE' || tag === 'SECTION') return serializeContainer(node, nodeToMarkdown, serializeInlineMarkdown);
    return serializeInlineMarkdown(node).trim();
  }

  function toMarkdown() {
    const title = getDocTitle();
    const format = getFormat();
    const date = new Date().toISOString().split('T')[0];
    const nodes = getFilteredNodes();

    const heading = nodes[0]?.tagName === 'H1' ? nodes.shift() : null;
    let md = `# ${heading ? serializeInlineMarkdown(heading) : title}\n\n`;
    if (includeHeaderFooter()) {
      md += `> Format: ${format} | Generated: ${date} | STRUCTURA\n\n---\n\n`;
    }
    if (includeTOC()) {
      const headings = collectHeadings(nodes);
      if (headings.length > 0) {
        md += `## Table of Contents\n\n`;
        md += headings.map(h => `${'  '.repeat(h.level - 1)}- ${h.text}`).join('\n') + '\n\n';
      }
    }

    const bodyBlocks = nodes.map(nodeToMarkdown).filter(Boolean);
    md += bodyBlocks.join('\n\n') + '\n';

    downloadText(md, `${sanitizeFilename(title)}.md`, 'text/markdown');
    showToast('✅ Markdown downloaded!', 'success');
  }

  // ── HTML Export ──────────────────────────────────────────────
  function toHTML() {
    const title = getDocTitle();
    const format = getFormat();
    const nodes = getFilteredNodes();
    const heading = nodes[0]?.tagName === 'H1' ? nodes.shift() : null;
    const wrapper = document.createElement('div');
    nodes.forEach(n => wrapper.appendChild(n.cloneNode(true)));
    const safeBody = window.EDITOR?.sanitizeHtml ? EDITOR.sanitizeHtml(wrapper.innerHTML) : wrapper.innerHTML;

    let tocHtml = '';
    if (includeTOC()) {
      const headings = collectHeadings(nodes);
      if (headings.length > 0) {
        tocHtml = `<nav class="toc"><h2>Table of Contents</h2><ul>${headings
          .map(h => `<li style="margin-left:${(h.level - 1) * 16}px;">${escapeHtml(h.text)}</li>`)
          .join('')}</ul></nav>`;
      }
    }

    const headerHtml = includeHeaderFooter()
      ? `<div class="meta">${escapeHtml(format)} Format · Exported from STRUCTURA · ${new Date().toLocaleDateString()}</div>`
      : '';
    const footerHtml = includeHeaderFooter()
      ? `<footer class="doc-footer">STRUCTURA Workspace</footer>`
      : '';

    const fullHTML = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>${escapeHtml(title)}</title>
  <style>
    body { font-family: 'Georgia', serif; max-width: 800px; margin: 60px auto; padding: 0 40px; font-size: 12pt; line-height: 1.8; color: #1F2937; background: #FFFEF9; }
    h1 { font-size: 20pt; text-align: center; margin-bottom: 8px; }
    h2 { font-size: 14pt; margin-top: 28px; border-bottom: 1px solid #e5e7eb; padding-bottom: 4px; }
    h3 { font-size: 12pt; font-style: italic; }
    p { text-align: justify; }
    table { border-collapse: collapse; width: 100%; margin: 20px 0; }
    th { background: #1F2937; color: white; padding: 8px 12px; }
    td { border: 1px solid #e5e7eb; padding: 7px 12px; }
    code { font-family: monospace; background: #f3f4f6; padding: 2px 6px; border-radius: 3px; }
    .toc { background: #f8fafc; border: 1px solid #e5e7eb; padding: 12px 20px; border-radius: 8px; margin-bottom: 24px; }
    .meta { text-align: center; color: #6B7280; font-size: 10pt; margin-bottom: 32px; }
    .doc-footer { margin-top: 48px; border-top: 1px solid #e5e7eb; padding-top: 12px; text-align: center; font-size: 9pt; color: #6B7280; }
  </style>
</head>
<body>
<h1>${escapeHtml(heading?.textContent || title)}</h1>
${headerHtml}
${tocHtml}
${safeBody}
${footerHtml}
</body>
</html>`;

    downloadText(fullHTML, `${sanitizeFilename(title)}.html`, 'text/html');
    showToast('✅ HTML downloaded!', 'success');
  }

  function plainText(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    if (node.tagName === 'BR') return '\n';
    if (node.tagName === 'TABLE') {
      const grid = [];
      const tableRows = Array.from(node.querySelectorAll('tr')).filter(row=>row.closest('table')===node);
      tableRows.forEach((row,y) => {
        grid[y] ||= [];
        let x = 0;
        for (const cell of Array.from(row.children).filter(child=>['TD','TH'].includes(child.tagName))) {
          const width = Math.max(1,Math.min(100,Number(cell.getAttribute('colspan')) || 1));
          const rowspan = cell.getAttribute('rowspan');
          const height = Math.max(1,Math.min(100,rowspan==='0' ? tableRows.length-y : Number(rowspan) || 1));
          while (grid[y].slice(x,x+width).some(value=>value!==undefined)) x++;
          for (let dy=0; dy<height && y+dy<tableRows.length; dy++) {
            grid[y+dy] ||= [];
            for (let dx=0; dx<width; dx++) grid[y+dy][x+dx] = '';
          }
          grid[y][x] = Array.from(cell.childNodes).map(plainText).join('').trim()
            .replace(/\\/g,'\\\\').replace(/\t/g,'\\t').replace(/\r?\n/g,'\\n');
          x += width;
        }
      });
      const width = Math.max(0,...grid.map(row=>row.length));
      const rows = grid.map(row=>Array.from({length:width},(_,x)=>row[x] ?? '').join('\t'));
      return '\n\n'+[node.querySelector('caption')?.textContent.trim(),...rows].filter(value=>value!==undefined).join('\n')+'\n\n';
    }
    const value = Array.from(node.childNodes).map(plainText).join('');
    return /^(?:DIV|SECTION|FIGURE|FIGCAPTION|P|H[1-6]|PRE|LI|BLOCKQUOTE)$/.test(node.tagName) ? `${value}\n\n` : value;
  }

  // ── TXT Export ───────────────────────────────────────────────
  function toTXT() {
    const title = getDocTitle();
    const nodes = getFilteredNodes();
    const heading = nodes[0]?.tagName === 'H1' ? nodes.shift() : null;
    const text = nodes.map(plainText).join('').replace(/^\n+|\n+$/g,'').replace(/\n{3,}/g,'\n\n');
    const footer = includeHeaderFooter() ? '\n\n---\nExported from STRUCTURA' : '';
    const content = `${heading?.textContent || title}\n${'='.repeat(60)}\n\n${text}${footer}`;
    downloadText(content, `${sanitizeFilename(title)}.txt`, 'text/plain');
    showToast('✅ Text file downloaded!', 'success');
  }

  // ── DOM-based LaTeX Export ───────────────────────────────────
  function escapeLatex(str) {
    const replacements = {
      '\\': '\\textbackslash{}', '~': '\\textasciitilde{}', '^': '\\textasciicircum{}',
      'α': '\\ensuremath{\\alpha}', 'β': '\\ensuremath{\\beta}', 'Δ': '\\ensuremath{\\Delta}',
      'λ': '\\ensuremath{\\lambda}', 'µ': '\\ensuremath{\\mu}', 'μ': '\\ensuremath{\\mu}',
      'π': '\\ensuremath{\\pi}', 'σ': '\\ensuremath{\\sigma}', '≤': '\\ensuremath{\\leq}',
      '≥': '\\ensuremath{\\geq}', '−': '\\ensuremath{-}', '±': '\\ensuremath{\\pm}',
      '×': '\\ensuremath{\\times}', '°': '\\textdegree{}', '²': '\\textsuperscript{2}',
      '₀': '\\textsubscript{0}', '₁': '\\textsubscript{1}', '₂': '\\textsubscript{2}',
    };
    return (str || '').replace(/[\\&%$#_{}~^αβΔλµμπσ≤≥−±×°²₀₁₂]/g, char => replacements[char] || '\\' + char);
  }

  function serializeInlineLatex(node) {
    if (node.nodeType === Node.TEXT_NODE) return escapeLatex(node.nodeValue || '');
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (tag === 'BR') return ' \\\\\n';
    if (tag === 'SPAN' && node.classList.contains('equation')) {
      return '\\texttt{' + escapeLatex((node.textContent || '').trim()) + '}';
    }
    const inner = Array.from(node.childNodes).map(serializeInlineLatex).join('');
    if (tag === 'STRONG' || tag === 'B') return `\\textbf{${inner}}`;
    if (tag === 'EM' || tag === 'I') return `\\textit{${inner}}`;
    if (tag === 'U') return `\\underline{${inner}}`;
    if (tag === 'CODE') return `\\texttt{${inner}}`;
    if (tag === 'SUB') return '\\textsubscript{' + inner + '}';
    if (tag === 'SUP') return '\\textsuperscript{' + inner + '}';
    if (tag === 'A') {
      const href = node.getAttribute('href') || '';
      if (/^(?:https?:\/\/|mailto:)[^\s{}\\]+$/i.test(href)) return '\\href{' + escapeLatex(href) + '}{' + inner + '}';
    }
    if (tag === 'IMG') return escapeLatex(node.getAttribute('alt') || 'Research figure');
    return inner;
  }

  function nodeToLatex(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      const t = (node.nodeValue || '').trim();
      return t ? escapeLatex(t) : '';
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (tag === 'DIV' && node.classList?.contains('page-break')) return '\\newpage';
    if (tag === 'HR') return '\\noindent\\rule{\\linewidth}{0.4pt}';
    if (node.classList?.contains('equation-block')) {
      return '\\begin{center}\\texttt{' + escapeLatex((node.textContent || '').trim()) + '}\\end{center}';
    }
    if (tag === 'IMG') {
      const alt = escapeLatex(node.getAttribute('alt') || 'Research figure');
      return `% [Embedded image omitted in .tex source: ${alt}]\n% \\includegraphics[width=0.9\\textwidth]{figure.png}`;
    }
    if (tag === 'H1') return `\\section{${escapeLatex((node.textContent || '').trim())}}`;
    if (tag === 'H2') return `\\section{${escapeLatex((node.textContent || '').trim())}}`;
    if (tag === 'H3') return `\\subsection{${escapeLatex((node.textContent || '').trim())}}`;
    if (tag === 'H4') return `\\subsubsection{${escapeLatex((node.textContent || '').trim())}}`;
    if (tag === 'PRE') {
      return `\\begin{verbatim}\n${(node.textContent || '').trimEnd()}\n\\end{verbatim}`;
    }
    if (tag === 'BLOCKQUOTE') {
      return `\\begin{quote}\n${serializeInlineLatex(node).trim()}\n\\end{quote}`;
    }
    if (tag === 'UL') {
      const items = Array.from(node.children).filter(c => c.tagName === 'LI')
        .map(li => `  \\item ${serializeInlineLatex(li).trim()}`).join('\n');
      return `\\begin{itemize}\n${items}\n\\end{itemize}`;
    }
    if (tag === 'OL') {
      const items = Array.from(node.children).filter(c => c.tagName === 'LI')
        .map(li => `  \\item ${serializeInlineLatex(li).trim()}`).join('\n');
      return `\\begin{enumerate}\n${items}\n\\end{enumerate}`;
    }
    if (tag === 'TABLE') {
      const rows = Array.from(node.querySelectorAll('tr'));
      if (rows.length === 0) return '';
      const cols = Math.max(...rows.map(r => r.children.length), 1);
      const cell = `p{\\dimexpr\\linewidth/${cols}-2\\tabcolsep-2\\arrayrulewidth\\relax}`;
      const spec = '|' + Array(cols).fill(cell).join('|') + '|';
      const texRows = rows.map(tr =>
        Array.from(tr.children).map(c => serializeInlineLatex(c).trim()).join(' & ') + ' \\\\ \\hline'
      ).join('\n');
      const caption = node.querySelector('caption');
      const text = caption ? serializeInlineLatex(caption).trim() + '\n\n' : '';
      return text + '\\noindent\\begin{tabular}{' + spec + '}\n\\hline\n' + texRows + '\n\\end{tabular}';
    }
    if (tag === 'DIV' || tag === 'FIGURE' || tag === 'SECTION') return serializeContainer(node, nodeToLatex, serializeInlineLatex);
    return serializeInlineLatex(node).trim();
  }

  function toLaTeX() {
    const title = getDocTitle();
    const cfg = getLayoutConfig();
    const nodes = getFilteredNodes();
    const layout = cfg?.layout || {};
    const page = cfg?.page;
    const type = cfg?.typography;
    const thesis = cfg?.id === 'thesis';
    const docClass = thesis ? 'report' : 'article';
    const front = nodes[0]?.tagName === 'H1' ? nodes.shift() : null;
    const authors = [];
    while (nodes[0]?.getAttribute?.('data-author') ||
           ['author','authors','affiliation','publication_metadata'].includes(nodes[0]?.getAttribute?.('data-section'))) {
      authors.push(serializeInlineLatex(nodes.shift()));
    }
    const options = [];
    if (page?.margins_mm) {
      const m = page.margins_mm;
      options.push(`\\usepackage[paperwidth=${+page.width_mm}mm,paperheight=${+page.height_mm}mm,top=${+m.top}mm,bottom=${+m.bottom}mm,left=${+m.left}mm,right=${+m.right}mm]{geometry}`);
    }
    if (layout.columns === 2) options.push(`\\setlength{\\columnsep}{${+layout.column_gap_mm}mm}`);
    if (type) {
      options.push(`\\setlength{\\parskip}{${+type.paragraph_spacing_pt}pt}`,
        `\\setlength{\\parindent}{${+(type.first_line_mm || 0)}mm}`);
    }
    if (!includePageNums()) options.push('\\pagestyle{empty}');
    let role = '';
    const body = nodes.map(node => {
      if (cfg && /^H[1-4]$/.test(node.tagName)) {
        role = node.getAttribute('data-section-id') || '';
        const chapter = thesis && layout.page_break_sections?.includes(role);
        const level = chapter ? 'chapter' : ({H3:'subsection', H4:'subsubsection'})[node.tagName] || 'section';
        const label = escapeLatex(node.textContent.trim());
        const br = !chapter && layout.page_break_sections?.includes(role) ? '\\clearpage\n' : '';
        return br + `\\${level}*{${label}}` + (includeTOC() ? `\n\\addcontentsline{toc}{${level}}{${label}}` : '');
      }
      const text = nodeToLatex(node);
      return role === 'references' && type?.reference_hanging_mm && node.tagName === 'P'
        ? `\\hangindent=${+type.reference_hanging_mm}mm\\hangafter=1 ${text}` : text;
    }).filter(Boolean).join('\n\n');
    const titleBlock = `\\begin{center}\n{\\Large\\bfseries ${front ? serializeInlineLatex(front) : escapeLatex(title)}\\par}\n${authors.join('\\\\\n')}\n\\end{center}`;
    const opening = layout.columns === 2 ? `\\twocolumn[{${titleBlock}}]`
      : titleBlock + (layout.title_page && body ? '\n\\clearpage' : '');
    const size = type ? `\\fontsize{${+type.body_size_pt}pt}{${(type.body_size_pt * type.line_spacing).toFixed(2)}pt}\\selectfont` : '';
    const latex = `\\documentclass{${docClass}}
\\usepackage[utf8]{inputenc}
\\usepackage{amsmath,graphicx}
${options.join('\n')}
\\usepackage{hyperref}
\\begin{document}
${size}
${opening}
${includeTOC() ? '\\tableofcontents\n' : ''}
${body}
\\end{document}
`;

    downloadText(latex, `${sanitizeFilename(title)}.tex`, 'text/plain');
    showToast('✅ LaTeX file downloaded!', 'success');
  }

  // ── Helpers ──────────────────────────────────────────────────
  function downloadText(content, filename, mimeType) {
    const blob = new Blob([content], { type: mimeType + ';charset=utf-8;' });
    downloadBlob(blob, filename);
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function sanitizeFilename(name) {
    return name.replace(/[^a-z0-9_\-. ]/gi, '_').replace(/\s+/g, '_').slice(0, 60);
  }

  async function toRTF() {
    showToast('⏳ Generating RTF…', 'info');
    try {
      const response = await (window.RESEARCH_WORKFLOW?.processRequest || fetch)('/api/export/rtf', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: getDocTitle(),
          html: getEditorHTML(),
          options: getOptions(),
          layout_config: getLayoutConfig(),
        })
      }, (_,message)=>{ if (message) setStatus(message,'working'); });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.error || `HTTP ${response.status}`);
      }
      const blob = await response.blob();
      downloadBlob(blob, `${sanitizeFilename(getDocTitle())}.rtf`);
      showToast('✅ RTF document downloaded!', 'success');
      return true;
    } catch (err) {
      showToast('❌ RTF export failed: ' + err.message, 'error');
      return false;
    }
  }

  const formats = {
    docx: ['Word', toDOCX], pdf: ['PDF', toPDF], markdown: ['Markdown', toMarkdown],
    rtf: ['rich text', toRTF], latex: ['LaTeX', toLaTeX], html: ['HTML', toHTML], txt: ['plain text', toTXT],
  };
  let selectedFormat = 'docx';
  let exporting = false;
  function useNativeLayout() {
    return window.CASUAL_DOCS?.isActive() && !document.getElementById('exportCustomizeLayout')?.checked
      && ['docx', 'pdf'].includes(selectedFormat);
  }
  function refreshDialog() {
    const modal = document.getElementById('exportModal');
    if (!modal) return;
    const verb = selectedFormat === 'pdf' && useNativeLayout() ? 'Print / save PDF' : `Download ${formats[selectedFormat][0]}`;
    modal.querySelector('#exportSubmit span').textContent = verb;
    document.getElementById('exportOptions').disabled = Boolean(useNativeLayout());
    modal.querySelectorAll('[data-export]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.export === selectedFormat));
    });
    if (!exporting) {
      const limits = exportLimits(selectedFormat);
      setStatus(limits,'');
    }
  }
  function exportLimits(format) {
    if (useNativeLayout()) return '';
    if (format==='txt') return 'Plain text keeps table rows and tab-separated columns. Images and rich formatting are omitted.';
    if (format==='latex') return 'LaTeX keeps text and supported equations. Embedded image files are not included.';
    if (format==='markdown' || format==='html') return 'This format keeps editable text and supported markup. Word-only structures and page layout can be lost.';
    if (format==='rtf') return 'RTF keeps basic text and tables. Native equations, figures and Word-only structures can be lost.';
    return 'Custom layout reconstructs the editor preview. Use original editor layout for native Word structures or exact equation layout.';
  }
  function setStatus(message, state = '') {
    const status = document.getElementById('exportState');
    status.textContent = message;
    status.dataset.state = state;
  }
  function prepareDialog() {
    const modal = document.getElementById('exportModal');
    modal?.querySelectorAll('[data-export]').forEach(button => {
      button.onclick = () => {
        if (exporting) return;
        selectedFormat = button.dataset.export;
        setStatus('');
        refreshDialog();
      };
    });
    if (!exporting) setStatus('');
    refreshDialog();
  }
  async function runDialog() {
    if (!window.CASUAL_DOCS?.isActive()) return showToast('Open a document before exporting.', 'warning');
    if (exporting) return;
    const chosen = selectedFormat;
    const start = performance.now();
    const report = action => window.APP?.reportEditorEvent?.(action, {format:chosen,start});
    const native = useNativeLayout();
    const submit = document.getElementById('exportSubmit');
    const options = document.getElementById('exportCustomizeLayout');
    exporting = submit.disabled = options.disabled = true;
    setStatus('Preparing your file…', 'working');
    try {
      if (native && chosen === 'pdf') {
        await window.APP.printDocument();
        report('print_opened');
        setStatus('Choose Save as PDF in the print window.');
      } else {
        const result = await (native ? toNativeDOCX() : formats[chosen][1]());
        if (native || !['pdf','docx','rtf'].includes(chosen)) report(result === false ? 'export_failed' : 'export_ready');
        if (result === false) setStatus('Could not export. Try again.', 'error');
        else setStatus(exportLimits(chosen) || 'Download started.', 'success');
      }
    } catch (error) {
      report('export_failed');
      setStatus(error.message || 'Could not export. Try again.', 'error');
    } finally {
      exporting = submit.disabled = options.disabled = false;
    }
  }

  return { downloadText: (text, filename) => downloadBlob(new Blob([text], {type:'text/plain;charset=utf-8'}), filename), toPDF, toDOCX, toNativeDOCX, toRTF, toMarkdown, toHTML, toTXT, toLaTeX, prepareDialog, refreshDialog, runDialog };
})();
window.EXPORT = EXPORT;
