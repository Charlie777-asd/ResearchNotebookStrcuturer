"""Prepare independent, offline development review and a training-only queue."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile

from .common import LABELS, QUALIFIERS, ROLES, digest, file_digest, load_rows, write_json
from .corpus import HEADINGS
from .review import KEYS, spreadsheet_text

PAGE = r"""<!doctype html><html lang="en"><meta charset="utf-8"><title>STRUCTURA V8 independent development review</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{max-width:75ch;margin:2rem auto;padding:0 1rem;color:#182d24;background:#fbf9f0;font:16px system-ui,sans-serif}
button,input,select,textarea{font:inherit}.row{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center}
section,article{padding:1rem;background:#fff;border:1px solid #cbd4c9;border-radius:6px;margin:1rem 0}
blockquote{margin:.7rem 0;padding:.7rem;background:#edf3ea;white-space:pre-wrap}
button{cursor:pointer;border:1px solid #316655;border-radius:4px;background:#edf3ea;padding:.4rem .7rem}
button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible{outline:3px solid #589782}
label{display:block;margin:.45rem 0}select,textarea,input:not([type=checkbox]){width:100%;box-sizing:border-box;padding:.4rem}
fieldset{margin:1rem 0}fieldset label{display:inline-block;padding-right:.6rem}
summary{cursor:pointer}
</style>
<h1>Independent development review</h1>
<p id="role"></p><p>Use the original context to label the highlighted passage. Record uncertainty or mixed roles where it matters. Keep your review separate from the other reviewer.</p>
<div class="row"><button id="prev">Previous</button><button id="next">Next</button><button id="jump">Next unfinished</button><strong id="status" role="status"></strong></div>
<article><small id="identity"></small><p><a id="sourceLink" target="_blank" rel="noopener">Open source article</a></p>
<p id="headings"></p><details><summary>Preceding passage</summary><p id="left"></p></details>
<blockquote id="target"></blockquote><details><summary>Following passage</summary><p id="right"></p></details></article>
<section><label>Primary role <select id="label"></select></label><p id="definition"></p>
<details><summary>Secondary roles, qualifiers and role spans</summary>
<label>Secondary role names, separated by | <input id="second"></label>
<fieldset id="qualifiers"><legend>Qualifiers</legend></fieldset>
<label>Optional role spans as JSON. Use zero-based, half-open offsets. <textarea id="spans" rows="3"></textarea></label>
</details>
<details><summary>Ontology reference</summary><dl id="ontology"></dl></details></section>
<div class="row"><button id="csv">Download review CSV</button><button id="backup">Save progress file</button>
<button id="restore">Restore progress file</button><input id="file" type="file" accept=".json" hidden></div>
<script id="package" type="application/json">__DATA__</script>
<script>
const packet=JSON.parse(document.getElementById('package').textContent), by=id=>document.getElementById(id);
const {rows,roles,reviewer,packetHash}=packet;
const storage='STRUCTURA-v8-dev-'+packetHash+'-'+reviewer;
let index=0, records={};
try{records=JSON.parse(localStorage.getItem(storage)||'{}')}catch{}
function node(tag,value){const n=document.createElement(tag);n.textContent=value;return n}
by('label').append(new Option('Choose a role',''));
for(const [key,value] of Object.entries(roles)){
  by('label').append(new Option(key.replaceAll('_',' '),key));
  by('ontology').append(node('dt',key),node('dd',value));
}
for(const key of packet.qualifiers){
 const label=node('label',' '+key.replaceAll('_',' ')), box=node('input','');
 box.type='checkbox';box.value=key;box.addEventListener('change',save);label.prepend(box);by('qualifiers').append(label);
}
const boxes=()=>Array.from(by('qualifiers').querySelectorAll('input'));
function update(){
 let completed=rows.filter(r=>records[r.id]?.role).length;
 by('status').textContent=(index+1)+' / '+rows.length+' • '+completed+' complete';
 by('definition').textContent=roles[by('label').value]||'';
}
function load(){
 const row=rows[index], saved=records[row.id]||{};
 by('identity').textContent=row.id+' · '+row.discipline+' · '+row.source_locator;
 by('sourceLink').href=row.source_url;
 by('headings').textContent=row.headings.join(' › ');
 by('left').textContent=row.previous||'None available.';
 by('right').textContent=row.next||'None available.';
 by('target').textContent=row.text;
 by('label').value=saved.role||'';by('second').value=saved.secondary_roles||'';by('spans').value=saved.spans_json||'';
 for(const box of boxes())box.checked=(saved.qualifiers||'').split('|').includes(box.value);
 by('prev').disabled=index===0;by('next').disabled=index===rows.length-1;
 update();
}
function save(){
 const item={role:by('label').value,secondary_roles:by('second').value.trim(),
  qualifiers:boxes().filter(b=>b.checked).map(b=>b.value).join('|'),spans_json:by('spans').value.trim()};
 records[rows[index].id]=item;
 try{localStorage.setItem(storage,JSON.stringify(records))}catch{}
 update();
}
for(const field of ['label','second','spans'])by(field).addEventListener('input',save);
by('prev').onclick=()=>{save();if(index){index--;load()}};
by('next').onclick=()=>{save();if(index<rows.length-1){index++;load()}};
by('jump').onclick=()=>{save();for(let j=1;j<=rows.length;j++){const n=(index+j)%rows.length;
 if(!records[rows[n].id]?.role){index=n;load();return}}};
function download(name,payload,type){
 const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([payload],{type}));link.download=name;
 document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}
const quote=value=>'"'+String(value??'').replaceAll('"','""')+'"';
by('csv').onclick=()=>{
 save();
 const lines=['id,text_hash,role,secondary_roles,qualifiers,spans_json'];
 for(const row of rows){const r=records[row.id]||{};
   lines.push([row.id,row.text_hash,r.role,r.secondary_roles,r.qualifiers,r.spans_json].map(quote).join(','));
 }
 download('dev-review-'+reviewer.toLowerCase()+'.csv','\ufeff'+lines.join('\r\n'),'text/csv;charset=utf-8');
};
by('backup').onclick=()=>{save();download('progress-'+reviewer+'.json',JSON.stringify({packetHash,reviewer,records}),'application/json')};
by('restore').onclick=()=>by('file').click();
by('file').onchange=async()=>{
 const file=by('file').files[0];if(!file)return;
 try{
  const saved=JSON.parse(await file.text());
  if(saved.packetHash!==packetHash||saved.reviewer!==reviewer)throw Error('This progress file belongs to a different packet or reviewer.');
  records={};for(const row of rows)if(Object.hasOwn(saved.records,row.id))records[row.id]=saved.records[row.id];
  load();save();
 }catch(err){alert(err.message)}finally{by('file').value=''}
};
by('role').textContent='Reviewer '+reviewer+' · '+rows.length+' passages. Download the finished CSV and share it with the adjudicator.';
load();
</script></html>"""


def heading_prior(row):
    name = row["headings"][-1] if row["headings"] else ""
    return HEADINGS.get(re.sub(r"^\s*(?:\d+[.\s]+)+", "", name).strip().casefold())


def samples(rows, size):
    strata = defaultdict(list)
    for row in rows:
        strata[heading_prior(row) or "unmapped"].append(row)
    for rows_in_stratum in strata.values():
        rows_in_stratum.sort(key=lambda row: digest(["noon-dev-v1", row["id"]]))
    chosen = []
    # Headings serve as sampling strata only. They are never imported as gold.
    # Seed rare strata, then cycle disciplines for the remaining passages.
    for key in sorted(strata):
        portion = 15 if key != "unmapped" else 32
        chosen.extend(strata[key][:portion])
        del strata[key][:portion]
    leftover = defaultdict(list)
    for row in sorted((r for group in strata.values() for r in group),
                      key=lambda r: digest(["noon-dev-v1", r["id"]])):
        leftover[row["discipline"]].append(row)
    while len(chosen) < size and any(leftover.values()):
        for name in sorted(leftover):
            if leftover[name] and len(chosen) < size:
                chosen.append(leftover[name].pop())
    return sorted(chosen, key=lambda row: (row["document_id"], row["order"]))


def review_pack(dev, train, out):
    input_rows = load_rows(dev)
    if any(row["split"] != "dev" or row.get("label") is not None for row in input_rows):
        raise ValueError("Only the blinded development pool belongs in the reviewer pack.")
    out.mkdir(parents=True, exist_ok=True)
    rows = samples(input_rows, 240)
    if len(rows) < 200:
        raise ValueError("Insufficient development rows.")
    plain = out / "development-quick.blind.csv"
    fields = ("id", "document_id", "discipline", "document_type", "source_url", "source_locator",
              "headings", "previous", "text", "next")
    output_rows = [{**{key: row[key] for key in fields}, "text_hash": digest(row["text"])} for row in rows]
    with plain.open("w", encoding="utf-8-sig", newline="") as stream:
        csv_rows = csv.DictWriter(stream, KEYS)
        csv_rows.writeheader()
        for row in output_rows:
            flattened = {**row, "headings": " > ".join(row["headings"])}
            csv_rows.writerow({key: spreadsheet_text(str(value)) for key, value in flattened.items()})
    receipt = {"pool_sha256": file_digest(dev), "packet_sha256": file_digest(plain), "ids": [row["id"] for row in rows],
               "documents": len({row["document_id"] for row in rows}), "split": "dev", "labels_in_packet": False,
               "sampling_protocol": "development-only rare-heading and balanced discipline sampling; no label suggestions"}
    write_json(plain.with_suffix(".packet.json"), receipt)
    for reviewer in ("A", "B"):
        payload = json.dumps({"rows": output_rows, "roles": ROLES, "qualifiers": sorted(QUALIFIERS),
                              "reviewer": reviewer, "packetHash": receipt["packet_sha256"]}, ensure_ascii=True)
        (out / f"reviewer-{reviewer}.html").write_text(PAGE.replace("__DATA__", payload.replace("<","\\u003c")), encoding="utf-8")
    support = Counter()
    weak = defaultdict(list)
    for row in load_rows(train):
        if row["split"] != "train" or not row.get("source_license", "").startswith("https://creativecommons.org/"):
            raise ValueError("Assisted weak-label audit can only inspect licensed training passages.")
        if row["annotation"] == "heading_weak":
            support[row["label"]] += 1
            weak[row["label"]].append(row)
    write_json(out / "training-assistance.json", {"training_sha256": file_digest(train),
        "existing_weak_training_labels": sum(support.values()), "role_support": dict(support),
        "underrepresented_roles": [role for role in LABELS if support[role] < 25],
        "teacher_generated_labels_approved": 0,
        "evaluation_and_review_packets_touched": False,
        "policy": "Reuse licensed heading-derived training labels with weak-label weight. Add Qwen outputs only after qualification."})
    with (out / "training-weak-review.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, ("id", "text_hash", "weak_suggestion", "text", "source_url", "reviewed_role"))
        writer.writeheader()
        for label in sorted(weak, key=lambda role: (support[role], role)):
            for row in sorted(weak[label], key=lambda item: digest(["train-weak-v1", item["id"]]))[:8]:
                writer.writerow({"id": row["id"], "text_hash": digest(row["text"]), "weak_suggestion": label,
                                 "text": spreadsheet_text(row["text"]), "source_url": row["source_url"]})
    with ZipFile(out / "development-review-kit.zip", "w", ZIP_DEFLATED) as package:
        for file in (plain, plain.with_suffix(".packet.json"), out/"reviewer-A.html", out/"reviewer-B.html"):
            package.write(file, file.name)
    with ZipFile(out/"development-review-kit.zip") as package:
        assert package.testzip() is None
    print(f"Prepared {len(rows)} blinded development passages from {receipt['documents']} documents.", flush=True)


def disputes(source, output):
    """Give the adjudicator only disputed source passages and original decisions."""
    fields = ("id", "text_hash", "source_url", "text", "reviewer_a", "reviewer_b",
              "role", "secondary_roles", "qualifiers", "spans_json")
    rows = load_rows(source)
    if not rows or any(row["split"] != "dev" or "reviewer_a" not in row or "reviewer_b" not in row for row in rows):
        raise ValueError("Supply development conflicts emitted by the reconciliation command.")
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        for row in rows:
            record = {key: row[key] for key in fields if key in row}
            for name in ("reviewer_a", "reviewer_b"):
                record[name] = json.dumps(record[name], ensure_ascii=False)
            writer.writerow({key: spreadsheet_text(str(value)) for key, value in record.items()})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for flag in ("dev","train","out"):
        parser.add_argument("--"+flag, type=Path, required=flag == "out")
    parser.add_argument("--disputes", type=Path, help="Create the adjudicator CSV from development conflicts.")
    args=parser.parse_args()
    if args.disputes:
        disputes(args.disputes, args.out)
    elif args.dev and args.train:
        review_pack(args.dev,args.train,args.out)
    else:
        parser.error("Supply --dev and --train, or --disputes.")


if __name__=="__main__":
    main()
