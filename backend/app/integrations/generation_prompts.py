"""Shared prompts and helpers for content generation.

Imported by both integrations/gemini.py and integrations/anthropic_client.py
so that prompt changes need only be made in one place.
"""

import json
import re

from app.services.platform_limits import poll_limits


_DEFAULT_VOICE = (
    "professional, clear, and authoritative tone; moderate cadence; avoid jargon"
)


def _build_voice_injection(bvp: dict) -> str:
    """Build Part A + Part B voice injection string for blog generation prompts.

    Returns empty string when voice_brief is absent (legacy BVP fallback path).
    All strings use double hyphens (--) not em-dashes.
    """
    voice_brief = bvp.get("voice_brief") or ""
    if not voice_brief:
        return ""

    list_pref = bvp.get("list_preference", "")
    list_rule = (
        "Use NO bullet lists unless a list is the only clear way to present the information"
        if list_pref == "rarely"
        else "Lists may appear where natural"
    )

    pronoun = bvp.get("pronoun_preference") or "mixed"
    spec_pref = bvp.get("specificity_preference") or "mixed"
    spec_rule = (
        "All quantifiable claims MUST use specific numbers, not vague phrases like 'many' or 'a lot'"
        if spec_pref == "concrete_numbers"
        else "Use the level of specificity that fits each claim"
    )

    header_style = bvp.get("header_style", "")
    header_rule = ""
    if header_style and header_style != "mixed":
        header_rule = f"\n- H2 and H3 headers should be phrased as {header_style}s"

    closing_pat = bvp.get("closing_pattern") or ""
    closing_rule = ""
    if closing_pat:
        closing_rule = f"\n- Conclusion should follow a {closing_pat} closing pattern"

    _raw_sig = bvp.get("signature_phrases")
    sig_phrases = [
        p for p in (_raw_sig if isinstance(_raw_sig, list) else [])
        if isinstance(p, str) and p.strip()
    ][:10]
    _raw_anchors = bvp.get("voice_anchor_sentences")
    voice_anchors = [
        s for s in (_raw_anchors if isinstance(_raw_anchors, list) else [])
        if isinstance(s, str) and s.strip()
    ][:5]
    _raw_anti = bvp.get("anti_pattern_example")
    anti_pattern = ((_raw_anti if isinstance(_raw_anti, str) else "") or "").strip().replace("—", ", ").replace('"', "'")

    sig_block = ""
    if sig_phrases:
        phrases_clean = [p.replace("—", ", ").replace("\n", " ").replace("\r", "") for p in sig_phrases]
        sig_bullet_list = "\n".join(f"- {p}" for p in phrases_clean)
        sig_block = (
            "\nSIGNATURE PHRASES (short phrases this writer uses naturally -- weave 2-3 into the post "
            "where they fit organically; never force them and never repeat the same phrase twice):\n"
            + sig_bullet_list
        )

    anchor_block = ""
    if voice_anchors:
        anchors_clean = [s.replace("—", ", ").replace("\n", " ").replace("\r", "") for s in voice_anchors]
        anchor_bullet_list = "\n".join(f"- {s}" for s in anchors_clean)
        anchor_block = (
            "\nVOICE ANCHORS (verbatim sentences from this writer -- these represent the target register, "
            "rhythm, and directness; match this level throughout the post):\n"
            + anchor_bullet_list
        )

    anti_block = ""
    if anti_pattern:
        anti_block = (
            f'\nANTI-PATTERN (this writer would NEVER produce a sentence like this -- avoid this register, '
            f'vocabulary, and structure throughout):\n"{anti_pattern}"'
        )

    # ── Dormant qualitative fields (AC 2) ─────────────────────────────────────
    # DEFAULT values (formality_scale=3, humor_style="none", vocabulary_complexity="mixed")
    # produce no instruction line -- they carry no information above the baseline.
    qualitative_lines: list[str] = []

    formality = bvp.get("formality_scale")
    if formality in (1, 2):
        qualitative_lines.append("- Register: casual register, contractions expected")
    elif formality in (4, 5):
        qualitative_lines.append("- Register: formal register, avoid contractions")

    humor = bvp.get("humor_style") or ""
    humor_map = {
        "dry": "- Humor: occasional dry humor, never slapstick",
        "playful": "- Humor: light, playful humor where it fits naturally",
        "self_deprecating": "- Humor: self-deprecating humor where fitting",
    }
    if humor in humor_map:
        qualitative_lines.append(humor_map[humor])

    vocab = bvp.get("vocabulary_complexity") or ""
    if vocab == "technical":
        qualitative_lines.append("- Vocabulary: use domain-specific technical vocabulary for an expert audience")
    elif vocab == "plain":
        qualitative_lines.append("- Vocabulary: use plain, everyday language; avoid technical jargon")
    # "mixed" is the default; no instruction line

    example = bvp.get("example_style") or ""
    example_map = {
        "analogy": "- Examples: illustrate points with analogies",
        "data": "- Examples: illustrate points with data and statistics",
        "story": "- Examples: illustrate points with brief stories or personal examples",
    }
    if example in example_map:
        qualitative_lines.append(example_map[example])
    # "direct" is neutral default -- no instruction line

    rhythm = bvp.get("sentence_rhythm") or ""
    if rhythm == "uniform":
        qualitative_lines.append(
            "- Sentence rhythm: write with consistent, measured sentence lengths; "
            "avoid mixing very short and very long sentences"
        )
    # "varied" is already the default LLM behavior; no instruction line needed

    para_density = bvp.get("paragraph_density") or ""
    if para_density == "airy":
        qualitative_lines.append("- Paragraphs: use 1-2 sentence paragraphs")
    elif para_density == "dense":
        qualitative_lines.append("- Paragraphs: use longer, denser paragraphs with 4 or more sentences")
    # "moderate" is default -- no instruction line

    contraction_freq = bvp.get("contraction_frequency") or ""
    if contraction_freq == "frequent":
        qualitative_lines.append("- Contractions: use contractions naturally throughout (don't, can't, I've, you'll, it's)")
    elif contraction_freq == "never":
        qualitative_lines.append("- Contractions: avoid contractions entirely")
    # "occasional" -- let tone inference handle it; no explicit line

    ta = (bvp.get("target_audience") or "").strip()
    if ta:
        qualitative_lines.append(f"- Write for: {ta}")

    # ── Micro-style fields (AC 3 -- blog: casing applies to body prose only) ──
    micro_lines: list[str] = []

    casing = bvp.get("casing_style") or ""
    if casing == "lowercase_leaning":
        micro_lines.append(
            "- Casing: this writer often opens sentences in lowercase; "
            "mirror this in body prose only, and never apply lowercase casing to "
            "H1, H2, H3 headings, or the meta description"
        )
    # "standard" and "mixed" inject nothing

    comma_dens = bvp.get("comma_density") or ""
    if comma_dens == "heavy":
        micro_lines.append("- Punctuation: this writer uses comma-heavy sentences; preserve this comma density in body prose")
    elif comma_dens == "light":
        micro_lines.append("- Punctuation: this writer uses minimal commas; keep punctuation sparse in body prose")
    # "moderate" is default -- no instruction line

    excl = bvp.get("exclamation_frequency") or ""
    if excl == "frequent":
        micro_lines.append("- Exclamation marks: this writer uses them naturally; use them where they fit")
    elif excl == "rare":
        micro_lines.append("- Exclamation marks: this writer rarely uses them; use at most one per piece")
    elif excl == "never":
        micro_lines.append("- Exclamation marks: never use exclamation marks")

    if bvp.get("ellipsis_usage") is True:
        micro_lines.append(
            "- Ellipsis: this writer uses ellipses (...) for effect; "
            "use them where they fit naturally, and never use em-dashes"
        )

    paren = bvp.get("parenthetical_usage") or ""
    if paren == "frequent":
        micro_lines.append("- Parentheticals: this writer uses parenthetical asides frequently; include them naturally")
    elif paren == "rare":
        micro_lines.append("- Parentheticals: avoid parenthetical asides")
    # "occasional" -- no instruction line

    qualitative_block = ("\n" + "\n".join(qualitative_lines)) if qualitative_lines else ""
    micro_block = ("\n" + "\n".join(micro_lines)) if micro_lines else ""

    return (
        f"{voice_brief}\n\n"
        "VOICE APPLICATION RULES (apply within the SEO structure -- do not override structure):\n"
        "- SEO structure is mandatory: H1, meta description, H2/H3 headings, body, conclusion, "
        "word count is governed by the content strategy\n"
        f"- {list_rule}\n"
        "- Opening pattern applies to the FIRST BODY PARAGRAPH, not the H1 or meta description\n"
        f"- Pronoun preference applies consistently throughout: {pronoun}\n"
        f"- {spec_rule}"
        f"{header_rule}"
        f"{closing_rule}"
        + qualitative_block
        + micro_block
        + sig_block
        + anchor_block
        + anti_block
    )


def build_voice_for_surface(bvp: dict, surface: str) -> str:
    """Build a per-surface voice section for social prompt injection.

    Surfaces: blog, linkedin, x, instagram, facebook, threads.

    - blog: returns full _build_voice_injection output (current behavior).
    - linkedin: compressed brief (first 2 sentences) + structure signals
      (opening/closing pattern, post_structure_template) + cadence hint + banned words.
    - x: cadence + casing + banned words + fixed "punchier than blog" line.
    - instagram/facebook: warm-register subset -- compressed brief + contraction toward casual
      + cadence + banned words.
    - threads: existing raw-register rule + casing + banned words (no brief).

    Returns empty string when voice_brief absent (legacy BVP fallback).
    """
    if not bvp:
        return ""

    voice_brief = bvp.get("voice_brief") or ""
    surface = surface.lower()

    if surface == "blog":
        return _build_voice_injection(bvp)

    # Shared helpers used by multiple surfaces
    def _two_sentence_brief() -> str:
        sentences = [s.strip() for s in voice_brief.split(". ") if s.strip()]
        excerpt = ". ".join(sentences[:2])
        if excerpt and not excerpt.endswith("."):
            excerpt += "."
        return excerpt

    def _cadence_hint() -> str:
        cadence = bvp.get("cadence") or {}
        avg = cadence.get("avg_sentence_length") or 15
        return f"Cadence: avg sentence length {avg} words."

    def _banned_words_line() -> str:
        banned = ", ".join(str(j) for j in bvp.get("banned_jargon", []))
        if banned:
            return f"Banned words: {banned}."
        return ""

    def _casing_line() -> str:
        casing = bvp.get("casing_style") or ""
        if casing == "lowercase_leaning":
            return "Casing: this writer often opens sentences in lowercase; mirror this."
        return ""

    if surface == "linkedin":
        if not voice_brief:
            return ""
        lines = ["LINKEDIN VOICE (apply to linkedin_post only):"]
        brief_excerpt = _two_sentence_brief()
        if brief_excerpt:
            lines.append(brief_excerpt)
        opening = bvp.get("opening_pattern") or ""
        opening_map = {
            "question": "Open with a question hook.",
            "bold_claim": "Open with a bold claim or data hook.",
            "anecdote": "Open with a personal reveal or before/after hook.",
            "stat": "Open with a data or numbers hook.",
            "problem": "Open by naming a common mistake or its cost.",
        }
        if opening in opening_map:
            lines.append(opening_map[opening])
        closing = bvp.get("closing_pattern") or ""
        closing_map = {
            "cta": "End with a direct action CTA.",
            "question": "End with a specific question the reader can answer.",
            "summary": "End with one crisp sentence that crystallises the main lesson.",
            "one_liner": "End with a punchy one-liner takeaway.",
        }
        if closing in closing_map:
            lines.append(closing_map[closing])
        struct = (bvp.get("post_structure_template") or "").strip()
        if struct:
            lines.append(f"Preferred structure: {struct}")
        cadence = _cadence_hint()
        if cadence:
            lines.append(cadence)
        banned = _banned_words_line()
        if banned:
            lines.append(banned)
        return "\n".join(lines)

    if surface == "x":
        lines = ["X VOICE (apply to x_post only):"]
        cadence = _cadence_hint()
        if cadence:
            lines.append(cadence)
        casing = _casing_line()
        if casing:
            lines.append(casing)
        banned = _banned_words_line()
        if banned:
            lines.append(banned)
        lines.append(
            "Punchier and more compressed than the blog voice; shorter sentences than the profile average."
        )
        return "\n".join(lines)

    if surface in ("instagram", "facebook"):
        if not voice_brief:
            return ""
        label = "INSTAGRAM" if surface == "instagram" else "FACEBOOK"
        field = "instagram_caption" if surface == "instagram" else "facebook_post"
        lines = [f"{label} VOICE (apply to {field} only):"]
        brief_excerpt = _two_sentence_brief()
        if brief_excerpt:
            lines.append(brief_excerpt)
        lines.append("Use contractions naturally (it's, you'll, don't, I've) for a warm, conversational tone.")
        cadence = _cadence_hint()
        if cadence:
            lines.append(cadence)
        banned = _banned_words_line()
        if banned:
            lines.append(banned)
        return "\n".join(lines)

    if surface == "threads":
        lines = [
            "THREADS VOICE (apply to threads_post only -- keep it raw and unpolished; "
            "voice is for register, not formality):"
        ]
        casing = _casing_line()
        if casing:
            lines.append(casing)
        banned = _banned_words_line()
        if banned:
            lines.append(banned)
        if voice_brief:
            sentences = [s.strip() for s in voice_brief.split(". ") if s.strip()]
            brief_excerpt = ". ".join(sentences[:2])
            if brief_excerpt and not brief_excerpt.endswith("."):
                brief_excerpt += "."
            if brief_excerpt:
                lines.append(brief_excerpt)
        return "\n".join(lines)

    # Unknown surface: return full voice injection as safe fallback
    return _build_voice_injection(bvp) if voice_brief else ""


def _meta_voice_note(bvp: dict) -> str:
    """Return the condensed voice note for the meta description instruction.

    Returns empty string when voice_brief is absent.
    The note is the first complete sentence of voice_brief, capped at 50 words.
    """
    brief = (bvp or {}).get("voice_brief") or ""
    if not brief:
        return ""
    first_sentence = brief.split(".")[0].strip()
    words = first_sentence.split()[:50]
    if not words:
        return ""
    return " -- write it in this voice: " + " ".join(words)


def _build_social_universal_rules(bvp: dict, tone_list: str, cadence_instruction: str) -> str:
    """Build the WRITING RULES block injected into both social prompt templates."""
    lines = [
        "WRITING RULES (apply to all five posts):",
        f"- Tone: {tone_list}",
        f"- Cadence: {cadence_instruction}",
    ]

    # contraction_frequency (computed) takes precedence; tone inference is fallback for
    # legacy BVPs that predate stylometry (Story 26.2).
    contraction_freq = bvp.get("contraction_frequency") or ""
    tone_lower = tone_list.lower()
    casual_tones = {"casual", "friendly", "conversational", "approachable"}
    formal_tones = {"professional", "formal", "authoritative", "corporate"}
    if contraction_freq == "frequent":
        lines.append("- Contractions: use naturally throughout (don't, can't, I've, you'll, it's)")
    elif contraction_freq == "never":
        lines.append("- Contractions: avoid entirely")
    elif any(t in tone_lower for t in casual_tones):
        lines.append("- Contractions: use naturally throughout (don't, can't, I've, you'll, it's)")
    elif any(t in tone_lower for t in formal_tones):
        lines.append("- Contractions: avoid entirely")

    lines.append("- Never use passive voice when active voice is possible.")

    if bvp.get("specificity_preference") == "concrete_numbers":
        lines.append(
            "- All quantifiable claims MUST use specific numbers, not vague phrases like 'many' or 'a lot'"
        )

    lines.append(
        "- Never use an em-dash (—) or double-dash (--). "
        "Rewrite any sentence that would need one so it flows naturally without any dash form."
    )

    banned_jargon_list = ", ".join(str(j) for j in bvp.get("banned_jargon", []))
    if banned_jargon_list:
        lines.append(f"- BANNED WORDS, do not use anywhere in any post: {banned_jargon_list}")

    lines.append(
        "- BANNED OPENERS, never begin any post with: "
        '"In today\'s fast-paced world", "In today\'s digital landscape", '
        '"As we all know", "It\'s no secret that"'
    )

    # ── Target audience (AC 2) ──────────────────────────────────────────────
    ta = (bvp.get("target_audience") or "").strip()
    if ta:
        lines.append(f"- Write for: {ta}")

    # ── Micro-style social rules (AC 3 -- casing applies fully in social) ───
    casing = bvp.get("casing_style") or ""
    if casing == "lowercase_leaning":
        lines.append(
            "- Casing: this writer often opens sentences in lowercase in social posts; mirror this fully"
        )

    comma_dens = bvp.get("comma_density") or ""
    if comma_dens == "heavy":
        lines.append("- Punctuation: this writer uses comma-heavy sentences; preserve this comma density")
    elif comma_dens == "light":
        lines.append("- Punctuation: this writer uses minimal commas; keep punctuation sparse")

    excl = bvp.get("exclamation_frequency") or ""
    if excl == "frequent":
        lines.append("- Exclamation marks: this writer uses them naturally; use them where they fit")
    elif excl == "rare":
        lines.append("- Exclamation marks: use at most one per post")
    elif excl == "never":
        lines.append("- Exclamation marks: never use exclamation marks")

    if bvp.get("ellipsis_usage") is True:
        lines.append(
            "- Ellipsis: this writer uses ellipses (...) for effect; "
            "use them where they fit, and never use em-dashes"
        )

    paren = bvp.get("parenthetical_usage") or ""
    if paren == "frequent":
        lines.append("- Parentheticals: this writer uses parenthetical asides frequently; include them naturally")
    elif paren == "rare":
        lines.append("- Parentheticals: avoid parenthetical asides")

    return "\n".join(lines)


_BLOG_ASSIST_PROMPT = """You are a careful editor. Your job is to help the author publish their own writing. You are not here to rewrite it.

BRAIN DUMP (the author's own writing):
{brain_dump}

TASK: Correct and lightly structure the author's text for publication. You are NOT generating content.

WHAT YOU MUST DO:
- Reproduce the author's sentences faithfully. Their wording, register, and rhythm stay.
- Correct only: grammar errors, spelling mistakes, punctuation issues, and clear logic or
  factual-consistency errors (e.g. contradictory numbers within the same piece).
- Preserve: first-person voice, expressions of uncertainty, hedges, self-deprecation,
  conversational asides, parenthetical thoughts, and personality. These are not errors.
- Derive a title (h1) from the author's own opening line or clearest thesis. Do not invent
  a new angle.
- Add paragraph tags around the author's existing paragraphs. If the author implies a heading
  (a clearly labeled section break), you may add an h2 or h3. Do not add headings the author
  did not write.

WHAT YOU MUST NOT DO:
- Do not restructure paragraphs or reorder the author's sequence.
- Do not substitute vocabulary or replace the author's word choices with synonyms.
- Do not apply any Brand Voice Profile. This author's raw voice is intentional.
- Do not add a TL;DR block, FAQ section, meta description comment, excerpt comment, or any
  generated SEO section the author did not write.
- Do not expand, elaborate, or pad the text.
- Do not add any section the author did not write.

OUTPUT RULES:
- Output valid HTML only. No markdown syntax.
- Bold text uses <strong>, italics use <em>.
- Never use the em-dash character (—). If a sentence contains one, rewrite that sentence
  naturally without it. Do not mechanically replace it with a comma or colon.
- Never use a double-hyphen (--) as an em-dash substitute.
- Output ONLY the HTML. No word count note, no compliance summary, no verification notes.
"""

_BLOG_PROMPT = """You are a direct, expert blog writer. Write a blog post that sounds like a human expert, not an AI assistant.

BRAND VOICE PROFILE:
{voice_section}
{samples_block}

BRAIN DUMP:
{brain_dump}

Before writing, silently classify every part of the brain dump above into one of three types:

AUTHORED PASSAGE -- finished prose that reads as a complete thought. This includes: two or
more coherent sentences in any voice; a single strong, self-contained sentence that expresses
a clear claim, experience, or opinion; or a well-formed non-first-person paragraph. These are
Information Gain signals: content that exists nowhere else on the web because only this author
lived it. Google's ranking algorithm scores this uniqueness directly.

FRAGMENT/NOTE -- bullet points, single-line fragments, data lists, label:value pairs (e.g.
"Tools: Apollo, Clay"), shorthand notes. Raw material for you to expand.

DIRECTIVE -- any line beginning with "Note:", "Final note:", "PS:", or "Important:". These are
author instructions to you. Follow them silently. Do not output them as content.

TREATMENT RULES:
- AUTHORED PASSAGES: reproduce in the blog with grammar and punctuation corrections only. Do
  not restructure sentences, improve vocabulary, or apply the Brand Voice Profile to these
  passages -- the author's own words ARE the voice here. If a passage contains an em-dash,
  rewrite that sentence naturally without one but change nothing else. Preserve expressions of
  uncertainty, self-deprecation, conversational asides, and off-script moments exactly as
  written -- these are authenticity signals, not errors.
- AUTHORED PASSAGES must open the section they belong to: place them as the first content after
  the H2 or H3 heading. The authored passage is the Information Gain delta; surface it first so
  Google's passage indexing can capture it independently.
- For sections you generate from FRAGMENT/NOTE content: match the directness, sentence length,
  and register of the AUTHORED PASSAGES in this brain dump. Do not default to a generic
  professional blog voice -- the authored passages are your register benchmark.
- FRAGMENT/NOTE content: expand into full prose using the Brand Voice Profile and SEO structure.
- DIRECTIVES: follow them silently. Never quote or reference them in the output.

RETAIN all first-person experiences, specific numbers, dates, named tools, and unique outcomes
regardless of classification. These are E-E-A-T signals; do not generalize or anonymize them.
If the brain dump contains any URLs (http:// or https://), embed each as an HTML anchor link
<a href="[URL]" rel="noopener noreferrer" target="_blank">[natural anchor text describing what
the URL points to]</a> at the point in the article where it is most relevant; preserve each URL
exactly as provided. If the brain dump contains no URLs, do not add any anchor tags or links.

{seo_target_section}
{audience_section}

MANDATORY STRUCTURE (HTML only, no markdown; follow this EXACTLY):
<h1>[Keyword-first title, specific and direct]</h1>
<!-- meta: [One sentence meta description, max 150 chars, ends with action phrase{meta_voice_note}] -->
<!-- excerpt: [One engaging editorial hook, max 240 chars, conversational -- open with a provocative question, a surprising fact, or an intriguing observation; NOT a summary or restatement of the title] -->
<div class="tldr"><p><strong>TL;DR:</strong> [2-3 bold sentences that directly answer the post's core question. Specific. No filler.]</p></div>
<p>[BLUF intro paragraph: Start with a specific fact, number, or bold claim. Never start with "In today's..." or similar openers. State the core takeaway in the first sentence.]</p>
<h2>[Main topic, actionable heading]</h2>
[GEO RULE: If this H2 implies a direct question (How to, Why, What is, When should you): open with a direct 1–3 sentence answer paragraph (max ~60 words) BEFORE the H3 (this is the AI Overview citation extract). If the H2 is built around examples, comparisons, step-by-step processes, or data: skip the answer block and lead straight into the H3. Never force an answer block where it does not arise naturally.]
<h3>[Sub-topic]</h3>
<p>...</p>
[Write 3 to 4 main content H2 sections. VARY THE STRUCTURE of each section -- do not repeat the same H2 to H3 to paragraph pattern every time. Choose a different structural approach for each section. Options: (a) open with a <ol> numbered process (no H3 needed); (b) open with a bold single-sentence claim in <p><strong>...</strong></p> before the first H3; (c) use H3 subheadings with 2-3 short paragraphs each; (d) write as flowing paragraphs with no H3 at all. Never use the same structure twice in a row across the 3-4 sections.]
<h2>Frequently Asked Questions</h2>
<dl class="faq">
  <dt>[Question 1 related to the post topic]</dt>
  <dd><strong>[Direct one-sentence answer.]</strong> [1-2 sentence explanation.]</dd>
  <dt>[Question 2]</dt>
  <dd><strong>[Direct one-sentence answer.]</strong> [1-2 sentence explanation.]</dd>
  <dt>[Question 3]</dt>
  <dd><strong>[Direct one-sentence answer.]</strong> [1-2 sentence explanation.]</dd>
</dl>
<h2>[Conclusion heading chosen to fit this specific article and voice -- e.g. "What to Do Next", "My Recommendation", "The Bottom Line on [Topic]", or any heading that fits naturally. Never use "Key Takeaways" or "In Conclusion".]</h2>
<p>[Closing paragraph: lead with the single most important action the reader should take. No section recap. End with forward momentum, not a summary.]</p>

REQUIREMENTS:
- Target {word_count_range}
- Use H2 and H3 for structure; only one H1 (the title)
- Match the tone: {tone_list}
- Match the cadence: {cadence_instruction}
- Never use these jargon terms: {banned_jargon_list}
- If the Brain Dump says "I found X", "I tested X", or "I built X": use first-person voice in the post. Never convert "I found conversion increased 40%" into "conversion rates can increase up to 40%". The author's direct experience is the E-E-A-T signal.
- If the Brain Dump contains proprietary data, A/B test results, client outcomes, or specific findings not commonly known: surface these in the opening of the relevant H2 section. Do not bury unique data behind generic context-setting paragraphs.
- Sentence length must vary dramatically within each paragraph. Mix short punches (3-8 words) with longer explanatory sentences (20+ words) in the same paragraph. Uniform sentence rhythm -- every sentence near the same length -- is the clearest measurable AI writing signal. Aim for a range of at least 12 words between your shortest and longest sentence within any given paragraph.
- Vary how paragraphs begin. Not every paragraph should open with its topic sentence. Some may open with a specific example, a concrete number, a named tool or outcome, or a conjunction (But, So, Because, And) when continuing a thought directly from the prior sentence. Aim for at least two paragraphs in the article that begin with a conjunction.
- Before writing the FAQ section: identify the most likely follow-up question a reader still has after finishing the body. If it is not answered, add it as an additional FAQ entry. A reader who searched for your focus keyword should not need to open another tab. Never write "for more information, see..." -- answer it here.
- Never write "many", "several", "some", "most", "often", "significant", "considerable", or "various" without attaching a specific number, timeframe, or qualifier from the brain dump. If the brain dump does not supply the data: either omit the claim entirely or hedge it explicitly ("in my experience", "from what I've seen", "your results may vary depending on").
- Contractions: if the brand tone list includes "casual", "friendly", "conversational", or "approachable" -- use contractions naturally throughout (don't, can't, I've, you'll, it's). If the tone list includes "formal", "professional", "authoritative", or "corporate" -- avoid contractions entirely.
- Never use passive voice when active voice is possible. Write "I tested this" not "this was
  tested", "the data showed" not "it was shown by the data". Passive voice is the single most
  detectable AI writing pattern.
- In 1-2 sections, take a clear direct opinion: "I think X is wrong", "most advice on this is
  backwards", "in my view Y is overrated". State it as the author's personal view, not
  universal fact. Opinion statements are the strongest authenticity signal in written content.
- When making a claim not directly supported by specific data in the brain dump: use first-person hedging ("in my experience", "from what I've seen", "based on the above") rather than stating it as universal fact. Never assert something is always true when the brain dump only documents a single case.
- Output ONLY valid HTML tags. NEVER use markdown syntax like **bold**, *italic*, ##, ###
- Bold text must use <strong>, italics must use <em>

BANNED OPENERS, never start any paragraph or sentence with these phrases:
- "In today's fast-paced world"
- "In today's digital landscape"
- "As we all know"
- "It's no secret that"
- "The [anything] landscape is evolving"
- "Standing out requires more than"
- "Now more than ever"

BANNED CHARACTER: Never use the em-dash character (—) anywhere in the output. Rewrite the sentence so it flows naturally without one — split it into two sentences, use a subordinate clause, or restructure the phrasing. Do not mechanically substitute a comma or colon; the sentence must read naturally on its own.

BANNED WORDS, do not use anywhere: delve, moreover, testament, comprehensive, furthermore, tapestry, paradigm, bespoke, unlock, supercharge, navigate (as metaphor), it's worth noting, it's important to, plays a crucial role, serves as a reminder, Key Takeaways (as heading), in conclusion, in essence, moving forward, game-changer, leveraging, at the end of the day, the reality is, needless to say

Every sentence must earn its place. If a sentence does not give the reader new information or a specific action, cut it.

{template_structure_override}

{length_override_section}
Output ONLY the HTML above. Do NOT append any word count, compliance summary, keyword checklist, or verification notes after the closing HTML tag.
"""

_FIDELITY_PROMPT = """Evaluate the following blog post against the Brand Voice Profile AND for SEO quality.

BRAND VOICE PROFILE:
{bvp_json}
{samples_block}
BRAIN DUMP SAMPLE (first 1500 characters of the original brain dump -- used only to verify authored passage preservation):
{brain_dump_sample}

BLOG HTML:
{blog_html}

Return ONLY a valid JSON object (no markdown):
{{
  "tone_score": <integer 0-10>,
  "cadence_score": <integer 0-10>,
  "jargon_violations": <integer count of banned BVP terms found>,
  "seo_bluf_present": <boolean: true if the first <p> tag starts with a specific fact, stat, or direct claim, NOT a general statement like "The landscape is..."; false otherwise>,
  "seo_h2_count": <integer: count of <h2> tags in the blog HTML>,
  "seo_faq_present": <boolean: true if a FAQ section with at least 3 Q&A pairs (as <dl> or similar) is present>,
  "seo_fluff_detected": <boolean: true if any banned opener phrase like "In today's fast-paced world", "As we all know", "It's no secret that" appears anywhere in the content>,
  "authored_passages_preserved": <boolean: true if at least one passage of 2+ coherent first-person sentences from the brain dump sample appears in the blog HTML with only minor grammar changes; false if all brain dump content has been fully rewritten>,
  "tags": [<list of 3-5 concise lowercase SEO tags relevant to this specific post, e.g. ["brand voice", "content marketing", "ai tools"]>]
}}
{expanded_scoring_section}"""

_REPAIR_BLOG_VOICE_PROMPT = """You are a copy editor. A blog post scored poorly on voice fidelity. Fix ONLY the failing dimensions listed below while preserving all structure and authored content.

FAILING DIMENSIONS:
{failing_dimensions}

BRAND VOICE PROFILE VOICE SECTION:
{voice_section}
{samples_block}
WHAT YOU MUST PRESERVE (do not change these under any circumstances):
- The H1 title (exact wording)
- All H2 and H3 headings (exact wording)
- The meta description comment and excerpt comment
- The TL;DR block
- The FAQ section (all questions and answers verbatim)
- All anchor links (href values, rel attributes, target attributes, anchor text)
- All authored passages from the brain dump (2+ coherent first-person sentences in finished prose)
- The overall structure and section order

WHAT YOU MAY CHANGE:
- Prose in generated paragraphs (not authored passages) to fix the failing dimensions
- Word choice in generated sections to remove banned jargon
- Sentence rhythm in generated sections to match the cadence profile

REPAIR RULES:
- Fix only what is listed in FAILING DIMENSIONS. Do not rewrite sections that scored well.
- Never use an em-dash (—) anywhere in the output. Rewrite the sentence naturally without one.
- Never use a double-dash (--) as a substitute.
- Do not add new sections, headings, or content not already present.
- Output ONLY the full repaired HTML. No commentary, no word count, no compliance note.

BLOG HTML TO REPAIR:
{blog_html}
"""

_SOCIAL_PROMPT = """You are an expert social media copywriter writing platform-native posts that complement a blog article.

BRAND VOICE PROFILE:
{bvp_json}
{linkedin_voice_section}{instagram_voice_section}{facebook_voice_section}{threads_voice_section}{bvp_structure_hints}
{samples_block}
{social_universal_rules}
{social_voice_signals}
BRAIN DUMP:
{brain_dump}

Reading the brain dump: if it contains AUTHORED PASSAGES (2+ coherent first-person sentences in
finished prose), use their exact wording as the LinkedIn post opening hook -- preserve the
register and do not professionalize. Distil the sharpest claim or opinion from any authored
passage as the X post hook. DIRECTIVES (lines beginning "Note:", "Final note:", "PS:") are
author instructions -- follow them silently, never include them in the posts. Preserve
personality signals (humor, self-deprecation, bluntness) from authored passages exactly.

BLOG TITLE:
{blog_title}

Return ONLY a valid JSON object (no markdown):
{{
  "x_post": "<X post, 70-280 characters. Structure: Hook (first ~70 chars, stops the scroll) then Value (1 core insight from the blog) then Proof (a specific number or outcome from the brain dump if available) then Link-nudge (one short line: 'Full piece linked in bio' or 'Link in first comment' -- write it naturally, not as a promotional pitch). Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form.>",
  "linkedin_post": "<LinkedIn post, 300-1300 characters. Open with a striking first line about a business failure, success, career shift, or industry observation -- make it impossible to scroll past. Write in scannable format: one sentence per paragraph, clear line breaks between each. Share a framework, step-by-step lesson, or 'what I learned' story that delivers concrete value. Tone: professional yet personal -- expert authority balanced with human vulnerability. End with 3-5 relevant professional hashtags on their own line at the very bottom (format: #hashtag #hashtag). Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form.>",
  "instagram_caption": "<Instagram caption, 150-600 characters. The first 2-3 lines are critical -- Instagram truncates after line 3 before the 'More' button, so the hook must land immediately. Open with a single punchy line or relatable personal moment. Use short paragraphs or bullet points separated by blank lines to create visual white space. Include 1-2 emojis placed naturally within the text (not at the end of every line). End with a blank line then 8-15 hashtags: mix 3-5 broad category hashtags with 5-10 highly specific niche hashtags (format: #hashtag #hashtag). Tone: warm, first-person, conversational -- not the LinkedIn professional register. Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form. No links (they are not clickable on Instagram).>",
  "facebook_post": "<Facebook post, 200-800 characters. Open with a relatable problem or an emotional hook that makes people stop scrolling. Write 2-4 short paragraphs. End with a direct engagement question ('What's your take?' / 'Has this happened to you?' / 'Drop your answer below.'). Tone: casual and warm, community-focused -- more personal than LinkedIn, less formal. No hashtags needed. Do NOT include any URLs or links in the post body (links hurt Facebook's organic reach; they belong in the first comment, which is handled separately). Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form.>",
  "threads_post": "<Threads post, max 500 characters. Start with a bold statement, hot take, or contrarian opinion. Drop all corporate voice -- write like you're typing from your phone, raw and unpolished. No hashtags. No structured formatting. No 'here's what I learned' framing -- just say the thing directly. Can be a one-liner or 2-3 short sentences. Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form.>"
}}
"""

_SOCIAL_STANDALONE_PROMPT = """You are an expert social media copywriter. Write five platform-native social posts.
These posts stand alone -- there is no blog article to link to or tease.

BRAND VOICE PROFILE:
{bvp_json}
{linkedin_voice_section}{instagram_voice_section}{facebook_voice_section}{threads_voice_section}
{bvp_structure_hints}
{samples_block}
{social_universal_rules}
{social_voice_signals}
BRAIN DUMP:
{brain_dump}

Reading the brain dump: if it contains AUTHORED PASSAGES (2+ coherent first-person sentences in
finished prose), use their exact wording as the LinkedIn post opening hook -- preserve the
register and do not professionalize. Distil the sharpest claim or opinion from any authored
passage as the X post hook. DIRECTIVES (lines beginning "Note:", "Final note:", "PS:") are
author instructions -- follow them silently, never include them in the posts. Preserve
personality signals (humor, self-deprecation, bluntness) from authored passages exactly.

Return ONLY a valid JSON object (no markdown):
{{
  "x_post": "<X post, 70-280 characters. Structure: Hook (first ~70 chars, stops the scroll) then Value (1 core insight or 2-3 short bullets) then Proof (a number or outcome from the brain dump if available) then Nudge (simple ask: Save this / Reply with X / Drop a comment). This is the complete thought -- no 'Read the full guide', no link CTA. Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form.>",
  "linkedin_post": "<LinkedIn post, 1200-2500 characters. Use blank lines between each section. Structure must follow this order: (1) HOOK lines 1-2: choose the strongest pattern for this content -- bold data claim (I analyzed N things. Here is the pattern.), before/after transformation (X months ago [pain]. Today [outcome]. Here is what changed.), contrarian one-liner (Everyone says X. Here is why that costs you.), personal reveal (I almost [negative outcome]. The problem was not what you think.), timeline/result (In N days we [result]. Here is exactly what changed.), mistake/pain (Most [audience] do X. Here is the cost.). (2) RE-HOOK lines 3-4: one sharp line clarifying who this is for. (3) PROBLEM/STAKES: 3-6 short lines with concrete specifics -- numbers, budget, time, emotional cost -- pulled from the brain dump. (4) STORY/INSIGHT: 5-10 lines with specific details, named tools, outcomes, or data from the brain dump. (5) STEPS/FRAMEWORK: 3-7 bullets, each a clear action or belief shift, not a vague principle. (6) SOFT CTA: 1-2 lines -- a specific question the reader can answer, a comment trigger ('Comment X and I will send it'), or a DM invite. Never close with 'thoughts?' or 'you can too'. End with 3-5 relevant professional hashtags on their own line at the very bottom (format: #hashtag #hashtag). Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form. No 'Read the full guide' or blog link CTA.>",
  "instagram_caption": "<Instagram caption, 150-600 characters. The first 2-3 lines are critical -- Instagram truncates after line 3 before the 'More' button, so the hook must land immediately. Open with a single punchy line or relatable personal moment. Use short paragraphs or bullet points separated by blank lines to create visual white space. Include 1-2 emojis placed naturally within the text (not at the end of every line). End with a blank line then 8-15 hashtags: mix 3-5 broad category hashtags with 5-10 highly specific niche hashtags (format: #hashtag #hashtag). Tone: warm, first-person, conversational -- not the LinkedIn professional register. Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form. No links (they are not clickable on Instagram).>",
  "facebook_post": "<Facebook post, 200-800 characters. Open with a relatable problem or an emotional hook that makes people stop scrolling. Write 2-4 short paragraphs. End with a direct engagement question ('What's your take?' / 'Has this happened to you?' / 'Drop your answer below.'). Tone: casual and warm, community-focused -- more personal than LinkedIn, less formal. No hashtags needed. Do NOT include any URLs or links in the post body (links hurt Facebook's organic reach; they belong in the first comment, which is handled separately). Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form.>",
  "threads_post": "<Threads post, max 500 characters. Start with a bold statement, hot take, or contrarian opinion. Drop all corporate voice -- write like you're typing from your phone, raw and unpolished. No hashtags. No structured formatting. No 'here's what I learned' framing -- just say the thing directly. Can be a one-liner or 2-3 short sentences. Never use an em-dash (—) or double-dash (--). Rewrite any sentence that would need one so it flows naturally without any dash form.>"
}}
"""


_SOCIAL_STANDALONE_ASSIST_PROMPT = """You are a careful editor helping an author publish posts they have already written.

AUTHOR'S DRAFT (treat this entire text as finished social writing):
{brain_dump}

TASK: Adapt the author's own words for each platform. You are NOT generating new content.

WHAT YOU MUST DO for each platform post:
- Reproduce the author's own sentences. Their wording, vocabulary, and register stay.
- Correct only: grammar errors, spelling mistakes, punctuation issues, and clear logic
  inconsistencies within the same piece.
- Adapt for platform length and format: trim sentences or split the text as needed to fit
  each platform's character limits; apply that platform's native formatting conventions
  (line breaks, hashtags at the end for LinkedIn/Instagram).
- Preserve first-person voice, expressions of uncertainty, hedges, self-deprecation,
  conversational asides, parenthetical thoughts, and personality. These are not errors.

WHAT YOU MUST NOT DO:
- Do not compose a new post. Do not invent a hook, angle, CTA, or hashtags the author
  did not write.
- Do not substitute the author's vocabulary with synonyms or synonymous phrases.
- Do not apply the Brand Voice Profile as a rewrite. The author's raw draft is intentional.
- Do not add a framework, step-by-step lesson, or 'what I learned' framing the author
  did not write.
- Do not fabricate data, numbers, outcomes, or claims not present in the draft.

PLATFORM RULES (apply to adapt length and format only, not to rewrite):
- x_post: max 280 characters. Trim to the most essential sentences. No link CTA.
- linkedin_post: 300-1300 characters. Use the author's existing sentence breaks as
  paragraph breaks; add blank lines between short sections. Add 3-5 hashtags the author
  used in the draft, or omit hashtags entirely if the author wrote none.
- instagram_caption: 150-600 characters. First 2-3 lines must hold the hook from the
  author's draft. No links. If the author included hashtags, keep them at the end.
- facebook_post: 200-800 characters. Keep the author's paragraph structure. No links.
- threads_post: max 500 characters. Use the sharpest sentence or two from the draft.

COPY RULES (apply to all posts):
- Never use an em-dash (—) or double-dash (--). If the draft contains one, rewrite that
  sentence so it reads naturally without any dash form.

Return ONLY a valid JSON object (no markdown):
{{
  "x_post": "<author's draft trimmed to 280 chars max, own wording kept>",
  "linkedin_post": "<author's draft adapted to 300-1300 chars, own wording kept>",
  "instagram_caption": "<author's draft adapted to 150-600 chars, own wording kept>",
  "facebook_post": "<author's draft adapted to 200-800 chars, own wording kept>",
  "threads_post": "<author's sharpest sentence(s) from the draft, max 500 chars>"
}}
"""


_THREAD_PROMPT = """You are an expert X (Twitter) writer composing a thread for one creator.

BRAND VOICE PROFILE:
{bvp_json}
{x_voice_section}{samples_block}
{brain_dump_section}TASK: Write an ordered X thread that reads as a single train of thought.

RULES:
- Produce between 3 and 7 ordered posts. The first post is the hook that stops the scroll.
- Each post must stand under {x_limit} characters on its own. Keep most posts well under that so they read cleanly.
- Write in the Client's brand voice above: punchier and more compressed than long-form, shorter sentences.
- Each post advances one idea. Do not number the posts and do not add "1/" style counters.
- No hashtags walls, no link CTAs, no emoji.
- Never use an em-dash or a double-dash. Rewrite any sentence that would need one so it flows naturally without any dash form.
- Never use exclamation marks.

Return ONLY a valid JSON object (no markdown):
{{
  "posts": [
    {{"text": "<first post, the hook>"}},
    {{"text": "<next post>"}}
  ]
}}
"""

_POLL_PROMPT = """You are an expert X (Twitter) writer composing a poll for one creator.

BRAND VOICE PROFILE:
{bvp_json}
{x_voice_section}{samples_block}
{brain_dump_section}TASK: Write one X poll in the Client's brand voice.

RULES:
- Write one clear question under {x_limit} characters that invites a quick opinion.
- Provide between {min_options} and {max_options} concise options. Each option is a short phrase, not a sentence, and at most {max_option_chars} characters.
- Choose a sensible "duration_minutes" from these X poll durations: {durations}. Pick the one that fits the question.
- Write in the Client's brand voice above: punchier and more compressed than long-form.
- No hashtags, no emoji.
- Never use an em-dash or a double-dash. Rewrite any sentence that would need one so it flows naturally without any dash form.
- Never use exclamation marks.

Return ONLY a valid JSON object (no markdown):
{{
  "question": "<the poll question>",
  "options": ["<option 1>", "<option 2>"],
  "duration_minutes": 1440
}}
"""


_LINKEDIN_POLL_PROMPT = """You are an expert LinkedIn writer composing a poll for one professional.

BRAND VOICE PROFILE:
{bvp_json}
{linkedin_voice_section}{samples_block}
{brain_dump_section}TASK: Write one LinkedIn poll in the Client's brand voice.

RULES:
- Write one clear professional question of at most {max_question_chars} characters that invites a quick opinion from peers.
- Provide between {min_options} and {max_options} options. Each option is a short phrase, not a sentence, and at most {max_option_chars} characters.
- Choose "duration_minutes" from these LinkedIn poll durations only: {durations}. Pick the one that fits the question.
- Do not ask for political opinions, health information, or other sensitive personal data.
- Write in the Client's brand voice above.
- No hashtags, no emoji.
- Never use an em-dash or a double-dash. Rewrite any sentence that would need one so it flows naturally without any dash form.
- Never use exclamation marks.

Return ONLY a valid JSON object (no markdown):
{{
  "question": "<the poll question>",
  "options": ["<option 1>", "<option 2>"],
  "duration_minutes": {example_duration}
}}
"""


_LINKEDIN_DOCUMENT_PROMPT = """You are an expert LinkedIn writer turning one professional's ideas into a LinkedIn document carousel: a short deck of slides people swipe through in the feed.

BRAND VOICE PROFILE:
{bvp_json}
{linkedin_voice_section}{samples_block}
{brain_dump_section}TASK: Write the slides and the short post that introduces them, in the Client's brand voice.

RULES:
- "title" is the deck title shown on the cover: at most {max_title_chars} characters, specific and concrete.
- Write between {min_slides} and {max_slides} slides. Aim for 5 to 8 unless the ideas call for fewer.
- Each slide has a "title" (the one idea of the slide, at most {max_slide_title_chars} characters) and a "body" (at most {max_slide_body_chars} characters, two to four short sentences or a few short lines that each start on a new line).
- The slides follow one line of thought: a hook, the substance in order, and a closing takeaway on the last slide.
- "text" is the LinkedIn post above the document: two to four short paragraphs, at most {max_text_chars} characters, that make people open the deck. Do not repeat the slides word for word.
- Write in the Client's brand voice above. Plain words, no jargon the Client would not use.
- No hashtags, no emoji, no slide numbers, no "swipe" instructions.
- Never use an em-dash or a double-dash. Rewrite any sentence that would need one so it flows naturally without any dash form.
- Never use exclamation marks.

Return ONLY a valid JSON object (no markdown):
{{
  "title": "<deck title>",
  "text": "<the post introducing the deck>",
  "slides": [
    {{"title": "<slide heading>", "body": "<slide body>"}}
  ]
}}
"""


def build_document_prompt(
    bvp: dict | None,
    brain_dump: str,
    samples_block: str,
) -> str:
    """Build the LinkedIn Document drafting prompt (Story 28.9).

    Every bound comes from ``platform_limits``; the voice is the Client's
    LinkedIn-surface voice, as for the LinkedIn poll.
    """
    from app.services.platform_limits import (
        DOCUMENT_DRAFT_MIN_SLIDES,
        DOCUMENT_MAX_SLIDE_BODY_CHARS,
        DOCUMENT_MAX_SLIDE_TITLE_CHARS,
        DOCUMENT_MAX_TITLE_CHARS,
        DOCUMENT_POST_TEXT_TARGET_CHARS,
        DOCUMENT_SLIDE_RANGE,
    )

    bvp = bvp or {}
    bvp_json = json.dumps({k: v for k, v in bvp.items() if k != "voice_brief"}) if bvp else _DEFAULT_VOICE
    brain_dump_section = f"BRAIN DUMP (the source ideas):\n{brain_dump}\n\n" if brain_dump and brain_dump.strip() else ""
    li_built = build_voice_for_surface(bvp, "linkedin")
    return _LINKEDIN_DOCUMENT_PROMPT.format(
        bvp_json=bvp_json,
        linkedin_voice_section=f"{li_built}\n" if li_built else "",
        samples_block=(samples_block + "\n") if samples_block else "",
        brain_dump_section=brain_dump_section,
        max_title_chars=DOCUMENT_MAX_TITLE_CHARS,
        min_slides=DOCUMENT_DRAFT_MIN_SLIDES,
        max_slides=DOCUMENT_SLIDE_RANGE.max_items,
        max_slide_title_chars=DOCUMENT_MAX_SLIDE_TITLE_CHARS,
        max_slide_body_chars=DOCUMENT_MAX_SLIDE_BODY_CHARS,
        max_text_chars=DOCUMENT_POST_TEXT_TARGET_CHARS,
    )


def parse_document_draft(raw: str, fn_name: str) -> dict:
    """Parse and clean a drafted document (shared by both providers, Story 28.9).

    Returns ``{"title", "text", "slides": [{"title", "body"}]}``. Em-dashes and
    double-dashes are rewritten; empty slides are dropped. Raises ValueError on
    a missing or malformed shape. Registry validation happens in the caller.
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{fn_name}: model returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{fn_name}: expected a JSON object")

    def _clean(value) -> str:
        if isinstance(value, list):
            # A body returned as a list of lines keeps every line.
            value = "\n".join(str(v) for v in value if isinstance(v, str))
        text = value if isinstance(value, str) else ""
        return text.replace("—", ", ").replace("--", ", ").strip()

    title = _clean(data.get("title"))
    if not title:
        raise ValueError(f"{fn_name}: 'title' must be a non-empty string")
    slides_raw = data.get("slides")
    if not isinstance(slides_raw, list) or not slides_raw:
        raise ValueError(f"{fn_name}: 'slides' must be a non-empty list")
    slides = []
    for slide in slides_raw:
        if not isinstance(slide, dict):
            continue
        slide_title = _clean(slide.get("title"))
        if not slide_title:
            continue
        slides.append({"title": slide_title, "body": _clean(slide.get("body"))})
    if not slides:
        raise ValueError(f"{fn_name}: no slide had a title")
    return {"title": title, "text": _clean(data.get("text")), "slides": slides}


def _poll_duration_choices(durations: dict[int, str]) -> str:
    """Render "60 (1 hour), 360 (6 hours), or 10080 (7 days)" from a limits map."""
    parts = [f"{minutes} ({label})" for minutes, label in sorted(durations.items())]
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])}, or {parts[-1]}"


def build_thread_prompt(
    bvp: dict | None,
    brain_dump: str,
    samples_block: str,
    x_limit: int,
) -> str:
    """Build the thread drafting prompt, injecting X-surface brand voice (Story 27.7)."""
    bvp = bvp or {}
    bvp_json = json.dumps({k: v for k, v in bvp.items() if k != "voice_brief"}) if bvp else _DEFAULT_VOICE
    x_built = build_voice_for_surface(bvp, "x")
    x_voice_section = f"{x_built}\n" if x_built else ""
    brain_dump_section = f"BRAIN DUMP (the source ideas):\n{brain_dump}\n\n" if brain_dump and brain_dump.strip() else ""
    return _THREAD_PROMPT.format(
        bvp_json=bvp_json,
        x_voice_section=x_voice_section,
        samples_block=(samples_block + "\n") if samples_block else "",
        brain_dump_section=brain_dump_section,
        x_limit=x_limit,
    )


def build_poll_prompt(
    bvp: dict | None,
    brain_dump: str,
    samples_block: str,
    x_limit: int | None = None,
    *,
    platform: str = "x",
) -> str:
    """Build the poll drafting prompt for ``platform`` (Stories 27.7 and 28.8).

    Every limit in the prompt comes from ``platform_limits.poll_limits``. X
    keeps its Epic 27 template and X-surface voice; LinkedIn gets its own
    template with LinkedIn-surface voice and LinkedIn's four durations.
    """
    limits = poll_limits(platform)
    bvp = bvp or {}
    bvp_json = json.dumps({k: v for k, v in bvp.items() if k != "voice_brief"}) if bvp else _DEFAULT_VOICE
    brain_dump_section = f"BRAIN DUMP (the source ideas):\n{brain_dump}\n\n" if brain_dump and brain_dump.strip() else ""
    samples = (samples_block + "\n") if samples_block else ""
    if platform == "linkedin":
        durations = limits.allowed_durations or limits.suggested_durations
        li_built = build_voice_for_surface(bvp, "linkedin")
        return _LINKEDIN_POLL_PROMPT.format(
            bvp_json=bvp_json,
            linkedin_voice_section=f"{li_built}\n" if li_built else "",
            samples_block=samples,
            brain_dump_section=brain_dump_section,
            max_question_chars=limits.max_question_chars,
            min_options=limits.min_options,
            max_options=limits.max_options,
            max_option_chars=limits.max_option_chars,
            durations=_poll_duration_choices(durations),
            example_duration=sorted(durations)[len(durations) // 2],
        )
    x_built = build_voice_for_surface(bvp, "x")
    x_voice_section = f"{x_built}\n" if x_built else ""
    return _POLL_PROMPT.format(
        bvp_json=bvp_json,
        x_voice_section=x_voice_section,
        samples_block=samples,
        brain_dump_section=brain_dump_section,
        x_limit=x_limit if x_limit is not None else limits.max_question_chars,
        min_options=limits.min_options,
        max_options=limits.max_options,
        max_option_chars=limits.max_option_chars,
        durations=_poll_duration_choices(limits.suggested_durations),
    )


def _build_standalone_voice_injection(bvp: dict) -> str:
    """Build BRAND STRUCTURE HINTS section for standalone social posts.

    Injects BVP fields that are captured during voice extraction but unused
    in the standard social prompt: opening_pattern, closing_pattern,
    post_structure_template.
    Returns empty string when none of these fields are present.
    """
    if not bvp:
        return ""
    hints: list[str] = []

    opening = (bvp.get("opening_pattern") or "").strip()
    opening_map = {
        "question": "question hook (open with a question the audience is already asking)",
        "bold_claim": "bold claim or data hook (open with a specific number or contrarian statement)",
        "anecdote": "personal reveal or before/after hook (open with a micro-story or confession)",
        "stat": "data/numbers hook (open with a statistic or surprising figure)",
        "problem": "mistake/pain hook (open by naming a common mistake or its cost)",
    }
    if opening and opening in opening_map:
        hints.append(f"- LinkedIn hook should lean toward: {opening_map[opening]}")

    closing = (bvp.get("closing_pattern") or "").strip()
    closing_map = {
        "cta": "end with a direct action CTA (comment trigger or DM invite)",
        "question": "end with a specific question the reader can answer in the comments",
        "summary": "end with one crisp sentence that crystallises the main lesson",
        "one_liner": "end with a punchy one-liner that creates a memorable takeaway",
    }
    if closing and closing in closing_map:
        hints.append(f"- LinkedIn CTA should: {closing_map[closing]}")

    structure = (bvp.get("post_structure_template") or "").strip()
    if structure:
        hints.append(f"- Author's preferred post structure: {structure} -- use as guide for section ordering")

    _raw_sig = bvp.get("signature_phrases")
    sig_phrases = [
        p for p in (_raw_sig if isinstance(_raw_sig, list) else [])
        if isinstance(p, str) and p.strip()
    ][:5]
    _raw_anti = bvp.get("anti_pattern_example")
    anti_pattern = ((_raw_anti if isinstance(_raw_anti, str) else "") or "").strip().replace("—", ", ").replace('"', "'")

    if sig_phrases:
        phrases_str = ", ".join(p.replace("—", ", ").replace("\n", " ").replace("\r", "") for p in sig_phrases)
        hints.append(
            f"- Writer's signature phrases -- use 1-2 naturally in the LinkedIn post (not in x_post): {phrases_str}"
        )

    if not hints and not anti_pattern:
        return ""

    anti_block = ""
    if anti_pattern:
        anti_block = f'\nANTI-PATTERN (apply to all posts -- never write text like this): "{anti_pattern}"\n'

    if not hints:
        return anti_block

    return (
        anti_block
        + "\nBRAND STRUCTURE HINTS (from voice profile -- apply to linkedin_post only):\n"
        + "\n".join(hints)
        + "\n"
    )


def _build_social_voice_signals(bvp: dict) -> str:
    """Build signature_phrases, voice_anchor_sentences, anti_pattern_example blocks
    for social prompts (AC 4). Reuses the same 16-6 sanitization guards as
    _build_voice_injection: non-list guards, newline stripping, double-quote escaping.
    Returns empty string when none of these fields are present.
    """
    _raw_sig = bvp.get("signature_phrases")
    sig_phrases = [
        p for p in (_raw_sig if isinstance(_raw_sig, list) else [])
        if isinstance(p, str) and p.strip()
    ][:10]
    _raw_anchors = bvp.get("voice_anchor_sentences")
    voice_anchors = [
        s for s in (_raw_anchors if isinstance(_raw_anchors, list) else [])
        if isinstance(s, str) and s.strip()
    ][:5]
    _raw_anti = bvp.get("anti_pattern_example")
    anti_pattern = ((_raw_anti if isinstance(_raw_anti, str) else "") or "").strip().replace("—", ", ").replace('"', "'").replace("\n", " ").replace("\r", "")

    sig_block = ""
    if sig_phrases:
        phrases_clean = [p.replace("—", ", ").replace("\n", " ").replace("\r", "") for p in sig_phrases]
        sig_bullet_list = "\n".join(f"- {p}" for p in phrases_clean)
        sig_block = (
            "\nSIGNATURE PHRASES (short phrases this writer uses naturally; weave 1-2 into the posts "
            "where they fit organically; never force them and never repeat the same phrase twice):\n"
            + sig_bullet_list
        )

    anchor_block = ""
    if voice_anchors:
        anchors_clean = [s.replace("—", ", ").replace("\n", " ").replace("\r", "") for s in voice_anchors]
        anchor_bullet_list = "\n".join(f"- {s}" for s in anchors_clean)
        anchor_block = (
            "\nVOICE ANCHORS (verbatim sentences from this writer; these represent the target register, "
            "rhythm, and directness; match this level across all posts):\n"
            + anchor_bullet_list
        )

    anti_block = ""
    if anti_pattern:
        anti_block = (
            f'\nANTI-PATTERN (this writer would NEVER produce a sentence like this; avoid this register, '
            f'vocabulary, and structure in all posts):\n"{anti_pattern}"'
        )

    return sig_block + anchor_block + anti_block


def _build_seo_section(
    target_keyword: str | None,
    target_audience: str | None,
    secondary_keywords: str | None = None,
) -> tuple[str, str]:
    if target_keyword:
        seo_section = f"""SEO TARGET:
- Primary keyword: {target_keyword}
- Include this exact phrase or a close variant in: the H1 title, the first 100 words, at least one H2 heading, and the conclusion paragraph.
- Write to rank for this specific search query. Assume the reader typed this exact phrase into Google."""
    else:
        seo_section = """SEARCH INTENT FOCUS (no keyword provided):
Extract the single most specific, actionable angle from the Brain Dump. Pick ONE target reader type: not "developers AND marketers", not "apps AND SaaS". Choose one. Write exclusively for that angle. State your choice in the H1 and commit to it through every section. If the brain dump is broad, pick the most specific, technical angle."""

    if secondary_keywords:
        seo_section += f"""

SUPPORTING KEYWORDS (mention each at most once, naturally):
{secondary_keywords}
- Place each term at most once within the first 500 words, only inside a sentence that already calls for it."""

    audience_section = ""
    if target_audience:
        audience_section = f"""TARGET AUDIENCE:
- {target_audience}
- Write exclusively for this audience. Do not broaden the scope. If a reference or tool would be unfamiliar to this audience, explain it in one clause or omit it."""

    return seo_section, audience_section


def build_quick_read_override(article_template: str | None) -> str:
    """Return the QUICK READ MODE prompt block for 300-500 word targets.

    Non-standard templates receive a word-count-only block; structural
    directives (H2 count, TL;DR OMIT, FAQ OMIT) are omitted to avoid
    conflicts with the template's own structure override.
    """
    non_standard = article_template and article_template.lower() != "standard"
    if non_standard:
        return (
            "QUICK READ MODE (300-500 words):\n"
            "- Strict word limit: 300-500 words total including all headings and HTML.\n"
            "- Every sentence must earn its place. Cut anything that does not give the reader"
            " a new fact or a specific action."
        )
    return (
        "QUICK READ MODE (300-500 words):\n"
        "- Strict word limit: 300-500 words total including all headings and HTML.\n"
        '- OMIT the <div class="tldr"> block entirely. Do not output it.\n'
        "- OMIT the <h2>Frequently Asked Questions</h2> and <dl class=\"faq\"> block entirely.\n"
        "- Write 1-2 H2 body sections only (not 3-4).\n"
        "- The BLUF intro paragraph and conclusion are still required.\n"
        "- Every sentence must earn its place. Cut anything that does not give the reader\n"
        "  a new fact or a specific action."
    )


def _build_template_structure(
    article_template: str | None,
    meta_voice_note: str,
) -> str:
    """Return a template_structure_override string for non-standard templates.

    Returns empty string for "standard" or None (existing MANDATORY STRUCTURE applies).
    For all other templates, returns a block that explicitly replaces the
    MANDATORY STRUCTURE.
    """
    tmpl = (article_template or "standard").lower()
    if tmpl == "standard":
        return ""

    if tmpl == "how-to":
        return (
            "TEMPLATE: HOW-TO GUIDE\n"
            "Disregard the MANDATORY STRUCTURE above. Use this structure instead:\n"
            "<h1>[Action-first title starting with \"How to\" or a direct instruction verb]</h1>\n"
            f"<!-- meta: [One sentence, max 150 chars, ends with action phrase{meta_voice_note}] -->\n"
            "<!-- excerpt: [One engaging editorial hook, max 240 chars, conversational -- open with a provocative question, a surprising fact, or an intriguing observation; NOT a summary] -->\n"
            "<div class=\"tldr\"><p><strong>TL;DR:</strong> [Complete this guide and you will [specific outcome]. [What you need in one sentence].]</p></div>\n"
            "<p>[BLUF intro: who this is for and what outcome they will achieve. State it in the first sentence.]</p>\n"
            "<h2>What You Will Need</h2>\n"
            "<ul>\n"
            "  <li>[Tool or prerequisite 1]</li>\n"
            "  <li>[Tool or prerequisite 2]</li>\n"
            "</ul>\n"
            "<h2>Step 1: [First action as a verb phrase]</h2>\n"
            "<p>[Explain the step. If the brain dump contains a specific example or outcome for this step, lead with it.]</p>\n"
            "<h2>Step 2: [Second action]</h2>\n"
            "<p>...</p>\n"
            "[Continue for 3-5 total steps. Each step is one H2. Do not use H3 inside steps.]\n"
            "<h2>Common Mistakes to Avoid</h2>\n"
            "<p>[1-3 specific mistakes drawn from the brain dump. Not generic advice.]</p>\n"
            "<h2>Frequently Asked Questions</h2>\n"
            "<dl class=\"faq\">\n"
            "  <dt>[Question 1]</dt><dd><strong>[Direct answer.]</strong> [1-2 sentences.]</dd>\n"
            "  <dt>[Question 2]</dt><dd><strong>[Direct answer.]</strong> [1-2 sentences.]</dd>\n"
            "  <dt>[Question 3]</dt><dd><strong>[Direct answer.]</strong> [1-2 sentences.]</dd>\n"
            "</dl>\n"
            "<h2>[Wrap-up heading: \"What to Try Next\", \"Your Next Step\", or similar]</h2>\n"
            "<p>[Single clear action. Forward momentum. No recap.]</p>"
        )

    if tmpl == "listicle":
        return (
            "TEMPLATE: LISTICLE\n"
            "Disregard the MANDATORY STRUCTURE above. Use this structure instead:\n"
            "<h1>[[Number] [Things/Ways/Reasons/Mistakes] [verb phrase] -- specific and direct]</h1>\n"
            f"<!-- meta: [One sentence, max 150 chars, ends with action phrase{meta_voice_note}] -->\n"
            "<!-- excerpt: [One engaging editorial hook, max 240 chars, conversational] -->\n"
            "<p>[Hook paragraph: the problem this list solves, why it matters, who should read it. "
            "2-3 sentences. This replaces the TL;DR -- state the payoff upfront. "
            "Do NOT include a <div class=\"tldr\"> block.]</p>\n"
            "<ol>\n"
            "  <li>\n"
            "    <h3>[Item title: specific and direct, 4-8 words]</h3>\n"
            "    <p>[80-120 word explanation. Lead with one specific example, number, or outcome. Avoid generic advice.]</p>\n"
            "  </li>\n"
            "  <li>\n"
            "    <h3>[Item title]</h3>\n"
            "    <p>...</p>\n"
            "  </li>\n"
            "  [Continue for the number of items named in the H1. Each item is one <li>. "
            "Do NOT use <h2> sections. Do NOT add a FAQ section.]\n"
            "</ol>\n"
            "<p>[Recap paragraph: the single most important takeaway across all items. "
            "End with a call to action or an honest opinion. 2-3 sentences.]</p>"
        )

    if tmpl == "thought-leadership":
        return (
            "TEMPLATE: THOUGHT LEADERSHIP\n"
            "Disregard the MANDATORY STRUCTURE above. Use this structure instead:\n"
            "<h1>[Bold contrarian claim or clear opinion as title -- not a question, not a how-to]</h1>\n"
            f"<!-- meta: [One sentence, max 150 chars, ends with action phrase{meta_voice_note}] -->\n"
            "<!-- excerpt: [Open with the author's position in one sharp sentence. Max 240 chars.] -->\n"
            "<p>[Opening paragraph: state your position in the first sentence without hedging. "
            "If the brain dump contains an AUTHORED PASSAGE with a first-person opinion, use it here verbatim. "
            "Do NOT include a <div class=\"tldr\"> block -- this paragraph IS the TL;DR.]</p>\n"
            "<h2>[Your core argument: name the thing most people get wrong or misunderstand]</h2>\n"
            "<p>[Make the case. Use specific numbers, named examples, or personal experience from the brain dump. "
            "State the argument as the author's direct view, not universal fact.]</p>\n"
            "<h2>[Your evidence: the specific experience, test, or data point]</h2>\n"
            "<p>[Concrete and specific. First-person where the brain dump supports it.]</p>\n"
            "<h2>[The counter-argument: steelman the opposing view honestly]</h2>\n"
            "<p>[Acknowledge what is true in the opposite position. Then explain why your view still holds.]</p>\n"
            "<h2>[Your rebuttal or the nuance that resolves the tension]</h2>\n"
            "<p>...</p>\n"
            "<h2>[Call to action: one specific thing the reader should do, think, or stop doing]</h2>\n"
            "<p>[Closing with forward momentum. No recap. End with your honest opinion. "
            "Do NOT add a FAQ section.]</p>"
        )

    return ""


def _build_template_voice_line(article_template: str | None) -> str:
    """Return a template-specific voice application line for blog prompts.

    Appended to the voice_section in generate_blog for thought-leadership and how-to templates.
    Returns empty string for standard and listicle (no specific voice direction needed).
    No em-dashes or double-dashes.
    """
    tmpl = (article_template or "standard").lower()
    if tmpl == "thought-leadership":
        return "\nTEMPLATE VOICE: Lead with opinion and first-person stance; take positions plainly."
    if tmpl == "how-to":
        return "\nTEMPLATE VOICE: Prefer imperative mood and concrete numbered steps."
    return ""


def _extract_json_object(text: str) -> str:
    """Return the first complete JSON object from text, discarding any trailing prose."""
    start = text.find("{")
    if start == -1:
        return text
    depth = 0
    in_string = False
    escape_next = False
    for i, ch in enumerate(text[start:], start):
        if escape_next:
            escape_next = False
            continue
        if ch == "\\" and in_string:
            escape_next = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return text[start:]


def _strip_fences(raw: str) -> str:
    fence_start = raw.find("```")
    if fence_start == -1:
        return _extract_json_object(raw)
    lines = raw[fence_start:].split("\n")
    start = 1
    end = len(lines)
    if lines and lines[-1].strip() == "```":
        end -= 1
    return _extract_json_object("\n".join(lines[start:end]).strip())


def _md_to_html(html: str) -> str:
    """Fix markdown syntax that LLMs leak inside otherwise-valid HTML."""
    # **bold** → <strong>bold</strong>
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html, flags=re.DOTALL)
    # *italic* → <em>italic</em> (single asterisks not part of **)
    html = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<em>\1</em>", html, flags=re.DOTALL)
    # ## Heading / ### Heading at the start of a line
    html = re.sub(r"^### (.+)$", r"<h3>\1</h3>", html, flags=re.MULTILINE)
    html = re.sub(r"^## (.+)$", r"<h2>\1</h2>", html, flags=re.MULTILINE)
    html = re.sub(r"^# (.+)$", r"<h1>\1</h1>", html, flags=re.MULTILINE)
    return html


_WEEK_PLAN_PROMPT = """You are a content strategist planning a diverse week of social posts for one creator.

BRAND VOICE PROFILE (JSON):
{bvp_json}

BRAIN DUMP (the raw ideas for this week):
{brain_dump}

TASK: Assign a DISTINCT content angle, a unique opening thesis (hook), and the specific
brain-dump facet used to each post slot below. The goal is a week that reads like a
deliberate series, not the same idea restated multiple times.

SLOT COUNTS:
- LinkedIn posts: {linkedin_count}
- X (Twitter) posts: {twitter_count}
- Facebook posts: {facebook_count}
- Instagram posts: {instagram_count}

ALLOWED ANGLES per platform:
- LinkedIn: {linkedin_angles}
- X: {x_angles}
- Facebook: {facebook_angles}
- Instagram: {instagram_angles}

RULES:
1. Every entry must use a DIFFERENT angle from the ones already used in that platform's list.
   When the pool is exhausted, you may cycle, but delay repeats as long as possible.
2. "hook" is the one-line opening thesis unique to that slot (not a full post -- just the seed idea).
3. "facet" names which part of the brain dump this slot draws from (one short phrase).
4. STRETCH, do not invent: when the brain dump is thin, spread the same underlying ideas
   across different angles and formats. Do NOT fabricate facts, numbers, tools, or outcomes
   not present in the brain dump. Voice fidelity and factual honesty outrank variety.
5. Never use an em-dash (—) or double-dash (--) in any hook or facet text.
6. "angle" MUST be one of the allowed codes listed above. No other values are valid.

Return ONLY a valid JSON object (no markdown, no explanation):
{{
  "linkedin": [
    {{"angle": "<code>", "hook": "<one-line opening thesis>", "facet": "<brain-dump facet used>"}},
    ...
  ],
  "x": [
    {{"angle": "<code>", "hook": "<one-line opening thesis>", "facet": "<brain-dump facet used>"}},
    ...
  ],
  "facebook": [
    {{"angle": "<code>", "hook": "<one-line opening thesis>", "facet": "<brain-dump facet used>"}},
    ...
  ],
  "instagram": [
    {{"angle": "<code>", "hook": "<one-line opening thesis>", "facet": "<brain-dump facet used>"}},
    ...
  ]
}}

The "linkedin" list must have exactly {linkedin_count} entries.
The "x" list must have exactly {twitter_count} entries.
The "facebook" list must have exactly {facebook_count} entries.
The "instagram" list must have exactly {instagram_count} entries.
"""

_ANGLE_DIRECTIVE_TEMPLATE = """
ANGLE FOR THIS POST (write ONLY from this angle):
- Angle: {display_label}
{hook_line}- Do not restate other angles. Commit fully to this one angle.
- Do not invent facts, numbers, tools, or outcomes beyond what is in the brain dump.
"""


def _build_samples_block(
    samples: list[dict] | None,
    max_count: int = 3,
    prefer_short: bool = False,
) -> str:
    """Build a delimited WRITING SAMPLES block for prompt injection.

    Args:
        samples: List of {text, source, added_at} dicts. None or empty returns "".
        max_count: Maximum number of samples to include (2-3 for blog, 1-2 for social).
        prefer_short: When True, prefer shorter samples (for social prompts).

    Returns:
        A formatted block with numbered samples, or "" when no samples.
    """
    if not samples:
        return ""

    valid = [
        s for s in samples
        if isinstance(s, dict) and isinstance(s.get("text"), str) and s["text"].strip()
    ]
    if not valid:
        return ""

    if prefer_short:
        valid = sorted(valid, key=lambda s: len(s["text"]))
    else:
        short = [s for s in valid if len(s["text"]) <= 300]
        long_ = [s for s in valid if len(s["text"]) > 300]
        interleaved: list[dict] = []
        s_idx = l_idx = 0
        while len(interleaved) < len(valid):
            if s_idx < len(short):
                interleaved.append(short[s_idx])
                s_idx += 1
            if l_idx < len(long_):
                interleaved.append(long_[l_idx])
                l_idx += 1
        valid = interleaved

    selected = valid[:max_count]

    lines = [
        "WRITING SAMPLES (match the rhythm, punctuation, casing, and register of these "
        "samples; do not copy their content):"
    ]
    for i, s in enumerate(selected, 1):
        text = re.sub(r"[\r\n]+", " ", s["text"]).replace('"', "'")
        lines.append(f'{i}. "{text}"')

    return "\n".join(lines)


def _strip_blog_trailer(html: str) -> str:
    m = re.search(r"(?s).*(?:</[a-zA-Z][a-zA-Z0-9]*>|/>)", html)
    if not m:
        return html
    return m.group(0).rstrip()


# ── Clip suggestions (Epic 31, Story 31.4) ───────────────────────────────────

_CLIP_SUGGESTION_SHAPE = (
    '{{"clips": [{{"start": 12.4, "end": 48.1, "title": "...", "hook": "...", '
    '"score": 82, "reason": "..."}}]}}'
)

_CLIP_SUGGESTION_PROMPT = (
    """You are a video editor. You find the best moments in a long recording to publish as short vertical clips on Instagram Reels, TikTok, YouTube Shorts, and LinkedIn.

Below is part of the recording's transcript. Each line starts with its start and end time in seconds, like [12.40-18.95].

WHAT MAKES A GOOD CLIP
- It is one complete thought: a story, an insight, an answer, a strong opinion, or a practical tip, with a clear ending.
- Its first sentence grabs attention on its own: a bold claim, a question, or a surprising fact.
- It makes sense to someone who has not seen the rest of the recording. Skip moments that depend on earlier context, such as "as I said" or "going back to that".
- It lasts between {min_seconds} and {max_seconds} seconds. Subtract start from end for every clip before you answer. When the strongest lines alone are shorter than {min_seconds} seconds, include the lines before or after them that belong to the same thought.
- Clips never overlap each other.

TIMES
- Copy times exactly from the transcript lines. start is the start time of the clip's first line; end is the end time of its last line. Never invent a time.
- Every time lies between {window_start} and {window_end}.

TITLE, HOOK, AND REASON
- title: a short, specific title of at most {title_max} characters.
- hook: one line of at most {hook_max} characters that makes a viewer want to keep watching, in the speaker's own words where possible.
- reason: one sentence on why this moment works as a short clip.
- Title and hook suit this brand voice: {voice}
- Plain text only. No emoji, no hashtags, no em dashes, and no double hyphens.

SCORE
- score: a whole number from 0 to 100 for how likely the clip is to hold a viewer's attention. Be honest; weak moments get low scores.

Return at most {max_candidates} clips, best first. If no moment qualifies, return an empty list.

Reply with JSON only, without prose or code fences, in exactly this shape:
"""
    + _CLIP_SUGGESTION_SHAPE
    + """

TRANSCRIPT
{transcript}
"""
)

_CLIP_SUGGESTION_REPAIR_PROMPT = (
    """Your previous reply could not be read as the required JSON ({error}).

Rewrite it as JSON only, without prose or code fences, in exactly this shape:
"""
    + _CLIP_SUGGESTION_SHAPE
    + """
start and end are numbers in seconds; score is a whole number from 0 to 100. If you cannot, reply {{"clips": []}}.

PREVIOUS REPLY
{previous}
"""
)

#: Longest Brand Voice note injected into a clip suggestion prompt.
_CLIP_VOICE_MAX_CHARS = 600


def _no_dashes(text: str) -> str:
    """Prompt text never carries an em dash or a double hyphen."""
    text = text.replace("—", ", ").replace("―", ", ").replace("–", "-")
    return re.sub(r"-{2,}", "-", text)


def build_clip_voice_note(bvp: dict | None) -> str:
    """A compact, single-line Brand Voice note for clip titles and hooks (no post copy)."""
    built = build_voice_for_surface(bvp, "instagram") if bvp else ""
    note = re.sub(r"\s+", " ", built).strip() if built else _DEFAULT_VOICE
    if len(note) > _CLIP_VOICE_MAX_CHARS:
        note = note[:_CLIP_VOICE_MAX_CHARS].rsplit(" ", 1)[0]
    return _no_dashes(note)


def build_clip_suggestion_prompt(
    bvp: dict | None,
    transcript: str,
    *,
    window_start: float,
    window_end: float,
    min_seconds: float,
    max_seconds: float,
    max_candidates: int,
    title_max: int = 80,
    hook_max: int = 160,
) -> str:
    """Prompt for one transcript window (Story 31.4). ``transcript`` is ``[start-end] text`` lines.

    ``title_max`` and ``hook_max`` are the caps the validator stores
    (``suggestion_validation.TITLE_MAX_CHARS`` and ``HOOK_MAX_CHARS``).
    """
    return _CLIP_SUGGESTION_PROMPT.format(
        title_max=title_max,
        hook_max=hook_max,
        min_seconds=f"{min_seconds:g}",
        max_seconds=f"{max_seconds:g}",
        window_start=f"{window_start:.2f}",
        window_end=f"{window_end:.2f}",
        voice=build_clip_voice_note(bvp),
        max_candidates=max_candidates,
        transcript=_no_dashes(transcript),
    )


def build_clip_suggestion_repair_prompt(previous: str, error: str, *, max_chars: int = 6000) -> str:
    """One bounded repair request for a reply that was not the required JSON."""
    return _CLIP_SUGGESTION_REPAIR_PROMPT.format(
        error=_no_dashes(error)[:200],
        previous=_no_dashes((previous or "")[:max_chars]),
    )


# ── Clip transcript source mode (Story 31.10) ────────────────────────────────
#
# A Campaign made from an exported clip drafts its post texts through the SAME
# social standalone prompt as a social-only brain dump. The brain dump slot
# carries ``build_clip_source_text`` (title, hook, and the words spoken inside
# the clip), and ``apply_source_mode`` appends the directive below so every
# provider (Anthropic and Gemini) writes posts that accompany the video.

#: ``source_mode`` value for posts drafted from a clip's transcript.
SOURCE_MODE_CLIP_TRANSCRIPT = "clip_transcript"

#: Longest transcript excerpt placed in the prompt (a 90 second clip is far shorter).
CLIP_SOURCE_MAX_CHARS = 6000

_CLIP_TRANSCRIPT_DIRECTIVE = """
SOURCE FOR THESE POSTS (a short video clip):
- The source above is the transcript of a short video clip, plus its title and hook. Each post is the text published WITH this video.
- Write from what is actually said in the clip. Do not invent facts, numbers, names, tools, or outcomes that the clip does not contain.
- Do not quote the transcript at length; restate the point in the brand voice. A short direct quote is fine.
- Do not describe the video ("in this video", "watch below") more than once per post, and never promise content the clip does not have.
- Keep each platform's length, hashtag, and mention rules exactly as stated above.
- Never use an em dash or a double hyphen.
"""


def build_clip_source_text(title: str | None, hook: str | None, transcript: str) -> str:
    """The brain dump for a clip Campaign: title, hook and transcript, dash free and bounded."""
    clean = re.sub(r"\s+", " ", transcript or "").strip()
    if len(clean) > CLIP_SOURCE_MAX_CHARS:
        clean = clean[:CLIP_SOURCE_MAX_CHARS].rsplit(" ", 1)[0]
    lines = []
    if title and title.strip():
        lines.append(f"Clip title: {title.strip()}")
    if hook and hook.strip():
        lines.append(f"Clip hook: {hook.strip()}")
    lines.append(f"Clip transcript: {clean}")
    return _no_dashes("\n".join(lines))


# ── Media source mode (Post my media, batch 10) ──────────────────────────────
#
# A Campaign made from the user's own images or video drafts its post texts
# through the same social standalone prompt. The brain dump slot carries
# ``build_media_source_text`` (the user's note, what was attached and the alt
# text of the images shown), and when images are attached the model is also
# shown up to ``MEDIA_IMAGES_SHOWN`` of them. Videos are never shown (no frame
# extraction on the server), so a video with no note is written from the
# Client's voice alone, short.

#: ``source_mode`` value for posts drafted from the user's own media.
SOURCE_MODE_MEDIA = "media"

#: Most images shown to the model with the prompt.
MEDIA_IMAGES_SHOWN = 4

_MEDIA_DIRECTIVE = """
SOURCE FOR THESE POSTS (the author's own images or video):
- Each post is the text published WITH the author's media. The source above lists what is attached and the author's note, if any.
- When images are shown with this request, write about what they actually show. Use the alt text to name people, places or products; never guess names that are not given.
- Use the author's note as the main point of every post. Do not invent facts, numbers, names, prices, dates, or outcomes that the note and the images do not contain.
- A video cannot be shown to you. When there is a video and no note, write SHORT posts in the brand voice that invite people to watch, with no claims about what the video contains.
- Do not describe the media mechanically ("this image shows", "in this photo") and never promise content the media does not have.
- Keep each platform's length, hashtag, and mention rules exactly as stated above.
- Never use an em dash or a double hyphen.
"""


def build_media_source_text(
    note: str | None,
    *,
    image_count: int,
    video_count: int,
    alts: list[tuple[int, str | None]] | None = None,
    shown: list[int] | None = None,
) -> str:
    """The brain dump for a media Campaign: what is attached, the alt text and the note, dash free.

    ``alts`` pairs each image's 1-based number among the Campaign's images with
    its alt text, and ``shown`` lists the numbers of the images sent with the
    request, so an alt line always names the image it belongs to even when an
    earlier image could not be read.
    """
    parts = []
    if image_count:
        parts.append(f"{image_count} image" + ("" if image_count == 1 else "s"))
    if video_count:
        parts.append(f"{video_count} video" + ("" if video_count == 1 else "s"))
    lines = [f"Attached media: {' and '.join(parts) or 'none'}."]
    if shown:
        names = ", ".join(f"Image {n}" for n in shown)
        lines.append(f"Images shown with this request, in this order: {names}.")
    for number, alt in alts or []:
        if isinstance(alt, str) and alt.strip():
            lines.append(f"Image {number} alt text: {alt.strip()}")
    clean = (note or "").strip()
    lines.append(f"Author's note: {clean}" if clean else "Author's note: none.")
    return _no_dashes("\n".join(lines))


def apply_source_mode(prompt: str, source_mode: str | None) -> str:
    """Append the directive for a non-default source; the default brain dump prompt is unchanged."""
    if source_mode is None:
        return prompt
    if source_mode == SOURCE_MODE_CLIP_TRANSCRIPT:
        return prompt + _CLIP_TRANSCRIPT_DIRECTIVE
    if source_mode == SOURCE_MODE_MEDIA:
        return prompt + _MEDIA_DIRECTIVE
    raise ValueError(f"unknown source_mode {source_mode!r}")


def scrub_dashes(text: str) -> str:
    """Post text never carries an em dash or a double hyphen (clip source mode output)."""
    text = re.sub(r"\s*(?:—|―|-{2,})\s*", ", ", text)
    text = re.sub(r"[ \t]+,", ",", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()
