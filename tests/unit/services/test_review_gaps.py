from types import SimpleNamespace

from src.core.models import ParagraphStatus
from src.core.models.translation import Paragraph, TranslationRecord
from src.services.review_gaps import review_gaps


def para(i, quality_status=None, review=None, confirmed=False, modified=False):
    p = Paragraph(id=f"p{i}", index=i, source=f"source {i}")
    if quality_status is not None:
        p.translations["pro"] = TranslationRecord(text=f"译文 {i}", model="pro", quality_status=quality_status,
                                                  quality_review=review or {})
    if confirmed:
        p.confirmed = f"确认 {i}"
    if modified:
        p.status = ParagraphStatus.MODIFIED
    return p


def section(sid, *paragraphs):
    return SimpleNamespace(section_id=sid, title=f"Title {sid}", paragraphs=list(paragraphs))


def test_review_gaps_finds_sections_that_fell_back_to_the_draft():
    got = review_gaps([
        section("01", para(0, "passed"), para(1, "passed")),
        section("02", para(0, "review_pending"), para(1, "revision_pending"), para(2, "passed")),
        section("03", para(0, "manual_review")),
        # 普通方法 / 老项目：默认 unreviewed，不算；没译的也不算
        section("04", para(0, "unreviewed"), para(1)),
        # 人工确认过、手动改过的不算
        section("05", para(0, "verification_pending", confirmed=True), para(1, "review_pending", modified=True)),
        # 审校证明写的是 complete（新格式）的不算
        section("06", para(0, "review_pending", review={"status": "complete"})),
    ])
    assert got["unreviewed_sections"] == [{"section_id": "02", "title": "Title 02", "paragraphs": 2}]
    assert got["manual_review_sections"] == [{"section_id": "03", "title": "Title 03", "paragraphs": 1}]
