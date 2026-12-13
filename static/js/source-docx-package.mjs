// Check the ZIP directory before letting the editor expand an original Word file.
export function checkSourceDocx(buffer) {
  const data = new DataView(buffer);
  let end = data.byteLength-22;
  const first = Math.max(0,end-65535);
  while (end >= first && (data.getUint32(end,true) !== 0x06054b50 ||
      end+22+data.getUint16(end+20,true) !== data.byteLength)) end--;
  if (end < first || data.getUint16(end+4,true) || data.getUint16(end+6,true)) throw Error('The Word ZIP directory is invalid.');
  const entries = data.getUint16(end+10,true);
  let cursor = data.getUint32(end+16,true);
  const limit = cursor+data.getUint32(end+12,true);
  if (!entries || entries>1024 || limit>end || entries!==data.getUint16(end+8,true)) throw Error('The Word package exceeds safe preview limits.');
  let expanded = 0;
  const names = new Set();
  const entriesByName = new Map();
  const decoder = new TextDecoder();
  for (let entry = 0; entry < entries; entry++) {
    if (cursor+46>limit || data.getUint32(cursor,true)!==0x02014b50 || (data.getUint16(cursor+8,true)&1)) {
      throw Error('Encrypted or invalid Word packages cannot be previewed.');
    }
    const length = data.getUint16(cursor+28,true);
    const next = cursor+46+length+data.getUint16(cursor+30,true)+data.getUint16(cursor+32,true);
    const size = data.getUint32(cursor+24,true);
    if (next>limit || size>16*1024*1024 || (expanded+=size)>32*1024*1024) throw Error('The expanded Word package exceeds safe preview limits.');
    const name = decoder.decode(new Uint8Array(buffer,cursor+46,length));
    if (names.has(name) || /(^|[/\\])\.\.(?:[/\\]|$)|vbaProject\.bin/i.test(name)) throw Error('The Word package contains an unsupported entry.');
    names.add(name);
    entriesByName.set(name,{size,method:data.getUint16(cursor+10,true),compressed:data.getUint32(cursor+20,true),
                           start:data.getUint32(cursor+42,true)});
    cursor = next;
  }
  if (cursor!==limit || !names.has('[Content_Types].xml') || !names.has('word/document.xml')) throw Error('The file is not a supported DOCX document.');
  return entriesByName;
}

async function readXml(buffer, {size,method,compressed,start}) {
  const data = new DataView(buffer);
    if (start+30>data.byteLength || data.getUint32(start,true)!==0x04034b50) throw Error('Invalid Word XML package.');
    const offset = start+30+data.getUint16(start+26,true)+data.getUint16(start+28,true);
    if (offset+compressed>data.byteLength || ![0,8].includes(method)) throw Error('Unsupported Word XML package.');
    const packed = new Uint8Array(buffer,offset,compressed);
    const stream = new Blob([packed]).stream();
    const reader = (method===0 ? stream : stream.pipeThrough(new DecompressionStream('deflate-raw'))).getReader();
    let decoder;
    let xml = '', expanded = 0;
    for (;;) {
      const {done,value} = await reader.read();
      if (done) break;
      if ((expanded+=value.byteLength)>size) {
        await reader.cancel();
        throw Error('The Word XML part exceeds its declared size.');
      }
      if (!decoder) {
        const encoding = (value[0]===0xff && value[1]===0xfe) || (value[0]===0x3c && value[1]===0) ? 'utf-16le' :
          (value[0]===0xfe && value[1]===0xff) || (value[0]===0 && value[1]===0x3c) ? 'utf-16be' : 'utf-8';
        decoder = new TextDecoder(encoding, {fatal:true});
      }
      xml += decoder.decode(value,{stream:true});
    }
    if (!decoder || expanded !== size) throw Error('The Word XML part is incomplete.');
    xml += decoder.decode();
    const document = new DOMParser().parseFromString(xml,'application/xml');
    if (document.doctype || document.getElementsByTagName('parsererror').length) throw Error('The Word XML part is invalid.');
    return document;
}

export async function validateSourceDocx(input) {
  const buffer = input instanceof Blob ? await input.arrayBuffer() :
    ArrayBuffer.isView(input) ? input.buffer.slice(input.byteOffset, input.byteOffset + input.byteLength) : input;
  const entries = checkSourceDocx(buffer);
  const types = await readXml(buffer, entries.get('[Content_Types].xml'));
  const main = await readXml(buffer, entries.get('word/document.xml'));
  if (types.documentElement.localName !== 'Types' ||
      main.documentElement.namespaceURI !== 'http://schemas.openxmlformats.org/wordprocessingml/2006/main' ||
      main.documentElement.localName !== 'document' || !main.documentElement.children.length) {
    throw Error('The Word document is missing its main content.');
  }
  return buffer;
}

export async function rewriteFooterRelationships(buffer, changes) {
  const entries = checkSourceDocx(buffer);
  const updates = new Map();
  for (const [name,entry] of entries) {
    if (!/^word\/_rels\/footer\d+\.xml\.rels$/.test(name) || entry.size>256000) continue;
    const document = await readXml(buffer, entry);
    let changed = false;
    for (const link of document.documentElement.children) {
      if (link.getAttribute('TargetMode')!=='External' || !link.getAttribute('Type')?.endsWith('/hyperlink')) continue;
      const url = changes.get(link.getAttribute('Target'));
      if (!url) continue;
      link.setAttribute('Target',url);
      changed = true;
    }
    if (changed) updates.set(name,new XMLSerializer().serializeToString(document));
  }
  return updates;
}
