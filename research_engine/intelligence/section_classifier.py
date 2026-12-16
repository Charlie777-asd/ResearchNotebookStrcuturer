"""Academic-role inference and compatibility facade for template planning."""
from __future__ import annotations

import re

from research_engine.config import CLASSIFIER_CONFIG
from research_engine.intelligence.academic_roles import (
    HEADING_ROLES, OBJECT_ROLE, PARENTS, ROLE_BY_PROFILE, discourse_roles,
    statement_scope,
)
from research_engine.preprocessing.sentence_segmenter import statement_spans
from research_engine.intelligence.heading_detector import match_heading_role, normalize_heading_text
from research_engine.intelligence.semantic_encoder import SemanticEncoder, pairwise_cosine


CANONICAL_PROFILES: dict[str, dict] = {
    "abstract": {
        "heading_aliases": ["abstract", "summary", "overview", "synopsis"],
        "keywords": [
            "this paper presents", "in this study", "we propose", "we investigate",
            "key findings", "experimental results demonstrate", "summary", "abstract",
            "the objective of this", "we evaluate", "results show that",
        ],
        "prototype": (
            "Abstract summarizing the research problem, objective, proposed methodology, "
            "experimental evaluation, main quantitative findings, and conclusions in brief."
        ),
    },
    "executive_summary": {
        "heading_aliases": ["executive summary", "management summary"],
        "keywords": [
            "executive summary", "stakeholders", "key outcomes", "deliverables",
            "overall recommendation", "high-level summary", "project outcome",
        ],
        "prototype": (
            "Executive summary presenting technical objectives, major findings, "
            "deliverables, impact, and key recommendations for decision makers."
        ),
    },
    "keywords": {
        "heading_aliases": ["keywords", "index terms", "key terms", "tags"],
        "keywords": ["keywords:", "index terms:", "index terms", "keywords"],
        "prototype": "Index terms and technical keywords separating domain concepts.",
    },
    "introduction": {
        "heading_aliases": ["introduction", "motivation", "intro"],
        "keywords": [
            "background", "motivation", "problem", "challenge", "increasingly",
            "in recent years", "hypothesis", "research question", "contribute",
            "contributions", "scope", "goal", "aim of this", "significant challenge",
            "urban", "critical need", "we address", "paper is organized",
        ],
        "prototype": (
            "Introduction establishing domain context, research background, motivation, "
            "problem statement, hypothesis, research gap, and main paper contributions."
        ),
    },
    "objectives": {
        "heading_aliases": ["objectives", "scope", "objectives & scope", "aims", "goals", "objective"],
        "keywords": [
            "objective", "objectives", "specific aim", "scope", "deliverable",
            "milestone", "target", "requirements", "functional requirement", "out of scope",
        ],
        "prototype": "Project objectives, measurable deliverables, constraints, and scope boundaries.",
    },
    "related_work": {
        "heading_aliases": [
            "related work", "literature review", "prior work", "previous studies",
            "state of the art", "literature survey", "thematic analysis",
        ],
        "keywords": [
            "prior work", "previous studies", "existing approaches", "literature",
            "et al.", "survey", "taxonom", "reviewed", "researchers proposed",
            "earlier work", "in contrast to", "compared with existing", "published between",
            "inclusion criteria", "screening", "synthesis",
        ],
        "prototype": (
            "Related work and literature review synthesizing prior academic studies, "
            "comparing existing methods, identifying gaps, and positioning current work."
        ),
    },
    "methodology": {
        "heading_aliases": [
            "methodology", "methods", "materials and methods", "approach",
            "proposed method", "experimental design", "procedure", "protocol",
            "architecture", "system architecture", "system design", "design", "implementation",
        ],
        "keywords": [
            "method", "methodology", "procedure", "protocol", "algorithm",
            "architecture", "pipeline", "sensor", "microcontroller", "arduino",
            "esp32", "mqtt", "prepared", "collected", "sampling", "calibrated",
            "we designed", "trained", "parameters", "layer", "equation",
            "batch", "epoch", "epochs", "hyperparameter", "learning rate",
            "step 1", "workflow", "framework", "hardware", "software", "module",
            "defined", "formula", "variable",
        ],
        "prototype": (
            "Methodology describing experimental design, data collection procedures, "
            "system architecture, algorithms, sensors, hardware modules, and implementation."
        ),
    },
    "experimental_setup": {
        "heading_aliases": [
            "experimental setup", "experiment", "evaluation setup", "testbed",
            "materials", "apparatus", "dataset", "dataset preparation", "data preparation",
            "implementation details",
        ],
        "keywords": [
            "dataset", "testbed", "apparatus", "equipment", "hyperparameter",
            "batch size", "learning rate", "epoch", "test tubes", "control group",
            "benchmark", "evaluation metric", "cross-validation", "baseline",
            "temperature", "interval", "duration", "hardware", "gpu", "cpu",
        ],
        "prototype": (
            "Experimental setup detailing testbed hardware, datasets, parameters, "
            "control conditions, duration, monitoring intervals, and evaluation metrics."
        ),
    },
    "results": {
        "heading_aliases": [
            "results", "findings", "experimental results", "evaluation",
            "benchmarks", "performance", "outcomes", "analysis",
            "field readings", "readings", "measurements", "observations",
        ],
        "keywords": [
            "result", "observed", "measured",             "accuracy", "precision", "recall", "f1", "rmse", "latency", "throughput", "error rate", "mg/min", "mg/l",
            "ppm", "ntu", "ms", "p <", "table", "figure", "outperformed",
            "achieved", "doubled", "increased", "decreased", "average", "mean",
            "preliminary", "final", "held-out", "test set", "validation", "baseline",
        ],
        "prototype": (
            "Results reporting quantitative measurements, experimental tables, metrics, "
            "accuracy comparisons, statistical significance, and observed outcomes."
        ),
    },
    "discussion": {
        "heading_aliases": [
            "discussion", "interpretation", "implications", "limitations",
            "limitation", "threats to validity", "risks", "risks & limitations",
        ],
        "keywords": [
            "discussion", "implies", "suggests that", "interpretation", "limitation",
            "trade-off", "threat to validity", "constraint", "unexpected", "anomaly",
            "practical implication", "sensitivity", "sensor drift", "power consumption",
        ],
        "prototype": (
            "Discussion interpreting experimental results, theoretical and practical implications, "
            "limitations, sample bias, generalizability, trade-offs, and validity considerations."
        ),
    },
    "search_strategy": {
        "heading_aliases": ["search strategy", "search protocol", "inclusion criteria", "selection criteria"],
        "keywords": [
            "queried", "ieee xplore", "acm digital library", "pubmed", "scopus",
            "inclusion criteria", "exclusion criteria", "screening", "retained",
            "published between", "database search", "search string", "prisma",
        ],
        "prototype": (
            "Search strategy and inclusion criteria specifying academic databases queried, "
            "date ranges, search terms, screening pipeline, and number of retained primary studies."
        ),
    },
    "taxonomy": {
        "heading_aliases": ["taxonomy", "categorization", "classification of studies", "taxonomy of methods"],
        "keywords": [
            "taxonomy", "categorized", "grouped into", "classification", "clusters",
            "categories", "families of", "strands of", "dimensions",
        ],
        "prototype": "Taxonomy organizing surveyed literature into methodological categories or families.",
    },
    "research_gaps": {
        "heading_aliases": ["research gaps", "open challenges", "open problems", "gaps"],
        "keywords": [
            "research gap", "gaps", "only a few", "rarely evaluated", "overlooked",
            "lack of", "unexplored", "missing benchmark", "remain underexplored", "open problem",
        ],
        "prototype": "Research gaps identifying underexplored constraints and missing evaluations.",
    },
    "conclusion": {
        "heading_aliases": [
            "conclusion", "conclusions", "concluding remarks", "future work",
            "future directions", "future research", "conclusion & future work",
            "recommendations", "synthesis",
        ],
        "keywords": [
            "in conclusion", "to conclude", "conclude", "this work demonstrated",
            "supports the hypothesis", "future work", "in summary", "we recommend",
            "next step", "deployment", "further research", "overall",
        ],
        "prototype": "Conclusion summarizing research contributions, recommendations, and future directions.",
    },
    "acknowledgements": {
        "heading_aliases": ["acknowledgements", "acknowledgments", "funding"],
        "keywords": ["funded by", "grant", "acknowledge", "thank", "support from", "scholarship"],
        "prototype": "Acknowledgements thanking funding agencies, advisors, and institutions.",
    },
    "references": {
        "heading_aliases": ["references", "bibliography", "works cited", "citations"],
        "keywords": ["doi:", "arxiv:", "ieee", "acm", "proceedings", "journal of", "vol.", "pp."],
        "prototype": "References and bibliographic citations formatted with authors, title, venue, and year.",
    },
    "appendix": {
        "heading_aliases": ["appendix", "appendices", "supplementary material", "supplementary"],
        "keywords": ["appendix", "supplementary", "raw log", "hyperparameter table", "proof of"],
        "prototype": "Appendix containing supplementary proofs, configuration schemas, and raw logs.",
    },
    "case_context": {
        "heading_aliases": ["case background", "background & context", "context", "organization", "case overview"],
        "keywords": ["organization", "site", "municipality", "hospital", "enterprise", "stakeholder", "legacy system", "baseline conditions"],
        "prototype": "Case study background describing target organization, baseline infrastructure, and field site.",
    },
    "problem_statement": {
        "heading_aliases": ["problem statement", "research gap", "problem formulation", "core challenge"],
        "keywords": ["problem statement", "bottleneck", "core challenge", "diagnostic indicator", "failure mode", "pain point", "gaps remain"],
        "prototype": "Problem statement defining the core challenge, research gap, failure modes, and operational constraints.",
    },
    "title_meta": {
        "heading_aliases": ["title", "authors", "affiliations", "author information"],
        "keywords": ["department of", "university of", "corresponding author", "affiliation", "orcid"],
        "prototype": "Manuscript title, author names, institutional affiliations, and correspondence metadata.",
    },
}


def preview_manuscript_sections(paragraphs, template):
    """Classify manuscript paragraphs for the Engine Structuring preview (no crash on list-valued roles)."""
    blocks = []
    for idx, para in enumerate(paragraphs or []):
        if not isinstance(para, dict):
            continue
        bid = str(para.get("id") or f"P{idx + 1}")
        blocks.append({
            "id": bid,
            "text": str(para.get("text") or ""),
            "detected_heading": str(para.get("detected_heading") or ""),
            "filename": str(para.get("filename") or "Preview"),
            "page": int(para.get("page") or 1),
            "content_type": str(para.get("content_type") or "paragraph"),
        })
    return classify_blocks_rle(blocks, template or {})


def resolve_section_roles(section: dict) -> list[str]:
    """Map any template section definition cleanly to canonical RLE roles."""
    sid = (section.get("id") or "").lower()
    lbl = normalize_heading_text(section.get("label") or "")
    roles: list[str] = []
    if sid in CANONICAL_PROFILES:
        return [sid]

    combined = f"{sid.replace('_', ' ')} {lbl}".strip()
    role_cues = [
        ("title_meta", ["title", "author", "affiliation"]),
        ("abstract", ["abstract", "summary"]),
        ("executive_summary", ["executive summary"]),
        ("keywords", ["keyword", "index term"]),
        ("problem_statement", ["problem statement", "problem formulation"]),
        ("case_context", ["background", "case", "organization", "context"]),
        ("introduction", ["introduction", "motivation", "hypothesis"]),
        ("objectives", ["objective", "scope", "requirement", "deliverable"]),
        ("search_strategy", ["search", "inclusion", "screening", "selection"]),
        ("taxonomy", ["taxonomy", "categor", "classif", "thematic", "synthesis"]),
        ("research_gaps", ["gap", "open challenge", "open problem"]),
        ("related_work", ["related", "literature", "prior work", "review", "survey", "thematic", "synthesis"]),
        ("methodology", ["method", "approach", "protocol", "design", "architecture", "implementation", "solution", "intervention", "body"]),
        ("experimental_setup", ["setup", "dataset", "apparatus", "evaluation setup", "testing"]),
        ("results", ["result", "finding", "outcome", "benchmark", "evaluation", "metric", "empirical"]),
        ("discussion", ["discussion", "implication", "limitation", "risk", "validity", "lesson"]),
        ("conclusion", ["conclusion", "future work", "recommendation"]),
        ("acknowledgements", ["acknowledg"]),
        ("references", ["reference", "bibliography", "cited"]),
        ("appendix", ["appendix", "supplement"]),
    ]
    for role, cues in role_cues:
        if any(c in combined for c in cues) and role not in roles:
            roles.append(role)
    if not roles:
        roles.append("methodology")
    return roles


def _infer_text_role_hint(text: str) -> str:
    """Infer a canonical section role from strong textual cues (no heading)."""
    low = (text or "").lower()
    if re.match(r"^(?:abstract|summary)\b", low):
        return "abstract"
    if re.match(
        r"^(?:this|the current|an?)\s+(?:[\w-]+\s+){0,4}(?:study|paper|work|article|trial|cohort|investigation|report|note|catalysis|experiment)\s+"
        r"(?:evaluates?|examines?|explores?|presents?|proposes?|investigates?|introduces?|analy[sz]es?|enables?|tests?|resolves?|quantifies?)\b|"
        r"^(?:we\s+(?:present|propose|introduce|evaluate|investigate|assess)\b|using\s+[^,.]{4,60},\s+we\s+(?:test|evaluate|investigate|examine)|"
        r"in summary,\s+(?:conformal|dual-layer|[\w-]+\s+){1,4}(?:stabilizes?|reduces?|improves?|demonstrates?))",
        low,
    ):
        return "abstract"
    if re.match(r"^(?:keywords|index terms)\b", low):
        return "keywords"
    if re.search(r"\b(?:memory|disk storage|resource requirements|deployed model)\b", low) and re.search(r"\d", low):
        return "results"
    if re.search(r"\b(?:objective|aim|goal)s?\b|\b(?:seeks|aims)\s+to\b", low) and not re.search(r"objective function", low):
        return "objectives"
    if re.search(
        r"\blimitation[s]?\b|\blimited to\b|\bconstrained to\b|\bremains (?:untested|a constraining|constrained|unverified|projected|uncertain)\b|\bdid not include\b|"
        r"\bdegraded under\b|\bindicating sensitivity\b|\bgeneralization remains\b|\bthreats? to validity\b|"
        r"\bcannot be (?:generalized|ruled out)\b|\bwas not sampled\b|\bnot evaluated\b|\bwarranting\b|\bmasks\b.*\bbelow\b|"
        r"\bdo not replicate\b|\bdoes not extrapolate\b|\bwere excluded from\b|\bmay (?:inflate|explain|underestimate)\b|\bunobserved confounding\b|"
        r"\bprevent(?:s)? (?:strict|evaluating)\b|\boverhead on legacy\b",
        low,
    ):
        return "discussion"
    if re.search(
        r"\b(?:future|subsequent|further)\s+(?:[\w-]+\s+){0,3}(?:work|research|directions?|studies|runs?|trials?|experiments?|fieldwork|cruises?|investigations?|monitoring|surveillance)\b|"
        r"\b(?:in conclusion|to conclude|taken together)\b|^overall,\b",
        low,
    ):
        return "conclusion"
    # Comparative performance: interpretive / trade-off discussion vs quantitative results.
    if re.search(r"\bcomparative\s+(?:findings?|performance|results?|analysis)\s+(?:show|suggest|indicate|demonstrate|reveal)s?\b", low) or (
        re.search(r"\b(?:may reflect|suggest|indicate)s?\s+(?:that|inter-|\w+\s+mismatch|limiting factor)\b", low)
        and re.search(r"\b(?:rather than|however|though|although|remains faster|relative to|warranting|remains)\b", low)
    ):
        return "discussion"
    if re.search(r"\bcomparative findings?\b|\boutperform(?:ed|ing)?\b|\bsurpassing\b|\bremains faster\b", low):
        return "results"
    if re.search(
        r"\b(?:achieved|reached|reduced|lowered|improved|declined|dropped|increased|yielded|demonstrated|retained|lifted|survived|emerged|surfaced|delivered|coincided)\b.*\b"
        r"(?:\d+(?:\.\d+)?\s*(?:%|x\b|db|mpa|kpa|ms|ns|hz|ev|mm|mha|kw|rmse|mae|f1|auroc|precision|recall|sensitivity|million)|from\s+\d+(?:\.\d+)?%?\s+to\s+\d+|improved by\s+\d+|reduction|versus\s+\d|themes\b)|"
        r"\bno statistically significant (?:gain|difference)\b|\bconflicting false positives\b",
        low,
    ):
        return "results"
    # Dataset partitioning / evaluation procedure / testbed parameters belong to experimental setup.
    if re.search(
        r"\b(?:partitioned into|split into|training \(|validation \(|test \(|stratified sampling|"
        r"data split|train/test split|evaluation (?:procedure|protocol|used)|"
        r"held-out test|evaluation metrics?|\d+-fold\b.*cross-validation|patient-disjoint|"
        r"experiments? were conducted|trials? were conducted|tests? were conducted|cutoff limits?|measurement shots?|"
        r"ansatz layers?|circuit depth|were (?:deployed|cured|immersed|incubated|sampled|recruited|assayed|cycled|dosed|emulated|executed|imaged|linked|loaded|swept|transcribed|coded|irradiated)|"
        r"walked at\b.*\bincline\b|specimens?\s*\(\d+|samples were|cluster-randomized trial|thematic analysis|grounded theory|audio (?:interviews|diaries))\b",
        low,
    ):
        return "experimental_setup"
    # Feature extraction / selection / fabrication / protocol / equations belong to methodology.
    if re.search(
        r"\bfeature selection\b|\bselected attributes\b|\bfeature set\b|\bfeature extraction\b|"
        r"\bnormalized prior to\b|\bextracted using\b|\bminimizes\b.*\bloss\b|"
        r"\b(?:were patterned via|followed by\b.*\b(?:polishing|annealing)|were sampled using|were lowered to|were fused with|projected into)\b",
        low,
    ):
        return "methodology"
    # A table introduction belongs with the table in Results.
    if re.search(r"\btable\s*\d+\b", low) and re.search(
        r"\b(?:compares|shows|reports|summarizes|presents|lists)\b", low
    ):
        return "results"
    # Equation definitions stay with the equation in Methodology.
    if re.search(r"\bwhere\b", low) and re.search(
        r"\b(?:denotes|represents|is the|is defined as|is the measured|is the input)\b", low
    ):
        return "methodology"
    if re.search(r"\bdataset\b", low) and not re.search(r"\b(?:were acquired|were extracted|normalized)\b", low):
        return "experimental_setup"
    if re.search(
        r"\b(?:related work|literature review|literature)\b|"
        r"\b(?:previous|prior|earlier|existing|conventional|traditional)\s+(?:[\w-]+\s+){0,4}(?:stud[a-z]*|work|research|investigations?|campaigns?|formulations?|models?|methods?|approaches?|actuators?|techniques?|systems?|surveys?|assays?|decoders?|modifications?|bars?|inventories|reactions)\b|"
        r"\bet\s+al\.\s*\(\d{4}\)",
        low,
    ):
        return "related_work"
    if re.search(
        r"\b(?:remains? (?:challenging|a critical challenge|an unsolved)|suffer from|is complicated by|poses?\s+(?:\w+\s+){0,2}risks?|"
        r"motivating automated|in recent years|conventional monitoring relies|is critical for|relies on\b.*\bthat avoid|offers?\s+a\b.*\bcapable of|"
        r"growing demand|compromises?\b|undermines?\b|contributes directly to|drives premature|induces?\b.*\bunless|motivates replacing|compels?)\b",
        low,
    ):
        return "introduction"
    if re.search(r"\b(?:result|finding|outcome|benchmark|metric)s?\b", low) and re.search(r"\d", low):
        return "results"
    if re.search(r"\b(?:methodology|procedure|protocol|algorithm|architecture|design|augmentation|minimi[sz]es?|optimizer|training|epoch|batch size|learning rate|lithography|annealing|priors?|kernels?|regressions?)\b", low):
        return "experimental_setup" if re.search(r"\b(?:training|epoch|batch size|learning rate|optimizer|hyperparameter)\b", low) else "methodology"
    if re.search(r"\b(?:conclusion|in summary|to conclude)\b", low):
        return "conclusion"
    if re.search(
        r"\b(?:introduction|in recent years|background:|study background|research background|theoretical background|background of\b|grown rapidly|pose risks|costly|challenge|need for|"
        r"crop loss|worldwide|early detection is critical|remains a critical challenge|has emerged|"
        r"threatens?|conventional monitoring relies)\b",
        low,
    ):
        return "introduction"
    if re.search(r"^\[?\d+\]?\.?\s+[a-z].*(?:19|20)\d{2}", low) or "doi:" in low or "arxiv:" in low:
        return "references"
    return ""


def _score_rules_stage2(text: str, roles: list[str]) -> float:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return 0.0
    lower = text.lower()
    score = 0.0

    ref_lines = sum(
        1 for ln in lines
        if re.match(r"^(?:\[\d+\]|\d+\.\s+[A-Z]).+(?:19|20)\d{2}", ln) or "doi:" in ln.lower() or "arxiv:" in ln.lower()
    )
    ref_ratio = ref_lines / max(1, len(lines))
    if "references" in roles:
        if ref_ratio >= 0.45:
            score = max(score, 0.95)
        elif ref_ratio > 0:
            score = max(score, 0.35)
    elif ref_ratio >= 0.6:
        return 0.0

    inline_cites = len(re.findall(r"(?:\[\d+(?:,\s*\d+)*\]|\([A-Z][a-zA-Z\-]+(?:\s+et\s+al\.)?,\s*(?:19|20)\d{2}\))", text))
    if inline_cites >= 1 and any(r in roles for r in ("related_work", "introduction", "discussion")):
        score = max(score, min(0.85, 0.35 + inline_cites * 0.2))

    quant_hits = len(re.findall(
        r"\b\d+(?:\.\d+)?\s*(?:%|db|mpa|mg/min|mg/l|ppm|ntu|ms|s|m|km|cm|mm|min|minutes|hours|days|weeks|events|hz|khz|mb|gb|kw|kwh|mwh|c|degrees|samples|participants|trials|Accuracy|F1|recall|precision)\b",
        text,
        flags=re.IGNORECASE,
    ))
    has_table = ("|" in text and "---" in text) or ("\t" in text)
    has_outcome_verb = bool(re.search(
        r"\b(?:achieved|reached|increased|declined|decreased|improved|reduced|lowered|yielded|outperformed|surpassing|log-bayes factor)\b",
        lower,
    ))
    has_protocol_verb = bool(re.search(
        r"\b(?:were deployed|were cured|were immersed|were incubated|were patterned|were sampled|were recruited|walked at|carrying|followed by)\b",
        lower,
    ))
    if has_table and "results" in roles:
        score = max(score, 0.90)
    elif quant_hits >= 2:
        if has_outcome_verb and "results" in roles:
            score = max(score, min(0.92, 0.55 + quant_hits * 0.12))
        elif has_protocol_verb and ("experimental_setup" in roles or "methodology" in roles):
            score = max(score, min(0.88, 0.52 + quant_hits * 0.10))
        elif "results" in roles or "experimental_setup" in roles:
            score = max(score, min(0.86, 0.42 + quant_hits * 0.10))

    step_lines = sum(1 for ln in lines if re.match(r"^\d+[\.\)]\s+", ln))
    if step_lines >= 2 and ("methodology" in roles or "experimental_setup" in roles):
        score = max(score, 0.80)

    if "keywords" in roles and (lower.startswith("keywords:") or lower.startswith("index terms:")):
        score = max(score, 0.98)

    if "introduction" in roles and re.match(r"^(in recent years|historically|with the rapid growth|growing demand|legacy|traditional)\b", lower):
        score = max(score, 0.72)
    if "discussion" in roles and re.match(r"^(limitations|threats to validity|these findings suggest|one limitation)\b", lower):
        score = max(score, 0.88)
    if "methodology" in roles and re.match(r"^(we (?:extracted|collected|trained|designed|prepared|calibrated|constructed|installed|deployed|mounted|instrumented|implemented|configured)|the pipeline)\b", lower):
        score = max(score, 0.78)
    if "abstract" in roles and re.match(r"^(in this (?:study|paper|work)|this (?:paper|study|report) (?:presents|investigates|proposes))\b", lower):
        score = max(score, 0.82)
    if ("conclusion" in roles or "discussion" in roles) and re.search(
        r"\b(supports the hypothesis|in conclusion|future work|future research|overall results demonstrate)\b",
        lower,
    ):
        score = max(score, 0.90 if "conclusion" in roles else 0.78)

    return min(1.0, score)


def _score_keywords_stage3(text_lower: str, roles: list[str]) -> float:
    hits = 0.0
    vocab_size = 0
    for role in roles:
        kws = CANONICAL_PROFILES.get(role, {}).get("keywords", [])
        vocab_size += len(kws)
        for kw in kws:
            if kw in text_lower:
                hits += 1.6 if " " in kw else 1.0
    if vocab_size == 0:
        return 0.0
    return min(1.0, hits / 4.2)


def detect_duplicate_blocks(blocks: list[dict], similarity_threshold: float = 0.88) -> list[dict]:
    """Identify exact and near-duplicate blocks without silently deleting any content."""
    duplicates: list[dict] = []
    seen_exact: dict[tuple, str] = {}
    token_sets: list[tuple[str, set[str]]] = []

    for blk in blocks:
        bid = str(blk.get("id") or "")
        text = str(blk.get("text") or "").strip()
        if not bid or not text:
            continue
        norm = re.sub(r"\s+", " ", text.lower())
        exact = (blk.get("content_type"), blk.get("detected_heading"), text)
        if len(norm) >= 24 and exact in seen_exact:
            duplicates.append({
                "block_id": bid,
                "duplicate_of": seen_exact[exact],
                "kind": "exact",
                "similarity": 1.0,
                "text_preview": text[:160],
            })
            continue
        if len(norm) >= 24:
            seen_exact[exact] = bid

        tokens = set(re.findall(r"[a-z0-9]+", norm))
        if len(tokens) >= 8:
            matched_id = None
            best_sim = 0.0
            for prev_id, prev_toks in token_sets[-96:]:
                inter = len(tokens & prev_toks)
                union = len(tokens | prev_toks) or 1
                sim = inter / union
                if sim >= similarity_threshold and sim > best_sim:
                    best_sim = sim
                    matched_id = prev_id
            if matched_id:
                duplicates.append({
                    "block_id": bid,
                    "duplicate_of": matched_id,
                    "kind": "near_duplicate",
                    "similarity": round(best_sim, 2),
                    "text_preview": text[:160],
                })
            token_sets.append((bid, tokens))
    return duplicates


_PROTO_VEC_CACHE: dict[tuple[str, ...], object] = {}


def _semantic_role_scores(block_texts: list[str], profiles: tuple[str, ...]):
    """Fit lexical fallback jointly and reuse one embedding per scored passage."""
    proto_texts = tuple(CANONICAL_PROFILES[role]["prototype"] for role in profiles)
    encoder = SemanticEncoder()
    block_vectors = encoder.encode_corpus(block_texts)
    if encoder.engine == "bge-int8":
        proto_vectors = _PROTO_VEC_CACHE.get(proto_texts)
        if proto_vectors is None:
            proto_vectors = encoder.encode_corpus(list(proto_texts))
            if encoder.engine == "bge-int8":
                _PROTO_VEC_CACHE[proto_texts] = proto_vectors
        if encoder.engine == "bge-int8":
            return pairwise_cosine(block_vectors, proto_vectors), block_vectors, encoder.engine
    vectors = encoder.encode_corpus(list(proto_texts) + block_texts, prefer_semantic=False)
    return pairwise_cosine(vectors[len(profiles):], vectors[:len(profiles)]), None, encoder.engine


def _heading_role(block):
    heading = normalize_heading_text(block.get("detected_heading") or "")
    source_role = block.get("source_heading_role") or block.get("section_role")
    for profile, definition in CANONICAL_PROFILES.items():
        if heading in definition["heading_aliases"] or heading == profile.replace("_", " "):
            return HEADING_ROLES.get(heading, ROLE_BY_PROFILE[profile]), profile
    if heading in HEADING_ROLES:
        return HEADING_ROLES[heading], ""
    if source_role in ROLE_BY_PROFILE:
        return ROLE_BY_PROFILE[source_role], source_role
    matched = match_heading_role(heading) if heading else ""
    return ROLE_BY_PROFILE.get(matched, ""), matched or ""


def _discourse_role(signals, heading_role):
    if not signals:
        return ""
    first = signals[0]
    if first == "prior":
        return "literature_related_work"
    if first == "planned":
        return "future_work" if heading_role == "future_work" else "research_design"
    return first


def infer_academic_roles(blocks: list[dict], config: dict | None = None) -> list[dict]:
    """Infer academic roles without inspecting a template or a previous assignment."""
    from research_engine.intelligence.role_signals import explicit_role
    from research_engine.intelligence.trained_classifier import ROLE_TO_SECTIONS, TRAINED_CLASSIFIER

    cfg = {**CLASSIFIER_CONFIG, **(config or {})}
    profiles = tuple(role for role in CANONICAL_PROFILES if role not in {
        "case_context", "problem_statement", "taxonomy", "executive_summary", "title_meta",
        "search_strategy", "research_gaps", "appendix", "acknowledgements", "references", "keywords",
    })
    # Heading and native-object locks need no model execution. Additional
    # paragraphs remain available when the semantic service exhausts its budget.
    model_indices, structural, source_headings = [], [], []
    scoped_headings = {}
    for i, block in enumerate(blocks):
        text = str(block.get("text") or "")
        kind = str(block.get("content_type") or "paragraph")
        heading_role, _ = _heading_role(block)
        scope = (block.get("doc_id"), block.get("source_index"), block.get("filename"))
        heading = normalize_heading_text(block.get("detected_heading") or "")
        if heading_role and heading and (kind in {"heading", "section_heading"} or block.get("is_heading_only")):
            scoped_headings[(scope, heading)] = heading_role
        heading_role = heading_role or scoped_headings.get((scope, heading), "")
        source_headings.append(heading_role)
        native = OBJECT_ROLE.get(kind)
        if (i == 0 and kind == "paragraph" and not heading_role and "\n" not in text and
                1 < len(text.split()) <= 20 and len(text) <= 160 and
                sum(word[0].isupper() for word in text.split()) >= len(text.split()) * 0.6 and text[-1:].isalnum() and not text.lower().startswith(("reminder ", "note "))):
            native = "title"
        structural.append(native)
        if (text.strip() and not native and not heading_role and not block.get("review_reason")
                and kind not in {"table", "figure", "table_caption", "figure_caption"}):
            model_indices.append(i)
    model_indices = model_indices[:256]
    semantic_rows = {}
    backend = "structural"
    if model_indices:
        sem, vectors, backend = _semantic_role_scores(
            [str(blocks[i].get("text") or "")[:1600] for i in model_indices], profiles)
        for row, index in enumerate(model_indices):
            supervised = TRAINED_CLASSIFIER.predict_vector(vectors[row]) if vectors is not None else ("", 0.0)
            semantic_rows[index] = (sem[row], supervised)

    decisions = []
    for index, block in enumerate(blocks):
        text = str(block.get("text") or "")
        kind = str(block.get("content_type") or "paragraph")
        heading_role = source_headings[index]
        explicit = explicit_role(text)
        discourse = discourse_roles(text)
        evidence = str(block.get("evidence_role") or "")
        hint = _infer_text_role_hint(text)
        detail = _discourse_role(discourse, heading_role)
        marker = bool(re.match(r"^\s*(?:abstract|summary|keywords|index terms)\b", text, re.I))
        scores = {}

        def support(role, score, reason):
            if role and score > scores.get(role, (0, ""))[0]:
                scores[role] = (score, reason)

        native = structural[index]
        scientific_object = kind in {"table", "figure", "table_caption", "figure_caption"}
        source_reason = str(block.get("review_reason") or "")
        admin = explicit == "administrative" or evidence == "administrative" or block.get("review_kind") == "administrative"
        if admin:
            support("administrative", 0.95, "administrative_disclosure")
        elif native:
            support(native, 0.99, "native_object")
        elif marker and hint:
            support(ROLE_BY_PROFILE.get(hint), 0.98, "explicit_label")
        elif heading_role:
            support(heading_role, 0.96, "source_heading")
            if detail and PARENTS.get(detail, detail) == heading_role:
                support(detail, 0.97, "source_heading")
            elif detail:
                support(detail, 0.61, "statement_discourse")
        elif scientific_object:
            support("experimental_results", 0.83, "unheaded_scientific_object")
        else:
            semantics, (trained, trained_score) = semantic_rows.get(index, ((), ("", 0.0)))
            strongest = max(map(float, semantics), default=0)
            weakest = min(map(float, semantics), default=0)
            span = max(0.14, strongest - weakest)
            for j, profile in enumerate(profiles):
                lexical = _score_keywords_stage3(text.lower(), [profile])
                structural_score = _score_rules_stage2(text, [profile])
                similarity = max(0, float(semantics[j])) if len(semantics) else 0
                relative = max(0, (similarity - weakest) / span) if similarity else 0
                score = 0.30 * structural_score + 0.10 * lexical + 0.45 * (0.48 * similarity + 0.52 * relative)
                if trained and profile in ROLE_TO_SECTIONS.get(trained, ()):
                    score += 0.13 * trained_score
                support(ROLE_BY_PROFILE[profile], score, "combined_signals")
            # Academic discourse takes precedence over topical vocabulary.
            # The existing explicit patterns and evidence tags are additional
            # signals; the broadest legacy word cue cannot qualify on its own.
            if detail:
                support(detail, 0.85, "statement_discourse")
            for profile, score, reason in ((explicit, 0.81, "explicit_discourse"),
                                           (evidence, 0.76, "extraction_evidence"),
                                           (hint, 0.65, "discourse_cue")):
                role = ROLE_BY_PROFILE.get(profile)
                if role == "abstract" and profile == hint:
                    support("research_objectives", 0.68, "study_intent")
                    continue
                if not role:
                    continue
                if reason != "discourse_cue" or scores.get(role, (0, ""))[0] >= 0.14:
                    support(role, score, reason)

        ordered = sorted(scores.items(), key=lambda item: (-item[1][0], item[0]))
        best, (score, reason) = ordered[0] if ordered else ("unspecified", (0, "insufficient_context"))
        equivalent = {"architecture_implementation", "training_experimental_procedure",
                      "evaluation_methodology", "dataset_preparation", "data_collection"}
        neighboring = (equivalent, {"limitations", "interpretation"})
        parent = PARENTS.get(best, best)
        distinct = next((value for role, (value, _) in ordered[1:]
                         if PARENTS.get(role, role) != parent
                         and not any({parent, PARENTS.get(role, role)} <= group for group in neighboring)), 0)
        threshold = max(0.43, float(cfg["min_confidence_score"]))
        margin = float(cfg["ambiguity_margin"])
        ambiguous = score >= threshold and score < 0.92 and score - distinct < margin
        status = "assigned"
        explanation = reason.replace("_", " ").capitalize()
        if admin or source_reason or block.get("review_only"):
            status = "unassigned"
            explanation = source_reason or "Administrative or review-only source; retained for review."
        elif score < threshold or (len(text.split()) < 5 and not heading_role and not native and not marker and
                                   kind == "paragraph" and reason != "explicit_discourse"):
            status, explanation = "unassigned", "Insufficient academic context; original retained for review."
        elif ambiguous:
            status, explanation = "ambiguous", "Competing academic roles; original retained for review."

        statements = []
        if kind in {"paragraph", "list", "ocr_text"}:
            spans = statement_spans(text)
            for start, end in spans:
                passage = text[start:end]
                local = _discourse_role(discourse_roles(passage), heading_role)
                role = local or (best if status == "assigned" or admin else "unspecified")
                statements.append({"start": start, "end": end, "role": role, **statement_scope(passage, role)})
        selected = best if status == "assigned" or admin else "unspecified"
        decisions.append({
            "primary_role": selected, "academic_role": PARENTS.get(selected, selected),
            "role_source": reason, "classification_backend": backend,
            "confidence": round(score * 100), "classification_score": round(score * 100, 1),
            "confidence_kind": "policy_score",
            "role_candidates": [{"role": role, "score": round(value * 100, 1), "signal": why}
                                for role, (value, why) in ordered[:5]],
            "secondary_roles": list(dict.fromkeys(s["role"] for s in statements
                                   if s["role"] not in {selected, "unspecified"})),
            "statements": statements, **statement_scope(text, selected),
            "status": status, "reason": explanation,
        })
    return decisions


def classify_blocks_rle(blocks: list[dict], template: dict, config: dict | None = None) -> dict:
    """Infer source roles, then project them into the selected template."""
    from research_engine.intelligence.sdi import _context_links, attach_sdi
    from research_engine.structuring.document_planner import plan_document

    sections = template.get("sections") or []
    decisions = infer_academic_roles(blocks, config)
    for block, decision in zip(blocks, decisions):
        if decision["primary_role"] == "title":
            block["content_type"] = "document_title"
        elif decision["primary_role"] == "administrative":
            block["review_kind"] = "administrative"
    assignments, block_map, review, ambiguous = plan_document(
        blocks, decisions, sections, [resolve_section_roles(section) for section in sections],
        _context_links(blocks),
    )
    result = {
        "block_map": block_map, "assignments": assignments, "unassigned_ids": review,
        "ambiguous_ids": ambiguous, "duplicates": detect_duplicate_blocks(blocks),
        "batch_count": int(bool(blocks)), "mode_used": "native", "engine_name": "RLE Academic Classifier",
        "all_blocks_accounted": len(block_map) == len(blocks),
    }
    result["sdi"] = attach_sdi(blocks, template, result)
    return result
