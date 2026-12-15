# Generation prompts

All three runs used OpenAI’s built-in image generation in Codex. The reference roles and exact prompts are recorded below.

## Phone first pass

WizSite’s pinned phone Changelog capture supplied the navigation, editorial typography, and palette. Output: `phone-first.png`.

```text
Use case: ui-mockup. Generate a high-fidelity full-page PHONE design target for WizSite's new public Roadmap at a logical viewport width of 390 CSS pixels. This is a separate mobile composition. Input image 1 is a navigation, typography and color reference from WizSite's existing mobile Changelog. Preserve its compact public header (small existing wizard mark, Drivers, GitHub icon, Sign in, For teams), horizontal separator, 18px inner gutters and editorial Geist type. Replace the entire Changelog content with the Roadmap below. No phone hardware, browser chrome, frame, annotation, watermark, feature icons or extra text, and crop full bleed to the canvas. Render a tall page around 390 x 900 logical ratio at supported native resolution. Match warm dark flat ground #1b1916, primary #f3eee8, second #c8c0b8, hairlines #3a342e and restrained warm salmon #ff8f80 on link underlines and existing team button. The composition is a clean continuous left-aligned column. Legible, large 44px Roadmap title and 26px section titles, 17px rows, explicit dividers, readable spacing. Keep headlines and actions inside the screen. Render this exact body copy only, in this order:

Roadmap
From public GitHub records.

Now
Specs in progress
Run agents on more hosts
Recover interrupted work

Most wanted
Pause a fleet from the board
12 +1s     +1 on GitHub
Show who is reviewing a pull request
4 +1s      +1 on GitHub

Next
Share reusable project setups

Render Now entries as text links, with light understated underlines. The two request titles are separate rows; count in Geist Mono and the adjacent underlined +1 on GitHub link use their own action line underneath each title. The longer title can wrap naturally with no overlap or truncation. Show all three sections and both actions in full. Keep the GitHub links readable at phone scale. The footer can be omitted. No duplication of copy or invented labels, and do not use any text or release announcement from the reference body's content.
```

## Desktop target

WizSite’s pinned desktop Changelog capture supplied the navigation, editorial typography, and palette. Output: `desktop.png`.

```text
Use case: ui-mockup. Generate a high-fidelity full-width DESKTOP design target for WizSite's new public Roadmap at a logical viewport width of 1440 CSS pixels. Use input image 1 as the existing Changelog desktop navigation, typography, and palette reference. Build a separate desktop composition, replacing the Changelog body entirely. A horizontal header across the canvas has the existing small wizard mark and OpenWiz wordmark on the left and Pricing, Drivers, Changelog, the GitHub icon, Sign in, and Get it for your team on the right. Use the existing warm light sign-in button and restrained salmon team button. Remove browser chrome and scrollbars. Landscape page around 1440 x 900 logical ratio, full bleed. Match the dark warm flat ground #1b1916, primary #f3eee8, supporting #c8c0b8, hairline #3a342e, and salmon #ff8f80 for existing team button and link underline. Editorial Geist typography like the reference. Main content starts near the left header brand alignment, at 80–100px, limited to a 760px reading column. Keep generous intentional negative space to the right. No image decorations, dashboard grid, hero card, or footer. Strong 68px page title, 26px section headings, and 17px row copy. Exact single-column body order and copy:

Roadmap
From public GitHub records.

Now
Specs in progress
Run agents on more hosts
Recover interrupted work

Most wanted
Pause a fleet from the board          12 +1s     +1 on GitHub
Show who is reviewing a pull request  4 +1s      +1 on GitHub

Next
Share reusable project setups

Separate Now, Most wanted and Next with subtle lines. Specs in progress is a muted caption and Share reusable project setups is plain body copy, both without underline. Underline only the two linked Now titles and the two +1 on GitHub actions. The two Most wanted rows keep their respective counts and actions right aligned in fixed columns with tabular Geist Mono numbers. Use no extra markers, badges, status labels, chrome, watermarks, device frame or duplicated copy. Show everything clearly within the target.
```

## Phone target revision

The phone first pass supplied the generated composition. This edit corrected noninteractive underlines and wrapping. Output: `phone.png`.

```text
Revise this generated full-page PHONE Roadmap design target for a 390 CSS-pixel logical width. Keep the existing compact public header, warm dark background, editorial Geist styling, left gutter, section separators, and the exact roadmap copy, counts, and order. Make only these corrections. Remove the underlines below the noninteractive caption “Specs in progress” and the noninteractive Next text “Share reusable project setups”. Those two strings are plain text. Keep the underlines for both Now links and both “+1 on GitHub” actions. Show the longer Most wanted title as clean readable text on two lines with “pull request” together on the second line and its count and link fully visible below. Preserve the respective counts “12 +1s” and “4 +1s”, all letters, and all other placements. Maintain the generous edge gutters and show Next in full. No browser or device frame, no decorative content. A complete portrait design target around a 390 by 844 logical display ratio at the tool’s supported resolution.
```
