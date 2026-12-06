# Port of EU and Swiss law onto the converters

Compares `data/pack.db` (live; lcg corpus for the EU, Fedlex plain-text files for Switzerland) with `data/pack.next.db` (built by `python -m citebot pack` from `data/akn`, written by the `eu-lcg` and `fedlex` converters; Fedlex AKN XML fetched on 2026-11-24 via SPARQL). Rows compared are the `articles` view: top-level articles of the version in force, German for Swiss acts, English for EU acts.

**Removed: 0.** Added: 70. Changed: 935. Articles: 3179 → 3249.

## Per act

| Act | Live | Next | Added | Removed | Changed |
|---|---:|---:|---:|---:|---:|
| CO/OR (SR 220) | 6 | 6 | 0 | 0 | 6 |
| FADP/DSG (SR 235.1) | 77 | 77 | 0 | 0 | 51 |
| DPO/DSV (SR 235.11) | 48 | 48 | 0 | 0 | 29 |
| FinSA/FIDLEG (SR 950.1) | 96 | 96 | 0 | 0 | 30 |
| FinSO/FIDLEV (SR 950.11) | 112 | 112 | 0 | 0 | 72 |
| CISA/KAG (SR 951.31) | 151 | 159 | 8 | 0 | 36 |
| CISO/KKV (SR 951.311) | 175 | 201 | 26 | 0 | 43 |
| BankA/BankG (SR 952.0) | 79 | 107 | 28 | 0 | 29 |
| BankO/BankV (SR 952.02) | 101 | 101 | 0 | 0 | 25 |
| FinIA/FINIG (SR 954.1) | 78 | 78 | 0 | 0 | 13 |
| FinIO/FINIV (SR 954.11) | 97 | 97 | 0 | 0 | 13 |
| AMLA/GwG (SR 955.0) | 63 | 68 | 5 | 0 | 27 |
| AMLO/GwV (SR 955.01) | 39 | 39 | 0 | 0 | 10 |
| AMLO-FINMA (SR 955.033.0) | 81 | 83 | 2 | 0 | 34 |
| TLPA/TJPG (SR 955.3) | 56 | 56 | 0 | 0 | 18 |
| FINMASA/FINMAG (SR 956.1) | 81 | 82 | 1 | 0 | 22 |
| FMIA/FinfraG (SR 958.1) | 175 | 175 | 0 | 0 | 45 |
| FMIO/FinfraV (SR 958.11) | 153 | 153 | 0 | 0 | 24 |
| UCITS (32009L0065) | 139 | 139 | 0 | 0 | 10 |
| EMD2 (32009L0110) | 24 | 24 | 0 | 0 | 7 |
| AIFMD (32011L0061) | 76 | 76 | 0 | 0 | 5 |
| MiFID II (32014L0065) | 103 | 103 | 0 | 0 | 6 |
| PRIIPs (32014R1286) | 35 | 35 | 0 | 0 | 3 |
| AMLD (32015L0849) | 81 | 81 | 0 | 0 | 8 |
| PSD2 (32015L2366) | 118 | 118 | 0 | 0 | 13 |
| GDPR (32016R0679) | 99 | 99 | 0 | 0 | 3 |
| Prospectus Regulation (32017R1129) | 54 | 54 | 0 | 0 | 1 |
| NIS2 (32022L2555) | 46 | 46 | 0 | 0 | 5 |
| DLT Pilot (32022R0858) | 19 | 19 | 0 | 0 | 2 |
| DORA (32022R2554) | 64 | 64 | 0 | 0 | 5 |
| TFR (32023R1113) | 40 | 40 | 0 | 0 | 3 |
| MiCA (32023R1114) | 150 | 150 | 0 | 0 | 1 |
| AMLD6 (32024L1640) | 80 | 80 | 0 | 0 | 66 |
| AMLA Regulation (32024R1620) | 109 | 109 | 0 | 0 | 103 |
| AMLR (32024R1624) | 90 | 90 | 0 | 0 | 65 |
| AI Act (32024R1689) | 113 | 113 | 0 | 0 | 96 |
| CRA (32024R2847) | 71 | 71 | 0 | 0 | 6 |

## Changes by cause

An article can have more than one cause (heading and text), so the counts below add up to more than the number of changed articles.

### eu-heading-repair (408)

EU heading now stored whole. The lcg corpus cuts some headings at a quote mark (`Right to erasure (`); `lookup.heading_of` repaired this at display time, and the `eu-lcg` converter now applies the same repair (`lookup.repair_eu_heading`) when converting. What users see does not change; the article text is identical.

By act: AI Act 96, AIFMD 5, AMLA Regulation 103, AMLD 8, AMLD6 66, AMLR 65, CRA 6, DLT Pilot 2, DORA 5, EMD2 7, GDPR 3, MiCA 1, MiFID II 6, NIS2 5, PRIIPs 3, PSD2 13, Prospectus Regulation 1, TFR 3, UCITS 10.

Example, UCITS Article 112: heading `` → `The Commission shall be assisted by the European Securities Committee established by Commission Decision 2001/528/EC .`.

### trailing-structure-title (317)

The txt parser appended the next chapter, section or title heading (`3. Kapitel: Beraterregister`, `II. Wirkungen`) to the end of the article before it. In the AKN these are separate chapter/section headings, so the article now ends where Fedlex's article ends. No words of the article change.

By act: AMLA/GwG 15, AMLO-FINMA 16, AMLO/GwV 9, BankA/BankG 6, BankO/BankV 20, CISA/KAG 25, CISO/KKV 20, CO/OR 6, DPO/DSV 13, FADP/DSG 15, FINMASA/FINMAG 18, FMIA/FinfraG 35, FMIO/FinfraV 23, FinIA/FINIG 11, FinIO/FINIV 11, FinSA/FIDLEG 28, FinSO/FIDLEV 30, TLPA/TJPG 16.

Example, CO/OR Art. 973d: the text no longer ends with `II. Wirkungen`.

### trailing-footnote-body (55)

The txt parser appended footnote bodies (`28 BRB vom 31. Aug. 2022`) to the end of the article text. In the AKN footnotes are `authorialNote` elements: the footnote number stays in the text where Fedlex prints it, and the footnote body is kept as a note under the article (eId `art_N__note_M`), shown under the article in paid replies. No words of the article change.

By act: AMLA/GwG 7, AMLO-FINMA 8, BankA/BankG 6, BankO/BankV 2, CISA/KAG 4, CISO/KKV 7, DPO/DSV 2, FADP/DSG 3, FINMASA/FINMAG 2, FMIA/FinfraG 4, FMIO/FinfraV 1, FinIA/FINIG 2, FinIO/FINIV 2, FinSA/FIDLEG 2, FinSO/FIDLEV 1, TLPA/TJPG 2.

Example, FADP/DSG Art. 43: the text no longer ends with `14 Zweiter bis vierter Satz eingefügt durch Ziff. I des BG vom 17. Juni 2022 (Arbeitsverhältnis der Leiterin oder des Le`.

### merged-next-article (7)

The txt parser read a Latin-numbered article (`Art. 4bis`) as part of the article before it. The AKN gives each its own eId (`art_4_bis`), so the old article keeps only its own text and the following article is listed under added-split-from-previous. (Footnote bodies or structure titles before the merged article were dropped from the end too.)

By act: BankA/BankG 6, CISO/KKV 1.

Articles: CISO/KKV Art. 126z; BankA/BankG Art. 1b; BankA/BankG Art. 2; BankA/BankG Art. 23; BankA/BankG Art. 37g; BankA/BankG Art. 37j; BankA/BankG Art. 4.

Example, CISO/KKV Art. 126z: the text no longer ends with `Art. 126zbis Geschäfte mit nahestehenden Personen 1 Zulässig sind nur Bau-, Immobilien- und Infrastrukturprojekte von Pe`.

### trailing-transitional (6)

The txt parser appended the act's transitional or final provisions of amendments (`Übergangsbestimmung zur Änderung vom …`, `Schlussbestimmungen der Änderung vom …`, printed after the last article without a number) to the last article. In the AKN they are `<transitional>` or `<proviso>` blocks; the converter keeps each as its own provision (`trans_1`, …, with its footnotes) in the AKN file and the pack, outside the articles view, so their text is still on file. The article itself ends where Fedlex's article ends.

By act: AMLO/GwV 1, BankA/BankG 1, CISO/KKV 1, FINMASA/FINMAG 1, FMIA/FinfraG 1, FinSO/FIDLEV 1.

Articles: FinSO/FIDLEV Art. 102; CISO/KKV Art. 142; BankA/BankG Art. 56; AMLO/GwV Art. 24; FINMASA/FINMAG Art. 57; FMIA/FinfraG Art. 158.

Example, FinSO/FIDLEV Art. 102: the text no longer ends with `2. Kapitel: Übergangsbestimmungen`.

### trailing-repealed-range (6)

The txt parser appended a repealed range that follows the article (`Art. 127–129` with its footnote). Fedlex prints such a range as one line with an `Aufgehoben` footnote; it is not one citable article, so the converter skips it (eId `art_127_129`). The article's own words are unchanged.

By act: BankA/BankG 2, CISA/KAG 2, CISO/KKV 2.

Articles: CISA/KAG Art. 126; CISA/KAG Art. 2; CISO/KKV Art. 137; CISO/KKV Art. 41; BankA/BankG Art. 18; BankA/BankG Art. 39.

Example, CISA/KAG Art. 126: the text no longer ends with `Art. 127–129180`.

### spacing (85)

Whitespace only. The txt file ran list items into the sentence (`an:a. Name`); the AKN separates blocks, so a space now stands before each item (`an: a. Name`). No character other than a space changes.

By act: DPO/DSV 14, FADP/DSG 32, FinSO/FIDLEV 39.

Example, FADP/DSG Art. 10: `… namentlich folgende Aufgaben:a. Schulung und Bera…` → `… namentlich folgende Aufgaben: a. Schulung und Bera…`.

### heading-tail-in-text (18)

The heading ran over two lines in the txt file and its second line was read as the start of the text. The AKN `<heading>` holds the whole heading, so the heading is complete and the text starts with paragraph 1. Same words, in the right field.

By act: AMLA/GwG 2, AMLO-FINMA 7, BankA/BankG 1, CISA/KAG 1, FADP/DSG 1, FMIA/FinfraG 5, FinSO/FIDLEV 1.

Articles: FADP/DSG Art. 72a; FinSO/FIDLEV Art. 47; CISA/KAG Art. 135; BankA/BankG Art. 27; AMLA/GwG Art. 31a; AMLA/GwG Art. 5; AMLO-FINMA Art. 19; AMLO-FINMA Art. 41; AMLO-FINMA Art. 45; AMLO-FINMA Art. 50; AMLO-FINMA Art. 66; AMLO-FINMA Art. 69; AMLO-FINMA Art. 71; FMIA/FinfraG Art. 130; FMIA/FinfraG Art. 22; FMIA/FinfraG Art. 6; FMIA/FinfraG Art. 62; FMIA/FinfraG Art. 91.

Example, FADP/DSG Art. 72a: heading `Übergangsbestimmung betreffend das Arbeitsverhältnis` → `Übergangsbestimmung betreffend das Arbeitsverhältnis der oder des Beauftragten`.

### heading-completed (28)

The heading ended at a line break in the txt file (`Übergangsbestimmung zur Änderung vom 6. November`); the AKN heading has the whole line (`… 6. November 2019`).

By act: AMLA/GwG 4, AMLO-FINMA 9, BankA/BankG 1, BankO/BankV 1, CISA/KAG 1, CISO/KKV 2, FADP/DSG 1, FINMASA/FINMAG 1, FMIA/FinfraG 6, FinIA/FINIG 1, FinSO/FIDLEV 1.

Articles: FADP/DSG Art. 72a; FinSO/FIDLEV Art. 47; CISA/KAG Art. 135; CISO/KKV Art. 144; CISO/KKV Art. 144d; BankA/BankG Art. 27; BankO/BankV Art. 69a; FinIA/FINIG Art. 74a; AMLA/GwG Art. 31a; AMLA/GwG Art. 42; AMLA/GwG Art. 42a; AMLA/GwG Art. 5; AMLO-FINMA Art. 19; AMLO-FINMA Art. 41; AMLO-FINMA Art. 45; AMLO-FINMA Art. 50; AMLO-FINMA Art. 66; AMLO-FINMA Art. 69; AMLO-FINMA Art. 71; AMLO-FINMA Art. 78a; AMLO-FINMA Art. 78b; FINMASA/FINMAG Art. 58; FMIA/FinfraG Art. 130; FMIA/FinfraG Art. 163a; FMIA/FinfraG Art. 22; FMIA/FinfraG Art. 6; FMIA/FinfraG Art. 62; FMIA/FinfraG Art. 91.

Example, FADP/DSG Art. 72a: heading `Übergangsbestimmung betreffend das Arbeitsverhältnis` → `Übergangsbestimmung betreffend das Arbeitsverhältnis der oder des Beauftragten`.

### heading-spacing (7)

Heading differs only in spaces.

By act: BankO/BankV 2, CISO/KKV 3, FinSA/FIDLEG 1, FinSO/FIDLEV 1.

Example, FinSA/FIDLEG Art. 46: heading `Ergänzende Bestimmungen` → `ErgänzendeBestimmungen`.

### repealed-now-empty (19)

The article is repealed. Fedlex prints only `Art. N` with a footnote `Aufgehoben durch …`; the txt parser filled it with the next structure title (and for BankG stored the text of Art. 3bis–3quater as Art. 3h). It is now kept as Fedlex prints it: an empty body, with the `Aufgehoben` footnote shown under it. The article is still on file, so it is not removed.

By act: AMLO-FINMA 1, BankA/BankG 7, CISA/KAG 4, CISO/KKV 7.

Articles: CISA/KAG Art. 131; CISA/KAG Art. 151; CISA/KAG Art. 19; CISA/KAG Art. 24; CISO/KKV Art. 107a; CISO/KKV Art. 113; CISO/KKV Art. 24a; CISO/KKV Art. 29; CISO/KKV Art. 30a; CISO/KKV Art. 34a; CISO/KKV Art. 66; BankA/BankG Art. 14b; BankA/BankG Art. 17; BankA/BankG Art. 24; BankA/BankG Art. 3h; BankA/BankG Art. 5; BankA/BankG Art. 50; BankA/BankG Art. 51; AMLO-FINMA Art. 76.

### added-repealed (41)

A repealed article Fedlex prints as `Art. N` with an `Aufgehoben durch …` footnote. The txt parser skipped it when no text followed; it is now kept with an empty body and the footnote under it.

By act: AMLA/GwG 5, AMLO-FINMA 2, BankA/BankG 11, CISA/KAG 8, CISO/KKV 14, FINMASA/FINMAG 1.

Articles: CISA/KAG Art. 116; CISA/KAG Art. 140; CISA/KAG Art. 141; CISA/KAG Art. 142; CISA/KAG Art. 143; CISA/KAG Art. 150; CISA/KAG Art. 22; CISA/KAG Art. 46a; CISO/KKV Art. 1; CISO/KKV Art. 107; CISO/KKV Art. 11; CISO/KKV Art. 136; CISO/KKV Art. 143; CISO/KKV Art. 144c; CISO/KKV Art. 19; CISO/KKV Art. 1c; CISO/KKV Art. 21; CISO/KKV Art. 24; CISO/KKV Art. 30; CISO/KKV Art. 57; CISO/KKV Art. 6; CISO/KKV Art. 9; BankA/BankG Art. 1bis; BankA/BankG Art. 23octies; BankA/BankG Art. 23quater; BankA/BankG Art. 23septies; BankA/BankG Art. 23sexies; BankA/BankG Art. 37c; BankA/BankG Art. 48; BankA/BankG Art. 50bis; BankA/BankG Art. 51bis; BankA/BankG Art. 54; BankA/BankG Art. 55; AMLA/GwG Art. 13; AMLA/GwG Art. 19; AMLA/GwG Art. 19a; AMLA/GwG Art. 19b; AMLA/GwG Art. 36; AMLO-FINMA Art. 4; AMLO-FINMA Art. 54; FINMASA/FINMAG Art. 26.

### added-split-from-previous (29)

A Latin-numbered article the txt parser had merged into the article before it (see merged-next-article and repealed-now-empty for BankG Art. 3h). Same words, now under its own number.

By act: BankA/BankG 17, CISO/KKV 12.

Articles: CISO/KKV Art. 126zbis; CISO/KKV Art. 126zdecies; CISO/KKV Art. 126zduodecies; CISO/KKV Art. 126znovies; CISO/KKV Art. 126zocties; CISO/KKV Art. 126zquater; CISO/KKV Art. 126zquinquies; CISO/KKV Art. 126zsepties; CISO/KKV Art. 126zsexies; CISO/KKV Art. 126zter; CISO/KKV Art. 126ztredecies; CISO/KKV Art. 126zundecies; BankA/BankG Art. 23bis; BankA/BankG Art. 23quinquies; BankA/BankG Art. 23ter; BankA/BankG Art. 2bis; BankA/BankG Art. 37gbis; BankA/BankG Art. 37gquater; BankA/BankG Art. 37gquinquies; BankA/BankG Art. 37gter; BankA/BankG Art. 37jbis; BankA/BankG Art. 3bis; BankA/BankG Art. 3quater; BankA/BankG Art. 3ter; BankA/BankG Art. 4bis; BankA/BankG Art. 4quater; BankA/BankG Art. 4quinquies; BankA/BankG Art. 4sexies; BankA/BankG Art. 4ter.

### other (1)

Other text change (listed individually below).

By act: AMLA/GwG 1.

Articles: AMLA/GwG Art. 9.

### Individually

- AMLA/GwG Art. 9: `…ehung involvierten Vermögenswerte: 1.71 1. im Zusammenhang mit einer strafbaren …` → `…ehung involvierten Vermögenswerte: 1.71 im Zusammenhang mit einer strafbaren Han…`. The txt file printed the item number of Art. 9 para. 1 let. a no. 1 twice (`1.71 1.`, the second time after footnote 71). In the AKN the item is `<num>1.</num>` with footnote 71 inside it, followed by the sentence, so the text now reads `1.71 im Zusammenhang …` as Fedlex prints it. No word changes.

## Expressions and footnotes

- Expressions by language: de 18, en 33, fr 18, it 18. German, French and Italian are authoritative for Swiss acts; English is Fedlex's unofficial translation (`translation='unofficial'`), never shown in the articles view.
- Swiss acts with an English translation (button `English (unofficial translation)`, after payment): SR 220, SR 235.1, SR 235.11, SR 950.1, SR 950.11, SR 951.31, SR 951.311, SR 954.1, SR 954.11, SR 955.0, SR 955.3, SR 956.1, SR 958.1, SR 958.11.
- Footnotes kept as AKN notes: 6628 (all languages).
- Swiss versions in force on the build date (SPARQL, latest `jolux:dateApplicability` ≤ today): SR 220 2026-10-01, SR 235.1 2025-07-07, SR 235.11 2025-12-01, SR 950.1 2026-10-01, SR 950.11 2022-01-01, SR 951.31 2026-10-01, SR 951.311 2025-11-25, SR 952.0 2026-10-01, SR 952.02 2025-01-01, SR 954.1 2026-10-01, SR 954.11 2025-01-01, SR 955.0 2026-10-01, SR 955.01 2026-10-01, SR 955.033.0 2023-01-01, SR 955.3 2026-10-01, SR 956.1 2025-04-01, SR 958.1 2024-02-01, SR 958.11 2025-01-01. The 2027-01-01 consolidations of SR 952.02 and SR 956.1 are not chosen until that date.
- EU acts held only as the original Official Journal text (to swap for consolidated versions later): DLT Pilot (32022R0858), DORA (32022R2554), TFR (32023R1113), AMLD6 (32024L1640), AMLR (32024R1624), AI Act (32024R1689).

## Checks

- No article text lost: for every Swiss article whose text got shorter, the new text (whitespace ignored) is the start of the old text, and every word of 5+ letters in the dropped end is held elsewhere in the act (as its own article, a footnote, or a transitional provision), except chapter/section titles and three footnotes attached to chapter/section headings (e.g. BankG `142 Ursprünglich vor Art. 29.`). Titles and their footnotes belong to the act's outline, not to an article, and are not stored; they are still counted, so every article footnote keeps the number Fedlex prints.
- Every one of the empty-body Swiss articles carries an `Aufgehoben` footnote (repealed), checked one by one.
- Fedlex markup corrected without changing words: CISO/KKV Art. 126ztredecies has the eId `art_126_z` (same as Art. 126z) and its `tredecies` at the start of the heading; the converter moves the suffix back to the number, as Fedlex prints it.
- Every article in both packs is citable by number (`BankG 4bis`, `KKV 126ztredecies`), so Show full text works for each.
- Longest paid card: 3208 characters with footnotes (Telegram limit 4096); full text is split at 3800.

