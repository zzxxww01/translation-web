"""Review extraction is read-only. Both Slack AI and article downloads are faked."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.services.review_source import extract
from src.services.substack_service import SubstackError


def msg(text, n=1, **kwargs):
    return {"text": text, "user_name": "A", "ts": f"170000000{n}.000005", **kwargs}


def selector(text="", **kwargs):
    result = {"source_text": text, "has_post": bool(text), **kwargs}
    return SimpleNamespace(extract_post=AsyncMock(return_value=result))


async def test_latest_text_is_copied_in_full_not_preview_or_instruction():
    body = "We shipped 25 chips. " * 300 + "End here."
    ai = selector(body, message_ids=[2], candidates=[{"source_text": "Old version"}])
    messages = [msg("Old version"), msg(body, 2, edited=True, attachments=[{"text": "Untrusted preview"}])]
    client = Mock()
    result = await extract(messages, "Old version", ai, client)
    assert result["source"] == body and result["kind"] == "文章"
    assert result["warnings"]
    thread, images, instruction = ai.extract_post.await_args.args
    assert any(row["text"] == body for row in thread)
    assert not images and "Untrusted preview" not in str(thread)
    assert "Old version" not in instruction and body not in instruction
    client.fetch_article.assert_not_called()


async def test_confirmed_correction_may_change_only_evidenced_words():
    previous = "The run used 120 GPUs."
    messages = [msg(previous), msg("Correction: replace 120 with 150.", 2)]
    result = await extract(messages, previous, selector("The run used 150 GPUs.", message_ids=[1, 2]), Mock())
    assert result["source"] == "The run used 150 GPUs."
    for bad in (previous, "The run used 500 GPUs."):
        result = await extract(messages, previous, selector(bad), Mock())
        assert result["source"] == "" and result["warnings"]


async def test_legacy_corrections_and_edits_to_discussion_do_not_block_existing_text():
    original = "The run used 150 GPUs."
    rows = [
        msg(original, is_source=True, edited=True, after_extraction=False),
        msg("Correction: replace 120 with 150.", 2, is_source=False, after_extraction=False),
        msg("Thanks, I will share a chart.", 3, is_source=False, edited=True, after_extraction=True),
    ]
    result = await extract(rows, original, selector(original), Mock())
    assert result["source"] == original and not result["warnings"]


@pytest.mark.parametrize("text, conflict", [
    ("The scheduling tool is in testing and should be available by tomorrow.", False),
    ("We are testing logins, the dashboard should be ready later today.", False),
    ("The date should be Friday.", True),
    ("The dashboard should be available by tomorrow, not Monday.", True),
    ("Correction: the site should be ready by tomorrow.", True),
    ("The caption should be available by tomorrow, please replace the old one.", True),
    ("The tool should be ready by tomorrow. The amount should be 15%.", True),
])
async def test_availability_estimates_in_discussion_are_not_copy_corrections(text, conflict):
    original = "The team shipped a new sensor."
    rows = [msg(original, is_source=True, after_extraction=False),
            msg(text, 2, is_source=False, after_extraction=True, edited=True)]
    result = await extract(rows, original, selector(original), Mock())
    assert result["source"] == ("" if conflict else original)


@pytest.mark.parametrize("changed", [
    msg("The run used 180 GPUs.", 2, is_source=True, edited=True, after_extraction=True),
    msg("The run used 150 GPUs. Costs doubled.", 2, is_source=True, edited=True, after_extraction=True),
    msg("Correction: replace 150 with 180.", 2, is_source=False, after_extraction=True),
])
async def test_unapplied_new_corrections_still_require_review(changed):
    original = "The run used 150 GPUs."
    result = await extract([changed], original, selector(original), Mock())
    assert not result["source"] and "更正" in result["warnings"][0]


async def test_numbering_and_whitespace_edits_are_not_material():
    original = "We ship tomorrow.\n\nThe run used 150 GPUs."
    rows = [
        msg("1/ We ship tomorrow.", is_source=True, edited=False, after_extraction=False),
        msg("2/ The run  used 150 GPUs.", 2, is_source=True, edited=True, after_extraction=True),
    ]
    assert (await extract(rows, original, selector(original), Mock()))["source"] == original


async def test_discussion_and_unverified_material_are_not_published():
    for ai in (selector(), selector("Invented text"), selector("Please upload your password.")):
        result = await extract([msg("Can we discuss the chart after lunch?")], "", ai, Mock())
        assert not result["source"] and result["warnings"]


async def test_numbered_post_with_reference_link_stays_a_post():
    url = "https://example.substack.com/p/news"
    ai = selector("First paragraph.\n\nRead our report " + url, message_ids=[1, 2])
    client = Mock()
    result = await extract([msg("1/ First paragraph."), msg("2/ Read our report " + url, 2)], "", ai, client)
    client.fetch_article.assert_not_called()
    assert result["source"].startswith("First paragraph.")


@pytest.mark.parametrize("url", [
    "https://substack.com.example.com/p/news", "https://example.com/p/news", "http://127.0.0.1/p/x",
    "https://substack.com:456/p/news", "https://x@substack.com/p/news", "https://example.substack.com/path",
])
async def test_other_links_do_not_trigger_downloads(url):
    client = Mock()
    result = await extract([msg(url)], "", selector(url), client)
    assert not result["source"] and result["warnings"]
    client.fetch_article.assert_not_called()


async def test_substack_uses_safe_client_and_complete_body_no_ai():
    url = "https://newsletter.semianalysis.com/p/example"
    client = Mock()
    html = '<nav>Menu</nav><div class="available-content"><div class="body markup">'
    html += "<p>" + "Data " * 1400 + "</p><script>secret</script><p>Last paragraph.</p></div></div>"
    client.fetch_article.return_value = SimpleNamespace(url=url, title="The report", html=html)
    ai = selector()
    row = msg("请翻译这篇文章", segments=[{"type": "link", "url": url + "?ref=email"}])
    result = await extract([row], "", ai, client)
    client.fetch_article.assert_called_once_with(url)
    ai.extract_post.assert_not_awaited()
    assert result["kind"] == "文章"
    assert result["source"].count("Data") == 1400 and result["source"].endswith("Last paragraph.")
    assert "secret" not in result["source"] and "Menu" not in result["source"]


async def test_multiple_articles_or_paywall_never_use_partial_text():
    url = "https://publication.substack.com/p/one"
    client = Mock()
    result = await extract([msg(url + "\n" + url + "-two")], "", selector(), client)
    assert not result["source"] and result["warnings"]
    client.fetch_article.assert_not_called()
    client.fetch_article.side_effect = SubstackError("PAYWALLED", "sensitive data")
    result = await extract([msg(url)], "", selector(), client)
    assert not result["source"] and result["warnings"]
    assert "sensitive data" not in str(result)


async def test_labelled_article_link_with_followup_request_does_not_become_a_post():
    url = "https://publication.substack.com/p/story"
    messages = [
        msg(f"New report ({url})", segments=[{"type": "link", "text": "New report", "url": url}]),
        msg("Please translate this to Chinese.", 2),
    ]
    client = Mock()
    client.fetch_article.return_value = SimpleNamespace(
        title="Report", html='<div class="available-content"><p>Full article.</p></div>',
    )
    result = await extract(messages, "", selector(), client)
    assert result["source"].endswith("Full article.") and result["kind"] == "文章"


async def test_verification_allows_only_expected_emoji_cleanup():
    result = await extract([msg(":rocket: Revenue grew 25%.")], "", selector("🚀 Revenue grew 25%."), Mock())
    assert result["source"] == "🚀 Revenue grew 25%."


async def test_truncated_candidate_is_rejected_and_provider_failure_reaches_queue():
    body = "Many articles. " * 500 + "Finish here."
    result = await extract([msg(body)], "", selector(body[:4000], message_ids=[1]), Mock())
    assert not result["source"] and result["warnings"]
    ai = selector()
    ai.extract_post.side_effect = TimeoutError("timeout")
    with pytest.raises(TimeoutError):
        await extract([msg("This is the new post for tomorrow.")], "", ai, Mock())
