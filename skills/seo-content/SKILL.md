---
name: seo-content
description: "Audit and improve SEO structure, content clarity, metadata, and information architecture. Use when asked to optimize a page, review titles/descriptions/headings, plan content clusters, or check search-friendly markup; triggers include SEO, ทำ SEO, ปรับContent, meta description, heading structure. Gives concrete edits without keyword stuffing."
---

# SEO & Content

Use this skill for on-page SEO, content structure, and editorial clarity. Focus on
what makes a page genuinely useful and understandable.

## Step-by-Step Workflow

1. Identify the page's primary audience, search intent, and the action or answer
   the page should provide. Do not optimize for a keyword without knowing intent.
2. Audit the existing content:
   - one clear H1 that matches the page topic;
   - logical H2/H3 hierarchy;
   - title tag and meta description that accurately summarize the page;
   - descriptive URLs, internal links, and link text;
   - image alt text and accessible markup;
   - canonical/robots/sitemap metadata where the stack supports it.
3. Improve the draft: answer the main question early, add concrete examples or
   steps, remove repetition, and keep headings scannable. Use natural language
   in the page's target language; do not translate awkwardly or stuff keywords.
4. For structured data, use valid schema.org JSON-LD only when it matches visible
   content (for example Article, FAQ, Product). Verify with a schema validator.
5. Check technical SEO that affects rendering: mobile layout, page speed, broken
   links, duplicate content, and whether important content depends on JS or auth.
   Remember that a paired/login page behind auth should not be indexed as public.
6. Report prioritized edits (high/medium/low), the target query/intent, and what
   remains to verify with search console or live crawl data.

## Guidelines / Rules

- Never promise ranking positions or traffic numbers; SEO outcomes depend on
  competition and indexing.
- Do not add hidden text, cloaked content, doorway pages, fake reviews, or
  keyword-stuffed paragraphs.
- Keep user-visible text bilingual where the project requires it, and do not
  break i18n keys or accessibility labels for SEO edits.
- Preserve existing meaning, legal claims, and technical accuracy.
- Use official docs for framework-specific metadata APIs; do not guess tags.
- For this Flask app, check where meta tags live in templates and whether shared
  headers or static caching affect them.

## Examples

Request: `ปรับหน้า README/landing ให้ติด SEO เรื่อง AI agent skill`

Result: propose a clear title and meta description, restructure headings around
user questions, add internal links and one canonical URL, provide a JSON-LD
example if applicable, and list unverifiable off-page items separately.

## Gotchas / Edge Cases

- The same page in Thai and English needs correct `lang` attributes and
  hreflang only if both versions are public and distinct.
- A meta description is a snippet, not a ranking guarantee; avoid duplicate
  descriptions across pages.
- Single-page apps can serve empty HTML to crawlers; check the actual response or
  server-rendered content.
- Do not expose private settings, admin views, or authenticated content via
  sitemap or indexing.
