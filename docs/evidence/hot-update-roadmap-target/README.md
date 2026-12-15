# Public roadmap targets

| Target | Logical viewport | Generated PNG |
| --- | ---: | ---: |
| [Phone](phone.png) | 390 × 844 CSS px | 852 × 1846 px |
| [Desktop](desktop.png) | 1440 × 900 CSS px | 1586 × 992 px |

Both show the populated state from [the synthetic packet](content.json), with Now, Most wanted and Next in that order. [Brief and references](brief.md) · [Design specification](design.md) · [Exact prompts and generation route](prompt.md)

**Visual inspection.** Both images show the same three headings, two Now rows, two requests with counts of 12 and 4, and one Next row. In the phone image, midway down Most wanted, the second title wraps at “pull request” with its count and action below it. All content sits inside the gutters. On desktop, the titles, counts and links align within the left reading column. The original [phone iteration](phone-first.png) underlined two plain-text labels. The selected phone target corrects both underlines and demonstrates the longer title wrapping.

**Color roles.** Against the pinned site canvas, the primary text, supporting text and muted text give 15.21:1, 9.76:1 and 6.89:1 respectively. The team button's text and fill give 7.93:1. These ratios are for the specified site colors. HU11 checks loaded type, contrast, focus, real touch targets and horizontal overflow in the browser.

**Evidence check.** Run `python3 -I docs/evidence/hot-update-roadmap-target/verify.py` from the repository. The red run failed before the phone image existed. In a scratch copy, an incomplete PNG failed with one fixed reason and preserved all three input hashes. Restoring the selected PNG made the same command pass, with the desktop and packet byte-identical through the retry.

The images are generated with the built-in OpenAI image tool in Codex. HU11 requires separate, recorded target approval before implementing the page.
