import pytest

from src.services.claude_alignment import Target, align_claude_translation, pair_blocks, parse_blocks, split_like

EN = """# Datacenters 2027: The Year of Acceleration

By Jeremie Eliahou Ontiveros and Dylan Patel

## Introduction

Not a week goes without another piece of datacenter FUD about the 2027 buildout.

![](https://cdn.example.com/img1.png)

Behind these pictures there are real shortages of labor and transformers.

- There aren't enough wafers for the 12-hi cubes
- 4-Hi resolves the stranded memory capacity issue

## Will There Be Enough GPUs?

HBM takes roughly 3x the wafer area of commodity DRAM per bit.
"""

ZH = """# 2027 数据中心：加速之年

作者：Jeremie Eliahou Ontiveros、Dylan Patel

## 引言

每周都有新的数据中心唱衰论调，矛头指向 2027 年的建设。

![](https://cdn.example.com/img1.png)

这些图片背后，劳动力和变压器确实短缺。

- 晶圆不够做 12-hi 堆叠
- 4-Hi 解决了容量「搁浅」的问题

## GPU 够不够？

每比特 HBM 占用的晶圆面积约为普通 DRAM 的 3 倍。
"""


def targets():
    return [
        Target("p000", "s0", "By Jeremie Eliahou Ontiveros and Dylan Patel"),
        Target("section:s1", "s1", "Introduction", "section"),
        Target("p001", "s1", "Not a week goes without another piece of datacenter FUD about the 2027 buildout."),
        Target("p002", "s1", "https://cdn.example.com/img1.png", "image"),
        Target("p003", "s1", "Behind these pictures there are real shortages of labor and transformers."),
        Target("p004", "s1", "There aren't enough wafers for the 12-hi cubes", "li"),
        Target("p005", "s1", "4-Hi resolves the stranded memory capacity issue", "li"),
        Target("section:s2", "s2", "Will There Be Enough GPUs?", "section"),
        Target("p006", "s2", "HBM takes roughly 3x the wafer area of commodity DRAM per bit."),
    ]


def test_parse_blocks_strips_markers_and_keeps_structure():
    kinds = [(b.kind, b.text[:6]) for b in parse_blocks(ZH)]
    assert kinds[0] == ("h1", "2027 数")
    assert ("li", "晶圆不够做 ") in kinds and ("image", "![](ht") in kinds


def test_one_to_one_alignment_fills_every_target_and_extracts_title():
    result = align_claude_translation(EN, ZH, targets())
    assert result.title == "2027 数据中心：加速之年"
    assert result.texts["section:s1"] == "引言"
    assert result.texts["p001"].startswith("每周都有")
    assert result.texts["p005"] == "4-Hi 解决了容量「搁浅」的问题"
    assert result.texts["section:s2"] == "GPU 够不够？"
    assert result.stats["unaligned"] == 0


def test_long_paragraph_split_on_import_gets_its_chinese_cut_at_sentence_ends():
    en = "## Intro\n\nAlpha beta gamma delta. Epsilon zeta eta theta.\n"
    zh = "## 引言\n\n甲乙丙丁。戊己庚辛。\n"
    split = [Target("section:s", "s", "Intro", "section"),
             Target("p1", "s", "Alpha beta gamma delta."), Target("p2", "s", "Epsilon zeta eta theta.")]
    result = align_claude_translation(en, zh, split)
    assert result.texts["p1"] == "甲乙丙丁。" and result.texts["p2"] == "戊己庚辛。"
    assert result.stats["split_by_sentence"] == 1 and result.stats["split_failures"] == 0


def test_chinese_that_cannot_be_cut_stays_whole_on_the_first_paragraph():
    en = "Alpha beta gamma delta. Epsilon zeta eta theta.\n"
    zh = "甲乙丙丁戊己庚辛\n"
    split = [Target("p1", "s", "Alpha beta gamma delta."), Target("p2", "s", "Epsilon zeta eta theta.")]
    result = align_claude_translation(en, zh, split)
    assert result.texts["p1"] == "甲乙丙丁戊己庚辛" and "p2" not in result.texts
    assert result.stats["split_failures"] == 1


def test_split_like_follows_english_sentence_counts_when_they_match():
    sources = ["One. Two. Three.", "Four."]
    assert split_like("一。二。三。四。", sources) == ["一。二。三。", "四。"]


def test_split_like_falls_back_to_length_ratio_and_never_leaves_a_part_empty():
    sources = ["A long first part that carries most of the words here.", "Short tail."]
    parts = split_like("很长的第一部分，几乎占了全部字数，而且一句话说完。第二句也属于前面。尾巴。", sources)
    assert parts == ["很长的第一部分，几乎占了全部字数，而且一句话说完。第二句也属于前面。", "尾巴。"]
    assert split_like("只有一句。", ["One.", "Two.", "Three."]) is None


@pytest.mark.parametrize("text, parts", [
    ("**加粗。还在加粗。**后面一句。", ["**加粗。还在加粗。**", "后面一句。"]),
    ("[链接。里面](https://x.com)。外面。", ["[链接。里面](https://x.com)。", "外面。"]),
    ("[链接](https://x.com/search?q=1,2)。外面。", ["[链接](https://x.com/search?q=1,2)。", "外面。"]),
    ("__加粗。还在加粗。__后面一句。", ["__加粗。还在加粗。__", "后面一句。"]),
    ("`代码。还是代码。`后面一句。", ["`代码。还是代码。`", "后面一句。"]),
])
def test_links_and_emphasis_are_never_cut_but_sentences_around_them_are(text, parts):
    assert split_like(text, ["First sentence.", "Second sentence."]) == parts


def test_split_paragraph_with_a_link_in_the_english_markdown_still_gets_cut():
    # 英文稿里是 Markdown 链接，项目原文是网页取出的纯文字（2026-11-23 北京一文 2 处因此没切）
    en = "As they [wrote in April](https://doi.org/x), progress is slow. Self-restraint is an illusion.\n"
    zh = "正如他们[四月所写](https://doi.org/x)，进展缓慢。自我约束是幻想。\n"
    split = [Target("p1", "s", "As they wrote in April, progress is slow."), Target("p2", "s", "Self-restraint is an illusion.")]
    result = align_claude_translation(en, zh, split)
    assert result.texts == {"p1": "正如他们[四月所写](https://doi.org/x)，进展缓慢。", "p2": "自我约束是幻想。"}
    assert result.stats["split_failures"] == 0


@pytest.mark.parametrize("text", [
    "**加粗。一直加粗到最后。**",
    "<span>里面。还是里面。</span>外面。",
    "甲 &amp; 乙，丙和丁",
    "第一句。\\*这是字面星号。",
    "访问 https://example.com/?q=1,2 后继续。下一句。",
])
def test_markdown_is_kept_whole_instead_of_risking_broken_formatting(text):
    sources = ["First sentence.", "Second sentence."]
    assert split_like(text, sources) is None
    targets = [Target("p1", "s", sources[0]), Target("p2", "s", sources[1])]
    aligned = align_claude_translation(" ".join(sources), text, targets)
    assert aligned.texts == {"p1": text}


def test_numbered_markdown_split_across_editor_paragraphs():
    en = "2. **Change the direction.** The consumer used to pull. Now producers push."
    zh = "2. **改变方向。** 原先由消费端拉取。现在改由生产端推送。"
    targets = [Target("a", "s", "2. Change the direction. The consumer used to pull."),
               Target("b", "s", "Now producers push.")]
    assert align_claude_translation(en, zh, targets).texts == {
        "a": "2. **改变方向。** 原先由消费端拉取。", "b": "现在改由生产端推送。"}


def test_technical_ampersands_are_not_html_entities():
    assert split_like("布局布线（P&R）。验证。", ["Place and route.", "Verify."]) == ["布局布线（P&R）。", "验证。"]
    assert split_like("A&amp;B。验证。", ["A and B.", "Verify."]) is None


def test_numeric_inequalities_are_not_html():
    assert split_like("薄膜 < 2 nm。厚度 > 10 nm。", ["Thin.", "Thick."]) == ["薄膜 < 2 nm。", "厚度 > 10 nm。"]


def test_quoted_list_can_cross_the_editors_paragraph_boundary():
    en = "> * **Price.** This rose.\n> * **Order.** Some orders shipped. Others are pending.\n> * **Supply.** It held."
    zh = "> * **价格。** 上涨了。\n> * **订单。** 部分已发货。余下待发。\n> * **供应。** 保持稳定。"
    targets = [Target("a", "s", "* Price. This rose. * Order. Some orders shipped.", "blockquote"),
               Target("b", "s", "Others are pending. * Supply. It held.", "blockquote")]
    result = align_claude_translation(en, zh, targets)
    assert result.texts == {"a": "* **价格。** 上涨了。\n* **订单。** 部分已发货。", "b": "余下待发。\n* **供应。** 保持稳定。"}


def test_split_preserves_whitespace_and_quoted_sentence_endings():
    text = "第一句。  第二句说：‘结束！’ 下一句。  "
    parts = split_like(text, ["One.", "Two.", "Three."])
    assert parts == ["第一句。", "  第二句说：‘结束！’", " 下一句。  "]
    assert "".join(parts) == text


def test_clause_fallback_does_not_split_thousands_separators():
    assert split_like("投入 12,000 美元，随后扩大规模", ["One.", "Two."]) == ["投入 12,000 美元，", "随后扩大规模"]


def test_split_requires_targets_and_nonempty_text():
    assert split_like("一句。", []) is None
    assert split_like("   ", ["One."]) is None
    assert split_like("**一句。**", ["One."]) == ["**一句。**"]


def test_multiline_markdown_is_not_split_at_soft_line_break():
    sources = ["First sentence.", "Second sentence."]
    text = "**第一行\n第二行**"
    result = align_claude_translation(" ".join(sources), text, [Target("p1", "s", sources[0]), Target("p2", "s", sources[1])])
    assert result.texts == {"p1": text}


def test_sentence_splitting_does_not_distribute_accidental_target_matches():
    result = align_claude_translation("First alpha.", "第一句。第二句。", [
        Target("p1", "s", "First alpha."), Target("p2", "s", "First alpha."),
    ])
    assert result.texts == {"p1": "第一句。第二句。"}


def test_sentence_splitting_only_applies_to_body_paragraphs():
    result = align_claude_translation("## First alpha. Second beta.", "## 甲。乙。", [
        Target("section:s", "s", "First alpha.", "section"), Target("p1", "s", "Second beta."),
    ])
    assert result.texts == {"section:s": "甲。乙。"}


def test_short_heading_whose_words_all_reappear_in_the_next_paragraph_stays_a_heading():
    # 2026-10-29「华为与 DeepSeek 的共生关系」：标题的每个词都在下一段里，以前标题行拿到了整段正文
    en = (
        "Hardware raises the ceiling, but software lets you reach it.\n\n"
        "## DeepSeek Open Source\n\n"
        "For the 6 repos that received Ascend support, only TileLang is usable; this comes after DeepSeek's open source week.\n\n"
        "## Ascend 950\n\n"
        "We deep-dived into CANN and the Ascend 950 architecture in our earlier article.\n"
    )
    zh = (
        "硬件抬高了上限，软件决定能不能达到。\n\n"
        "## DeepSeek 的开源仓库\n\n"
        "在获得昇腾支持的 6 个仓库中，只有 TileLang 可用；这批支持是在 DeepSeek 开源周之后补上的。\n\n"
        "## 昇腾 950\n\n"
        "我们曾深入剖析过 CANN 与昇腾 950 架构。\n"
    )
    targets = [
        Target("s0/p000", "s0", "Hardware raises the ceiling, but software lets you reach it."),
        Target("section:s1", "s1", "DeepSeek Open Source", "section"),
        Target("s1/p000", "s1", "For the 6 repos that received Ascend support, only TileLang is usable; this comes after DeepSeek's open source week."),
        Target("section:s2", "s2", "Ascend 950", "section"),
        Target("s2/p000", "s2", "We deep-dived into CANN and the Ascend 950 architecture in our earlier article."),
    ]
    result = align_claude_translation(en, zh, targets)
    assert result.texts == {
        "s0/p000": "硬件抬高了上限，软件决定能不能达到。",
        "section:s1": "DeepSeek 的开源仓库",
        "s1/p000": "在获得昇腾支持的 6 个仓库中，只有 TileLang 可用；这批支持是在 DeepSeek 开源周之后补上的。",
        "section:s2": "昇腾 950",
        "s2/p000": "我们曾深入剖析过 CANN 与昇腾 950 架构。",
    }
    assert result.stats["split_failures"] == 0 and result.stats["merged_blocks"] == 0


def test_heading_kept_as_plain_paragraph_in_the_agent_draft_still_aligns():
    # Agent 的英文稿偶尔把标题写成普通段落：打折后仍然够分，照样对上
    result = align_claude_translation("Intro\n\nBody about wafers.\n", "引言\n\n关于晶圆的正文。\n",
                                      [Target("section:s", "s", "Intro", "section"), Target("s/p0", "s", "Body about wafers.")])
    assert result.texts == {"section:s": "引言", "s/p0": "关于晶圆的正文。"}


def test_block_missing_from_project_is_merged_into_previous_paragraph():
    en = "First paragraph about wafer supply.\n\nSubscribe for the full model.\n\nSecond paragraph about HBM demand.\n"
    zh = "关于晶圆供给的第一段。\n\n订阅即可获取完整模型。\n\n关于 HBM 需求的第二段。\n"
    project = [Target("p1", "s", "First paragraph about wafer supply."), Target("p2", "s", "Second paragraph about HBM demand.")]
    result = align_claude_translation(en, zh, project)
    assert result.texts["p1"] == "关于晶圆供给的第一段。\n\n订阅即可获取完整模型。"
    assert result.texts["p2"] == "关于 HBM 需求的第二段。"
    assert result.stats["merged_blocks"] == 1


def test_extra_chinese_block_is_paired_with_its_neighbour_not_dropped():
    en = parse_blocks("## A\n\nOne 2027 paragraph.\n\n## B\n")
    zh = parse_blocks("## 甲\n\n一段 2027。\n\n补充一句。\n\n## 乙\n")
    pairs = dict(pair_blocks(en, zh))
    assert pairs[1] == [1, 2] and pairs[2] == [3]


def test_short_caption_goes_to_its_own_block_not_the_long_paragraph_sharing_its_word():
    # 2026-11-23 TPU 一文：「Source」到处都是被当虚词，「Source: Meta」只剩 "meta"，和下一段长正文打平；
    # 抢走长段之后长段名下挂三段、拼不回原文、拆不开，真正的两段空着
    en = ("Source: Google\n\nSource: Meta\n\n"
          "Muse Spark Open is Meta’s latest open model for agentic inference. "
          "Furthermore, the submission uses HiCache offloading to improve prefix cache hits.\n\n"
          "Source: SemiAnalysis\n\nSource: RadixArk\n")
    zh = ("来源：Google\n\n来源：Meta\n\n"
          "Muse Spark Open 是 Meta 最新的开源模型，用于智能体推理。为了提高前缀缓存命中率，这份提交还启用了 HiCache 卸载。\n\n"
          "来源：SemiAnalysis\n\n来源：RadixArk\n")
    project = [
        Target("p0", "s", "Source: Google"),
        Target("p1", "s", "Source: Meta"),
        Target("p2", "s", "Muse Spark Open is Meta’s latest open model for agentic inference."),
        Target("p3", "s", "Furthermore, the submission uses HiCache offloading to improve prefix cache hits."),
        Target("p4", "s", "Source: SemiAnalysis"),
        Target("p5", "s", "Source: RadixArk"),
    ]
    result = align_claude_translation(en, zh, project)
    assert result.texts["p1"] == "来源：Meta"
    assert result.texts["p2"] == "Muse Spark Open 是 Meta 最新的开源模型，用于智能体推理。"
    assert result.texts["p3"] == "为了提高前缀缓存命中率，这份提交还启用了 HiCache 卸载。"
    assert result.stats["unaligned"] == 0


def test_unmatched_line_between_two_anchors_takes_the_one_leftover_block():
    # 网页把署名折叠成「A, B, and 4 others」，en.md 照抄，项目里是完整名单：词对不上，位置是确定的
    en = ("### Subtitle about TPU inference economics\n\nBy Bryan Shan, Alec Ibarra, and 4 others\n\n"
          "Nov 05, 2026 · Paid\n\nIn November we published a newsletter about TPU sales.\n")
    zh = ("### 关于 TPU 推理经济性的副标题\n\n作者：Bryan Shan、Alec Ibarra 等 6 人\n\n"
          "2026 年 11 月 5 日 · 付费\n\n去年 11 月，我们发表了一篇关于 TPU 销售的文章。\n")
    project = [
        Target("p0", "s", "Subtitle about TPU inference economics", "h3"),
        Target("p1", "s", "By Bryan Shan, Alec Ibarra, Cam Quilici, Kimbo Chen, Wenyao Gao, Dylan Patel, and Myron Xie"),
        Target("p2", "s", "Nov 05, 2026 · Paid"),
        Target("p3", "s", "In November we published a newsletter about TPU sales."),
    ]
    result = align_claude_translation(en, zh, project)
    assert result.texts["p1"] == "作者：Bryan Shan、Alec Ibarra 等 6 人"
    assert result.stats["gap_filled"] == 1 and result.stats["unaligned"] == 0


def test_gap_is_not_filled_when_counts_differ():
    en = "Alpha paragraph about wafers.\n\nUnrelated promo one.\n\nUnrelated promo two.\n\nOmega paragraph about HBM.\n"
    zh = "关于晶圆的阿尔法段。\n\n推广一。\n\n推广二。\n\n关于 HBM 的欧米伽段。\n"
    project = [Target("a", "s", "Alpha paragraph about wafers."), Target("x", "s", "Completely different words here"),
               Target("o", "s", "Omega paragraph about HBM.")]
    result = align_claude_translation(en, zh, project)
    assert "x" not in result.texts and result.stats["gap_filled"] == 0


def test_numbered_paragraph_keeps_its_number_when_project_stores_it_as_text():
    en = ("1. Models fail to realize that chip measurements are confounded.\n"
          "2. Models realize the issues with the chip assay.\n\n"
          "- A bullet item about wafers\n")
    zh = "1. 模型没有意识到芯片测量受到干扰。\n2. 模型意识到芯片检测有问题。\n\n- 关于晶圆的列表项\n"
    project = [
        Target("a", "s", "1. Models fail to realize that chip measurements are confounded."),
        Target("b", "s", "2. Models realize the issues with the chip assay."),
        Target("c", "s", "A bullet item about wafers", "li"),
    ]
    result = align_claude_translation(en, zh, project)
    assert result.texts["a"] == "1. 模型没有意识到芯片测量受到干扰。"
    assert result.texts["b"] == "2. 模型意识到芯片检测有问题。"
    assert result.texts["c"] == "关于晶圆的列表项"
