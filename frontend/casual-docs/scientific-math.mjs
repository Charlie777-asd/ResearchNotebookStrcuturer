import katex from 'katex';
import 'katex/contrib/mhchem';

export function renderNotation(text, display = false) {
  if (!text.trim() || text.length > 2000) throw Error('Enter a formula of up to 2,000 characters.');
  return katex.renderToString(text,{displayMode:display,output:'mathml',trust:false,strict:'error',maxExpand:100,maxSize:15});
}
