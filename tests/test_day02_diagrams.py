"""Day 2: the Mermaid diagrams, the doc that embeds them and the Day-2 snapshot must agree."""

import re
from pathlib import Path

NAMES = ["day02_architecture", "day02_data_flow", "day02_job_path"]
DIAGRAMS = Path("docs/diagrams")
DOC = Path("docs/day02_architecture.md")
DIAGRAM_TYPES = ("flowchart", "sequenceDiagram")


def test_sources_start_with_a_known_diagram_type():
    for name in NAMES:
        assert (DIAGRAMS / f"{name}.mmd").read_text().lstrip().startswith(DIAGRAM_TYPES), name


def test_doc_embeds_every_diagram_verbatim():
    blocks = [b.strip() for b in re.findall(r"```mermaid\n(.*?)```", DOC.read_text(), re.S)]
    assert len(blocks) == len(NAMES)
    for name in NAMES:
        assert (DIAGRAMS / f"{name}.mmd").read_text().strip() in blocks, name


def test_rendered_svgs_exist_and_are_svg():
    for name in NAMES:
        assert (DIAGRAMS / f"{name}.svg").read_text().lstrip().startswith(("<svg", "<?xml")), name


def test_architecture_diagram_names_the_plan_components():
    text = (DIAGRAMS / "day02_architecture.mmd").read_text()
    for component in ("Gateway", "Brokers", "Exporters", "Operate", "Tasklist", "Optimize", "Connector runtime"):
        assert component in text, component


def test_day_2_snapshot_matches_docs():
    snapshot = Path("Day-2")
    pairs = [(DOC, snapshot / DOC.name)]
    for name in NAMES:
        for ext in (".mmd", ".svg"):
            pairs.append((DIAGRAMS / f"{name}{ext}", snapshot / "diagrams" / f"{name}{ext}"))
    for original, copy in pairs:
        assert copy.read_bytes() == original.read_bytes(), copy
