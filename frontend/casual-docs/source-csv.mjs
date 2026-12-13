import Papa from 'papaparse';

export function csvPage(file, page, pageSize, signal) {
  return new Promise((resolve, reject) => {
    let total = 0;
    let malformed = false;
    const rows = [];
    const from = (page-1)*pageSize;
    Papa.parse(file, { delimiter:',', skipEmptyLines:false, dynamicTyping:false,
      chunk(chunk, parser) {
        if (signal.aborted) { parser.abort(); return; }
        const start = Math.max(0, from-total);
        const end = Math.max(start, from+pageSize-total);
        if (start < chunk.data.length) rows.push(...chunk.data.slice(start,end));
        total += chunk.data.length;
        malformed ||= chunk.errors.length > 0;
      },
      complete() { if (signal.aborted) reject(signal.reason); else resolve({ rows,total,malformed }); },
      error: reject,
    });
  });
}
