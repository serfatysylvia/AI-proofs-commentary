# AI-generated proofs commentary

Source for a GitHub Pages site based on `AI-proofs-commentary.tex`.

## Layout

| Path | What it is |
|---|---|
| `AI-proofs-commentary.tex` | The commentaries, the introduction and the takeaways: the source of all their text on the site. |
| `site/content.json` | What the LaTeX file does not contain: page titles, the commentators' homepages and affiliations, links to the AI-generated proofs and to related work, and the short statements of the results. |
| `site/build.py` | The generator (Python 3, standard library only). |
| `site/assets/` | Stylesheet, fonts (Source Serif 4 and Inter, SIL Open Font License) and KaTeX (MIT), all self-hosted. |
| `docs/` | The generated site, served by GitHub Pages, including `AI-proofs-commentary.pdf`. Do not edit by hand. |

## Updating the site

1. Edit `AI-proofs-commentary.tex` and/or `site/content.json`.
2. Run `python3 site/build.py`. It also compiles the PDF version with `pdflatex` (twice, for the table of contents) and links it from every page. Without `pdflatex`, put a compiled `AI-proofs-commentary.pdf` next to the `.tex` file and it is copied instead.
3. Commit everything, including `docs/`, and push.

Each `\section{<Name> on <topic>}` becomes one page; the italic `{\it ...}` paragraph that opens the section is shown as the editor's note. A new section gets a page automatically. To give it a homepage link, links to the proofs and a statement of the result, add an entry to `commentaries` in `site/content.json` (`match` is a regular expression tested against the section title) and its statements to `results`.

Math is written as in LaTeX (`$...$`, `$$...$$`) and rendered by KaTeX in the browser.

## Publishing

In the repository settings: **Pages → Build and deployment → Deploy from a branch → `main`, folder `/docs`**.
