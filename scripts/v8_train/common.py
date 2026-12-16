"""Training-only format shared by corpus preparation, GPU training and CPU scoring."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

ROLES = {
    "architecture_implementation": "Mathematical definitions, theory developed here, algorithm or implementation design.",
    "background_motivation": "Research context, problem, rationale or gap motivating the work.",
    "conclusion": "Endpoint or take-home conclusion stated by the authors.",
    "data_collection": "Source, recruitment, sampling, acquisition or dataset description.",
    "dataset_preparation": "Cleaning, exclusions, filtering, splitting, transformation or preprocessing.",
    "evaluation_methodology": "How performance was judged, with metrics, comparisons, validation or uncertainty estimation.",
    "experimental_results": "Observed or measured findings, including quantitative, negative and corrected results.",
    "future_work": "Planned extension or research direction. Qualify claims of timing.",
    "interpretation": "Meaning, inference, implications or explanation of findings.",
    "limitations": "Study boundary, assumption, uncertainty, weaknesses or excluded conclusions.",
    "literature_related_work": "Prior research, comparison to literature or theoretical foundations drawn from prior work.",
    "non_academic": "Administrative or unrelated material such as a scheduling reminder.",
    "references": "Bibliographic entry or reference list material.",
    "research_objectives": "Objective, hypothesis, research question or expected outcome.",
    "training_experimental_procedure": "Study procedure, experimental design, materials, equipment or parameter configuration.",
    "unspecified": "Insufficient information or no defensible role.",
}
LABELS = tuple(ROLES)
QUALIFIERS = {"negated", "uncertain", "prior_work", "current_work", "planned",
              "preliminary", "final", "corrected", "theoretical", "observational", "hypothesis"}
TEACHER = "Qwen/Qwen2.5-7B-Instruct"
STUDENT = "microsoft/MiniLM-L12-H384-uncased"
REFERENCE = "FacebookAI/roberta-base"
REVISIONS = {
    TEACHER: "a09a35458c702b33eeacc393d103063234e8bc28",
    STUDENT: "44acabbec0ef496f6dbc93adadea57f376b7c0ec",
    REFERENCE: "e2da8e2f811d1448a5b465c236feacd80ffbac7b",
}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    data = value if isinstance(value, bytes) else canonical(value).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def load_rows(path):
    with Path(path).open(encoding="utf-8-sig") as source:
        return [json.loads(line) for line in source if line.strip()]


def write_rows(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(canonical(row) + "\n")
    temp.replace(path)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(path)


def words(text):
    return re.findall(r"[\w]+", text.casefold())


def context_for(row, target):
    """Real source heading hierarchy and adjacent passages only."""
    return (
        ("[STRUCTURE] ", " › ".join(row.get("headings", []))),
        ("[PREVIOUS] ", row.get("previous", "")),
        ("[TARGET] ", target),
        ("[NEXT] ", row.get("next", "")),
    )


def encode_context(tokenizer, row, window):
    """Apply the identical input transform to HF and CPU ORT scoring.

    Extra context receives a bounded budget. All target tokens are retained
    across consecutive windows. No model-specific pooled embedding is used.
    """
    if window not in (256, 512):
        raise ValueError("Use a registered 256- or 512-token window.")
    structure, previous, target, following = context_for(row, row["text"])
    enc = lambda text: tokenizer.encode(text, add_special_tokens=False, truncation=False, verbose=False)
    markers = [enc(tag) for tag, _ in (structure, previous, target, following)]
    special = tokenizer.num_special_tokens_to_add(pair=False)
    cap = window - special - sum(map(len, markers))
    tokens = enc(target[1])
    if not tokens or cap < 128:
        raise ValueError("Empty target or excessive marker length.")
    structure_tokens = enc(structure[1])[:cap // 6]
    before = enc(previous[1])[-(cap // 6):]
    after = enc(following[1])[:cap // 6]
    # Embed targets that fit in a single window whenever they can fit at all.
    slots = cap if len(tokens) <= cap else cap * 3 // 4
    all_rows = []
    for start in range(0, len(tokens), slots):
        target_slice = tokens[start:start + slots]
        spare = cap - len(target_slice)
        heading = structure_tokens[:spare // 3]
        context = (spare - len(heading)) // 2
        left = before[-context:] if context else []
        right = after[:spare - len(heading) - len(left)]
        fragments = [chunk for marker, part in zip(markers, (heading, left, target_slice, right))
                     if part for chunk in (marker, part)]
        ids = tokenizer.build_inputs_with_special_tokens([token for chunk in fragments for token in chunk])
        assert len(ids) <= window
        all_rows.append({"input_ids": ids, "attention_mask": [1] * len(ids)})
    return all_rows
