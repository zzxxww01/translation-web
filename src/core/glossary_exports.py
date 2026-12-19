"""Publish local agent inputs after committing a global glossary revision."""
import json
import logging
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from scripts.sync_glossary_to_skill import render_markdown

logger = logging.getLogger(__name__)


def _files(glossary):
    raw = glossary.model_dump(mode="json")
    terms = [t for t in raw["terms"] if t["status"] == "active"]
    return {
        "glossary-en-zh.md": render_markdown(raw),
        "terms.json": json.dumps({"version": glossary.version, "terms": terms}, ensure_ascii=False),
    }


def in_sync(root: Path, glossary) -> bool:
    try:
        return all((root / "agents" / name).read_text(encoding="utf-8") == body
                   for name, body in _files(glossary).items())
    except OSError:
        return False


def publish(root: Path, glossary) -> bool:
    directory = root / "agents"
    try:
        directory.mkdir(exist_ok=True)
        for name, body in _files(glossary).items():
            with NamedTemporaryFile(dir=directory, delete=False, mode="w", encoding="utf-8") as tmp:
                try:
                    tmp.write(body)
                    tmp.flush()
                    os.replace(tmp.name, directory / name)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
        logger.info("Published glossary v%s", glossary.version)
        return True
    except Exception:
        logger.exception("Cannot refresh glossary exports v%s", glossary.version)
        return False
