"""PDF layout regressions through extraction, RLE and the assembled template."""

import io
import os
import re
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import fitz
from bs4 import BeautifulSoup

from server import app
from research_engine.extraction.native_objects import Glyph
from research_engine.extraction.pdf_formula import display_formula


def make_layout_pdf():
    with fitz.open() as pdf:
        page = pdf.new_page(width=612, height=792)
        page.insert_text((40, 35), "Example Journal", fontsize=10)
        page.insert_text((40, 765), "Example Journal | 1 / 2", fontsize=8)
        page.insert_text((180, 100), "Coordinate Study", fontsize=22)
        page.insert_text((36, 160), "Citation: Example et al.", fontsize=8)
        page.insert_text((180, 150), "Abstract", fontsize=14, fontname="hebo")
        page.insert_text((180, 175), "This report describes a repeatable workflow for measurements.", fontsize=11)
        page.insert_text((180, 240), "Materials and methods", fontsize=14, fontname="hebo")
        page.insert_text((180, 265), "Signal preparation", fontsize=12, fontname="tibo")
        page.insert_text((180, 285), "Detailed measurements were taken across all four experiments.", fontsize=11)

        page = pdf.new_page(width=612, height=792)
        page.insert_text((40, 35), "Example Journal", fontsize=10)
        page.insert_text((40, 765), "Example Journal | 2 / 2", fontsize=8)
        # Content stream order intentionally alternates between columns.
        for position, text in (
            ((325, 96), "Right lane first measurement paragraph."),
            ((48, 100), "Left lane first calibration paragraph."),
            ((325, 146), "Right lane second measurement paragraph."),
            ((48, 150), "Left lane second calibration paragraph."),
        ):
            page.insert_text(position, text, fontsize=11)
        page.draw_rect((88, 195, 240, 242))
        page.draw_rect((350, 195, 505, 242))
        page.draw_line((240, 218), (350, 218))
        page.insert_text((105, 222), "Input calibration", fontsize=11)
        page.insert_text((368, 222), "Output calculation", fontsize=11)
        page.insert_text((88, 258), "Figure 1. Workflow for the calculation.", fontsize=10)
        page.insert_text((160, 294), "y = 2x + 1", fontsize=11)
        page.insert_text((48, 339), "Results", fontsize=14, fontname="hebo")
        page.insert_text((48, 368), "Table 1. Observed measurements.", fontsize=10)
        for y in (380, 402, 424):
            page.draw_line((48, y), (310, y))
        for x in (48, 179, 310):
            page.draw_line((x, 380), (x, 424))
        for x, y, text in ((56, 395, "Run"), (188, 395, "Output"), (56, 416, "Trial"), (188, 416, "42")):
            page.insert_text((x, y), text, fontsize=10)
        page.draw_rect((80, 490, 178, 525))
        page.draw_rect((214, 490, 317, 525))
        page.draw_line((178, 510), (214, 510))
        return pdf.tobytes()


class PdfLayoutTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_nested_formula_rules_are_owned_once(self):
        area = fitz.Rect(0,20,54,53)
        glyphs = [Glyph('1',18,22,28,8,'Math'), Glyph('2',18,22,37,8,'Math'),
                  Glyph('3',18,22,48,8,'Math')]
        rules = [{'rect':fitz.Rect(11,40,31,40.5)}, {'rect':fitz.Rect(15,32,25,32.5)}]
        tree = display_formula(glyphs,area,rules)
        leaf = lambda digit: ['row',['text',digit,'plain']]
        self.assertEqual(tree,['row',['fraction',['row',['fraction',leaf('1'),leaf('2')]],leaf('3')]])
        unknown = [*glyphs[:2],Glyph('\x07',18,22,48,8,'Unknown')]
        self.assertIsNone(display_formula(unknown,area,rules))

    def test_baseline_chars_in_fraction_scope_do_not_fail(self):
        """Regression test for BUG-097–099: equations like 'Precision = TP/(TP+FP)'

        where baseline text ('Precision =') falls within the x-range of a fraction
        rule must not raise 'Unresolved fraction rule'. Baseline-adjacent chars are
        treated as surrounding text; only above/below glyphs form the fraction.
        """
        area = fitz.Rect(0, 270, 612, 330)
        glyphs = [
            Glyph('P',40,47,300,11,'Math'), Glyph('r',47,54,300,11,'Math'),
            Glyph('e',54,61,300,11,'Math'), Glyph('c',61,68,300,11,'Math'),
            Glyph('i',68,72,300,11,'Math'), Glyph('s',72,79,300,11,'Math'),
            Glyph('i',79,83,300,11,'Math'), Glyph('o',83,90,300,11,'Math'),
            Glyph('n',90,97,300,11,'Math'), Glyph('=',100,107,300,11,'Math'),
            Glyph('T',130,137,285,9,'Math'), Glyph('P',137,144,285,9,'Math'),
            Glyph('T',130,137,315,9,'Math'), Glyph('P',137,144,315,9,'Math'),
            Glyph('+',144,151,315,9,'Math'), Glyph('F',151,158,315,9,'Math'),
            Glyph('P',158,165,315,9,'Math'),
        ]
        rules = [{'rect': fitz.Rect(100, 300, 200, 301)}]
        tree = display_formula(glyphs, area, rules)
        self.assertIsNotNone(tree)
        self.assertEqual(tree[0], 'row')
        kinds = [node[0] for node in tree[1:]]
        self.assertIn('fraction', kinds)

    def upload(self, content, name):
        response = self.client.post("/api/upload-multi", data={"files": (io.BytesIO(content), name)})
        self.assertEqual(response.status_code, 200, response.get_json().get("error"))
        return response.get_json()

    def structure(self, blocks, mode="native"):
        response = self.client.post("/api/structure-research", json={
            "template_id": "ieee", "mode": mode, "blocks": blocks,
        })
        self.assertEqual(response.status_code, 200, response.get_json().get("error"))
        return response.get_json()

    def assert_complete(self, res):
        soup = BeautifulSoup(res["assembled_html"], "html.parser")
        ids = {node["data-block-id"] for node in soup.select("[data-block-id]")}
        destinations = res.get("block_destinations") or {}
        expected = {
            b["id"] for b in res["blocks"]
            if destinations.get(b["id"]) not in {"duplicate", "source_only"}
        }
        self.assertEqual(ids, expected)
        self.assertTrue(res.get("source_ledger", {}).get("ok", True))
        self.assertTrue(res["all_blocks_accounted"])
        self.assertFalse(any(i["code"] == "source_preservation" for i in res["validation"]["issues"]))
        return soup

    def test_columns_hierarchy_visuals_and_manual_reassembly(self):
        uploaded = self.upload(make_layout_pdf(), "layout.pdf")
        blocks = uploaded["blocks"]
        body = [(b["position"], b["text"]) for b in blocks if "lane" in b["text"]]
        self.assertEqual([text.split()[0] for _, text in body], ["Left", "Left", "Right", "Right"])
        self.assertEqual(sum(b["content_type"] == "page_header" for b in blocks), 2)
        self.assertEqual(sum(b["content_type"] == "page_footer" for b in blocks), 2)
        self.assertTrue(any(b["content_type"] == "publication_metadata" and b["text"].startswith("Citation:") for b in blocks))
        subsection = next(b for b in blocks if b["text"] == "Signal preparation")
        self.assertEqual((subsection["heading_level"], subsection["section_role"]), (2, "methodology"))
        self.assertEqual(subsection["page"], 1)
        self.assertEqual(len(subsection["metadata"]["bbox"]), 4)

        flowchart, uncertain = [b for b in blocks if b["content_type"] == "figure"]
        self.assertIn("Input calibration", flowchart["text"])
        self.assertIn("Output calculation", flowchart["text"])
        self.assertTrue(flowchart["image_data"].startswith("data:image/png;base64,"))
        self.assertTrue(uncertain["review_reason"])
        table = next(b for b in blocks if b["content_type"] == "table")
        self.assertIn("| Trial | 42 |", table["text"])
        equations = [b for b in blocks if b['content_type']=='equation']
        self.assertTrue(equations)
        self.assertTrue(all(not block['image_data'] for block in equations))

        native = self.structure(blocks)
        soup = self.assert_complete(native)
        self.assertEqual(soup.select_one(f'h4[data-block-id="{subsection["id"]}"]').text, "Signal preparation")
        self.assertEqual(soup.select_one(f'[data-block-id="{flowchart["id"]}"]')["data-section"], "methodology")
        self.assertIn(uncertain["id"], native["unassigned_ids"])
        self.assertTrue(soup.select_one('[data-section-id="publication_metadata"]'))
        exported = self.client.post("/api/export/pdf", json={
            "title": native["title"], "html": native["assembled_html"], "format": "ieee",
            "options": {"include_toc": False, "include_header_footer": False},
        })
        self.assertEqual(exported.status_code, 200)
        with fitz.open(stream=exported.data, filetype="pdf") as pdf:
            self.assertGreaterEqual(sum(len(page.get_image_info()) for page in pdf), 2)

        manual = self.structure(blocks, mode="manual")
        self.assertEqual(len(manual["unassigned_ids"]), len(blocks))
        reversed_ids = [b["id"] for b in reversed(blocks) if "lane" in b["text"]]
        assembled = self.client.post("/api/assemble-document", json={
            "template_id": "ieee", "blocks": manual["blocks"], "assignments": {"methodology": reversed_ids},
        }).get_json()
        self.assertEqual(
            [node["data-block-id"] for node in self.assert_complete(assembled).select('[data-section="methodology"]')],
            list(reversed(reversed_ids)),
        )

    def test_image_only_page_survives_when_ocr_is_unavailable(self):
        with fitz.open() as pdf:
            source = pdf.new_page(width=100, height=100)
            source.draw_rect((20, 20, 80, 80), fill=(0.1, 0.7, 0.3))
            image = source.get_pixmap().tobytes("png")
        with fitz.open() as pdf:
            page = pdf.new_page(width=100, height=100)
            page.insert_image(page.rect, stream=image)
            with patch("research_engine.extraction.pdf_extractor.ocr_pdf_page", return_value=("", "OCR unavailable.")):
                uploaded = self.upload(pdf.tobytes(), "scan.pdf")
        self.assertEqual(uploaded["total_words"], 0)
        self.assertTrue(any("no text layer" in warning for warning in uploaded["files"][0]["warnings"]))
        result = self.structure(uploaded["blocks"], mode="manual")
        self.assertEqual(result["unassigned_ids"], [uploaded["blocks"][0]["id"]])
        self.assertIsNotNone(self.assert_complete(result).select_one("img"))

    def test_article_opening_after_larger_masthead_and_spaced_abstract(self):
        with fitz.open() as pdf:
            page = pdf.new_page(width=612, height=792)
            page.insert_text((120,85), "Quarterly Journal of Calibration", fontsize=24)
            page.insert_text((144,111), "Journal homepage: example.invalid", fontsize=10)
            page.insert_text((40,153), "Estimating residual bias in marine sensors", fontsize=16)
            page.insert_text((40,173), "Ana Ruiz, Neel Das", fontsize=11)
            page.insert_text((42,221), "Article history:", fontsize=9)
            page.insert_text((212,221), "A B S T R A C T", fontsize=11)
            page.insert_text((212,248), "Calibration residuals reached 12.375 mV on the widest channel.", fontsize=10)
            page.insert_text((40,302), "1. Introduction", fontsize=11, fontname="hebo")
            page.insert_text((40,329), "Three independent measurements supplied the calibration baseline.", fontsize=10)
            content = pdf.tobytes()
        source = self.upload(content, "calibration.pdf")
        structured = self.structure(source["blocks"], mode="auto")
        self.assertEqual(structured["mode_used"], "preserve")
        self.assertEqual(structured["title"], "Estimating residual bias in marine sensors")
        self.assertEqual(source["files"][0]["metadata"]["byline"], "Ana Ruiz, Neel Das")
        soup = BeautifulSoup(structured["assembled_html"], "html.parser")
        self.assertIn("Abstract", soup.get_text())
        self.assertIn("12.375 mV", soup.get_text())
        self.assertNotIn("Quarterly Journal", soup.get_text())
        self.assertTrue(structured["all_blocks_accounted"])

    def test_overlapping_title_line_boxes_and_inline_abstract(self):
        with fitz.open() as pdf:
            page = pdf.new_page(width=612,height=792)
            page.insert_text((125,108),"Sampling bias in estuary",fontsize=22)
            page.insert_text((205,132),"monitoring",fontsize=22)
            page.insert_text((213,154),"A. Lee, R. Díaz",fontsize=11)
            page.insert_text((85,202),"Abstract: The final calibration residual was 12.375 mV.",fontsize=11)
            page.insert_text((85,254),"1.0 Introduction",fontsize=11,fontname="hebo")
            page.insert_text((85,281),"Four independent transects were sampled across the inlet.",fontsize=11)
            source = self.upload(pdf.tobytes(),"estuary.pdf")
        manuscript = self.structure(source["blocks"],mode="auto")
        self.assertEqual(manuscript["mode_used"],"preserve")
        self.assertEqual(manuscript["title"],"Sampling bias in estuary monitoring")
        self.assertIn("The final calibration residual was 12.375 mV.",manuscript["assembled_html"])
        self.assertIn(">Abstract</h",manuscript["assembled_html"])

    @unittest.skipUnless(os.environ.get("QA_JOURNAL_PDF"), "Set QA_JOURNAL_PDF for the King Saud manuscript")
    def test_king_saud_objects_and_numbers(self):
        path = Path(os.environ["QA_JOURNAL_PDF"])
        source = self.upload(path.read_bytes(), path.name)
        blocks = source["blocks"]
        metadata = source["files"][0]["metadata"]
        self.assertEqual(" ".join(metadata["title"].split()),
                         "Smart occupancy detection for road traffic parking using deep extreme learning machine")
        self.assertRegex(metadata["byline"],r"Shahan Yamin Siddiqui.*Muhammad Adnan Khan.*Sagheer Abbas.*Farrukh Khan")
        found = [b for b in blocks if b["content_type"] == "table"]
        self.assertEqual(len(found), 3)
        grids = [b["metadata"]["table_cells"] for b in found]
        for grid, expected in zip(grids[:2], [
            [["8897","204"],["1002","11328"]],
            [["6504","94"],["1156","6533"]],
        ]):
            self.assertEqual([[c["text"] for c in row[-2:]] for row in grid[-2:]], expected)
            self.assertEqual([(c.get("rowspan",1),c.get("colspan",1)) for c in grid[0]],[(2,2),(1,2)])
        self.assertEqual([[c["text"] for c in row] for row in grids[2][1:]],
                         [["Training","3.93 × 10−1.5","94.37","5.63"],
                          ["Testing","1.06 × 10−0.9","91.25","8.75"]])
        self.assertTrue(all(c["marks"][-1][2]=="sup" for c in [row[1] for row in grids[2][1:]]))
        figures = [b for b in blocks if b["content_type"]=="figure"]
        self.assertEqual([re.match(r"Fig\. \d+",b["caption_text"])[0] for b in figures],
                         ["Fig. 1","Fig. 2","Fig. 3"])
        matrices = [b for b in blocks if b["page"]==2 and b["metadata"].get("reconstruction")=="unresolved_formula"]
        self.assertGreaterEqual(sum(len(b["metadata"]["source_fragments"]) for b in matrices), 30)
        self.assertTrue(all(b["review_reason"] and b["metadata"]["bbox"] for b in matrices))
        page_two = " ".join(b["text"] for b in blocks if b["page"]==2)
        self.assertLess(page_two.index("Literature review"),page_two.index("In smart cities"))
        self.assertLess(page_two.index("In smart cities"),page_two.index("Proposed model"))
        self.assertLess(page_two.index("Proposed model"),page_two.index("To follow up"))

    @unittest.skipUnless(os.environ.get("RLE_JOURNAL_PDF"), "Set RLE_JOURNAL_PDF to run the journal regression")
    def test_published_journal_round_trip(self):
        path = Path(os.environ["RLE_JOURNAL_PDF"])
        content = path.read_bytes()
        uploaded = self.upload(content, path.name)
        blocks = uploaded["blocks"]
        self.assertEqual(uploaded["files"][0]["pages"], 21)
        kinds = Counter(b["content_type"] for b in blocks)
        for kind, count in (("page_header", 21), ("page_footer", 21), ("figure", 5),
                            ("figure_caption", 5), ("table", 6), ("table_caption", 6)):
            self.assertEqual(kinds[kind], count, kind)

        # Compare every page's extracted glyphs to PyMuPDF's unstructured text.
        # Drop only Markdown table delimiters introduced by reconstruction.
        with fitz.open(stream=content, filetype="pdf") as doc:
            for number, page in enumerate(doc, 1):
                source = re.sub(r"\s+", "", page.get_text())
                texts = []
                for block in (b for b in blocks if b["page"] == number):
                    text = block["text"]
                    if block["content_type"] == "table" and not block["image_data"]:
                        text = re.sub(r"(?m)^\|(?:[\s|-]*---[\s|-]*)\|$", "", text).replace("|", "")
                    texts.append(text)
                extracted = re.sub(r"\s+", "", "".join(texts))
                self.assertEqual(Counter(extracted), Counter(source), f"page {number}")

        structured = self.structure(blocks)
        soup = self.assert_complete(structured)
        for heading, section in (("Abstract", "abstract"), ("Materials and methods", "methodology"),
                                 ("Results", "results"), ("Discussion", "discussion"),
                                 ("Conclusion", "conclusion"), ("References", "references")):
            b = next(b for b in structured["blocks"] if b["text"] == heading)
            self.assertIn(b["id"], structured["assignments"][section])
        for b in (b for b in structured["blocks"] if b["content_type"] == "figure"):
            self.assertIsNotNone(soup.select_one(f'[data-block-id="{b["id"]}"] img'))
        reference_blocks = [b for b in structured["blocks"] if b["id"] in structured["assignments"]["references"]]
        self.assertTrue(any(b["text"].startswith("1. Bzdok") for b in reference_blocks))
        self.assertTrue(any(b["text"].startswith("31. Chicco") for b in reference_blocks))
        self.assertTrue(all(b["metadata"]["bbox"] for b in structured["blocks"]))
