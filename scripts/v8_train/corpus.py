"""Acquire article-licensed JATS and prepare document-grouped review pools."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

from .common import LABELS, digest, file_digest, load_rows, words, write_json, write_rows

API = "https://www.ebi.ac.uk/europepmc/webservices/rest"
TOPICS = {
    "architecture": '"built environment" OR "building design"',
    "civil_engineering": '"civil engineering" OR "structural analysis"',
    "education": '"education research" OR "learning outcomes"',
    "environmental_science": '"ecosystem services" OR "land use change"',
    "economics": '"economic analysis" OR "labor economics"',
    "energy_systems": '"renewable energy" OR "power grid"',
    "geoscience": '"sediment transport" OR "geophysics"',
    "linguistics": '"computational linguistics" OR "language acquisition"',
    "materials_science": '"materials science" OR "mechanical properties"',
    "mathematics": '"numerical analysis" OR "mathematical modeling"',
    "astronomy": '"astrophysics" OR "exoplanet"',
    "physical_chemistry": '"physical chemistry" OR "photochemistry"',
    "psychology": '"cognitive psychology" OR "human cognition"',
    "social_science": '"social science" OR "public policy"',
    "transportation": '"transport engineering" OR "urban mobility"',
}
HEADINGS = {
    "introduction": "background_motivation", "background": "background_motivation",
    "motivation": "background_motivation", "objectives": "research_objectives", "aims": "research_objectives",
    "research questions": "research_objectives", "hypotheses": "research_objectives",
    "related work": "literature_related_work", "literature review": "literature_related_work",
    "theoretical background": "literature_related_work", "study design": "training_experimental_procedure",
    "methods": "training_experimental_procedure", "methodology": "training_experimental_procedure",
    "materials and methods": "training_experimental_procedure", "experimental procedure": "training_experimental_procedure",
    "data collection": "data_collection", "data sources": "data_collection",
    "data preprocessing": "dataset_preparation", "data cleaning": "dataset_preparation",
    "data preparation": "dataset_preparation", "implementation": "architecture_implementation",
    "model architecture": "architecture_implementation", "algorithm": "architecture_implementation",
    "evaluation methodology": "evaluation_methodology", "evaluation metrics": "evaluation_methodology",
    "validation protocol": "evaluation_methodology", "results": "experimental_results",
    "findings": "experimental_results", "discussion": "interpretation",
    "interpretation": "interpretation", "limitations": "limitations",
    "study limitations": "limitations", "future work": "future_work", "future directions": "future_work",
    "conclusion": "conclusion", "conclusions": "conclusion", "references": "references",
    "acknowledgments": "non_academic", "acknowledgements": "non_academic",
}
SKIP_TAGS = {"fig", "fig-group", "table-wrap", "supplementary-material", "boxed-text", "media",
             "disp-formula", "tex-math", "permissions"}
RETRACTION = {"retraction", "correction", "expression-of-concern"}
PMC_ID = re.compile(r"PMC[0-9]+$")
LICENSE_TEXT = re.compile(r"https?://(?:www\.)?creativecommons\.org/(?:licenses/by/[1-4]\.0|publicdomain/zero/1\.0)/?", re.I)
FLAGGED_CREDIT = re.compile(r"third[- ]party|reproduced (?:from|with permission)|copyright.*(?:publisher|society)", re.I)
MAX_XML = 8 * 1024 * 1024


class PublicClient:
    def __init__(self, rate, timeout=26):
        self.interval, self.timeout = 1.0 / rate, timeout
        self.lock, self.next = threading.Lock(), 0

    def get(self, url, limit=MAX_XML):
        for attempt in range(3):
            with self.lock:
                remaining = self.next - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                self.next = time.monotonic() + self.interval
            try:
                request = Request(url, headers={"User-Agent": "STRUCTURA-V8-research-corpus/1.0"})
                with urlopen(request, timeout=self.timeout) as response:
                    data = response.read(limit + 1)
                    if len(data) > limit:
                        raise ValueError("Response exceeded byte limit.")
                    return data
            except HTTPError as exc:
                if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                    raise
                delay = exc.headers.get("Retry-After", "")
                if delay.isdecimal():
                    with self.lock:
                        self.next = max(self.next, time.monotonic() + min(120, int(delay)))
            except (OSError, URLError):
                if attempt == 2:
                    raise
            time.sleep(1 + attempt)
        raise RuntimeError("Requests exhausted")


def _norm(text):
    return " ".join(text.split())


def _tag(node):
    return node.tag.rsplit("}", 1)[-1]


def _child(node, name):
    return next((item for item in node if _tag(item) == name), None) if node is not None else None


def _children_text(node, name):
    return [_norm("".join(el.itertext())) for el in node if _tag(el) == name] if node is not None else []


def license_url(node):
    """Require an explicit, unambiguous article-level reuse license."""
    if node is None:
        return None
    urls = set()
    for license_node in node:
        if _tag(license_node) != "license":
            continue
        if license_node.attrib.get("license-type", "").lower() in {"tdm", "text-mining", "embargo"}:
            return None
        for child in license_node.iter():
            signals = list(child.attrib.values()) + [child.text or ""]
            for value in signals:
                if "creativecommons.org/" not in str(value).casefold():
                    continue
                # Prose links must end at the complete license path. Any
                # restrictive extra license makes automated reuse ambiguous.
                for link in re.findall(r"https?://[^\s<>()\"']+", value, flags=re.I):
                    cleaned = link.rstrip(".,;")
                    if "creativecommons.org/" not in cleaned.casefold():
                        continue
                    cleaned = cleaned.rstrip("/")
                    if not LICENSE_TEXT.fullmatch(cleaned):
                        return None
                    urls.add(cleaned.lower().replace("http://", "https://") + "/")
    return next(iter(urls)) if len(urls) == 1 else None


def parse_article(raw):
    if re.search(br"<!ENTITY\s", raw, re.I):
        raise ValueError("XML entities are outside the input format.")
    root = ET.fromstring(raw)
    if _tag(root) != "article" or root.attrib.get("article-type", "").casefold() in RETRACTION:
        raise ValueError("Unsupported or withdrawn article type.")
    lang = root.attrib.get("{http://www.w3.org/XML/1998/namespace}lang", "en")
    if lang.lower().split("-", 1)[0] != "en":
        raise ValueError("Outside the registered English-language scope.")
    meta = _child(_child(root, "front"), "article-meta")
    license_link = license_url(_child(meta, "permissions"))
    if not license_link:
        raise ValueError("Article lacks an explicit accepted CC BY or CC0 license.")
    if meta is None:
        raise ValueError("Missing attribution metadata.")
    title = " ".join(_children_text(_child(meta, "title-group"), "article-title"))
    doi = next((_norm("".join(n.itertext())).lower() for n in meta
                if _tag(n) == "article-id" and n.attrib.get("pub-id-type") == "doi"), "")
    article_pmc = next((_norm("".join(n.itertext())) for n in meta if _tag(n) == "article-id"
                        and n.attrib.get("pub-id-type") in {"pmc", "pmcid"}), "")
    if article_pmc.isdigit():
        article_pmc = "PMC" + article_pmc
    authors = []
    for contrib in meta.iter():
        if _tag(contrib) == "contrib" and contrib.attrib.get("contrib-type") == "author":
            name = _child(contrib, "name")
            if name is not None:
                authors.append(" ".join(_children_text(name, "given-names") + _children_text(name, "surname")))
    if not title or not any(authors):
        raise ValueError("Missing title or author attribution.")
    return root, {"title": title, "authors": authors, "doi": doi,
                  "article_pmc": article_pmc, "license_url": license_link,
                  "article_type": root.attrib.get("article-type", "article")}


def acquire(root, per_topic, rate, timeout, transport):
    root.mkdir(parents=True, exist_ok=True)
    client = PublicClient(rate, timeout)
    catalog = root / "catalog.jsonl"
    articles = {row["id"]: row for row in load_rows(catalog)} if catalog.exists() else {}
    candidates = {}
    used = set(articles)
    failures = Counter()
    for topic, query in TOPICS.items():
        present = sum(item["discipline_query"] == topic for item in articles.values())
        if present >= per_topic:
            continue
        # All scope terms are declared and topic allocation is stable.
        params = {"query": f"TITLE_ABS:({query}) AND OPEN_ACCESS:Y AND IN_PMC:Y AND LANG:eng "
                           "AND (LICENSE:cc-by OR LICENSE:cc0) AND FIRST_PDATE:[2017-01-01 TO 2025-12-31]",
                  "pageSize": min(200, max(25, per_topic * 2)), "format": "json", "resultType": "core"}
        try:
            results = json.loads(client.get(f"{API}/search?{urlencode(params)}"))
        except (ValueError, OSError, URLError) as exc:
            failures["search_" + type(exc).__name__] += 1
            print(f"{topic}: search failed ({exc})", flush=True)
            continue
        ids = [item["pmcid"] for item in results.get("resultList", {}).get("result", [])
               if PMC_ID.fullmatch(str(item.get("pmcid", ""))) and item["pmcid"] not in used]
        if ids:
            candidates[topic] = ids
            used.update(ids)
        print(f"{topic}: {len(ids)} distinct candidate identifiers", flush=True)

    def download(topic, ident):
        if transport == "pmc-s3":
            version = f"{ident}.1"
            url = f"https://pmc-oa-opendata.s3.amazonaws.com/{version}/{version}.xml"
        else:
            url = f"{API}/{ident}/fullTextXML"
        raw = client.get(url)
        article, extra = parse_article(raw)
        if extra["article_pmc"] and extra["article_pmc"] != ident:
            raise ValueError("Article identifier mismatch.")
        if not any(_tag(e) == "body" for e in article):
            raise ValueError("Missing main article body.")
        cache = root / "xml" / f"{ident}.xml.gz"
        cache.parent.mkdir(exist_ok=True)
        temp = cache.with_suffix(".tmp")
        temp.write_bytes(gzip.compress(raw, mtime=0))
        temp.replace(cache)
        return {
            "id": ident, "source": "NIH PMC Cloud JATS" if transport == "pmc-s3" else "Europe PMC JATS",
            "source_url": f"https://pmc.ncbi.nlm.nih.gov/articles/{ident}/",
            "acquisition_url": url, "acquired_at_utc": datetime.now(timezone.utc).isoformat(),
            "discipline_query": topic, "raw_sha256": digest(raw), "file": f"xml/{ident}.xml.gz", **extra,
        }

    with ThreadPoolExecutor(max_workers=5) as pool:
        # Download in bounded rounds. Checkpoint completed article metadata
        # before another round so subsequent jobs can resume acquisition.
        for _ in range(3):
            tasks = {}
            for topic, ids in candidates.items():
                missing = per_topic - sum(item["discipline_query"] == topic for item in articles.values())
                batch = ids[:max(0, missing)]
                del ids[:len(batch)]
                for ident in batch:
                    tasks[pool.submit(download, topic, ident)] = (topic, ident)
            if not tasks:
                break
            finished = 0
            for job in as_completed(tasks):
                topic, ident = tasks[job]
                try:
                    record = job.result()
                    articles[ident] = record
                except (ValueError, OSError, URLError, ET.ParseError) as exc:
                    category = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                    failures[category] += 1
                finished += 1
                if finished % 25 == 0:
                    write_rows(catalog, (articles[key] for key in sorted(articles)))
                    print(f"Acquisition checkpoint: {len(articles)} accepted documents; rejections {dict(failures)}",
                          flush=True)
            write_rows(catalog, (articles[key] for key in sorted(articles)))
    if not catalog.exists():
        write_rows(catalog, [])
    write_json(root / "acquisition.json", {"accepted_documents": len(articles),
        "topic_counts": dict(Counter(r["discipline_query"] for r in articles.values())), "rejections": dict(failures)})
    print(f"Prepared source cache: {len(articles)} articles", flush=True)


def _text(node):
    bits = [node.text or ""]
    for item in node:
        if _tag(item) not in SKIP_TAGS:
            if _tag(item) == "xref" and item.attrib.get("ref-type") in {"fig", "table", "supplementary-material"}:
                bits.append("".join(item.itertext()))
            elif _tag(item) != "inline-formula":
                bits.append(_text(item))
            else:
                bits.append("".join(item.itertext()))
        bits.append(item.tail or "")
    return "".join(bits)


def passages(article, doc):
    def walk(node, hierarchy):
        for item in node:
            name = _tag(item)
            if name == "sec":
                title = " ".join(_children_text(item, "title"))
                yield from walk(item, (*hierarchy, title) if title else hierarchy)
            elif name == "p":
                text = _norm(_text(item))
                if 32 <= len(text) <= 3500 and not FLAGGED_CREDIT.search(text):
                    yield text, hierarchy
    body = _child(article, "body")
    if body is None:
        return []
    rows = []
    full = list(walk(body, ()))
    back = _child(article, "back")
    if back is not None:
        ack = _child(back, "ack")
        if ack is not None:
            full.extend(walk(ack, ("Acknowledgments",)))
        refs = _child(back, "ref-list")
        if refs is not None:
            entries = []
            for ref in refs:
                if _tag(ref) != "ref":
                    continue
                citation = next((item for item in ref if _tag(item) in {"element-citation", "mixed-citation"}), None)
                if citation is None:
                    continue
                # Bibliographic facts only. Quoted content, supplementary
                # objects and portions of cited works remain outside this pool.
                fields = [_norm(_text(item)) for item in citation if _tag(item) in
                          {"person-group", "collab", "string-name", "article-title", "source", "year", "volume", "fpage", "lpage", "pub-id"}]
                text = " · ".join(field for field in fields if field)
                if 32 <= len(text) <= 500 and not FLAGGED_CREDIT.search(text):
                    entries.append((text, ("References",)))
            full.extend(entries[:5])
    for index, (text, path) in enumerate(full):
        before = full[index - 1] if index else ("", ())
        after = full[index + 1] if index + 1 < len(full) else ("", ())
        heading = re.sub(r"^\s*(?:\d+[.\s]+)+", "", path[-1]).strip().casefold() if path else ""
        label = HEADINGS.get(heading)
        source = doc["id"]
        rows.append({"id": f"{source}:{index:04d}", "document_id": source, "text": text,
                     "source_locator": f"/article/body prose-{index + 1}", "order": index,
                     "headings": list(path), "previous": before[0] if before[1] == path else "",
                     "next": after[0] if after[1] == path else "",
                     "discipline": doc["discipline_query"], "document_type": doc["article_type"],
                     "label": label, "annotation": "heading_weak" if label else "unlabelled"})
    return rows


def _family_clusters(documents, document_passages):
    """Group DOI/title aliases and shared research prose while ignoring boilerplate."""
    parent = {row["id"]: row["id"] for row in documents}
    by_key = {}
    by_band = defaultdict(list)

    def find(key):
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def merge(a, b):
        a, b = sorted((find(a), find(b)))
        parent[b] = a

    fingerprints = {}
    paragraph_docs = defaultdict(list)
    for doc in documents:
        key = doc["id"]
        rows = [row for row in document_passages[key] if row["label"] not in {"references", "non_academic"}]
        title_tokens = words(doc["title"])
        keys = [("doi", doc["doi"]), ("title", " ".join(title_tokens))] if len(title_tokens) >= 5 else [("doi", doc["doi"])]
        for kind, value in keys:
            if value:
                merge(key, by_key.setdefault((kind, value), key))
        unique = {}
        for row in rows:
            terms = words(row["text"])
            if len(terms) >= 24 and len(set(terms)) >= 12:
                unique[digest(terms)] = len(terms) >= 65 and len(set(terms)) >= 35
        for signature, long in unique.items():
            paragraph_docs[signature].append((key, long))
        full_text = " ".join(r["text"] for r in rows[:40])
        tokens = words(full_text)
        if not tokens:
            continue
        shingles = {tuple(tokens[i:i + 4]) for i in range(max(0, len(tokens) - 3))}
        shingles = {int(digest(list(token))[:12], 16) for token in shingles}
        if len(shingles) < 20:
            continue
        fingerprints[key] = shingles
        # Independent one-per-bucket signatures approximate locality-sensitive
        # overlap without storing every pairwise Jaccard candidate.
        buckets = [2**48] * 32
        for token in shingles:
            bucket = token & 31
            buckets[bucket] = min(token, buckets[bucket])
        for offset in range(0, 32, 4):
            band = (offset, tuple(buckets[offset:offset + 4]))
            if 2**48 in band[1]:
                continue
            for other in by_band[band]:
                a = fingerprints[other]
                if len(a & shingles) / len(a | shingles) >= .72:
                    merge(key, other)
            by_band[band].append(key)
    pair_hits = Counter()
    for passages in paragraph_docs.values():
        if not 2 <= len(passages) <= 3:
            continue
        for index, (left, long) in enumerate(passages):
            for right, _ in passages[index + 1:]:
                pair = tuple(sorted((left, right)))
                pair_hits[pair] += 1
                if long or pair_hits[pair] >= 2:
                    merge(left, right)
    return {key: find(key) for key in parent}


def prepare(source, out):
    catalog = sorted(load_rows(source / "catalog.jsonl"), key=lambda doc: doc["id"])
    root_passages = {}
    for doc in catalog:
        raw = gzip.decompress((source / doc["file"]).read_bytes())
        if digest(raw) != doc["raw_sha256"]:
            raise ValueError(f"Source checksum mismatch: {doc['id']}")
        article, extra = parse_article(raw)
        if extra["license_url"] != doc["license_url"] or extra["title"] != doc["title"]:
            raise ValueError(f"Attribution record mismatch: {doc['id']}")
        root_passages[doc["id"]] = passages(article, doc)
    catalog = [doc for doc in catalog if root_passages[doc["id"]]]
    families = _family_clusters(catalog, root_passages)
    family_topics = defaultdict(set)
    for doc in catalog:
        family_topics[families[doc["id"]]].add(doc["discipline_query"])
    topic_groups = defaultdict(list)
    for family, topics in family_topics.items():
        topic_groups[sorted(topics)[0]].append(family)
    split_for = {}
    for group in topic_groups.values():
        ordered = sorted(group, key=lambda item: digest(["V8-split-1", item]))
        n = len(ordered)
        test = max(1, round(n * .1)) if n >= 3 else 0
        dev = max(1, round(n * .1)) if n >= 3 else 0
        split_for.update({family: "test" if idx < test else "dev" if idx < test + dev else "train"
                          for idx, family in enumerate(ordered)})
    pools = defaultdict(list)
    public_doc_entries = []
    ordering = {"test": 0, "dev": 1, "train": 2}
    priority = lambda doc: (ordering[split_for[families[doc["id"]]]], doc["id"])
    owner = {}
    for doc in sorted(catalog, key=priority):
        split = split_for[families[doc["id"]]]
        for row in root_passages[doc["id"]]:
            signature = digest(words(row["text"]))
            owner.setdefault(signature, (row["id"], split))
    deduplicated = 0
    for doc in catalog:
        family = families[doc["id"]]
        split = split_for[family]
        entries = root_passages[doc["id"]]
        public_doc_entries.append({key: value for key, value in doc.items() if key != "file"} |
                                  {"family_id": family, "split": split, "extracted_passages": len(entries),
                                   "annotation_method": "weak exact-heading mapping plus blind review"})
        for row in entries:
            if owner[digest(words(row["text"]))][0] != row["id"]:
                deduplicated += 1
                continue
            neighbors = {key: row[key] if not row[key] or
                         owner.get(digest(words(row[key])), (None, split))[1] == split else ""
                         for key in ("previous", "next")}
            pools[split].append(dict(row, family_id=family, split=split,
                                     source_license=doc["license_url"], source_url=doc["source_url"], **neighbors))
    write_rows(out / "source-documents.jsonl", public_doc_entries)
    counts = {}
    for split in ("train", "dev", "test"):
        rows = pools[split]
        name = "train.weak.jsonl" if split == "train" else f"{split}.pool.jsonl"
        if split != "train":
            rows = [dict(row, label=None, annotation="awaiting_review") for row in rows]
        write_rows(out / name, rows)
        counts[split] = {
            "documents": len({r["document_id"] for r in rows}), "families": len({r["family_id"] for r in rows}),
            "disciplines": dict(Counter(r["discipline"] for r in rows)), "passages": len(rows),
            "label_counts": dict(Counter(r["label"] or "unlabelled" for r in rows)),
            "sha256": file_digest(out / name),
        }
    write_json(out / "DATASET-REALIZATION.json", {"source_count": len(catalog), "splits": counts,
        "licenses": dict(Counter(doc["license_url"] for doc in catalog)),
        "source_manifest_sha256": file_digest(out / "source-documents.jsonl"),
        "reviewed_final_passages": 0, "exact_duplicate_passages_excluded": deduplicated,
        "paraphrase_audit": "pending"})
    print(json.dumps(counts, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["acquire", "prepare"])
    parser.add_argument("--source", type=Path, default=Path("output/v8/corpus/raw"))
    parser.add_argument("--out", type=Path, default=Path("output/v8/corpus/prepared"))
    parser.add_argument("--per-topic", type=int, default=45)
    parser.add_argument("--rate", type=float, default=2.5)
    parser.add_argument("--timeout", type=int, default=26)
    parser.add_argument("--transport", choices=["europe-pmc", "pmc-s3"], default="pmc-s3")
    args = parser.parse_args()
    if not 1 <= args.per_topic <= 100 or not .1 <= args.rate <= 4 or not 5 <= args.timeout <= 90:
        parser.error("Use a bounded request rate (.1–4/s), per-topic cap (1–100), and timeout (5–90 s).")
    if args.phase == "acquire":
        acquire(args.source, args.per_topic, args.rate, args.timeout, args.transport)
    else:
        prepare(args.source, args.out)


if __name__ == "__main__":
    main()
