/**
 * export.js — Document Export Engine
 * AI Research Workspace
 */

const EXPORT = (() => {

  function getDocTitle() {
    return document.getElementById('docName')?.textContent?.trim() || 'Research Paper';
  }

  function getEditorEl() {
    return document.getElementById('editorContent');
  }

  function getEditorHTML() {
    if (window.EDITOR && typeof EDITOR.getCleanHTML === 'function') {
      return EDITOR.getCleanHTML();
    }
    return getEditorEl()?.innerHTML || '';
  }

  function getLayoutConfig() {
    if (window.APP && typeof APP.getLayoutConfig === 'function') {
      return APP.getLayoutConfig();
    }
    return null;
  }

  function getEditorText() {
    return getEditorEl()?.innerText || '';
  }

  function getFormat() {
    return document.getElementById('formatSelect')?.value?.toUpperCase() || 'IEEE';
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
    const editor = getEditorEl();
    if (!editor) return [];
    const clone = editor.cloneNode(true);
    clone.querySelectorAll('mark.find-highlight').forEach(mark => {
      mark.replaceWith(document.createTextNode(mark.textContent || ''));
    });
    clone.querySelectorAll('.ui-only, .source-badge, button, .page-break-label').forEach(el => el.remove());
    clone.normalize();

    const nodes = Array.from(clone.childNodes);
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

  // ── Genuine PDF Export (Server PyMuPDF + jsPDF fallback) ─────
  async function toPDF() {
    showToast('⏳ Generating PDF…', 'info');
    const title = getDocTitle();
    const html = getEditorHTML();
    const format = getFormat();
    const options = getOptions();
    const layout_config = getLayoutConfig();

    try {
      const resp = await fetch('/api/export/pdf', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title, format, html, options, layout_config })
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
        throw new Error(err.error || 'PDF generation failed');
      }
      const blob = await resp.blob();
      downloadBlob(blob, `${sanitizeFilename(title)}.pdf`);
      showToast('✅ PDF downloaded!', 'success');
    } catch (err) {
      console.error('Server PDF error, trying jsPDF fallback:', err);
      toPDFFallback(err.message);
    }
  }

  function toPDFFallback(errMsg) {
    const { jsPDF } = window.jspdf || {};
    if (!jsPDF) {
      showToast('❌ PDF export failed: ' + (errMsg || 'Unavailable'), 'error');
      return;
    }
    const doc = new jsPDF({ orientation: 'p', unit: 'mm', format: 'a4' });
    const title = getDocTitle();
    const format = getFormat();
    const nodes = getFilteredNodes();
    const margin = 20;
    const pageWidth = 210;
    const contentWidth = pageWidth - margin * 2;
    let y = margin;

    const addHeaderFooter = () => {
      const pg = doc.internal.getCurrentPageInfo().pageNumber;
      if (includeHeaderFooter()) {
        doc.setFont('helvetica', 'normal');
        doc.setFontSize(8);
        doc.setTextColor(148, 163, 184);
        doc.text(`${title.slice(0, 60)} (${format})`, margin, 11);
      }
      if (includePageNums() || includeHeaderFooter()) {
        doc.setFont('helvetica', 'normal');
        doc.setFontSize(8);
        doc.setTextColor(148, 163, 184);
        const footer = [
          includeHeaderFooter() ? 'ResearchAI' : '',
          includePageNums() ? `Page ${pg}` : ''
        ].filter(Boolean).join('  |  ');
        doc.text(footer, pageWidth / 2, 288, { align: 'center' });
      }
    };

    doc.setFont('helvetica', 'bold');
    doc.setFontSize(16);
    doc.setTextColor(15, 23, 42);
    const titleLines = doc.splitTextToSize(title, contentWidth);
    doc.text(titleLines, pageWidth / 2, y, { align: 'center' });
    y += titleLines.length * 7 + 8;

    const ensureSpace = (needed = 10) => {
      if (y + needed > 274) {
        addHeaderFooter();
        doc.addPage();
        y = margin;
      }
    };

    if (includeTOC()) {
      const headings = collectHeadings(nodes);
      if (headings.length > 0) {
        doc.setFont('helvetica', 'bold');
        doc.setFontSize(12);
        doc.text('Table of Contents', margin, y);
        y += 6;
        doc.setFont('helvetica', 'normal');
        doc.setFontSize(10);
        headings.forEach(h => {
          ensureSpace(6);
          doc.text(`${'  '.repeat(h.level - 1)}• ${h.text}`, margin + 2, y);
          y += 5;
        });
        y += 4;
      }
    }

    for (const node of nodes) {
      const tag = node.nodeType === Node.ELEMENT_NODE ? node.tagName.toUpperCase() : '#TEXT';
      const txt = (node.textContent || '').trim();
      if (!txt) continue;

      if (tag === 'H1' || tag === 'H2' || tag === 'H3') {
        ensureSpace(12);
        doc.setFont('helvetica', 'bold');
        doc.setFontSize(tag === 'H1' ? 14 : tag === 'H2' ? 12 : 11);
        doc.setTextColor(37, 99, 235);
        const wrapped = doc.splitTextToSize(txt, contentWidth);
        doc.text(wrapped, margin, y);
        y += wrapped.length * 6 + 3;
      } else {
        doc.setFont('helvetica', 'normal');
        doc.setFontSize(10.5);
        doc.setTextColor(31, 41, 55);
        const wrapped = doc.splitTextToSize(txt, contentWidth);
        for (const line of wrapped) {
          ensureSpace(6);
          doc.text(line, margin, y);
          y += 5.2;
        }
        y += 2;
      }
    }

    addHeaderFooter();
    doc.save(`${sanitizeFilename(title)}.pdf`);
    showToast('✅ PDF downloaded!', 'success');
  }

  // ── Genuine DOCX Export (via python-docx backend) ────────────
  async function toDOCX() {
    showToast('⏳ Generating DOCX…', 'info');
    const title = getDocTitle();
    const html = getEditorHTML();
    const format = getFormat();
    const options = getOptions();
    const layout_config = getLayoutConfig();

    try {
      const resp = await fetch('/api/export/docx', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title, format, html, options, layout_config })
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
        throw new Error(err.error || 'DOCX generation failed');
      }
      const blob = await resp.blob();
      downloadBlob(blob, `${sanitizeFilename(title)}.docx`);
      showToast('✅ DOCX downloaded!', 'success');
    } catch (err) {
      console.error('DOCX export error:', err);
      showToast('❌ DOCX export failed: ' + err.message, 'error');
    }
  }

  // ── DOM-based Markdown Serializer ────────────────────────────
  function serializeInlineMarkdown(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (tag === 'BR') return '\n';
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
    if (tag === 'IMG') {
      const alt = node.getAttribute('alt') || 'Figure';
      return `![${alt}](embedded-image)`;
    }
    if (/^H[1-4]$/.test(tag)) {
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
      return mdRows.join('\n');
    }
    return serializeInlineMarkdown(node).trim();
  }

  function toMarkdown() {
    const title = getDocTitle();
    const format = getFormat();
    const date = new Date().toISOString().split('T')[0];
    const nodes = getFilteredNodes();

    let md = `# ${title}\n\n`;
    if (includeHeaderFooter()) {
      md += `> Format: ${format} | Generated: ${date} | ResearchAI\n\n---\n\n`;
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
      ? `<div class="meta">${escapeHtml(format)} Format · Exported from ResearchAI · ${new Date().toLocaleDateString()}</div>`
      : '';
    const footerHtml = includeHeaderFooter()
      ? `<footer class="doc-footer">ResearchAI Workspace</footer>`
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
<h1>${escapeHtml(title)}</h1>
${headerHtml}
${tocHtml}
${safeBody}
${footerHtml}
</body>
</html>`;

    downloadText(fullHTML, `${sanitizeFilename(title)}.html`, 'text/html');
    showToast('✅ HTML downloaded!', 'success');
  }

  // ── TXT Export ───────────────────────────────────────────────
  function toTXT() {
    const title = getDocTitle();
    const nodes = getFilteredNodes();
    const text = nodes.map(n => (n.textContent || '').trim()).filter(Boolean).join('\n\n');
    const footer = includeHeaderFooter() ? '\n\n---\nExported from ResearchAI' : '';
    const content = `${title}\n${'='.repeat(60)}\n\n${text}${footer}`;
    downloadText(content, `${sanitizeFilename(title)}.txt`, 'text/plain');
    showToast('✅ Text file downloaded!', 'success');
  }

  // ── DOM-based LaTeX Export ───────────────────────────────────
  function escapeLatex(str) {
    return (str || '')
      .replace(/\\/g, '\\textbackslash{}')
      .replace(/([&%$#_{}])/g, '\\$1')
      .replace(/~/g, '\\textasciitilde{}')
      .replace(/\^/g, '\\textasciicircum{}');
  }

  function serializeInlineLatex(node) {
    if (node.nodeType === Node.TEXT_NODE) return escapeLatex(node.nodeValue || '');
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName.toUpperCase();
    if (tag === 'BR') return ' \\\\\n';
    if (tag === 'SPAN' && node.classList.contains('equation')) {
      return `$${(node.textContent || '').trim()}$`;
    }
    const inner = Array.from(node.childNodes).map(serializeInlineLatex).join('');
    if (tag === 'STRONG' || tag === 'B') return `\\textbf{${inner}}`;
    if (tag === 'EM' || tag === 'I') return `\\textit{${inner}}`;
    if (tag === 'U') return `\\underline{${inner}}`;
    if (tag === 'CODE') return `\\texttt{${inner}}`;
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
    if (tag === 'HR') return '\\noindent\\rule{\\textwidth}{0.4pt}';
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
      const spec = '| ' + Array(cols).fill('l').join(' | ') + ' |';
      const texRows = rows.map(tr =>
        Array.from(tr.children).map(c => serializeInlineLatex(c).trim()).join(' & ') + ' \\\\ \\hline'
      ).join('\n');
      return `\\begin{tabular}{${spec}}\n\\hline\n${texRows}\n\\end{tabular}`;
    }
    return serializeInlineLatex(node).trim();
  }

  function toLaTeX() {
    const title = getDocTitle();
    const format = getFormat();
    const nodes = getFilteredNodes();

    const docClass = format === 'IEEE' ? 'IEEEtran' : format === 'ACM' ? 'acmart' : 'article';
    const body = nodes.map(nodeToLatex).filter(Boolean).join('\n\n');
    const tocCmd = includeTOC() ? '\\tableofcontents\n\n' : '';
    const bibCmd = includeRefs()
      ? `\n\\bibliographystyle{${format === 'IEEE' ? 'IEEEtran' : 'plain'}}\n\\bibliography{references}\n`
      : '';

    const latex = `\\documentclass{${docClass}}
\\usepackage[utf8]{inputenc}
\\usepackage{amsmath}
\\usepackage{graphicx}
\\usepackage{cite}
\\usepackage{hyperref}

\\title{${escapeLatex(title)}}
\\author{Author Name}
\\date{\\today}

\\begin{document}

\\maketitle

${tocCmd}${body}
${bibCmd}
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
      const response = await fetch('/api/export/rtf', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: getDocTitle(),
          html: getEditorHTML(),
        })
      });
      if (!response.ok) {
        const err = await response.json().catch(() => ({}));
        throw new Error(err.error || `HTTP ${response.status}`);
      }
      const blob = await response.blob();
      downloadBlob(blob, `${sanitizeFilename(getDocTitle())}.rtf`);
      showToast('✅ RTF document downloaded!', 'success');
    } catch (err) {
      showToast('❌ RTF export failed: ' + err.message, 'error');
    }
  }

  return { toPDF, toDOCX, toRTF, toMarkdown, toHTML, toTXT, toLaTeX };
})();
window.EXPORT = EXPORT;
