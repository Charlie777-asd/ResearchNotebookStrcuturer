"""
samples_library.py — Demonstration Sample Research Documents (TXT, DOCX, PDF)
with Ground-Truth Expected Section Mappings for Testing & Accuracy Evaluation.

All sample texts are fictional demonstration data created for testing
ResearchAI structuring, editing, and export workflows.
"""

from __future__ import annotations

import io
import os
from copy import deepcopy

try:
    from docx import Document as DocxDocument
    DOCX_OK = True
except ImportError:
    DOCX_OK = False

try:
    import fitz
    PDF_OK = True
except ImportError:
    PDF_OK = False


SAMPLES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")

SAMPLES: dict[str, dict] = {
    "smart_parking": {
        "id": "smart_parking",
        "title": "Smart Parking System Using Ultrasonic Sensors",
        "short_label": "Smart Parking System",
        "category": "Basic Research Notes",
        "badge": "Demo · Basic Notes",
        "is_sample": True,
        "template_id": "ieee",
        "description": "Structured research notes covering problem, sensor hardware, test measurements, and conclusion.",
        "sources": [
            {
                "filename": "smart_parking_notes.txt",
                "paragraphs": [
                    {
                        "text": "Abstract: This study presents an IoT-enabled smart parking monitoring prototype using HC-SR04 ultrasonic range sensors and ESP32 microcontrollers to report bay occupancy with 96.4% detection accuracy.",
                        "expected_section": "abstract",
                    },
                    {
                        "text": "Introduction: Urban commuters spend significant time searching for open parking spaces, contributing to avoidable traffic congestion and fuel consumption. Reliable slot-level sensing can guide drivers directly to available bays.",
                        "expected_section": "introduction",
                    },
                    {
                        "text": "Methodology: Each parking bay overhead bracket houses an HC-SR04 ultrasonic sensor wired to an ESP32 Wi-Fi microcontroller. Distance echoes sampled every 2 seconds trigger occupied status whenever ceiling-to-object clearance drops below 180 cm, publishing state updates over MQTT.",
                        "expected_section": "methodology",
                    },
                    {
                        "text": "Experimental Setup: We deployed 12 sensor nodes in a covered garage testbed over 14 consecutive days under daytime lighting and evening low-temperature conditions (14C to 29C).",
                        "expected_section": "experimental_setup",
                    },
                    {
                        "text": "Results: Across 1,450 logged vehicle entry and exit events, the prototype achieved 96.4% precision, 95.8% recall, and an average notification latency of 380 ms from bumper entry to dashboard update.",
                        "expected_section": "results",
                    },
                    {
                        "text": "Conclusion: In conclusion, low-cost ultrasonic nodes reliably detect indoor parking occupancy in real time. Future work will evaluate waterproof IP67 enclosures for outdoor lots.",
                        "expected_section": "conclusion",
                    },
                    {
                        "text": "[1] R. Gupta and L. Chen, 'Low-Power Parking Occupancy Detection,' IEEE Sensors Journal, vol. 21, pp. 412-420, 2023.\n[2] M. Al-Mansoor, 'MQTT Telemetry Patterns in Smart Cities,' Journal of Urban Computing, 2024.",
                        "expected_section": "references",
                    },
                ],
            }
        ],
    },
    "student_performance": {
        "id": "student_performance",
        "title": "Predictive Modeling of Undergraduate Student Performance",
        "short_label": "Student Performance Analysis",
        "category": "Shuffled Paragraphs",
        "badge": "Demo · Shuffled Order",
        "is_sample": True,
        "template_id": "apa",
        "description": "Intentionally shuffled research paragraphs without headings to test NLP reordering and classification.",
        "sources": [
            {
                "filename": "student_performance_shuffled.txt",
                "paragraphs": [
                    {
                        "text": "The gradient boosting classifier achieved 88.5% accuracy and an F1 score of 0.87 across 5-fold stratified cross-validation, outperforming the logistic regression baseline (79.2% accuracy) by 9.3 percentage points.",
                        "expected_section": "results",
                    },
                    {
                        "text": "Limitations of this retrospective analysis include single-institution enrollment bias and unmeasured external socioeconomic stressors that may limit generalizability across community colleges.",
                        "expected_section": "discussion",
                    },
                    {
                        "text": "In this study, we investigate whether early LMS engagement logs predict final semester pass/fail risk among 640 first-year engineering undergraduates without relying on demographic attributes.",
                        "expected_section": "abstract",
                    },
                    {
                        "text": "Prior work by Alvarez et al. (2022) and Kim (2023) demonstrated that assignment submission regularity correlates strongly with course completion, yet few studies isolated Week 1 to Week 4 behavioral features.",
                        "expected_section": "literature_review",
                    },
                    {
                        "text": "We extracted 14 anonymized activity features per student, imputed missing quiz latencies using training-fold medians, and trained regularized logistic regression and gradient boosted decision trees using scikit-learn.",
                        "expected_section": "methodology",
                    },
                    {
                        "text": "Overall results demonstrate that early behavioral engagement flags high-risk learners four weeks before midterm exams. Future work will test advisor outreach interventions in a randomized trial.",
                        "expected_section": "discussion",
                    },
                ],
            }
        ],
    },
    "water_quality": {
        "id": "water_quality",
        "title": "Continuous River Water Quality Sensor Trial",
        "short_label": "Water Quality Monitoring",
        "category": "Missing Sections",
        "badge": "Demo · Incomplete Draft",
        "is_sample": True,
        "template_id": "general",
        "description": "Contains methodology, measurements, and citations but omits Abstract, Literature Review, and Conclusion.",
        "sources": [
            {
                "filename": "water_quality_field_notes.txt",
                "paragraphs": [
                    {
                        "text": "1. Problem Motivation: Seasonal agricultural runoff introduces sudden turbidity and dissolved oxygen drops into municipal intake tributaries, creating treatment delays when grab samples are tested only weekly.",
                        "expected_section": "introduction",
                    },
                    {
                        "text": "2. Sampling Procedure: Triplicate optical turbidity probes and galvanic dissolved oxygen sensors were calibrated at 20C using 10 NTU formazin standard and submerged 0.6 m below the river surface at three bridge stations.",
                        "expected_section": "methodology",
                    },
                    {
                        "text": "3. Field Readings: Station A recorded mean turbidity of 18.4 NTU and dissolved oxygen of 6.9 mg/L; downstream Station C spiked to 64.2 NTU and dropped to 4.1 mg/L after heavy rainfall on Day 6.",
                        "expected_section": "results",
                    },
                    {
                        "text": "[1] World Health Organization, 'Guidelines for Drinking-Water Quality,' 4th ed., Geneva, 2022.\n[2] P. Rao et al., 'In-Situ Optical Turbidity Calibration,' Environmental Monitoring, vol. 14, 2024.",
                        "expected_section": "references",
                    },
                ],
            }
        ],
    },
    "literature_review": {
        "id": "literature_review",
        "title": "Transformer Compression for Edge Devices: A Multi-Source Survey",
        "short_label": "Edge Transformer Literature Review",
        "category": "Multiple Source Documents",
        "badge": "Demo · 3 Source Files",
        "is_sample": True,
        "template_id": "literature_review",
        "description": "Three separate source files (search protocol, thematic study notes, and synthesis gap analysis).",
        "sources": [
            {
                "filename": "source1_search_protocol.txt",
                "paragraphs": [
                    {
                        "text": "Search Strategy & Inclusion Criteria: We queried IEEE Xplore and ACM Digital Library for peer-reviewed papers published between 2021 and 2025 covering INT4/INT8 quantization and structured pruning on ARM Cortex hardware, retaining 34 primary studies after screening.",
                        "expected_section": "search_strategy",
                    },
                ],
            },
            {
                "filename": "source2_taxonomy_notes.txt",
                "paragraphs": [
                    {
                        "text": "Taxonomy of Compression Methods: Studies grouped naturally into post-training quantization (16 papers), structured attention head pruning (11 papers), and knowledge distillation (7 papers).",
                        "expected_section": "thematic_synthesis",
                    },
                    {
                        "text": "Thematic Synthesis: Post-training INT8 quantization preserved within 1.2% ImageNet/GLUE accuracy on average across reviewed papers, whereas unstructured pruning suffered poor speedups without sparse accelerator kernels (Patel et al., 2024; Lin, 2023).",
                        "expected_section": "thematic_synthesis",
                    },
                ],
            },
            {
                "filename": "source3_gaps_conclusion.txt",
                "paragraphs": [
                    {
                        "text": "Research Gaps: Only 4 of 34 surveyed studies measured sustained thermal throttling and battery energy per token on real microcontroller boards rather than desktop GPUs.",
                        "expected_section": "research_gaps",
                    },
                    {
                        "text": "Conclusion: Standardizing on-device latency and millijoules-per-inference reporting is essential for future edge-AI benchmarks.",
                        "expected_section": "conclusion",
                    },
                ],
            },
        ],
    },
    "technical_report": {
        "id": "technical_report",
        "title": "Campus Microgrid Inverter Telemetry Engineering Report",
        "short_label": "Technical Project Report",
        "category": "Headings, Tables & Metrics",
        "badge": "Demo · Headings + Tables",
        "is_sample": True,
        "template_id": "technical_report",
        "description": "Engineering report featuring executive summary, system architecture, benchmark table, risks, and recommendations.",
        "sources": [
            {
                "filename": "microgrid_engineering_report.txt",
                "paragraphs": [
                    {
                        "text": "Executive Summary: Replacing legacy polling inverters with edge Modbus-over-TLS gateways reduced telemetry drop rates from 4.8% to 0.3% and cut substation fault detection latency below 1.2 seconds.",
                        "expected_section": "executive_summary",
                    },
                    {
                        "text": "System Architecture: Three 250 kVA solar inverters stream voltage, reactive power, and harmonic distortion registers via RS-485 into dual industrial ARM gateways running time-series buffering into InfluxDB.",
                        "expected_section": "architecture",
                    },
                    {
                        "text": "Evaluation & Benchmarks:\n| Metric | Legacy Poller | New TLS Gateway | Change |\n|---|---|---|---|\n| Packet Drop Rate | 4.8% | 0.3% | -93.8% |\n| Alert Latency | 18.5 s | 1.1 s | 16.8x faster |\n| CPU Utilization | 62% | 19% | -43 pts |",
                        "expected_section": "evaluation",
                    },
                    {
                        "text": "Risks & Limitations: RS-485 bus termination failures in Conduit B remain a single point of hardware sensitivity during lightning surges.",
                        "expected_section": "risks_limitations",
                    },
                    {
                        "text": "Conclusion & Recommendations: Proceed with Campus Phase 2 rollout and add optical RS-485 surge isolators on all outdoor conduits.",
                        "expected_section": "conclusion",
                    },
                ],
            }
        ],
    },
}


def ensure_sample_files() -> None:
    """Materialize TXT, DOCX, and PDF demonstration files cleanly on disk."""
    os.makedirs(SAMPLES_DIR, exist_ok=True)
    for sid, sample in SAMPLES.items():
        s_dir = os.path.join(SAMPLES_DIR, sid)
        os.makedirs(s_dir, exist_ok=True)

        full_text_blocks = []
        for src in sample["sources"]:
            if len(sample["sources"]) > 1:
                full_text_blocks.append(f"=== {src['filename']} ===")
            for p in src["paragraphs"]:
                full_text_blocks.append(p["text"])
        merged_txt = "\n\n".join(full_text_blocks)

        txt_path = os.path.join(s_dir, f"{sid}.txt")
        if not os.path.exists(txt_path):
            with open(txt_path, "w", encoding="utf-8") as fh:
                fh.write(f"[DEMONSTRATION SAMPLE DATA — {sample['title']}]\n\n{merged_txt}\n")

        docx_path = os.path.join(s_dir, f"{sid}.docx")
        if DOCX_OK and not os.path.exists(docx_path):
            doc = DocxDocument()
            doc.add_heading(sample["title"], level=1)
            doc.add_paragraph("Demonstration Sample Data (ResearchAI)")
            for src in sample["sources"]:
                if len(sample["sources"]) > 1:
                    doc.add_heading(src["filename"], level=2)
                for p in src["paragraphs"]:
                    doc.add_paragraph(p["text"])
            doc.save(docx_path)

        pdf_path = os.path.join(s_dir, f"{sid}.pdf")
        if PDF_OK and not os.path.exists(pdf_path):
            pdf = fitz.open()
            page = pdf.new_page(width=595, height=842)
            y = 54
            page.insert_text((50, y), sample["title"], fontsize=14, fontname="helv")
            y += 22
            page.insert_text((50, y), "Demonstration Sample Data (ResearchAI)", fontsize=9, fontname="helv")
            y += 20
            for block in full_text_blocks:
                rect = fitz.Rect(50, y, 545, 790)
                if rect.height < 40:
                    page = pdf.new_page(width=595, height=842)
                    y = 54
                    rect = fitz.Rect(50, y, 545, 790)
                rc = page.insert_textbox(rect, block, fontsize=10, fontname="helv", lineheight=1.35)
                lines_est = max(1, (len(block) // 82) + block.count("\n") + 1)
                y += lines_est * 14 + 10
                if y > 750 or rc < 0:
                    page = pdf.new_page(width=595, height=842)
                    y = 54
            pdf.save(pdf_path)
            pdf.close()


def list_samples() -> list[dict]:
    """Return sample catalog metadata cleanly labeled as demonstration data."""
    ensure_sample_files()
    items = []
    for s in SAMPLES.values():
        total_blocks = sum(len(src["paragraphs"]) for src in s["sources"])
        items.append({
            "id": s["id"],
            "title": s["title"],
            "short_label": s["short_label"],
            "category": s["category"],
            "badge": s["badge"],
            "is_sample": True,
            "template_id": s["template_id"],
            "description": s["description"],
            "source_count": len(s["sources"]),
            "block_count": total_blocks,
            "formats": ["txt", "docx", "pdf"],
        })
    return items


def get_sample(sample_id: str) -> dict | None:
    s = SAMPLES.get((sample_id or "").strip().lower())
    return deepcopy(s) if s else None


def get_sample_file_path(sample_id: str, fmt: str = "txt") -> str | None:
    ensure_sample_files()
    sid = (sample_id or "").strip().lower()
    clean_fmt = (fmt or "txt").strip().lower()
    if sid not in SAMPLES or clean_fmt not in ("txt", "docx", "pdf"):
        return None
    path = os.path.join(SAMPLES_DIR, sid, f"{sid}.{clean_fmt}")
    return path if os.path.exists(path) else None

