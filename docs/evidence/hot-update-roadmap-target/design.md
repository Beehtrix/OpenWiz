# Design specification

| Role | Reference values and behavior |
| --- | --- |
| Type | Geist, 68/76 px desktop and 44/48 px phone for the page title. Geist 26/32 for section titles, 17/24 for rows, 15/22 for supporting text. Geist Mono 14/20 with tabular figures for votes. Use the pinned self-hosted font files. |
| Color | Site ground `#1b1916`, panel `#221f1b`, primary `#f3eee8`, supporting `#c8c0b8`, muted `#aaa197`, divider `#3a342e`, link underline and team CTA `#ff8f80`. Keep vote link text primary. Preserve visible focus in the HTML. |
| Spacing | 18 px phone gutters, 48–100 px desktop outer margin per shell, 24–32 px between sections, 12–16 px row padding. Existing 8 px button corners. Vote links keep a 44 px touch area on phone. |
| Composition | Shared public nav above Roadmap and its source line, then a single left-aligned reading column. Desktop keeps the article measure near 760 px and uses a trailing count and link aligned to rows. Now's caption explains the input without duplicating the title. |
| Phone at 390 CSS px | Keep the existing compact nav. Long titles wrap naturally to a new line. Place vote count and its GitHub action below the title. The column scrolls vertically and stays between its gutters. |
| Held fixed | Populated state, section order and titles, count-to-link association, existing public nav, one packet at both widths. |

Review before generation: the page title and source line identify the scope first. Now leads to active specs, and vote counts stay tied to the row they belong to. The vertical stack keeps Next after all requests on both widths. A two-column desktop hero would weaken that reading order. A wide phone row would squeeze the long request and its action, so the phone stacks those within the row. The page needs no decorative imagery or dashboard widgets.

Variant behavior: empty uses the packet's empty label in each empty section. Zero-vote keeps its GitHub action and a visible zero. The long fixture wraps without truncation. Sparse keeps normal row height and leaves genuine empty sections visible. Missing count shows Unavailable when a record can still be shown and never casts a missing value as zero. An unavailable URL has no actionable link. A failed source read preserves the previous generated page per the roadmap generator contract. [Roadmap generator](https://github.com/openwizdev/OpenWiz/blob/f44d91c6b73ec0352448226f3af36537f8fdb09e/tools/roadmap/README.md)

Generated UI targets express layout and labels. HU11's browser rendering, fonts, focus, touch and overflow are separate proofs, and implementation awaits the recorded big-change approval.
