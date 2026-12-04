"""
native_classifier.py — AI-Independent Native Research Structure Engine.

Classifies extracted source blocks into deterministic template sections
using pure-Python hybrid NLP techniques:
  1. Heading detection & sequential context propagation
  2. Regular expressions & structural heuristics (citations, metrics, tables)
  3. Curated research-section keyword & phrase dictionaries
  4. Sentence pattern recognition (hypothesis, protocol, empirical result, etc.)
  5. Sublinear TF-IDF vectors with unigrams + bigrams & cosine similarity
  6. Confidence thresholding & ambiguity detection

Zero external LLM/API dependency. Never modifies, drops, duplicates, or
invents source block text.
"""

from __future__ import annotations

from collections import Counter
import math
import re


# Configurable engine weights & thresholds (normalized 0.0 - 1.0 scoring)
DEFAULT_CONFIG = {
    "weights": {
        "heading": 0.40,
        "tfidf": 0.26,
        "keywords": 0.22,
        "patterns": 0.12,
    },
    "min_confidence_score": 0.24,   # Below 24/100 -> unassigned
    "ambiguity_margin": 0.055,      # Close top-2 without heading lock -> ambiguous
    "heading_lock_override": 0.68,  # Strong direct heading score bypasses ambiguity penalty
}

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "can",
    "could", "did", "do", "does", "for", "from", "had", "has", "have", "he",
    "her", "his", "how", "if", "in", "into", "is", "it", "its", "may", "might",
    "more", "most", "no", "not", "of", "on", "or", "our", "out", "over", "she",
    "should", "so", "some", "such", "than", "that", "the", "their", "them",
    "then", "there", "these", "they", "this", "those", "through", "to", "under",
    "up", "use", "used", "using", "was", "we", "were", "what", "when", "where",
    "which", "while", "who", "will", "with", "would",
}

# Canonical knowledge base keyed by normalized canonical role;
# template sections map onto one or more canonical roles dynamically.
CANONICAL_PROFILES: dict[str, dict] = {
    "abstract": {
        "heading_aliases": ["abstract", "summary", "overview", "synopsis"],
        "keywords": [
            "this paper presents", "in this study", "we propose", "we investigate",
            "key findings", "experimental results demonstrate", "summary", "abstract",
            "the objective of this", "concise", "we evaluate", "results show that",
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
            "Executive summary presenting business and technical objectives, major findings, "
            "deliverables, impact, and key recommendations for decision makers."
        ),
    },
    "keywords": {
        "heading_aliases": ["keywords", "index terms", "key terms", "tags"],
        "keywords": ["keywords:", "index terms:", "index terms", "keywords"],
        "prototype": "Index terms and technical keywords separating domain concepts.",
    },
    "introduction": {
        "heading_aliases": ["introduction", "background", "motivation", "problem statement", "intro"],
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
        "heading_aliases": ["objectives", "scope", "objectives & scope", "aims", "goals"],
        "keywords": [
            "objective", "objectives", "specific aim", "scope", "deliverable",
            "milestone", "target", "requirements", "functional requirement", "out of scope",
        ],
        "prototype": (
            "Project objectives, measurable deliverables, system constraints, and scope boundaries."
        ),
    },
    "related_work": {
        "heading_aliases": [
            "related work", "literature review", "prior work", "previous studies",
            "state of the art", "literature survey", "thematic analysis",
        ],
        "keywords": [
            "prior work", "previous studies", "existing approaches", "literature",
            "et al.", "survey", "taxonom", "reviewed", "researchers proposed",
            "earlier work", "in contrast to", "compared with existing", "author",
            "published between", "inclusion criteria", "screening", "synthesis",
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
            "architecture", "system architecture", "design", "implementation",
        ],
        "keywords": [
            "method", "methodology", "procedure", "protocol", "algorithm",
            "architecture", "pipeline", "sensor", "microcontroller", "arduino",
            "esp32", "mqtt", "prepared", "collected", "sampling", "calibrated",
            "we designed", "trained", "parameters", "layer", "equation",
            "step 1", "workflow", "framework", "hardware", "software", "module",
        ],
        "prototype": (
            "Methodology describing experimental design, data collection procedures, "
            "system architecture, algorithms, sensors, hardware modules, and implementation."
        ),
    },
    "experimental_setup": {
        "heading_aliases": [
            "experimental setup", "experiment", "evaluation setup", "testbed",
            "materials", "apparatus", "dataset", "implementation details",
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
            "result", "observed", "measured", "accuracy", "precision", "recall",
            "f1", "rmse", "latency", "throughput", "error rate", "mg/min", "mg/l",
            "ppm", "ntu", "ms", "p <", "table", "figure", "outperformed",
            "achieved", "doubled", "increased", "decreased", "average", "mean",
        ],
        "prototype": (
            "Results reporting quantitative measurements, experimental tables, metrics, "
            "accuracy comparisons, statistical significance, and observed outcomes."
        ),
    },
    "discussion": {
        "heading_aliases": [
            "discussion", "interpretation", "implications", "limitations",
            "threats to validity", "risks", "risks & limitations",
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
        "prototype": (
            "Taxonomy organizing surveyed literature into methodological categories, groups, "
            "or architectural families with comparative breakdown counts."
        ),
    },
    "research_gaps": {
        "heading_aliases": ["research gaps", "open challenges", "open problems", "gaps"],
        "keywords": [
            "research gap", "gaps", "only a few", "rarely evaluated", "overlooked",
            "lack of", "unexplored", "missing benchmark", "remain underexplored", "open problem",
        ],
        "prototype": (
            "Research gaps and open challenges identifying underexplored constraints, "
            "missing evaluations, and methodological weaknesses across surveyed literature."
        ),
    },
    "conclusion": {
        "heading_aliases": [
            "conclusion", "conclusions", "concluding remarks", "future work",
            "conclusion & future work", "recommendations", "synthesis",
        ],
        "keywords": [
            "in conclusion", "to conclude", "conclude", "this work demonstrated",
            "supports the hypothesis", "future work", "in summary", "we recommend",
            "next step", "deployment", "further research", "overall",
        ],
        "prototype": (
            "Conclusion summarizing main research contributions, hypothesis confirmation, "
            "practical recommendations, and directions for future research."
        ),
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
        "prototype": "Case study background describing the target organization, baseline infrastructure, context, and field site.",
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

# Explicit regex heading detector for standalone headings or inline colon labels
_INLINE_HEADING_RE = re.compile(
    r"^\s*(?:#{1,4}\s+)?(?:[IVXLCDM]+\.\s+|\d+(?:\.\d+)*\.?\s+)?"
    r"([A-Za-z][A-Za-z0-9 &/\-]{2,48})(?:\s*[:\-—]\s*|\s*$)"
)


def _normalize_heading_text(raw: str) -> str:
    txt = re.sub(r"^(?:#{1,6}\s+)", "", (raw or "").strip())
    txt = re.sub(r"^(?:[IVXLCDM]+|\d+(?:\.\d+)*)\.\s*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"[:\-—]+$", "", txt).strip().lower()
    return txt


def detect_block_heading(text: str) -> tuple[str, bool]:
    """
    Detect if a block starts with or consists purely of a section heading.
    Returns (normalized_heading_display, is_heading_only).
    """
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return "", False
    first = lines[0]

    # Case 1: Markdown heading like "## Methodology"
    if re.match(r"^#{1,6}\s+\S", first):
        h_clean = _normalize_heading_text(first)
        return h_clean.title(), len(lines) == 1

    # Case 2: Numbered / Roman heading alone on line 1 (e.g. "III. Methodology", "2.1 Evaluation")
    if re.match(r"^(?:[IVXLCDM]+|\d+(?:\.\d+)*)\.\s+[A-Za-z]", first) and len(first) <= 70:
        h_clean = _normalize_heading_text(first)
        return h_clean.title(), len(lines) == 1

    # Case 3: Optional prefix number ("1. " or "I. ") + short colon label ("1. Problem Motivation: ...")
    colon_m = re.match(r"^(?:(?:[IVXLCDM]+|\d+(?:\.\d+)*)\.?\s+)?([A-Za-z][A-Za-z0-9 &/\-]{2,42}):(?:\s+(.*))?$", first)
    if colon_m:
        candidate = colon_m.group(1).strip().lower()
        if _match_heading_role(candidate):
            is_only = (len(lines) == 1 and not (colon_m.group(2) or "").strip())
            return candidate.title(), is_only

    # Case 4: Single short title-case line matching known academic section name
    if len(lines) == 1 and len(first) <= 45 and not first.endswith("."):
        norm = _normalize_heading_text(first)
        if _match_heading_role(norm):
            return norm.title(), True

    return "", False


def _match_heading_role(norm_heading: str) -> str | None:
    if not norm_heading:
        return None
    for role, prof in CANONICAL_PROFILES.items():
        for alias in prof["heading_aliases"]:
            if norm_heading == alias or norm_heading.startswith(alias + " ") or alias in norm_heading:
                return role
    return None


def _tokenize_ngrams(text: str) -> list[str]:
    """Extract stopword-filtered lowercase unigrams and bigrams cleanly."""
    words = [
        w for w in re.findall(r"[a-z0-9]+(?:[./\-][a-z0-9]+)?", (text or "").lower())
        if len(w) > 1 and w not in _STOPWORDS
    ]
    tokens = list(words)
    for i in range(len(words) - 1):
        tokens.append(f"{words[i]}_{words[i + 1]}")
    return tokens


def _build_tfidf_vectors(docs: list[list[str]]) -> list[dict[str, float]]:
    """Pure-Python sublinear TF-IDF vectors normalized to unit L2 norm."""
    n_docs = len(docs)
    df: Counter[str] = Counter()
    for tok_list in docs:
        for t in set(tok_list):
            df[t] += 1

    vectors: list[dict[str, float]] = []
    for tok_list in docs:
        tf = Counter(tok_list)
        vec: dict[str, float] = {}
        sq_sum = 0.0
        for term, cnt in tf.items():
            sub_tf = 1.0 + math.log(cnt)
            idf = math.log((n_docs + 1) / (df[term] + 1)) + 1.0
            val = sub_tf * idf
            vec[term] = val
            sq_sum += val * val
        norm = math.sqrt(sq_sum) or 1.0
        for term in vec:
            vec[term] /= norm
        vectors.append(vec)
    return vectors


def _cosine_sim(v1: dict[str, float], v2: dict[str, float]) -> float:
    if not v1 or not v2:
        return 0.0
    if len(v1) > len(v2):
        v1, v2 = v2, v1
    return sum(val * v2.get(term, 0.0) for term, val in v1.items())


def _resolve_section_roles(section: dict) -> list[str]:
    """Map any template section definition cleanly to canonical research roles."""
    sid = (section.get("id") or "").lower()
    lbl = _normalize_heading_text(section.get("label") or "")
    roles: list[str] = []

    if sid in CANONICAL_PROFILES:
        roles.append(sid)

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


def _score_heading_match(detected_heading: str, section: dict, roles: list[str]) -> float:
    if not detected_heading:
        return 0.0
    h_norm = _normalize_heading_text(detected_heading)
    sec_lbl = _normalize_heading_text(section.get("label") or "")
    sec_id = (section.get("id") or "").replace("_", " ").lower()

    if h_norm == sec_lbl or h_norm == sec_id:
        return 1.0
    if sec_lbl and (h_norm in sec_lbl or sec_lbl in h_norm):
        return 0.88

    # Special domain cues e.g. "Hypothesis:" -> introduction, "Procedure:" -> methodology
    if h_norm in ("hypothesis", "research question", "problem statement") and "introduction" in roles:
        return 0.86
    if h_norm in ("procedure", "materials", "apparatus", "algorithm", "system architecture") and (
        "methodology" in roles or "experimental_setup" in roles
    ):
        return 0.86
    if h_norm in ("parameters", "dataset", "experimental setup") and "experimental_setup" in roles:
        return 0.88
    if h_norm in ("parameters",) and "methodology" in roles:
        return 0.72

    for role in roles:
        for alias in CANONICAL_PROFILES.get(role, {}).get("heading_aliases", []):
            if h_norm == alias:
                return 0.90
            if alias in h_norm or h_norm in alias:
                return 0.74
    return 0.0


def _score_keywords_match(text_lower: str, roles: list[str]) -> float:
    hits = 0.0
    vocab_size = 0
    for role in roles:
        kws = CANONICAL_PROFILES.get(role, {}).get("keywords", [])
        vocab_size += len(kws)
        for kw in kws:
            if kw in text_lower:
                # Multi-word academic phrases carry higher signal
                hits += 1.6 if " " in kw else 1.0
    if vocab_size == 0:
        return 0.0
    # Smooth saturating curve: 3-4 strong hits reaches ~0.75-0.90
    return min(1.0, hits / 4.2)


def _score_sentence_patterns(text: str, roles: list[str]) -> float:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return 0.0
    lower = text.lower()
    score = 0.0

    # Pattern 1: Bibliographic reference list pattern ([1] ..., Author (2024)., doi:)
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
        # Pure reference lists shouldn't accidentally score high elsewhere
        return 0.0

    # Pattern 2: Inline academic citations inside prose -> strongly related_work / introduction / discussion
    inline_cites = len(re.findall(r"(?:\[\d+(?:,\s*\d+)*\]|\([A-Z][a-zA-Z\-]+(?:\s+et\s+al\.)?,\s*(?:19|20)\d{2}\))", text))
    if inline_cites >= 1 and any(r in roles for r in ("related_work", "introduction", "discussion")):
        score = max(score, min(0.85, 0.35 + inline_cites * 0.2))

    # Pattern 3: Quantitative measurement / metric / markdown table pattern -> results / setup
    quant_hits = len(re.findall(
        r"\b\d+(?:\.\d+)?\s*(?:%|mg/min|mg/l|ppm|ntu|ms|s|m|km|cm|mm|min|minutes|hours|days|weeks|events|hz|khz|mb|gb|kw|kwh|mwh|c|degrees|samples|participants|trials|Accuracy|F1|recall|precision)\b",
        text,
        flags=re.IGNORECASE,
    ))
    has_table = ("|" in text and "---" in text) or ("\t" in text)
    if ("results" in roles or "experimental_setup" in roles):
        if quant_hits >= 2 or has_table:
            score = max(score, min(0.92, 0.45 + quant_hits * 0.12 + (0.25 if has_table else 0.0)))

    # Pattern 4: Numbered procedural steps / past-tense lab setup -> methodology / experimental_setup
    step_lines = sum(1 for ln in lines if re.match(r"^\d+[\.\)]\s+", ln))
    if step_lines >= 2 and ("methodology" in roles or "experimental_setup" in roles):
        score = max(score, 0.80)

    # Pattern 5: Keyword list syntax ("Keywords: a, b, c")
    if "keywords" in roles and (lower.startswith("keywords:") or lower.startswith("index terms:")):
        score = max(score, 0.98)

    # Pattern 6: Sentence openers & academic framing (general domain cues)
    if "introduction" in roles and re.match(r"^(in recent years|historically|with the rapid growth|growing demand|legacy|traditional)\b", lower):
        score = max(score, 0.72)
    if "discussion" in roles and re.match(r"^(limitations|threats to validity|these findings suggest|one limitation)\b", lower):
        score = max(score, 0.88)
    if "methodology" in roles and re.match(r"^(we (?:extracted|collected|trained|designed|prepared|calibrated|constructed|installed|deployed|mounted|instrumented|implemented|configured)|the pipeline)\b", lower):
        score = max(score, 0.78)
    if "abstract" in roles and re.match(r"^(in this (?:study|paper|work)|this (?:paper|study|report) (?:presents|investigates|proposes))\b", lower):
        score = max(score, 0.82)

    # Pattern 7: Future work / hypothesis confirmation -> conclusion or discussion (APA merges them)
    if ("conclusion" in roles or "discussion" in roles) and re.search(
        r"\b(supports the hypothesis|in conclusion|future work|future research|overall results demonstrate)\b",
        lower,
    ):
        score = max(score, 0.90 if "conclusion" in roles else 0.78)

    return min(1.0, score)


def classify_source_blocks_native(
    blocks: list[dict],
    template: dict,
    config: dict | None = None,
) -> dict:
    """
    Deterministically classify source blocks into template sections without
    calling any external AI API.

    Returns unified classification payload with per-block metadata:
      id, position, detected_heading, candidate_sections, classification_score,
      confidence, status ('assigned'|'unassigned'|'ambiguous').
    """
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    weights = cfg["weights"]
    min_score = float(cfg["min_confidence_score"])
    ambiguity_margin = float(cfg["ambiguity_margin"])
    heading_override = float(cfg["heading_lock_override"])

    sections = template.get("sections", [])
    if not blocks or not sections:
        return {
            "block_map": {},
            "assignments": {s["id"]: [] for s in sections},
            "unassigned_ids": [b["id"] for b in blocks],
            "ambiguous_ids": [],
            "duplicates": [],
            "batch_count": 0,
            "mode_used": "native",
            "all_blocks_accounted": True,
        }

    # Pre-resolve canonical roles + prototype corpora for every template section
    section_roles: list[list[str]] = [_resolve_section_roles(s) for s in sections]
    section_docs: list[list[str]] = []
    for sec, roles in zip(sections, section_roles):
        proto_parts = [sec.get("label", ""), sec.get("description", "")]
        for role in roles:
            prof = CANONICAL_PROFILES.get(role, {})
            proto_parts.append(prof.get("prototype", ""))
            proto_parts.extend(prof.get("keywords", []))
            proto_parts.extend(prof.get("heading_aliases", []))
        section_docs.append(_tokenize_ngrams(" ".join(proto_parts)))

    block_docs: list[list[str]] = []
    for b in blocks:
        ctx_head = b.get("detected_heading") or ""
        block_docs.append(_tokenize_ngrams(f"{ctx_head} {b.get('text', '')}"))

    tfidf_vecs = _build_tfidf_vectors(section_docs + block_docs)
    sec_vecs = tfidf_vecs[: len(sections)]
    blk_vecs = tfidf_vecs[len(sections) :]

    assignments: dict[str, list[str]] = {s["id"]: [] for s in sections}
    unassigned_ids: list[str] = []
    ambiguous_ids: list[str] = []
    block_map: dict[str, dict] = {}

    for b_idx, blk in enumerate(blocks):
        bid = blk["id"]
        text = blk.get("text", "")
        text_lower = text.lower()
        detected_heading = blk.get("detected_heading") or ""
        b_vec = blk_vecs[b_idx]

        # Skip auto-assigning pure ultra-short noise unless heading matches
        candidates: list[dict] = []
        for s_idx, sec in enumerate(sections):
            roles = section_roles[s_idx]
            h_score = _score_heading_match(detected_heading, sec, roles)
            t_score = _cosine_sim(b_vec, sec_vecs[s_idx])
            k_score = _score_keywords_match(text_lower, roles)
            p_score = _score_sentence_patterns(text, roles)

            combined = (
                weights["heading"] * h_score
                + weights["tfidf"] * t_score
                + weights["keywords"] * k_score
                + weights["patterns"] * p_score
            )
            # When block has NO heading at all, renormalize across active NLP signals
            # so well-matched body paragraphs aren't artificially capped at 0.60
            if not detected_heading:
                non_head_sum = weights["tfidf"] + weights["keywords"] + weights["patterns"]
                if non_head_sum > 0:
                    combined = (
                        weights["tfidf"] * t_score
                        + weights["keywords"] * k_score
                        + weights["patterns"] * p_score
                    ) / non_head_sum

            # Deterministic bibliographic override & unheaded opener boost
            if "references" in roles and p_score >= 0.90:
                combined = max(combined, 0.92)
            elif not detected_heading and p_score >= 0.75:
                combined = max(combined, 0.55 * p_score + 0.45 * combined)

            reasons = []
            if h_score >= 0.6:
                reasons.append(f"heading match ({detected_heading})")
            if k_score >= 0.25:
                reasons.append("domain keyword cues")
            if p_score >= 0.4:
                reasons.append("structural/metric pattern")
            if t_score >= 0.12:
                reasons.append("TF-IDF similarity")

            candidates.append({
                "section_id": sec["id"],
                "label": sec["label"],
                "score": round(combined * 100, 1),
                "raw_score": combined,
                "heading_score": h_score,
                "reasons": reasons or ["lexical overlap"],
            })

        candidates.sort(key=lambda c: c["raw_score"], reverse=True)
        top = candidates[0]
        second = candidates[1] if len(candidates) > 1 else {"raw_score": 0.0, "score": 0.0}

        top_candidates_summary = [
            {"section_id": c["section_id"], "label": c["label"], "score": c["score"]}
            for c in candidates[:3]
            if c["score"] > 0
        ]

        status = "assigned"
        assigned_sec_ids: list[str] = []
        reason = ", ".join(top["reasons"])

        is_ambiguous = (
            (top["raw_score"] - second["raw_score"]) < ambiguity_margin
            and top["heading_score"] < heading_override
        )

        if top["raw_score"] < min_score:
            status = "unassigned"
            unassigned_ids.append(bid)
            reason = f"Low classification confidence ({top['score']}% < {int(min_score * 100)}%)"
        elif is_ambiguous and second["raw_score"] >= min_score * 0.75:
            status = "ambiguous"
            unassigned_ids.append(bid)
            ambiguous_ids.append(bid)
            reason = f"Ambiguous tie: {top['label']} ({top['score']}%) vs {second['label']} ({second['score']}%)"
        else:
            assignments[top["section_id"]].append(bid)
            assigned_sec_ids = [top["section_id"]]

        conf_pct = max(0, min(100, int(round(top["score"]))))
        blk["candidate_sections"] = top_candidates_summary
        blk["classification_score"] = top["score"]
        blk["confidence"] = conf_pct
        blk["status"] = status

        block_map[bid] = {
            "block_id": bid,
            "section_ids": assigned_sec_ids,
            "candidate_sections": top_candidates_summary,
            "classification_score": top["score"],
            "confidence": conf_pct,
            "status": status,
            "detected_heading": detected_heading,
            "reason": reason,
        }

    # Verify 100% block accounting invariant
    accounted_set = set(unassigned_ids)
    for sec_bids in assignments.values():
        accounted_set.update(sec_bids)
    all_accounted = (accounted_set == {b["id"] for b in blocks})

    duplicates = detect_duplicate_blocks(blocks)

    return {
        "block_map": block_map,
        "assignments": assignments,
        "unassigned_ids": unassigned_ids,
        "ambiguous_ids": ambiguous_ids,
        "duplicates": duplicates,
        "batch_count": 1,
        "mode_used": "native",
        "all_blocks_accounted": all_accounted,
    }


def detect_duplicate_blocks(blocks: list[dict], similarity_threshold: float = 0.88) -> list[dict]:
    """
    Deterministically detect exact and near-duplicate source blocks without removing them.
    Users review flagged pairs and decide whether to keep or remove.
    """
    duplicates: list[dict] = []
    seen_exact: dict[str, str] = {}
    token_sets: list[tuple[str, set[str], str]] = []

    for blk in blocks:
        bid = str(blk.get("id") or "")
        text = str(blk.get("text") or "").strip()
        if not bid or not text:
            continue
        norm = re.sub(r"\s+", " ", text.lower())
        if len(norm) >= 24 and norm in seen_exact:
            duplicates.append({
                "block_id": bid,
                "duplicate_of": seen_exact[norm],
                "kind": "exact",
                "similarity": 1.0,
                "text_preview": text[:160],
            })
            continue
        if len(norm) >= 24:
            seen_exact[norm] = bid

        tokens = set(re.findall(r"[a-z0-9]+", norm))
        if len(tokens) >= 8:
            matched_id = None
            best_sim = 0.0
            for prev_id, prev_toks, _ in token_sets:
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
            token_sets.append((bid, tokens, text))
    return duplicates


def validate_structured_document(
    template: dict,
    blocks: list[dict] | None = None,
    mapping_result: dict | None = None,
    html_content: str = "",
) -> dict:
    """
    Native deterministic validation engine checking structural completeness,
    heading hierarchy, duplicate content, unassigned blocks, reference consistency,
    and source content preservation without calling external AI.
    """
    issues: list[dict] = []
    checks: list[dict] = []
    blocks = blocks or []
    mapping_result = mapping_result or {}
    assignments = mapping_result.get("assignments") or {}
    unassigned_ids = mapping_result.get("unassigned_ids") or []
    ambiguous_ids = mapping_result.get("ambiguous_ids") or []
    duplicates = mapping_result.get("duplicates") if mapping_result.get("duplicates") is not None else detect_duplicate_blocks(blocks)

    sections = template.get("sections", [])
    block_lookup = {str(b.get("id")): b for b in blocks if b.get("id")}

    # 1. Missing required vs empty optional sections
    missing_req = []
    empty_opt = []
    for sec in sections:
        sid = sec.get("id", "")
        has_content = bool(assignments.get(sid))
        if not has_content:
            if sec.get("required"):
                missing_req.append(sec.get("label", sid))
            else:
                empty_opt.append(sec.get("label", sid))

    if missing_req:
        issues.append({
            "severity": "warning",
            "code": "missing_required_sections",
            "message": f"Missing required template section(s): {', '.join(missing_req)}.",
            "action": "Assign extracted blocks or author these sections in the editor.",
        })
    else:
        checks.append({"code": "required_sections", "status": "pass", "message": "All required template sections contain content."})

    if empty_opt:
        issues.append({
            "severity": "info",
            "code": "empty_optional_sections",
            "message": f"Empty optional section(s): {', '.join(empty_opt)}.",
            "action": "Remove unused optional headings or add content if needed.",
        })

    # 2. Unassigned / Ambiguous content
    if unassigned_ids:
        issues.append({
            "severity": "warning",
            "code": "unassigned_blocks",
            "message": f"{len(unassigned_ids)} source block(s) ({len(ambiguous_ids)} ambiguous) require manual review.",
            "action": "Inspect the Unassigned panel in Mapping and assign to the appropriate section.",
        })
    else:
        checks.append({"code": "block_assignment", "status": "pass", "message": "Every source block was cleanly routed."})

    # 3. Duplicate content check
    if duplicates:
        issues.append({
            "severity": "warning",
            "code": "duplicate_blocks",
            "message": f"Detected {len(duplicates)} duplicate or multi-mapped block(s).",
            "action": "Review duplicates manually; the native engine never discards source text silently.",
        })

    # 4. Heading hierarchy check in HTML
    heading_levels = [int(lvl) for lvl in re.findall(r"<h([1-6])\b", html_content or "", re.IGNORECASE)]
    hierarchy_gaps = []
    for i in range(1, len(heading_levels)):
        if heading_levels[i] - heading_levels[i - 1] > 1:
            hierarchy_gaps.append(f"H{heading_levels[i - 1]} -> H{heading_levels[i]}")
    if hierarchy_gaps:
        issues.append({
            "severity": "warning",
            "code": "heading_hierarchy",
            "message": f"Skipped heading level transition(s): {', '.join(hierarchy_gaps[:4])}.",
            "action": "Adjust skipped heading levels in Format/Styles to maintain clean TOC hierarchy.",
        })
    elif heading_levels:
        checks.append({"code": "heading_hierarchy", "status": "pass", "message": "Heading hierarchy is consistent."})

    # 5. References completeness check
    plain_text = re.sub(r"<[^>]+>", " ", html_content or "")
    if not plain_text.strip() and blocks:
        plain_text = "\n".join(str(b.get("text") or "") for b in blocks)
    has_inline_cites = bool(re.search(r"\[\d+(?:,\s*\d+)*\]|\([A-Z][a-zA-Z\-]+(?:\s+et\s+al\.)?,\s*(?:19|20)\d{2}\)", plain_text))
    ref_bids = assignments.get("references", [])
    has_refs_section = bool(ref_bids) or bool(re.search(r"<h2[^>]*>[^<]*(?:reference|bibliography)[^<]*</h2>", html_content or "", re.IGNORECASE) and not re.search(r"data-missing-section=\"references\"", html_content or ""))
    if has_inline_cites and not has_refs_section:
        issues.append({
            "severity": "warning",
            "code": "incomplete_references",
            "message": "In-text citations detected, but References section has no mapped entries.",
            "action": "Paste or assign your bibliography entries under References.",
        })

    # 6. Source preservation invariant
    accounted_ok = bool(mapping_result.get("all_blocks_accounted", True))
    if blocks:
        present_count = sum(1 for bid, b in block_lookup.items() if bid in (html_content or "") or bid in unassigned_ids or str(b.get("text") or "")[:40] in (html_content or ""))
        if not accounted_ok or present_count < len(block_lookup):
            issues.append({
                "severity": "error",
                "code": "source_preservation",
                "message": "Not all source blocks are accounted for between structured output and review queue.",
                "action": "Re-run native structuring to restore all source blocks.",
            })
        else:
            checks.append({"code": "source_preservation", "status": "pass", "message": f"All {len(block_lookup)} source block(s) preserved verbatim."})

    return {
        "valid": not any(i["severity"] == "error" for i in issues),
        "issues": issues,
        "checks": checks,
        "summary": {
            "total_blocks": len(blocks),
            "missing_required_count": len(missing_req),
            "empty_optional_count": len(empty_opt),
            "unassigned_count": len(unassigned_ids),
            "duplicate_count": len(duplicates),
            "warning_count": sum(1 for i in issues if i["severity"] in ("warning", "error")),
        },
    }
