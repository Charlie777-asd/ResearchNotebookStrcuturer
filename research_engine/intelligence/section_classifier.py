"""
research_engine/intelligence/section_classifier.py — 8-Stage Research Section Classifier.

Stages:
  1. Explicit heading & typography/style recognition
  2. Structural & quantitative pattern heuristics
  3. Curated research-domain keyword & phrase scoring
  4. RLE SemanticEncoder dense TF-IDF + char-ngram + LSA cosine similarity
  5. Neighboring paragraph & context-window propagation
  6. Template section ordering consistency cue
  7. Confidence & ambiguity margin calculation (explicitly heuristic, not calibrated probability)
  8. Unassigned / Review-Required preservation + duplicate detection without silent deletion
"""

from __future__ import annotations

import re

from research_engine.config import CLASSIFIER_CONFIG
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
        "heading_aliases": ["objectives", "scope", "objectives & scope", "aims", "goals"],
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
            "conclusion & future work", "recommendations", "synthesis",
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


def resolve_section_roles(section: dict) -> list[str]:
    """Map any template section definition cleanly to canonical RLE roles."""
    sid = (section.get("id") or "").lower()
    lbl = normalize_heading_text(section.get("label") or "")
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


def _score_heading_stage1(detected_heading: str, section: dict, roles: list[str]) -> float:
    if not detected_heading:
        return 0.0
    h_norm = normalize_heading_text(detected_heading)
    sec_lbl = normalize_heading_text(section.get("label") or "")
    sec_id = (section.get("id") or "").replace("_", " ").lower()

    if h_norm == sec_lbl or h_norm == sec_id:
        return 1.0
    if sec_lbl and (h_norm in sec_lbl or sec_lbl in h_norm):
        return 0.88
    if h_norm in ("hypothesis", "research question", "problem statement") and "introduction" in roles:
        return 0.86
    if h_norm in ("procedure", "materials", "apparatus", "algorithm", "system architecture", "system design") and (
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
        r"\b\d+(?:\.\d+)?\s*(?:%|mg/min|mg/l|ppm|ntu|ms|s|m|km|cm|mm|min|minutes|hours|days|weeks|events|hz|khz|mb|gb|kw|kwh|mwh|c|degrees|samples|participants|trials|Accuracy|F1|recall|precision)\b",
        text,
        flags=re.IGNORECASE,
    ))
    has_table = ("|" in text and "---" in text) or ("\t" in text)
    if ("results" in roles or "experimental_setup" in roles):
        if quant_hits >= 2 or has_table:
            score = max(score, min(0.92, 0.45 + quant_hits * 0.12 + (0.25 if has_table else 0.0)))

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
    seen_exact: dict[str, str] = {}
    token_sets: list[tuple[str, set[str]]] = []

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
            for prev_id, prev_toks in token_sets:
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


def _encode_sections_and_blocks(section_proto_texts: list[str], block_texts: list[str]):
    """Encode sections and blocks via MiniLM (caching section prototypes) or TF-IDF fallback."""
    from research_engine.intelligence.model_interface import MODEL_MANAGER

    encoder = SemanticEncoder()
    sess, tok = MODEL_MANAGER.acquire_minilm()
    if sess is not None and tok is not None:
        key = tuple(section_proto_texts)
        sec_vecs = _PROTO_VEC_CACHE.get(key)
        if sec_vecs is None:
            sec_vecs = encoder.encode_corpus(section_proto_texts, prefer_minilm=True)
            if len(_PROTO_VEC_CACHE) > 24:
                _PROTO_VEC_CACHE.clear()
            _PROTO_VEC_CACHE[key] = sec_vecs
        blk_vecs = encoder.encode_corpus(block_texts, prefer_minilm=True)
        return sec_vecs, blk_vecs

    all_vecs = encoder.encode_corpus(section_proto_texts + block_texts, prefer_minilm=False)
    return all_vecs[: len(section_proto_texts)], all_vecs[len(section_proto_texts) :]


def classify_blocks_rle(blocks: list[dict], template: dict, config: dict | None = None) -> dict:
    """Execute RLE 8-stage hybrid classification pipeline deterministically with zero external API."""
    cfg = {**CLASSIFIER_CONFIG, **(config or {})}
    weights = cfg["weights"]
    min_score = float(cfg["min_confidence_score"])
    ambiguity_margin = float(cfg["ambiguity_margin"])
    heading_override = float(cfg["heading_lock_override"])
    neighbor_bonus = float(cfg["neighbor_context_bonus"])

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
            "engine_name": "RLE 8-Stage Classifier",
            "all_blocks_accounted": True,
        }

    # Build rich section prototypes for Stage 4 semantic similarity
    section_roles: list[list[str]] = [resolve_section_roles(s) for s in sections]
    section_proto_texts: list[str] = []
    for sec, roles in zip(sections, section_roles):
        parts = [sec.get("label", ""), sec.get("description", "")]
        for role in roles:
            prof = CANONICAL_PROFILES.get(role, {})
            parts.append(prof.get("prototype", ""))
            parts.extend(prof.get("keywords", []))
            parts.extend(prof.get("heading_aliases", []))
        section_proto_texts.append(" ".join(parts))

    block_texts = [f"{b.get('detected_heading') or ''} {b.get('text', '')}".strip() for b in blocks]
    sec_vecs, blk_vecs = _encode_sections_and_blocks(section_proto_texts, block_texts)
    sem_matrix = pairwise_cosine(blk_vecs, sec_vecs)

    # First pass across Stages 1-4 + 6 (relative position order)
    per_block_scores: list[list[dict]] = []
    n_blocks = max(1, len(blocks))
    n_secs = max(1, len(sections))

    for b_idx, blk in enumerate(blocks):
        text = blk.get("text", "")
        text_lower = text.lower()
        detected_heading = blk.get("detected_heading") or ""
        rel_blk_pos = b_idx / n_blocks

        cands: list[dict] = []
        for s_idx, sec in enumerate(sections):
            roles = section_roles[s_idx]
            h_score = _score_heading_stage1(detected_heading, sec, roles)
            r_score = _score_rules_stage2(text, roles)
            k_score = _score_keywords_stage3(text_lower, roles)
            s_score = max(0.0, float(sem_matrix[b_idx, s_idx]))

            if detected_heading:
                combined = (
                    weights["heading"] * h_score
                    + weights["rules"] * r_score
                    + weights["keywords"] * k_score
                    + weights["semantic"] * s_score
                )
            else:
                denom = weights["rules"] + weights["keywords"] + weights["semantic"]
                combined = (
                    weights["rules"] * r_score
                    + weights["keywords"] * k_score
                    + weights["semantic"] * s_score
                ) / max(1e-6, denom)

            # Stage 6 slight order tie-breaker only when strong evidence doesn't contradict
            rel_sec_pos = s_idx / n_secs
            order_prox = max(0.0, 1.0 - abs(rel_blk_pos - rel_sec_pos))
            if combined >= min_score * 0.7:
                combined = min(1.0, combined + 0.025 * order_prox)

            if "references" in roles and r_score >= 0.90:
                combined = max(combined, 0.92)
            elif not detected_heading and r_score >= 0.75:
                combined = max(combined, 0.55 * r_score + 0.45 * combined)

            reasons = []
            if h_score >= 0.6:
                reasons.append(f"heading cue ({detected_heading})")
            if k_score >= 0.25:
                reasons.append("domain vocabulary")
            if r_score >= 0.4:
                reasons.append("structural pattern")
            if s_score >= 0.14:
                reasons.append("semantic similarity")

            cands.append({
                "section_id": sec["id"],
                "label": sec["label"],
                "raw_score": float(combined),
                "heading_score": h_score,
                "reasons": reasons or ["lexical features"],
            })
        per_block_scores.append(cands)

    # Stage 5: Neighboring paragraph context continuity (when unheaded moderate-score block follows a locked neighbor in same file)
    if neighbor_bonus > 0 and len(blocks) >= 2:
        prev_top_sid = None
        prev_file = None
        for b_idx, blk in enumerate(blocks):
            cands = per_block_scores[b_idx]
            sorted_c = sorted(cands, key=lambda c: c["raw_score"], reverse=True)
            best_c = sorted_c[0]
            if (
                not blk.get("detected_heading")
                and blk.get("filename") == prev_file
                and prev_top_sid is not None
                and min_score * 0.7 <= best_c["raw_score"] < 0.65
            ):
                for c in cands:
                    if c["section_id"] == prev_top_sid and c["raw_score"] >= min_score * 0.7:
                        c["raw_score"] = min(1.0, c["raw_score"] + neighbor_bonus)
                        if "neighbor continuity" not in c["reasons"]:
                            c["reasons"].append("neighbor continuity")
            prev_top_sid = sorted(cands, key=lambda c: c["raw_score"], reverse=True)[0]["section_id"]
            prev_file = blk.get("filename")

    # Stage 7 & 8: Confidence thresholding, ambiguity & Unassigned preservation
    assignments: dict[str, list[str]] = {s["id"]: [] for s in sections}
    unassigned_ids: list[str] = []
    ambiguous_ids: list[str] = []
    block_map: dict[str, dict] = {}

    for b_idx, blk in enumerate(blocks):
        bid = blk["id"]
        detected_heading = blk.get("detected_heading") or ""
        cands = sorted(per_block_scores[b_idx], key=lambda c: c["raw_score"], reverse=True)
        for c in cands:
            c["score"] = round(c["raw_score"] * 100, 1)

        top = cands[0]
        second = cands[1] if len(cands) > 1 else {"raw_score": 0.0, "score": 0.0, "label": ""}
        top_summary = [
            {"section_id": c["section_id"], "label": c["label"], "score": c["score"]}
            for c in cands[:3] if c["score"] > 0
        ]

        status = "assigned"
        assigned_secs: list[str] = []
        reason = ", ".join(top["reasons"])
        is_ambiguous = (
            (top["raw_score"] - second["raw_score"]) < ambiguity_margin
            and top["heading_score"] < heading_override
        )

        if top["raw_score"] < min_score:
            status = "unassigned"
            unassigned_ids.append(bid)
            reason = f"Below confidence threshold ({top['score']}% < {int(min_score * 100)}%)"
        elif is_ambiguous and second["raw_score"] >= min_score * 0.75:
            status = "ambiguous"
            unassigned_ids.append(bid)
            ambiguous_ids.append(bid)
            reason = f"Ambiguous tie: {top['label']} ({top['score']}%) vs {second['label']} ({second['score']}%)"
        else:
            assignments[top["section_id"]].append(bid)
            assigned_secs = [top["section_id"]]
            blk["assigned_section"] = top["section_id"]

        conf_pct = max(0, min(100, int(round(top["score"]))))
        blk["candidate_sections"] = top_summary
        blk["classification_score"] = top["score"]
        blk["confidence"] = conf_pct
        blk["status"] = status

        block_map[bid] = {
            "block_id": bid,
            "section_ids": assigned_secs,
            "candidate_sections": top_summary,
            "classification_score": top["score"],
            "confidence": conf_pct,
            "status": status,
            "detected_heading": detected_heading,
            "reason": reason,
        }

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
        "engine_name": "RLE 8-Stage Classifier",
        "all_blocks_accounted": all_accounted,
    }
