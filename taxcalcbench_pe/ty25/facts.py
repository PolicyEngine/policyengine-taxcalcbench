"""Read the pinned synthetic IRS forms using their positioned text layers.

The printed government templates and populated overlays use distinct PDF fonts.
Each layout identifies the baseline of its populated boxes in PDF points. Body
text in an unrecognized region fails instead of drifting into a neighboring box.
"""

import json
import logging
from collections.abc import Mapping
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .schema import Document, Fact, Facts, form_for_source

FACT_HASHES = Path(__file__).with_name("facts_hashes.json")

# SHA-256 of the positioned text in the printed template fonts, by page.
# The 1040 fingerprint covers both pages of the prior-year form.
TEMPLATE_HASHES = {
    "1040": "06b2dce6fd3b41cf689fe7742bbac043e635ea2a835be3e54a2dd6135d838f8b",
    "W-2": "394d50236dc5f2b896b3b84367d12448e2fc8618931f4a10c237edb68049e13b",
    "W-2G": "411f3c7720ed6fd46dbfd1f671c9ea2f6f8d4aed7135da44a4091c7ce0f4f2b5",
    "1098": "d47f75d2cabec06d091905ae87c225545359fc21f66eb5b46de426ac4f93321e",
    "1098-E": "5d511ae3eb120e665b569d5fadba97f3d455def112beb77fcbf73b5c1a9d37f5",
    "1098-T": "6010ebe1e9b9de40b0b10e650046ee220ee3f682669f08d1adfdbace6209dba8",
    "1099-B": "d9997e1fce1eb8bc91e880c77d1a9f3120d9d00a95c2541fc19d4ed1cd1fce62",
    "1099-DIV": "0f04fbffac1b822ffcd62ce582fe3731c1fbe48a94e035835343bc5fffa0b22b",
    "1099-G": "10bf87824ecd5e1984ea1e2446ced80bba1234d926095ea102de6cb82ec67003",
    "1099-INT": "dca6fc0f54ae7aaf616eb281cf0b0c93166d3e6f6540a27c81a7f4a3c241d8fb",
    "1099-MISC": "91a4817c341c457e92ac0fa2518ba53a0b277b522f268695c26d3eef8a2f9397",
    "1099-NEC": "9e32d00dcb2b00ebc5ed3fa5da2ae38f43b9d62b30e1239b1261b58d92e01eca",
    "1099-R": "5c60120961cba1dca9a40b4bb2e9db7f7639f4d2e8557ecd0016476b2eff1e69",
    "1099-SA": "753fbe8f945118538d15bda067a09146a507bc81e71bd3f1b3aadb343116298d",
}

# Keys are the baselines of overlay text in points, rounded to 0.1 pt.
# Populated dollars retain their exact text. Checkboxes only appear if marked.
LAYOUTS = {
    "W-2": {
        "ssn": {"a": (154.4, 736.2)},
        "text": {
            "b": (39.2, 712.2),
            "c_name": (39.2, 687.8),
            "e_first_name": (39.2, 592.2),
            "e_last_name": (175, 592.2),
            "12a_code": (464, 592.2),
            "12b_code": (464, 568.2),
            "12d_code": (464, 520.2),
            "14": (333.4, 542.8),
            "15": (39.2, 484.2),
            "15_id": (67, 484.2),
        },
        "money": {
            "1": (334.4, 712.2),
            "2": (456.8, 712.2),
            "3": (333.4, 688.2),
            "4": (455.8, 688.2),
            "5": (333.4, 664.2),
            "6": (455.8, 664.2),
            "7": (333.4, 640.2),
            "8": (455.8, 640.2),
            "10": (455.8, 616.2),
            "11": (333.4, 592.2),
            "12a": (491.8, 592.2),
            "12b": (491.8, 568.2),
            "12d": (491.8, 520.2),
            "16": (196.6, 484.2),
            "17": (283, 484.2),
            "18": (362.2, 484.2),
            "19": (448.6, 484.2),
        },
        "checkbox": {"13_retirement": (385.4, 566.1)},
    },
    "W-2G": {
        "ssn": {"recipient_ssn": (297.4, 616.2)},
        "text": {
            "recipient_name": (53.6, 580.2),
            "calendar_year_suffix": (546.8, 665.3),
            "3": (297.4, 700.2),
            "13": (297.4, 544.2),
        },
        "date": {"2": (398.2, 724.2)},
        "money": {
            "1": (308.4, 724.2),
            "4": (409.2, 700.2),
            "14": (409.2, 544.2),
            "15": (308.4, 508.2),
        },
    },
    "1098": {
        "ssn": {"recipient_ssn": (174, 638.8)},
        "text": {"recipient_name": (53.6, 590.8), "calendar_year": (411.6, 689.3)},
        "date": {"3": (397.2, 638.8)},
        "money": {"1": (310.8, 664.2), "2": (310.8, 634.2), "4": (310.8, 604.2)},
    },
    "1098-E": {
        "ssn": {"recipient_ssn": (174.8, 662.8)},
        "text": {"recipient_name": (54.4, 632.8)},
        "money": {"1": (310.4, 661.8)},
    },
    "1098-T": {
        "ssn": {"recipient_ssn": (174, 665.1)},
        "text": {"recipient_name": (53.6, 640.8), "filer_tin": (51.6, 665.1)},
        "money": {"1": (303.6, 724.2)},
        "checkbox": {"8": (283.5, 556.4)},
    },
    "1099-B": {
        "ssn": {"recipient_ssn": (182.2, 640.8)},
        "text": {
            "recipient_name": (53.6, 592.8),
            "8949": (297.4, 736.8),
            "1a": (297.4, 689.1),
        },
        "date": {"1b": (297.4, 665.1), "1c": (398.2, 665.1)},
        "money": {"1d": (309.9, 640.2), "1e": (411.6, 640.2)},
        "checkbox": {
            "2_short": (382.4, 602.4),
            "2_long": (382.4, 590.4),
            "2_ordinary": (382.4, 578.4),
        },
    },
    "1099-DIV": {
        "ssn": {"recipient_ssn": (174, 640.8)},
        "text": {"recipient_name": (53.6, 592.8), "calendar_year": (418.8, 689.3)},
        "money": {
            "1a": (306.4, 724.2),
            "1b": (306.4, 688.2),
            "2a": (306.4, 664.2),
        },
    },
    "1099-G": {
        "ssn": {"recipient_ssn": (174, 665.1)},
        "text": {"recipient_name": (53.6, 640.8), "calendar_year": (418.8, 689.3)},
        "money": {"1": (303.6, 724.2), "4": (404.4, 664.2)},
    },
    "1099-INT": {
        "ssn": {"recipient_ssn": (175, 640.8)},
        "text": {
            "recipient_name": (53.6, 592.8),
            "calendar_year": (433.2, 689.3),
            "7": (398.2, 568.2),
        },
        "money": {
            "1": (303.6, 688.2),
            "2": (303.6, 652.2),
            "3": (303.6, 616.2),
            "4": (303.6, 592.2),
            "5": (404.4, 592.2),
            "6": (303.6, 568.2),
            "8": (303.6, 532.2),
            "9": (404.4, 532.2),
            "10": (303.6, 496.2),
            "11": (404.4, 496.2),
            "12": (303.6, 472.2),
        },
    },
    "1099-MISC": {
        "ssn": {"recipient_ssn": (174, 638.8)},
        "text": {"recipient_name": (53.6, 590.8), "calendar_year": (418.8, 689.3)},
        "money": {
            "1": (310.8, 724.2),
            "2": (310.8, 688.2),
            "3": (310.8, 664.2),
            "4": (411.6, 664.2),
            "5": (310.8, 616.2),
            "6": (411.6, 616.2),
            "8": (411.6, 580.2),
            "9": (310.8, 544.2),
            "10": (411.6, 544.2),
            "11": (310.8, 508.2),
            "12": (411.6, 508.2),
            "15": (411.6, 472.2),
        },
    },
    "1099-NEC": {
        "ssn": {"recipient_ssn": (174, 665.1)},
        "text": {"recipient_name": (53.6, 640.8)},
        "money": {"1": (303.6, 664.2)},
    },
    "1099-R": {
        "ssn": {"recipient_ssn": (174, 616.2)},
        "text": {
            "recipient_name": (53.6, 590.8),
            "7": (297.4, 532.2),
            "15": (397.2, 484.2),
        },
        "money": {
            "1": (303.6, 724.2),
            "2a": (303.6, 688.2),
            "4": (404.4, 616.2),
            "5": (303.6, 568.2),
            "10": (58.8, 472.2),
            "14": (303.6, 484.2),
            "16": (505.2, 484.2),
        },
        "checkbox": {"2b_total": (462, 664.9), "7_ira": (378.1, 529.9)},
    },
    "1099-SA": {
        "ssn": {"recipient_ssn": (174, 665.1)},
        "text": {
            "recipient_name": (52.6, 640.8),
            "calendar_year": (418.8, 689.3),
            "3": (296.4, 640.8),
        },
        "money": {"1": (308.4, 664.2), "2": (409.2, 664.2), "4": (409.2, 628.2)},
        "checkbox": {"5_hsa": (339.2, 614.4)},
    },
}

REQUIRED = {
    "W-2": ("a", "e_first_name", "e_last_name", "1", "2", "3", "4", "5", "6"),
    "W-2G": ("1", "2"),
    "1098": ("1",),
    "1098-E": ("1",),
    "1098-T": ("1",),
    "1099-B": ("8949", "1a", "1b", "1c", "1d", "1e"),
    "1099-DIV": ("1a", "1b"),
    "1099-G": ("1",),
    "1099-INT": ("1",),
    "1099-MISC": ("1", "2", "3", "4", "5", "6", "8", "9", "10", "11", "12", "15"),
    "1099-NEC": ("1",),
    "1099-R": ("1", "2a", "7"),
    "1099-SA": ("1", "3"),
}

PRIOR_RETURN = {
    "ssn": {"taxpayer_ssn": (470.2, 695.1), "spouse_ssn": (470.2, 671.1)},
    "text": {
        "taxpayer_first_name": (37.2, 695.1),
        "taxpayer_last_name": (239.8, 695.1),
        "spouse_first_name": (37.2, 671.1),
        "spouse_last_name": (239.8, 671.1),
        "city": (37.2, 623.1),
        "state": (340.6, 623.1),
        "zip_code": (405.4, 623.1),
    },
}
for i, y in enumerate((406.2, 394.2, 382.2, 370.2), 1):
    PRIOR_RETURN["text"][f"dependent_name.{i}"] = (94.8, y)
    PRIOR_RETURN["ssn"][f"dependent_ssn.{i}"] = (267.6, y)
    PRIOR_RETURN["text"][f"dependent_relationship.{i}"] = (355.0, y)


def _page_text(page):
    printed = []
    cells = []

    def collect(value, matrix, text_matrix, font, _font_size):
        value = value.strip()
        if not value or not font:
            return
        a, b, c, d, e, f = matrix
        x, y = text_matrix[4:6]
        position = round(a * x + c * y + e, 1), round(b * x + d * y + f, 1)
        base_font = font.get("/BaseFont")
        if base_font == "/Helvetica":
            cells.append((position, value))
        else:
            printed.append((base_font, position, value))

    page.extract_text(visitor_text=collect)
    return printed, cells


def _outside_boxes(form, position):
    x, y = position
    # Current templates put payer and recipient mailing info in the left column.
    # W-2 and 1099-B add state boxes below it. Form 1099-R uses the lower left
    # column for several tax boxes, as well as an unneeded account number.
    if form == "W-2":
        return x < 290 and y > 496
    if form == "1099-B":
        return x < 290 and y > 449
    if form == "1099-R":
        return x < 290 and (y > 495 or position == (51.6, 436.2))
    return x < 290


def _read_boxes(source, form, cells, layout, required):
    positions = {
        position: (box, kind)
        for kind, boxes in layout.items()
        for box, position in boxes.items()
    }
    facts = []
    for position, value in cells:
        if position in positions:
            box, kind = positions[position]
            if value == "/" and (form, box) in {("W-2G", "13"), ("1099-R", "15")}:
                continue
            try:
                facts.append(Fact(box, kind, value))
            except ValueError:
                raise ValueError(f"Cannot read {source} box {box}") from None
        elif form != "1040" and not _outside_boxes(form, position):
            raise ValueError(f"Unrecognized box position {position} in {source}")
    document = Document(source, form, tuple(facts))
    if missing := set(required).difference(document.values):
        raise ValueError(f"Missing boxes in {source}: {', '.join(sorted(missing))}")
    return document


@contextmanager
def _silence_pypdf_logs():
    logger = logging.getLogger("pypdf")
    previous_level = logger.level
    logger.setLevel(logging.CRITICAL + 1)
    try:
        yield
    finally:
        logger.setLevel(previous_level)


def extract_document(source: str, content: bytes) -> Document:
    """Dispatch to the pinned template parser for one PDF."""
    form = form_for_source(source)
    try:
        with _silence_pypdf_logs():
            pdf = PdfReader(BytesIO(content))
            pages = (
                [_page_text(page) for page in pdf.pages]
                if len(pdf.pages) == (2 if form == "1040" else 1)
                else []
            )
    except (PyPdfError, ValueError):
        raise ValueError(f"Cannot read PDF {source}") from None
    if not pages:
        raise ValueError(f"Unexpected page count in {source}")

    template = [printed for printed, _ in pages]
    encoded = json.dumps(template, ensure_ascii=False, separators=(",", ":")).encode()
    if sha256(encoded).hexdigest() != TEMPLATE_HASHES[form]:
        raise ValueError(f"Unrecognized Form {form} template in {source}")
    cells = pages[0][1]

    if form == "1040":
        return _read_boxes(
            source,
            form,
            cells,
            PRIOR_RETURN,
            (
                "taxpayer_first_name",
                "taxpayer_last_name",
                "taxpayer_ssn",
                "city",
                "state",
                "zip_code",
            ),
        )
    required = REQUIRED[form]
    if form != "W-2":
        required += ("recipient_name", "recipient_ssn")
    return _read_boxes(source, form, cells, LAYOUTS[form], required)


def extract_documents(files: Mapping[str, bytes]) -> Facts:
    """Extract facts from only the PDFs in a verified input directory snapshot."""
    facts = Facts(
        tuple(
            extract_document(source, files[source])
            for source in sorted(files)
            if source.endswith(".pdf")
        )
    )
    return facts.resolve_owners()


def extract_facts(input_directory: Path) -> Facts:
    """Extract a case from its input directory alone."""
    return extract_documents(
        {file.name: file.read_bytes() for file in input_directory.glob("*.pdf")}
    )
