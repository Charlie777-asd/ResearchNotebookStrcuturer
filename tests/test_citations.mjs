import assert from 'node:assert/strict';
import test from 'node:test';
import { formatReferences, parseReferences } from '../frontend/casual-docs/citations.mjs';
import { renderNotation } from '../frontend/casual-docs/scientific-math.mjs';

test('imports BibTeX and RIS, then numbers only cited records in document order', () => {
  const [first] = parseReferences('@article{coastal,title={Coastal methods},author={Lee, Ada},year={2022},journal={Methods}}', 'bib');
  const [second] = parseReferences('TY  - JOUR\nID  - mountain\nTI  - Mountain methods\nAU  - Chen, Bo\nPY  - 2024\nER  - \n', 'ris');
  const library = [first, second];
  assert.deepEqual(formatReferences(library, [second.id, first.id, second.id], 'vancouver').labels, ['(1)', '(2)', '(1)']);
  assert.deepEqual(formatReferences(library, [first.id], 'apa').labels, ['(Lee, 2022)']);
  const { bibliography } = formatReferences(library, [second.id], 'vancouver');
  assert.match(bibliography, /Mountain methods/);
  assert.doesNotMatch(bibliography, /Coastal methods/);
  assert.throws(() => formatReferences(library, ['missing'], 'vancouver'), /lack library records/);
});

test('renders chemical subscripts and matrix math with native MathML markup', () => {
  assert.match(renderNotation(String.raw`\ce{2H2 + O2 -> 2H2O}`), /<msub>/);
  const matrix = renderNotation(String.raw`\begin{pmatrix}\alpha & x^2 \\ 3 & 4\end{pmatrix}`, true);
  assert.match(matrix, /<mtable\b/);
  assert.match(matrix, /<msup>/);
});
