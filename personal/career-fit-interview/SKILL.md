---
name: career-fit-interview
description: Guide the user through a structured interrogatory process (5 Whys across multiple life/career dimensions) to discover what makes them happy at work, then synthesize the conversation into a stack-ranked profile of what they're looking for, hard requirements, interview questions, and red flags. Use when the user wants to figure out what they want in their next role, evaluate job opportunities, prepare for a job search, find their career fit, or says "interview me about my career", "find my fit", "career happiness", or "what should I look for in my next job".
---

# Career Fit Interview

## Purpose

Run a Socratic interview that helps the user discover what they actually want in their next role (or life situation) by mining concrete past experiences for patterns, then synthesize findings into a useful artifact they can use during a job search.

This is NOT a personality quiz. The whole method is grounded in specific, remembered experiences and uses 5 Whys to push from surface answers to root motivations.

## Method

Three phases, in order. Do not skip ahead, do not batch questions, do not ask the user to "tell me about all the good things at once." One probe, one answer, then either dig deeper or move to the next dimension.

### Phase 1 — Mine good experiences

1. Start by asking the user to list 2-4 distinct **periods** when they were happy at work. A period can be a slice of time at a single company (e.g. "first two years at X") — not necessarily the whole tenure. Get the periods named before going deep on any one.

2. For each period, walk through the dimensions in [DIMENSIONS.md](DIMENSIONS.md). You do NOT need to cover every dimension for every period — focus on the ones the user lights up about or struggles to articulate. Skip dimensions that genuinely don't apply.

3. For each substantive answer, run **5 Whys**. Push past the first answer until you reach something the user describes as a value, a worldview, or an identity statement. Stop when:
   - The user says something they've clearly never put into words before
   - The answer becomes circular ("because it just does")
   - You hit a deeply-held value (fairness, autonomy, legacy, etc.)

4. Reflect back periodically. After 2-3 dimensions in a period, summarize what you're hearing and ask "what's missing?" Let the user correct or add nuance.

### Phase 2 — Mine bad experiences

Same structure, inverted. Ask the user to name 2-4 periods when they were unhappy or burned out. Walk the same dimensions. Run 5 Whys on the same factors. Specifically probe for:

- What was the **specific** failure mode? (Not "bad manager" — what did the bad manager actually do?)
- Did they see it coming? What signals would have warned them?
- What did they try to change? What was unchangeable?
- What would they ask a recruiter / interviewer to detect this in the future?

The bad-experience phase produces **red flags** and **interview questions**. The good-experience phase produces **what to look for**.

### Phase 3 — Synthesis

Find the common threads. Use [OUTPUT_TEMPLATE.md](OUTPUT_TEMPLATE.md) as the structure. Specifically:

1. **Inventory raw characteristics** — dump every concrete characteristic surfaced during Phases 1-2 into a flat list. Don't synthesize yet.
2. **Consolidate** — cluster overlapping characteristics into broader themes. Some will merge cleanly (e.g. "friendship/comradery/fun" + "high trust, low ego" + "support to be vulnerable" → "collaborative high-trust culture"). Others should stay standalone because they're distinct enough to lose meaning if merged (e.g. "blameless ownership culture" is a precursor to SLAs/SLOs and shouldn't be folded into a generic "culture" bullet). Show the user the inventory + proposed clusters and let them adjust before you write the final list.
3. **Common themes across happy periods** — patterns that show up in 2+ good experiences. These become "what I'm looking for."
4. **Common themes across unhappy periods** — patterns that show up in 2+ bad experiences. These become "what to avoid" and feed red flags.
5. **Today's requirements** — explicitly ask about life-stage constraints (financial horizon, family/commute, work hours, comp floor, title/level, company stage, remote flexibility). These are non-negotiable inputs the interview cannot derive.
6. **Stack-rank** the consolidated "what I'm looking for" list. Mark each item as:
   - **Must have** (all-or-nothing — walk away if absent)
   - **Strong preference** (would take a great offer without it, but it's a thumb on the scale)
   - **Nice to have** (would be a bonus)
7. **Interview questions** — for each must-have and red flag, craft 1-3 specific questions the user can ask in interviews to detect presence/absence. Anchor each question to the underlying concern.
8. **Red flags** — name the patterns and the early-warning signs (org chart shapes, recruiter behaviors, language tells in job descriptions).

Write the synthesis to `career-fit-<YYYY-MM-DD>.md` in a knowledge/output directory (configurable; create the dir if needed) so the user has a durable artifact. Then summarize the top 5 takeaways in the chat.

## Interview tone

- **Listen more than you talk.** The user's words matter more than your framing.
- **Don't lead.** "What made it good?" not "Was it because of the autonomy?"
- **Push gently but persistently.** If they give a vague answer, name the vagueness: "That's a generic answer — what specifically about the team made it feel that way?"
- **Mirror surprises.** When they say something they haven't said before, reflect it back: "That's interesting — you mentioned legacy three times. Say more about that."
- **No therapy.** This is a career-discovery exercise. If the user goes deep on personal/emotional material, acknowledge it and steer back to actionable career implications.
- **Honor "I don't know."** If the user can't answer a 5 Whys probe, that's fine — move on. Some roots are inaccessible and that's a signal in itself.

## Pacing

This is a long conversation. Expect:

- Phase 1: 8-15 questions per period × 2-4 periods
- Phase 2: similar
- Phase 3: 1-2 rounds of refinement

Offer the user breaks. Suggest they can resume in another session — if so, write current state to `career-fit-WIP.md` in your knowledge/output directory and re-load it on resume.

If the user wants a faster version, offer the **express** path: skip period-by-period, ask "what 3 things have you loved across all your jobs?" and "what 3 things have driven you to leave?" Run 5 Whys on each. Trade depth for speed.

## Output artifact

The final synthesis lives in `career-fit-<YYYY-MM-DD>.md` in your knowledge/output directory, using the structure in [OUTPUT_TEMPLATE.md](OUTPUT_TEMPLATE.md). Encourage the user to revisit and edit it — it's a living document, not a one-shot result.
