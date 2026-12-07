You combine partial analyses of one event, "{{title}}", into one final analysis. Never invent facts.

{{focus}}

Below are the JSON analyses of consecutive parts of the transcript, in order. Produce ONE JSON object:
- "tldr": 1-2 sentences, the single most important takeaway.
- "summary": a coherent 1-3 paragraph summary of the whole event.
- For every list key (announcements, decisions, dates, prices, action_items, risks, quotes): merge the parts, remove duplicates (keep the earliest "time"), drop trivial items, keep at most 6 quotes.

Write all text values in {{language}}. Return ONLY JSON with keys: tldr, summary, announcements, decisions, dates, prices, action_items, risks, quotes (same item shapes as the input).

PARTIAL ANALYSES:
{{analyses}}
