"""Structured scientific evidence index for RLE / SDI.

The index turns source blocks (paragraphs and native tables) into explicit
evidence records:

    model / experiment identity -> metric -> exact value -> unit -> status
    -> source block -> table row/column -> supporting context

Design rules:
  * A metric value is only recorded when the metric name (or a table header)
    is explicitly associated with the number. Nearby unrelated numbers are
    never promoted to a metric value.
  * Metric names, status (final/preliminary/baseline) and model identity are
    resolved inside the same sentence, so a later clause cannot relabel an
    earlier value.
  * Relative changes ("23.8% error reduction") and absolute changes
    ("4.6 percentage points") are recorded as change evidence, not as an
    absolute metric.
  * Training parameters (epochs, batch size, learning rate, attributes),
    dataset counts, reference years and formulas are classified separately.
  * Ambiguous / conflicting evidence is retained with ``status`` and
    ``conflict`` markers instead of being silently resolved.
"""

from __future__ import annotations

from research_engine.document_text import is_generated_evidence

import re
from dataclasses import dataclass, asdict

SCHEMA_VERSION = "sdi-evidence-2"

# Canonical metric -> aliases (longest aliases first when matching).
METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "r2": ("coefficient of determination", "r-squared", "r squared", "r²", "r2", "r^2"),
    "rmse": ("root mean square error", "root-mean-square error", "rmse"),
    "mae": ("mean absolute error", "mean-absolute-error", "mae"),
    "mse": ("mean squared error", "mean-squared-error", "mse"),
    "mape": ("mean absolute percentage error", "mape"),
    "accuracy": ("classification accuracy", "accuracy", "accurate"),
    "precision": ("precision",),
    "recall": ("recall",),
    "sensitivity": ("sensitivity", "true positive rate", "tpr"),
    "specificity": ("specificity", "true negative rate", "tnr"),
    "f1": ("macro-averaged f1-score", "macro-averaged f1", "macro f1-score", "macro f1 score", "macro-f1", "macro f1", "f1-score", "f1 score", "f1", "f-measure"),
    "fpr": ("false positive rate", "false-positive rate", "fpr"),
    "fnr": ("false negative rate", "false-negative rate", "fnr"),
    "auc": ("auc-roc", "roc-auc", "auc"),
    "latency": (
        "prediction latency",
        "inference latency",
        "inference time",
        "processing latency",
        "response latency",
        "response time",
        "assistance delay",
        "latency",
        "delay",
    ),
    "lod": ("limit of detection", "detection limit", "lod"),
    "throughput": ("throughput",),
    "efficiency": ("efficiency",),
    "error_rate": ("error rate", "error-rate"),
    "memory": ("peak inference memory", "peak memory", "memory footprint", "memory usage", "memory", "ram"),
    "disk_storage": ("disk storage", "disk size", "disk footprint", "storage size", "disk storage", "disk", "storage"),
    "cost": ("hardware cost", "unit cost", "cost"),
    "power": ("electrical power", "power consumption"),
    "distance": ("average route distance", "route distance", "distance"),
    "feasible_solutions": ("feasible solution rate", "feasible solutions", "feasible solution percentage"),
    "optimality_gap": ("optimality gap",),
    "execution_time": ("execution time",),
}

# Metrics whose natural unit is a percentage when no explicit unit is present.
PERCENT_METRICS = {
    "accuracy",
    "precision",
    "recall",
    "sensitivity",
    "specificity",
    "f1",
    "fpr",
    "fnr",
    "auc",
    "mape",
    "error_rate",
    "efficiency",
}

# Metrics whose natural unit is milliseconds when no explicit unit is present.
MS_METRICS = {"latency"}

# Metrics whose natural unit is a storage size when no explicit unit is present.
MEMORY_METRICS = {"memory", "disk_storage"}

UNIT_ALIASES: dict[str, str] = {
    "percentage points": "percentage points",
    "percentage point": "percentage points",
    "volumetric percentage points": "volumetric percentage points",
    "volumetric percentage point": "volumetric percentage points",
    "pp": "percentage points",
    "kw": "kW",
    "kwh": "kWh",
    "mw": "MW",
    "w": "W",
    "ms": "ms",
    "s": "s",
    "sec": "s",
    "seconds": "s",
    "milliseconds": "ms",
    "millisecond": "ms",
    "₹": "INR",
    "inr": "INR",
    "usd": "USD",
    "min": "min",
    "minutes": "min",
    "h": "h",
    "hours": "h",
    "%": "%",
    "percent": "%",
    "mg/l": "mg/L",
    "mg/min": "mg/min",
    "ppm": "ppm",
    "ntu": "NTU",
    "mm": "mm",
    "cm": "cm",
    "m": "m",
    "km": "km",
    "kilometers": "km",
    "kilometer": "km",
    "tb": "TB",
    "gb": "GB",
    "mb": "MB",
    "kb": "KB",
    "fps": "fps",
}

_NUMBER = r"[-+]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
_UNIT = (
    r"(?:(?:volumetric\s+)?percentage\s+points?|milliseconds?|seconds?|minutes?|hours?|kWh|kW|MW|mg/min|mg/L|"
    r"kilometers?|ppm|NTU|percent|USD|INR|TB|GB|MB|KB|fps|ms|sec|min|mm|cm|km|pp|W|s|h|%)"
    r"(?![A-Za-z])"
)
_METRIC_ALT = "|".join(
    re.escape(alias)
    for aliases in METRIC_ALIASES.values()
    for alias in aliases
)

_STATUS_RE = re.compile(r"\b(final(?:ized|ised)?|preliminary|initial|interim|best|baseline)\b", re.I)
_KNOWN_MODEL_RE = re.compile(
    r"\b((?:Hybrid\s+)?[A-Z][A-Z0-9]+(?:-[A-Z][A-Z0-9]+)+|Hybrid CNN-GRU|CNN-GRU|Gradient Boosting|Logistic Regression|Threshold-based|Signature-based|"
    r"Random Forest|LSTM|CNN|RNN|GRU|Transformer|SVM|XGBoost|BERT|ResNet|3D-CNN|MLP)\b",
    re.I,
)
_GENERIC_MODEL_RE = re.compile(
    r"\b(?:the\s+)?(?:final(?:ized|ised)?\s+)?"
    r"([A-Z][A-Za-z0-9]*(?:[-\s][A-Z][A-Za-z0-9]*){0,3})\s+"
    r"(?:model|detector|classifier|sensor|method|framework|network|algorithm|approach)\b"
)
_ACTOR_MODEL_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*){0,3})\s+"
    r"(?:achieved|recorded|reported|reached|obtained|showed|demonstrated)\b"
)
_LOWER_MODEL_RE = re.compile(
    r"\b([a-z]+-[a-z]+)\s+(?:detector|model|classifier|sensor|method|framework|network|algorithm|approach)\b"
)
_RELATIVE_RE = re.compile(
    r"\b(reduction|improvement|increase|decrease|gain|drop|lower|higher|"
    r"percentage points?|pp)\b",
    re.I,
)
_PARAM_RE = re.compile(
    r"\b(epochs?|batch size|learning rate|dropout|weight decay|seed|"
    r"hidden units?|layers?|parameters?|attributes?|features?)\b",
    re.I,
)
_DATASET_RE = re.compile(
    r"\b(observations?|samples?|records?|rows?|flows?|images?|participants?|"
    r"training (?:set|data)|test (?:set|data)|validation (?:set|data)|"
    r"cleaned|initial|raw)\b",
    re.I,
)
_FORMULA_RE = re.compile(r"(?:=|≈|\\sqrt|sqrt\s*\(|∑|\\sum|\\frac)", re.I)

_TARGET_RE = re.compile(
    r"(false positive rate|false-positive rate|fpr|false negative rate|false-negative rate|fnr|"
    r"average route distance|route distance|feasible solution rate|error rate|error|rmse|mae|latency|accuracy|sensitivity|specificity|precision|recall|f1)",
    re.I,
)

_AFTER_VERB = (
    r"(?:of|was|were|is|are|:|=|achieved|reached|at|around|approximately|about|~|"
    r"improved\s+to|increased\s+to|reduced\s+to|decreased\s+to|dropped\s+to|rose\s+to|fell\s+to|"
    r"to|recorded|measured|scored|obtained|stood\s+at|score\s+of|value\s+of|result\s+of)"
)
_ALLOWED_TAIL = re.compile(
    r"^(?:%|ms|s|sec|seconds|min|minutes|h|hours|kw|kwh|mw|w|mb|gb|kb|tb|ppm|ntu|"
    r"mg/l|mg/min|mm|cm|km|usd|inr|fps|percentage\s+points?|pp)?$",
    re.I,
)
_QUALIFIER_TAIL = {
    "macro",
    "average",
    "mean",
    "final",
    "relative",
    "of",
    "the",
    "a",
    "an",
    "approximately",
    "about",
    "overall",
    "best",
    "selected",
}


@dataclass
class EvidenceRecord:
    evidence_id: str
    kind: str  # metric | parameter | dataset_count | relative_change | reference_year
    metric: str
    value: float | None
    value_text: str
    unit: str
    status: str  # final | preliminary | baseline | unspecified
    model: str
    source_block_id: str
    table_row: int | None
    table_col: int | None
    context: str
    confidence: float
    conflict: bool = False
    change_type: str = ""  # absolute | relative (for change evidence)
    unit_explicit: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _canonical_metric(alias: str) -> str:
    low = alias.lower().strip()
    for metric, aliases in METRIC_ALIASES.items():
        if low in aliases:
            return metric
    return low


def _canonical_unit(raw: str | None) -> str:
    if not raw:
        return ""
    return UNIT_ALIASES.get(raw.strip().lower(), raw.strip())


def _sentence_bounds(text: str, pos: int) -> tuple[int, int]:
    """Return the sentence span containing *pos* (semicolons count as breaks)."""
    start = 0
    for match in re.finditer(r"[.!?;]\s+", text or ""):
        if match.end() <= pos:
            start = match.end()
        else:
            return start, match.start() + 1
    return start, len(text or "")


def _sentence_at(text: str, pos: int) -> str:
    start, end = _sentence_bounds(text, pos)
    return (text or "")[start:end]


def _status(text: str) -> str:
    match = _STATUS_RE.search(text or "")
    if not match:
        return "unspecified"
    value = match.group(1).lower()
    if value in {"preliminary", "initial", "interim"}:
        return "preliminary"
    if value.startswith("final"):
        return "final"
    return value


def _status_for(text: str, pos: int) -> str:
    """Resolve status inside the sentence containing *pos*.

    A value that appears before "the final model" in a "relative to ..." clause
    describes the baseline, not the final configuration; values after "final"
    belong to the final configuration.
    """
    sentence = _sentence_at(text, pos)
    low = sentence.lower()
    local = max(0, pos - _sentence_bounds(text, pos)[0])
    final_match = re.search(r"\bfinal(?:ized|ised)?\b", low)
    if final_match:
        final_pos = final_match.start()
        if local < final_pos and re.search(
            r"\b(relative to|compared with|compared to|baseline)\b", low
        ):
            return "baseline"
        if local >= final_pos:
            return "final"
    return _status(sentence)


def _model(text: str) -> str:
    for regex in (_GENERIC_MODEL_RE, _KNOWN_MODEL_RE, _ACTOR_MODEL_RE, _LOWER_MODEL_RE):
        match = regex.search(text or "")
        if not match:
            continue
        value = match.group(1).strip()
        value = re.sub(r"^(?:the|a|an)\b\s*", "", value, flags=re.I).strip()
        value = re.sub(r"^(?:final(?:ized|ised)?)\b\s*", "", value, flags=re.I).strip()
        if not value:
            continue
        if value.lower() in {
            "model",
            "detector",
            "classifier",
            "sensor",
            "method",
            "framework",
            "network",
            "algorithm",
            "approach",
        }:
            continue
        return value
    return ""


def _number(value: str) -> float | None:
    try:
        return float(value.replace(",", ""))
    except (TypeError, ValueError):
        return None


def _looks_like_year(value: float, context: str) -> bool:
    return 1900 <= value <= 2099 and bool(re.search(r"\b(19|20)\d{2}\b", context))


_NON_METRIC_TAIL_NOUN = re.compile(
    r"^\s*(?:epochs?|batch(?:es)?|iterations?|layers?|hidden\s+units?|trees?|estimators?|"
    r"folds?|samples?|observations?|records?|rows?|flows?|images?|patients?|subjects?|"
    r"participants?|trials?|clusters?|classes?|features?|attributes?|steps?|shots?|"
    r"intersections?|sites?|plots?|corridors?|nodes?|days?|weeks?|months?|years?)\b",
    re.I,
)


def _after_value(segment: str):
    match = re.match(
        rf"\s*(?:{_AFTER_VERB}\s*)?(?:₹\s*)?({_NUMBER})\s*({_UNIT})?",
        segment or "",
        re.I,
    )
    if not match:
        return None
    if not match.group(2) and _NON_METRIC_TAIL_NOUN.match((segment or "")[match.end():]):
        return None
    return match


_SKIP_MODIFIERS = {
    "and", "or", "but", "vs", "versus", "than", "with", "from", "while",
    "into", "over", "under", "for", "at", "by", "on", "to", "in", "as",
}


def _before_value(segment: str):
    matches = list(re.finditer(rf"({_NUMBER})\s*({_UNIT})?", segment or "", re.I))
    for match in reversed(matches):
        tail = (segment or "")[match.end():].strip().lower()
        if (
            not tail
            or _ALLOWED_TAIL.fullmatch(tail)
            or tail in _QUALIFIER_TAIL
            or (match.group(2) and re.fullmatch(r"[a-z]{3,20}", tail) and tail not in _SKIP_MODIFIERS)
        ):
            return match
    return None


def _infer_unit(metric: str, value: float, explicit: str | None) -> str:
    unit = _canonical_unit(explicit)
    if unit:
        return unit
    if metric in PERCENT_METRICS:
        # 0.96 in a table is a proportion, not 0.96%.
        return "%" if value > 1.0 else ""
    if metric in MS_METRICS:
        return "ms"
    if metric in MEMORY_METRICS:
        return "MB"
    return ""


def _extract_metric_from_text(text: str, block_id: str, base_index: int) -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    low = (text or "").lower()
    if not low.strip():
        return records

    # Formula blocks are not measured evidence.
    if _FORMULA_RE.search(text) and not re.search(r"\b(?:achieved|reached|was|is|of)\b", low):
        return records

    for metric, aliases in METRIC_ALIASES.items():
        for alias in aliases:
            # Word-boundary matching prevents "mse" from matching inside "rmse".
            alias_re = re.compile(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])")
            for match in alias_re.finditer(low):
                start, end = match.span()
                sent_start, sent_end = _sentence_bounds(text, start)
                sentence = text[sent_start:sent_end]
                after_segment = text[end:sent_end]
                before_segment = text[sent_start:start]

                after_cand = _after_value(after_segment)
                before_cand = _before_value(before_segment)
                if before_cand and before_cand.group(2) and (not after_cand or not after_cand.group(2)):
                    chosen = before_cand
                else:
                    chosen = after_cand or before_cand
                if not chosen:
                    continue
                value_text = chosen.group(1)
                value = _number(value_text)
                if value is None:
                    continue
                if _looks_like_year(value, sentence):
                    continue
                unit = _infer_unit(metric, value, chosen.group(2))

                records.append(
                    EvidenceRecord(
                        evidence_id=f"E{base_index + len(records) + 1}",
                        kind="metric",
                        metric=metric,
                        value=value,
                        value_text=value_text,
                        unit=unit,
                        status=_status_for(text, start),
                        model=_model(sentence),
                        source_block_id=block_id,
                        table_row=None,
                        table_col=None,
                        context=sentence.strip(),
                        confidence=0.9,
                        unit_explicit=bool(_canonical_unit(chosen.group(2))),
                    )
                )
    return records


def _metric_from_header(cell: str) -> str:
    low = cell.lower()
    for metric, aliases in METRIC_ALIASES.items():
        for alias in aliases:
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                return metric
    # Unknown scientific measures are discovered from the document, not a global registry.
    label = re.sub(r"\s*\([^)]*\)\s*$", "", cell).strip().lower()
    if label and re.fullmatch(r"[\w][\w /-]{1,100}", label) and label not in _MODEL_HEADERS:
        return re.sub(r"[ /-]+", "_", label)
    return ""


_MODEL_HEADERS = {
    "model",
    "method",
    "approach",
    "algorithm",
    "architecture",
    "detector",
    "classifier",
    "decoder",
    "sensor",
    "system",
    "treatment",
    "chemistry",
    "variant",
    "configuration",
    "scheme",
    "protocol",
    "pipeline",
    "candidate",
    "agent",
    "encoder",
}


def _table_records(block: dict, base_index: int) -> list[EvidenceRecord]:
    rows = block.get("table_cells") or block.get("rows")
    if not isinstance(rows, list) or len(rows) < 2:
        # Markdown / pipe tables may reach SDI as text without explicit cells.
        pipe_lines = [
            line.strip() for line in str(block.get("text") or "").splitlines()
            if line.strip().startswith("|") and line.count("|") >= 2
        ]
        parsed = []
        for line in pipe_lines:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if cells and not all(re.fullmatch(r":?-{3,}:?", c or "") for c in cells):
                parsed.append(cells)
        rows = parsed
    if not isinstance(rows, list) or len(rows) < 2:
        return []
    header = [str(c).strip() for c in rows[0]]
    header_low = [h.lower() for h in header]
    records: list[EvidenceRecord] = []

    # Case 1: generic "Metric | Value" table.
    metric_col = next((i for i, h in enumerate(header_low) if h in {"metric", "measure", "measurement", "name"}), None)
    value_col = next((i for i, h in enumerate(header_low) if h in {"value", "result", "score", "measurement"}), None)
    if metric_col is not None and value_col is not None:
        for r_idx, row in enumerate(rows[1:], start=1):
            if not isinstance(row, list) or max(metric_col, value_col) >= len(row):
                continue
            metric = _canonical_metric(str(row[metric_col]).strip())
            if not metric or metric in _MODEL_HEADERS:
                continue
            value_text = str(row[value_col]).strip()
            number_match = re.search(_NUMBER, value_text)
            if not number_match:
                continue
            value = _number(number_match.group(0))
            if value is None:
                continue
            unit_match = re.search(_UNIT, value_text, re.I)
            unit = _infer_unit(metric, value, unit_match.group(0) if unit_match else None)
            records.append(EvidenceRecord(
                evidence_id=f"E{base_index + len(records) + 1}", kind="metric", metric=metric,
                value=value, value_text=number_match.group(0), unit=unit,
                status="unspecified", model=str(row[0]).strip() if header_low[0] in _MODEL_HEADERS else _model(" | ".join(str(c) for c in row)),
                source_block_id=str(block.get("id") or ""), table_row=r_idx, table_col=value_col,
                context=" | ".join(str(c) for c in row), confidence=0.95,
                unit_explicit=bool(unit_match and _canonical_unit(unit_match.group(0))),
            ))
        return records

    # Case 2: wide table whose header cells are metric names (Precision, Recall,
    # F1 Score, RMSE (kW), ...). Each metric column is read independently.
    metric_cols: list[tuple[int, str, str]] = []
    for i, cell in enumerate(header):
        metric = _metric_from_header(cell)
        if not metric:
            continue
        unit_match = re.search(r"\(([^)]+)\)", cell)
        unit = _canonical_unit(unit_match.group(1)) if unit_match else ""
        metric_cols.append((i, metric, unit))
    for r_idx, row in enumerate(rows[1:], start=1):
        if not isinstance(row, list):
            continue
        for col, metric, header_unit in metric_cols:
            if col >= len(row):
                continue
            value_text = str(row[col]).strip()
            number_match = re.search(_NUMBER, value_text)
            if not number_match:
                continue
            value = _number(number_match.group(0))
            if value is None:
                continue
            unit = header_unit
            if not unit:
                unit_match = re.search(_UNIT, value_text, re.I)
                unit = _canonical_unit(unit_match.group(0)) if unit_match else ""
            explicit_unit = bool(unit)
            if not unit:
                unit = _infer_unit(metric, value, None)
            records.append(EvidenceRecord(
                evidence_id=f"E{base_index + len(records) + 1}", kind="metric", metric=metric,
                value=value, value_text=number_match.group(0), unit=unit,
                status="unspecified", model=str(row[0]).strip() if header_low[0] in _MODEL_HEADERS else _model(" | ".join(str(c) for c in row)),
                source_block_id=str(block.get("id") or ""), table_row=r_idx, table_col=col,
                context=" | ".join(str(c) for c in row), confidence=0.95,
                unit_explicit=explicit_unit,
            ))
    return records


def _canonical_target(raw: str | None, sentence: str) -> str:
    value = (raw or "").strip().lower()
    if not value:
        match = _TARGET_RE.search(sentence or "")
        value = match.group(1).lower() if match else "error"
    if "false positive" in value or value == "fpr":
        return "fpr"
    if "false negative" in value or value == "fnr":
        return "fnr"
    if value in {"error rate", "error-rate"}:
        return "error_rate"
    return value.replace(" ", "_")


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    """Split on sentence punctuation followed by whitespace so decimals such as
    ``4.6`` are never treated as sentence boundaries."""
    spans: list[tuple[int, int]] = []
    start = 0
    for match in re.finditer(r"[.!?;]\s+", text or ""):
        spans.append((start, match.start() + 1))
        start = match.end()
    spans.append((start, len(text or "")))
    return spans


def _relative_change_records(text: str, block_id: str, base_index: int) -> list[EvidenceRecord]:
    """Record explicit absolute and relative improvements.

    ``4.6 percentage points`` is an absolute change; ``71.9%`` is a relative
    change. They are kept as separate records so Ask can answer either question
    without conflating the two.
    """
    records: list[EvidenceRecord] = []
    text = text or ""
    for sent_start, sent_end in _sentence_spans(text):
        sentence = text[sent_start:sent_end]
        if not sentence.strip():
            continue
        sent_offset = sent_start
        patterns: list[tuple[re.Pattern, str]] = [
            # "reduced the false positive rate by 4.6 percentage points"
            (
                re.compile(
                    r"(?:reduced|decreased|lowered|improved|increased|raised)\s+(?:the\s+)?"
                    r"(?:classification\s+)?(false positive rate|false-positive rate|fpr|false negative rate|"
                    r"false-negative rate|fnr|average route distance|route distance|feasible solution rate|error rate|error|rmse|mae|latency|accuracy|sensitivity|specificity|precision|recall|f1)"
                    r"\s+by\s+(\d+(?:\.\d+)?)\s*(" + _UNIT + r")",
                    re.I,
                ),
                "verb_by",
            ),
            # "4.6 percentage points absolute reduction in FPR"
            (
                re.compile(
                    r"(\d+(?:\.\d+)?)\s*(percentage points?|pp)\s+(?:absolute\s+)?"
                    r"(?:reduction|decrease|drop|improvement|increase)\s+(?:in|of)\s+(?:the\s+)?"
                    r"(false positive rate|false-positive rate|fpr|false negative rate|false-negative rate|fnr|"
                    r"average route distance|route distance|feasible solution rate|error rate|error|rmse|mae|latency|accuracy|sensitivity|specificity|precision|recall|f1)",
                    re.I,
                ),
                "value_pp_target",
            ),
            # "a relative reduction of 71.9%"
            (
                re.compile(
                    r"(?:a\s+)?relative\s+(?:reduction|decrease|drop|improvement|increase)\s+(?:of|in)\s+"
                    r"(?:the\s+)?(false positive rate|false-positive rate|fpr|false negative rate|false-negative rate|fnr|"
                    r"average route distance|route distance|feasible solution rate|error rate|error|rmse|mae|latency|accuracy|sensitivity|specificity|precision|recall|f1)?"
                    r"\s*(?:was|of|:)?\s*(?:approximately|about)?\s*(\d+(?:\.\d+)?)\s*%",
                    re.I,
                ),
                "relative_of",
            ),
            # "23.8% relative error reduction"
            (
                re.compile(
                    r"(\d+(?:\.\d+)?)\s*%\s+(?:relative\s+)?"
                    r"(false positive rate|false-positive rate|fpr|false negative rate|false-negative rate|fnr|"
                    r"average route distance|route distance|feasible solution rate|error rate|error|rmse|mae|latency|accuracy|sensitivity|specificity|precision|recall|f1)"
                    r"\s+(?:reduction|decrease|drop|improvement|increase)",
                    re.I,
                ),
                "value_pct_target",
            ),
            # "relative error reduction was 23.8%"
            (
                re.compile(
                    r"(?:relative\s+)?(false positive rate|false-positive rate|fpr|false negative rate|false-negative rate|fnr|"
                    r"average route distance|route distance|feasible solution rate|error rate|error|rmse|mae|latency|accuracy|sensitivity|specificity|precision|recall|f1)"
                    r"\s+(?:reduction|decrease|drop|improvement|increase)\s+(?:was|of|:)?\s*(\d+(?:\.\d+)?)\s*%",
                    re.I,
                ),
                "target_was_pct",
            ),
            # "71.9% relative reduction in FPR"
            (
                re.compile(
                    r"(\d+(?:\.\d+)?)\s*%\s+(?:relative\s+)?(?:reduction|decrease|drop|improvement|increase)"
                    r"\s+(?:in|of)\s+(?:the\s+)?"
                    r"(false positive rate|false-positive rate|fpr|false negative rate|false-negative rate|fnr|"
                    r"average route distance|route distance|feasible solution rate|error rate|error|rmse|mae|latency|accuracy|sensitivity|specificity|precision|recall|f1)",
                    re.I,
                ),
                "value_pct_generic",
            ),
        ]
        for pattern, kind in patterns:
            for match in pattern.finditer(sentence):
                groups = match.groups()
                if kind == "verb_by":
                    target_raw, value_text, unit_raw = groups[0], groups[1], groups[2]
                elif kind == "value_pp_target":
                    value_text, unit_raw, target_raw = groups[0], groups[1], groups[2]
                elif kind == "relative_of":
                    target_raw, value_text = groups[0], groups[1]
                    unit_raw = "%"
                elif kind == "value_pct_target":
                    value_text, target_raw = groups[0], groups[1]
                    unit_raw = "%"
                elif kind == "target_was_pct":
                    target_raw, value_text = groups[0], groups[1]
                    unit_raw = "%"
                else:
                    value_text, target_raw = groups[0], groups[1]
                    unit_raw = "%"
                value = _number(value_text)
                if value is None:
                    continue
                unit = _canonical_unit(unit_raw)
                change_type = "relative" if unit == "%" else "absolute"
                target = _canonical_target(target_raw, sentence)
                direction = re.search(
                    r"(reduction|decrease|drop|improvement|increase|reduced|lowered|decreased|improved|raised)",
                    match.group(0),
                    re.I,
                )
                direction_word = direction.group(1).lower() if direction else "change"
                if direction_word in {"reduction", "decrease", "drop", "reduced", "lowered", "decreased"}:
                    metric = f"{change_type}_{target}_reduction"
                else:
                    metric = f"{change_type}_{target}_change"
                records.append(
                    EvidenceRecord(
                        evidence_id=f"E{base_index + len(records) + 1}",
                        kind="relative_change",
                        metric=metric,
                        value=value,
                        value_text=value_text,
                        unit=unit,
                        status=_status_for(text, sent_offset + match.start()),
                        model="" if re.search(r"\b(?:relative to|compared with|compared to)\b", sentence, re.I) else _model(sentence),
                        source_block_id=block_id,
                        table_row=None,
                        table_col=None,
                        context=match.group(0),
                        confidence=0.9,
                        change_type=change_type,
                    )
                )
    return records


def _parameter_records(text: str, block_id: str, base_index: int) -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    text = text or ""

    def add(
        metric: str,
        value: float | None,
        value_text: str,
        match_start: int,
        context: str,
        unit: str = "",
        kind: str = "parameter",
        status: str | None = None,
    ) -> None:
        records.append(
            EvidenceRecord(
                evidence_id=f"E{base_index + len(records) + 1}",
                kind=kind,
                metric=metric,
                value=value,
                value_text=value_text,
                unit=unit,
                status=status if status is not None else _status_for(text, match_start),
                model=_model(_sentence_at(text, match_start)),
                source_block_id=block_id,
                table_row=None,
                table_col=None,
                context=context,
                confidence=0.85,
            )
        )

    for match in re.finditer(r"\b(\d+(?:\.\d+)?)\s+epochs?\b", text, re.I):
        value = _number(match.group(1))
        if value is not None:
            add("epochs", value, match.group(1), match.start(), _sentence_at(text, match.start()))

    for match in re.finditer(r"\bepochs?\s*[:=]\s*(\d+(?:\.\d+)?)\b", text, re.I):
        add("epochs", float(match.group(1)), match.group(1), match.start(), match.group(0))

    for match in re.finditer(r"\boptimizer\s*(?:[:=]|was|is)\s*([A-Za-z][A-Za-z0-9+_-]{0,40})\b", text, re.I):
        add("optimizer", None, match.group(1), match.start(), match.group(0))

    for match in re.finditer(r"\b(\d+)\s+(?:[\w-]+\s+){0,3}(?:decision )?trees\b", text, re.I):
        value = _number(match.group(1))
        if value is not None:
            add("trees", value, match.group(1), match.start(), match.group(0))

    for match in re.finditer(r"\b(\d+)\s*[- ]?minutes?\s+interval\b", text, re.I):
        value = _number(match.group(1))
        if value is not None:
            add("sampling_interval", value, match.group(1), match.start(), match.group(0), unit="min")

    for match in re.finditer(r"\bbatch size\s*(?:of|=|:)?\s*(\d+)\b", text, re.I):
        value = _number(match.group(1))
        if value is not None:
            add("batch_size", value, match.group(1), match.start(), match.group(0))

    for match in re.finditer(r"\blearning rate\s*(?:of|=|:)?\s*([0-9.eE+-]+)\b", text, re.I):
        value = _number(match.group(1))
        if value is not None:
            add("learning_rate", value, match.group(1), match.start(), match.group(0))

    for match in re.finditer(r"\bdropout(?: probability| rate)?\s+(?:of\s+)?(" + _NUMBER + r")", text, re.I):
        value = _number(match.group(1))
        if value is not None:
            add("dropout", value, match.group(1), match.start(), match.group(0))

    # Dataset counts keep the source noun (flows, samples, observations, ...).
    for match in re.finditer(
        r"(?<![\d.])\b(\d[\d,]*)\s+(?:[A-Za-z][\w-]*\s+){0,3}(observations?|samples?|records?|rows?|flows?)\b",
        text,
        re.I,
    ):
        value = _number(match.group(1))
        if value is None:
            continue
        noun = match.group(2).lower()
        if not noun.endswith("s"):
            noun += "s"
        before = text[max(0, match.start() - 80):match.start()]
        after = text[match.end():match.end() + 50]
        qualifier = ""
        if re.search(r"\bremained\b", after, re.I) or re.search(
            r"\b(?:cleaned|after removing|after filtering|following the removal)\b", before, re.I
        ):
            qualifier = "cleaned"
        elif re.search(r"\b(?:excluding|excluded|removing|removed)\b", before, re.I):
            qualifier = "excluded"
        elif re.search(r"\b(?:initial|raw|original)\b", before, re.I):
            qualifier = "initial"
        metric = f"{qualifier}_{noun}" if qualifier else noun
        add(metric, value, match.group(1), match.start(), match.group(0), kind="dataset_count", status="unspecified")

    # Feature/attribute counts: qualifier may precede or follow the number.
    for match in re.finditer(r"\b(\d+)\s+(final |initial |selected |raw |input )?(?:attributes|features)\b", text, re.I):
        value = _number(match.group(1))
        if value is None:
            continue
        qualifier = (match.group(2) or "").strip().lower()
        if qualifier == "input":
            qualifier = ""
        if not qualifier:
            before = text[max(_sentence_bounds(text, match.start())[0], match.start() - 80):match.start()]
            if re.search(r"\b(?:initial|raw|original)\b", before, re.I):
                qualifier = "initial"
            elif re.search(r"\b(?:final(?:ized|ised)?|selected)\b", before, re.I):
                qualifier = "final"
            elif re.search(r"\bpreliminary\b", _sentence_at(text, match.start()), re.I):
                qualifier = "preliminary"
        metric = f"{qualifier}_attributes" if qualifier else "attributes"
        add(metric, value, match.group(1), match.start(), match.group(0), status="unspecified")

    return records


def build_evidence_index(blocks: list[dict]) -> list[dict]:
    """Build a deterministic evidence index from source blocks."""
    records: list[EvidenceRecord] = []
    for block in blocks or []:
        if (not isinstance(block, dict) or is_generated_evidence(block)
                or block.get("source_only") or block.get("review_kind") == "administrative"):
            continue
        bid = str(block.get("id") or "")
        if not bid:
            continue
        ctype = str(block.get("content_type") or "paragraph")
        if ctype in {"reference", "references", "page_header", "page_footer", "publication_metadata"}:
            continue
        text = str(block.get("text") or "")
        table_records = _table_records(block, len(records))
        records.extend(table_records)
        if ctype == "equation":
            continue
        if table_records:
            # Structured table evidence already carries row/column provenance;
            # do not re-parse the same cells as free text.
            continue
        records.extend(_extract_metric_from_text(text, bid, len(records)))
        records.extend(_relative_change_records(text, bid, len(records)))
        records.extend(_parameter_records(text, bid, len(records)))

    # Deduplicate overlapping alias matches (e.g. "inference latency" + "latency").
    deduped: list[EvidenceRecord] = []
    seen_keys: set[tuple] = set()
    for record in records:
        key = (
            record.kind,
            record.metric,
            record.value if record.value is not None else record.value_text,
            record.source_block_id,
            record.table_row,
            record.table_col,
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(record)
    records = deduped

    # Resolve identity from explicit subject statements, never metric counts.
    table_models = {r.model for r in records if r.table_row is not None and r.model}
    identities = {}
    for block in blocks or []:
        if not isinstance(block, dict) or not block.get("id"):
            continue
        if block.get("content_type") in {"reference", "references", "table", "equation"}:
            continue
        text = str(block.get("text") or "")
        for model in sorted(table_models, key=len, reverse=True):
            pattern = r"\b(?:final(?:ized|ised)?|proposed)\s+(?:the\s+)?" + re.escape(model) + r"(?!\w)"
            match = re.search(pattern, text, re.I)
            if match:
                identities.setdefault(model, (str(block["id"]), _sentence_at(text, match.start())))
    identity = next(iter(identities)) if len(identities) == 1 else ""
    for model, (bid, context) in identities.items():
        records.append(EvidenceRecord("", "experiment_identity", "final_model", None, model, "", "final", model, bid, None, None, context, 1.0))
    for record in records:
        if record.kind != "metric":
            continue
        if record.table_row is not None:
            if identity and record.model == identity:
                record.status = "final"
            continue
        # A comparison target is not the subject of the final experiment.
        subject = re.split(r"\b(?:compared with|compared to|relative to|versus|whereas)\b", record.context, maxsplit=1, flags=re.I)[0]
        named = [m for m in table_models if re.search(r"(?<!\w)" + re.escape(m) + r"(?!\w)", subject, re.I)]
        if len(named) == 1:
            record.model = named[0]
        elif record.status == "final":
            record.model = identity
        if record.status == "final" and identity and record.model != identity:
            record.status = "unspecified"
    for record in records:
        if record.kind == "relative_change" and record.status == "final":
            record.model = identity

    for i, record in enumerate(records, 1):
        record.evidence_id = f"E{i}"

    # Mark conflicting metric values (same metric, model and status, different values).
    by_key: dict[tuple[str, str, str], list[EvidenceRecord]] = {}
    for record in records:
        if record.kind != "metric":
            continue
        by_key.setdefault((record.metric, record.model.lower(), record.status), []).append(record)
    for group in by_key.values():
        values = {round(r.value, 6) for r in group if r.value is not None}
        if len(values) > 1:
            for record in group:
                record.conflict = True

    return [record.to_dict() for record in records]


def requested_metrics(question: str) -> list[str]:
    q = (question or "").lower()
    found: list[tuple[int, str]] = []
    for metric, aliases in METRIC_ALIASES.items():
        positions = []
        for alias in aliases:
            match = re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", q)
            if match:
                positions.append(match.start())
        if positions:
            found.append((min(positions), metric))
    return [metric for _, metric in sorted(found)]


def _status_filter(question: str) -> str | None:
    q = (question or "").lower()
    if re.search(r"\bpreliminary\b|\binitial\b|\binterim\b", q):
        return "preliminary"
    if re.search(r"\bfinal(?:ized|ised)?\b", q):
        return "final"
    if re.search(r"\bbaseline\b", q):
        return "baseline"
    return None


def _resolve_final_model(evidence: list[dict]) -> str | None:
    identities = {str(r.get("model") or "").lower() for r in evidence if r.get("kind") == "experiment_identity" and r.get("model")}
    return next(iter(identities)) if len(identities) == 1 else None


def _requested_models(question: str, evidence: list[dict]) -> list[str]:
    q = (question or "").lower()
    named = {str(r.get("model") or "").strip().lower() for r in evidence if r.get("model")}
    return sorted((m for m in named if re.search(rf"(?<!\w){re.escape(m)}(?!\w)", q)), key=lambda m: (-len(m), m))


def _rank(record: dict) -> tuple:
    status_rank = {"final": 3, "best": 3, "baseline": 1, "preliminary": 0, "unspecified": 2}
    return (
        1 if record.get("kind") == "metric" else 0,
        status_rank.get(str(record.get("status") or "unspecified"), 2),
        1 if record.get("table_row") is not None else 0,
        float(record.get("confidence") or 0.0),
    )


def _select_candidates(candidates: list[dict], question: str, metric: str) -> list[dict]:
    if not candidates:
        return []
    q = (question or "").lower()
    if re.search(r"\b(?:best|highest|lowest|shortest|longest|maximum|max|minimum|min)\b", q):
        choose_min = bool(re.search(r"\b(?:lowest|shortest|minimum|min)\b", q)) or (
            "best" in q and metric in {"rmse", "mae", "mse", "latency", "error_rate", "fpr", "fnr"}
        )
        # Do not compare unlike units or mix preliminary runs with table results.
        table = [r for r in candidates if r.get("table_row") is not None]
        candidates = table or candidates
        if len({r.get("unit") for r in candidates}) > 1:
            return []
        chosen = (min if choose_min else max)(candidates, key=lambda r: float(r.get("value") or 0))
        return [r for r in candidates if r.get("value") == chosen.get("value")]
    best_rank = max(_rank(r) for r in candidates)
    top = [r for r in candidates if _rank(r) == best_rank]
    # Preserve competing values instead of arbitrarily selecting one.
    distinct = {(r.get("model"), r.get("value"), r.get("unit")) for r in top}
    if len(distinct) == 1:
        return top[:1]
    return list({(r.get("model"), r.get("value"), r.get("unit")): r for r in top}.values())


def lookup_evidence(question: str, evidence: list[dict]) -> list[dict]:
    """Return evidence records that directly answer the question.

    Only explicit metric/parameter/count evidence is returned. The caller must
    still decide whether the evidence is sufficient.
    """
    q = (question or "").lower()
    wanted = requested_metrics(question)
    # Match document-discovered metric labels with whole-word boundaries.
    for metric in dict.fromkeys(str(r.get("metric") or "") for r in evidence if r.get("kind") == "metric"):
        label = metric.replace("_", " ")
        if metric not in wanted and label and re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", q):
            wanted.append(metric)
    status = _status_filter(question)
    matches: list[dict] = []

    final_model = _resolve_final_model(evidence)
    requested_models = _requested_models(question, evidence)
    if requested_models:
        model_filter = requested_models[0]
        # A named non-final model keeps its own result even when "final" is asked.
        apply_status = status if (status and model_filter == final_model) else None
    else:
        model_filter = final_model if status == "final" else None
        apply_status = status

    if not wanted and re.search(r"\b(?:which|what|identify|name)\b", q) and re.search(r"\b(?:final(?:ized|ised)?|proposed)\b", q) and re.search(r"\b(?:model|architecture|framework|algorithm)\b", q):
        return [r for r in evidence if r.get("kind") == "experiment_identity"] if final_model else []

    for metric in wanted:
        base = [r for r in evidence if r.get("metric") == metric and r.get("kind") == "metric"]
        candidates = list(base)
        if status == "final" and not requested_models and not final_model:
            explicit_final = [r for r in candidates if r.get("status") == "final" and r.get("table_row") is None]
            if explicit_final:
                candidates = explicit_final
            else:
                candidates = [r for r in candidates if not r.get("model") and r.get("table_row") is None]
        if model_filter:
            candidates = [r for r in candidates if str(r.get("model") or "").lower() == model_filter]
        if apply_status:
            filtered = [r for r in candidates if r.get("status") == apply_status]
            if filtered:
                candidates = filtered
            elif apply_status == "final":
                # Never claim a metric is missing when a valid table/text value
                # exists; prefer final, then unspecified, but never preliminary.
                candidates = [r for r in candidates if r.get("status") in {"final", "unspecified", "best"}]
            else:
                candidates = filtered
        if not candidates and status == "final" and not requested_models:
            candidates = [r for r in base if r.get("status") == "final" and not r.get("model")]
            if not candidates and metric == "disk_storage":
                unnamed = [r for r in base if not r.get("model") and r.get("status") == "unspecified"]
                if len({(r.get("value"), r.get("unit")) for r in unnamed}) == 1:
                    candidates = unnamed
        if candidates:
            matches.extend(_select_candidates(candidates, q, metric))

    if re.search(r"\b(?:relative|absolute|error reduction|improvement|improve|reduction|percentage points)\b", q):
        changes = [r for r in evidence if r.get("kind") == "relative_change"]
        if re.search(r"\b(?:absolute|percentage points?|pp)\b", q):
            changes = [r for r in changes if r.get("change_type") == "absolute" or r.get("unit") == "percentage points"]
        elif re.search(r"\brelative\b", q):
            changes = [r for r in changes if r.get("change_type") == "relative" or r.get("unit") == "%"]
        target_match = _TARGET_RE.search(q)
        if target_match:
            target = _canonical_target(target_match.group(1), q)
            targeted = [r for r in changes if target in str(r.get("metric") or "")]
            changes = targeted
        if re.search(r"\breduction|decrease|drop\b", q):
            reduced = [r for r in changes if "reduction" in str(r.get("metric") or "")]
            changes = reduced
        if re.search(r"\b(?:reduction|decrease|drop|improvement|increase|change)\b", q):
            # Never substitute a measured level for a requested delta.
            matches = [m for m in matches if m.get("kind") != "metric"]
        if changes:
            # A change question asks for the delta, not the absolute metric value.
            change_targets = {
                str(r.get("metric") or "").split("_")[1]
                for r in changes
                if len(str(r.get("metric") or "").split("_")) >= 3
            }
            matches = [
                m for m in matches
                if not (m.get("kind") == "metric" and str(m.get("metric") or "") in change_targets)
            ]
            matches.extend(sorted(changes, key=_rank, reverse=True)[:2])

    # Dataset counts / parameters asked explicitly.
    if re.search(r"\b(observations?|samples?|records?|rows?|flows?)\b", q):
        counts = [r for r in evidence if r.get("kind") == "dataset_count"]
        if counts:
            if re.search(r"\b(?:cleaned|cleaning|remained|remaining)\b", q):
                counts = [r for r in counts if str(r.get("metric") or "").startswith("cleaned_")]
            elif re.search(r"\b(?:initial|original|raw)\b", q):
                counts = [r for r in counts if str(r.get("metric") or "").startswith("initial_")]
            matches.extend(sorted(counts, key=lambda r: float(r.get("value") or 0), reverse=True)[:2])

    def _parameter(name: str, pattern: str, metric_names: tuple[str, ...] | None = None) -> None:
        if not re.search(pattern, q):
            return
        found = [r for r in evidence if r.get("metric") in (metric_names or (name,))]
        if not found:
            return
        if status:
            filtered = [r for r in found if r.get("status") == status]
            if filtered:
                found = filtered
            elif status == "final":
                found = [r for r in found if r.get("status") == "unspecified"]
            else:
                found = []
        if found:
            matches.append(max(found, key=_rank))

    _parameter("epochs", r"\bepochs?\b")
    _parameter("batch_size", r"\bbatch size\b")
    _parameter("learning_rate", r"\blearning rate\b")
    _parameter("dropout", r"\bdropout\b")
    _parameter("trees", r"\btrees\b")
    _parameter("sampling_interval", r"\b(?:sampling|recording) interval\b")
    if re.search(r"\battributes?\b|\bfeatures?\b", q):
        found = [
            r for r in evidence
            if r.get("metric") in {"final_attributes", "initial_attributes", "preliminary_attributes", "attributes"}
        ]
        if found:
            if re.search(r"\b(?:initial|raw|original)\b", q):
                found = [r for r in found if r.get("metric") == "initial_attributes"] or found
            elif re.search(r"\bpreliminary\b", q):
                found = [r for r in found if r.get("metric") == "preliminary_attributes"] or found
            else:
                found = [r for r in found if r.get("metric") == "final_attributes"] or found
            matches.append(max(found, key=_rank))

    # Deduplicate by evidence id.
    seen: set[str] = set()
    unique: list[dict] = []
    for record in matches:
        eid = str(record.get("evidence_id"))
        if eid in seen:
            continue
        seen.add(eid)
        unique.append(record)
    return unique


_LABELS = {
    "r2": "R²",
    "rmse": "RMSE",
    "mae": "MAE",
    "mse": "MSE",
    "mape": "MAPE",
    "f1": "F1",
    "fpr": "FPR",
    "fnr": "FNR",
    "auc": "AUC",
    "disk_storage": "disk storage",
}


def format_evidence_answer(records: list[dict]) -> str:
    """Compose a deterministic, evidence-grounded answer sentence."""
    if not records:
        return ""
    parts: list[str] = []
    for record in records:
        metric = str(record.get("metric") or "").replace("_", " ")
        value = str(record.get("value_text") or record.get("value") or "")
        unit = str(record.get("unit") or "")
        status = str(record.get("status") or "")
        model = str(record.get("model") or "")
        label = _LABELS.get(str(record.get("metric") or ""), metric)
        prefix = ""
        if status in {"final", "preliminary", "baseline"}:
            prefix = f"{status} "
        if model and model.lower() not in {"model", "system", "approach", "method"}:
            prefix = f"{prefix}{model} ".strip() + " "
        if record.get("kind") == "experiment_identity":
            parts.append(f"Final model: {model}")
        elif record.get("kind") == "relative_change":
            joined = f"{value}{unit}" if unit == "%" else f"{value} {unit}".strip()
            parts.append(f"{prefix}{joined} {metric}")
        elif record.get("kind") == "dataset_count":
            parts.append(f"{prefix}{value} {metric}")
        elif record.get("kind") == "parameter":
            parts.append(f"{prefix}{metric} {value}")
        else:
            joined = f"{value}{unit}" if unit == "%" else f"{value}{(' ' + unit) if unit else ''}"
            parts.append(f"{prefix}{label} {joined}".strip())
    # Preserve order but drop exact duplicates.
    deduped: list[str] = []
    for part in parts:
        if part not in deduped:
            deduped.append(part)
    return "Evidence found: " + "; ".join(deduped) + "."
