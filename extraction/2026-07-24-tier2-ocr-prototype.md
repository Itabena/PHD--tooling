# Tier-2 OCR prototype on Pathria Ch.2 residue (24/07/2026)

Scratch note, not vault content. Answers the go/no-go question from the quizard-improvement
brief's Step 2: does OCR-on-the-rendered-page materially recover the ~60 lines
`resolve_math_glyphs.py` still flags on Pathria Ch.2 (`extraction/apply_glyph_map.py
--flag-unmapped-glyphs` against the frozen `Chapter 2.extract.txt`), or does the residue
stay accepted as-is?

## Method

No new dependency installed. `pdftoppm` (already in the pinned `pdftools` env) rasterized the
relevant physical pages of the source PDF at 250dpi -- the same rendering step
`crop_exercise_screenshot.py` already does for exercise statements, just a whole page instead of
a label-bounded crop, since a body-text passage has no label to crop against (see Source Note
Types, "the quote is faithful and the source text is corrupt"). Each page image was then read
directly by a vision-capable model (Claude, this session) and transcribed to LaTeX/prose by eye --
the "general VLM over the page crop, folds in as an agent step rather than a pinned dependency"
option from the brief's Part B, tried before reaching for texify/Nougat/Marker as an installed
tool. Page offset confirmed empirically: physical page = printed page + 32 (checked against the
existing exercise deep-links, e.g. Problem 1.1 -> physical 54 = printed p.22).

Five regions sampled, spanning the chapter and covering different failure shapes (dropped
integral signs, dropped Greek letters, a calligraphic-vs-italic N conflation, and the
stacked-bounds reading-order problem called out in Source Note Types as resolve_math_glyphs.py's
known limit).

## Region-by-region comparison

**A. Ensemble average, printed p.26 (`Chapter 2.extract.txt` lines 82-85).**
Garbled (frozen extract, integral signs dropped to blank/control byte):
```
                                       f (q, p)ρ(q, p; t)d 3N q d 3N p
                               ⟨f⟩ =                                  .                     (3)
                                           ρ(q, p; t)d 3N q d 3N p
```
Recovered from the rendered page:
```
⟨f⟩ = [∫ f(q,p) ρ(q,p;t) d^{3N}q d^{3N}p] / [∫ ρ(q,p;t) d^{3N}q d^{3N}p]     (3)
```
Clean recovery -- both integral signs, otherwise identical to what the garbled text already had.

**B. Phase-space volume of a hypershell, printed p.33 (lines 403-433).**
Garbled:
```
radii 2m(E − Δ) and 2mE. For \x03 E, this is given by the thickness of the shell...
\x0f m \x101/2       2π 3N/2
\x03 N (2πmE)3N/2
```
Recovered:
```
radii √(2m(E−Δ)) and √(2mE). For Δ≪E, this is given by the thickness of the shell...
Δ(m/2E)^{1/2} { 2π^{3N/2} / [(3N/2)−1]! } (2mE)^{(3N−1)/2}
ω ≃ (Δ/E) V^N (2πmE)^{3N/2} / [(3N/2)−1]!
(ω/Γ)_asymp ≡ ω0 = h^{3N};  ...  ω0 = h^𝒩
```
This one is worth flagging specifically: the "N" in `\x03 N (2πmE)...` and the plain-text "N"
later in the same paragraph are *not the same symbol* on the rendered page -- Pathria uses a
calligraphic 𝒩 for "degrees of freedom" and an italic N for particle count, and the extraction
collapses both to the same ASCII `N`. That's not a byte-collision `resolve_math_glyphs.py` could
ever resolve (both are legitimately mapped, just to the same character) -- it's a distinct-glyph
loss that only the rendered page actually preserves.

**C. Harmonic-oscillator eigenvalues, printed p.34 (lines 496-501, 505-506).**
Garbled: `En = n +      ω;` (the `1/2` and `ℏ` both dropped); `for which  = ω, is simply 2π .`
(Δ and ℏ dropped).
Recovered: `E_n = (n + 1/2) ℏω;  n = 0,1,2,...  (14)`; `for which Δ = ℏω, is simply 2πℏ.`

**D. Heisenberg uncertainty relation, printed p.35 (lines 538-541).**
Garbled: `uncertainties  q and  p ... would be of order :  (qp)min ∼ ℏ.` (Δ dropped in three
places).
Recovered: `(ΔqΔp)_min ∼ ℏ.   (1)`

**E. Problems 2.8-2.9, printed p.38 (lines 660-686) -- the reading-order case.**
This is the one Source Note Types names as `resolve_math_glyphs.py`'s known limit: stacked
summation/product bounds drawn out of reading order by the content stream. Garbled text keeps
the symbols roughly present but disconnects the bound annotations from what they bound. Recovered
cleanly, in the right order, on the first read of the rendered page:
```
∫₀^∞ e^{-r} r² dr = 2
V_{3N} = ∫...∫_{0 ≤ Σ_{i=1}^{N} r_i ≤ R} ∏_{i=1}^{N} (4π r_i² dr_i) = (8πR³)^N / (3N)!
∫...∫_{0 ≤ Σ_{i=1}^{3N} |x_i| ≤ R} (dx_1...dx_{3N})
```
This is the strongest data point for the diagnosis in Source Note Types: the *reason*
`resolve_math_glyphs.py` can't reach this case (content-stream draw order != reading order) is
irrelevant to something reading the rendered page, because the rendered page was never in
stream order to begin with -- it's just a picture.

## Conclusion: go

All five regions recovered cleanly and legibly, with no fabrication -- every transcription is
directly checkable against the rendered page it came from, which is the same audit property the
quote-verifier already relies on for `.extract.txt`. The reading-order case (E) is the one tier 1
is fundamentally unable to reach (not a tuning gap, see the 24/07 Source Note Types entry), and
it's also the cleanest recovery here, which is the strongest possible signal that tier 2 is
solving a genuinely different problem rather than doing the same job worse.

Proceeding to Step 3: recording the integration design in Quiz Standards.md first, then a
narrowly-scoped `.extract.tex` fallback for threshold-crossing chapters (Pathria Ch.2 is the
concrete first case) plus a quote-verifier extension. Not building a general pinned-dependency
OCR tool (texify/Nougat/Marker) since the VLM-as-agent-step path already cleared the bar the
brief set for it, and pinning a new heavy dependency into a frozen toolchain isn't justified when
the lighter option already works.
