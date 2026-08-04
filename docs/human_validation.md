# Human validation

Downstream expert review of generated QA pairs, and the measurement it feeds.

## What we are actually measuring

The LLM judges assign a score and a set of exclusion codes to every candidate.
The conservative release rule is *top 50% by score, minus anything carrying a
code*. That rule is only as good as the judges' **recall**: a code on a fine
item costs us one usable item, but a missing code puts a bad item into the eval
set. So the number this pipeline reports is the miss rate — of the items the
judges passed, how many did the human expert flag.

Two design consequences follow, and both are enforced in code:

- **The published packet is blinded.** No score, eligibility flag, exclusion
  code, or selection rank reaches the site. `assert_blinded()` fails the build
  if any does, and the Pages workflow greps `site/` again before deploying.
  Unblinding keys are written to `data/validation/`, which is never published.
- **The packet contains passed *and* excluded items, interleaved.** Reviewing
  only the survivors would make recall unmeasurable. The shuffle is seeded, so
  the order is reproducible but carries no signal.

## The site

`site/` is a static review site: a fixed application shell plus one JSON packet
per statute.

```
site/
  index.html  app.js  styles.css     the shell — identical for every statute
  data/manifest.json                 regenerated from whatever packets exist
  data/packet_<law>.json             one per statute
```

One URL serves every statute behind a picker, so the reviewer's link never
changes as statutes are added. Deep links work: `#/FERPA` resumes where she
left off, `#/FERPA/12` opens item 12.

Answers live in the reviewer's browser (`localStorage`, keyed by statute and
packet hash) until she downloads them. Rebuilding a packet changes its hash, so
old answers are never silently mixed into a new cut of the data.

## Add or refresh a statute

```bash
python scripts/build_validation_ui.py FERPA \
    --qa data/ferpa_pilot/qa_with_provenance_ferpa.jsonl
```

That writes `site/data/packet_ferpa.json`, regenerates the manifest, refreshes
the shell, and puts the unblinding key in `data/validation/ferpa/`. Commit and
push `site/`; the rest is the deploy below. The manifest is derived from the
packets actually present, so deleting a packet file removes it from the site
rather than leaving a broken entry.

Requires the pinned U.S. Code XML under `data/raw/<release-point>/`. If it is
missing, re-download the exact files listed in
`data/manifests/release_manifest_119-102.json` and check their SHA-256s against
that manifest — do not re-run discovery, which would move the pin to a newer
release point.

Useful flags: `--only selected` restricts to the current release cut (this makes
recall unmeasurable — use it only for a pure spot-check), `--limit N` caps
packet size, `--seed 0` keeps file order.

Preview locally before pushing:

```bash
python -m http.server -d site 8000    # then open http://localhost:8000
```

## Deploy

**GitHub Pages** — `.github/workflows/pages.yml` publishes `site/` on every push
to `main` that touches it. One-time setup: repository *Settings → Pages →
Source: GitHub Actions*. The URL is `https://<owner>.github.io/<repo>/`. The
workflow refuses to deploy if judge signal is found anywhere in `site/`.

**Netlify or Cloudflare Pages** — `netlify.toml` sets publish directory `site`
with no build command; point either host at the repo. `site/_headers` adds
`X-Robots-Tag: noindex` so the review data does not end up in search results
(GitHub Pages honors the `robots` meta tag in `index.html` instead).

The site is public to anyone with the link — there is no login. It contains
generated questions and public statutory text, no personal data, but treat the
URL as unlisted rather than secret.

**Blinding is procedural, not enforced, when the site ships from this repo.**
The packets carry no judge signal and the deploy refuses to publish any, but
this repository is public and already contains `judgments_<law>.jsonl` and
`qa_with_provenance_<law>.jsonl` — the verdicts for the very items under review.
An annotator who goes looking can unblind herself. We accept that: she is given
a URL, not a repository, and has no reason to go hunting. If a future round
needs blinding to hold against a determined look — a paid annotator, an
adversarial reviewer, a published methods claim — publish the site from a
separate repo and leave the pipeline, judgments, and keys here.

## What the annotator does

Open the link, pick a statute. Each item shows the question, the answer, the
exact provision the answer was generated from (with the quoted basis underlined
and any inherited lead-in text marked as carried down), and the full text of the
section it sits in. Then the five checks from
`prompts/annotator_validation.md`, verbatim.

For every check: **Yes flags a problem.** There is an `Unsure` option and an
optional note per flag — the note is what makes a disagreement actionable.
Keyboard: `y`/`n`/`u` to answer, `1`–`5` to jump to a check, `←`/`→` between
items, `f` for the full section text.

**Download answers** produces the JSON file to send back, per statute;
the landing page also offers one bundled file across all statutes. `Load a file`
restores from either. If a browser refuses local storage, a banner says so and
downloading regularly is the only protection.

## Score the returned file

```bash
python scripts/score_validation.py \
    --responses responses_ferpa_2026-08-10.json \
    --key data/validation/ferpa/key_ferpa.json \
    --judgments data/ferpa_pilot/judgments_ferpa.jsonl \
    --disagreements data/validation/ferpa/disagreements_ferpa.csv
```

The report gives the miss rate with a Wilson interval, both across everything
the judges passed and within the top-50% cut alone; agreement by stratum; a
per-check confusion table; and every judge-passed item the expert flagged, with
her notes, so they can be read directly.

`--unsure {exclude,flag,clean}` sets how `Unsure` is treated in the binary
rates. It defaults to `exclude` and reports the counts separately; run it all
three ways to bound the result.

The scorer also lists judge codes with no counterpart question in the annotator
instrument (`PRIMARY_SOURCE_MISMATCH`, `ANSWER_CHANGES_MODALITY`,
`EVIDENCE_QUOTE_INVALID`, `SUBSTANTIAL_DUPLICATE`,
`EVIDENCE_SPANS_MULTIPLE_PROVISIONS`). Those are machine-only checks; the human
was never asked about them, so they can never be confirmed or contradicted here.

The bundled multi-statute file is a `{"bundles": [...]}` wrapper around the same
per-statute payloads; split it before scoring, or pass each statute's file
separately.

## Reading the result honestly

A 40-item packet gives a wide interval — a 10% observed miss rate on 31 passed
items has a 95% CI of roughly 3–26%. Treat a single pilot as a screen for
*whether* a failure mode exists, and size later packets to the precision you
need. Per-check recall is noisier still, since each check fires on only a
handful of items.

## Other statutes

The builder is law-generic and reads `config/laws.yaml`. All five laws resolve
against the pinned release: FERPA (61 eligible provision units), PPRA (28),
COPPA (76), CIPA (107, spanning titles 20 and 47), IDEA (1394). Point `--qa` at
that law's provenance JSONL and pass the law id.
