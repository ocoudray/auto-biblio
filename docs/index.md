# Auto Biblio Recap

An automated watch on AI research and engineering: it collects new papers, repositories,
releases, blog posts and community discussions, deduplicates them across sources, triages
them against an interest profile into a weekly digest, and maintains a living knowledge base
of notes and theme pages.

**Status:** sub-projects 1 to 3 are implemented, and the scouting of landmark ideas:

- *foundation and collection*: a daily, LLM-free collection from arXiv, Hugging Face Daily
  Papers, GitHub, Hacker News and RSS feeds into a separate data repository;
- *scouting*: a daily reading of every new item by a fast LLM, which rates its impact; the best reach the
  weekly jury, which singles out the landmark ideas of the week;
- *triage*: a weekly ranking with local embeddings, fair percentiles across sources, an
  LLM jury within a budget, and a raw digest by mail whose 👍/👎 feedback trains the scoring;
- *analysis and knowledge base*: notes (deep ones from the full text), a theme page rewritten
  in rotation and a weekly changelog, linked from the digest.

- [Getting started](getting-started.md): install, create a data repository, collect.
- [Triage](triage.md): how items are ranked, and every setting of `triage.yaml`.
- [Knowledge base](knowledge-base.md): notes, theme pages and changelog.
- [Design](superpowers/specs/2026-10-10-auto-biblio-vision-design.md): the overall vision
  the [collection spec](superpowers/specs/2026-10-10-socle-collecte-design.md) and the
  [triage spec](superpowers/specs/2026-10-10-triage-design.md).
- [API reference](reference/index.md): generated from the docstrings.
- [Coverage](coverage.md): latest test coverage report.
