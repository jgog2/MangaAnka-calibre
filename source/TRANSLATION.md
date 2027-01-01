# Offline translation (experimental)

MangaAnkā can translate English pages into Spanish, French or German, for downloads and imported books. In a review of comic pages it had not seen, roughly one line in five was wrong or awkward.

## Using it

Readers who chose Spanish, French or German see an offer beside a manga that is only available in English. **Translate into …** turns it on for that manga. If another source already has it in the reader's language, that is offered first. The same switch is in Book Customization. English readers never see it.

The first time, the translator downloads about 255 to 340 MB. Afterwards it runs without internet, an account or a GPU; looking up character names is the one optional online step. Supported on 64-bit Windows and Linux, and Apple Silicon Macs with macOS 14 or newer. Everything goes into `plugins/MangaAnka-translator` in Calibre's configuration folder. Delete that folder to remove it.

Once installed, the translator also translates a manga's description when MangaDex has no description in the reader's language.

The preview opens at once with the original pages and replaces them as they are translated, the page being viewed first. Finished pages are kept for refreshes and for the export.

Character names come from AniList, using only the series title or its AniList ID, and stay untranslated. The spelling on the page is never changed. Background characters whose names are ordinary words, such as Gross, are not protected. Turning off online search details turns this lookup off.

## How long it takes

Translation is slower than downloading. A 200-page volume usually takes 2 to 10 minutes, and older computers need longer. A 192-page volume took 2 minutes on a Ryzen 5 5600 desktop. The progress line shows pages done and the time left, the activity log records the total, and after the first translation MangaAnkā estimates the time for your computer.

It runs on the processor, using several pages at once when there are enough cores and free memory (about 1.5 GB for each). It runs at lower priority, so the computer stays usable. The graphics card is not used.

## How it works

`assets/translator/engine.py` runs in its own Python process, one job folder at a time.

1. PaddleOCR models find and read the text. Tall strips are read in overlapping tiles.
2. Lines are joined into balloons, and missed spaces, lost apostrophes and single misread letters are repaired. A sentence that runs across balloons ("I've come to..." / "...take your life.") is translated once and divided between them.
3. Names are protected. If a model rewords one, the sentence is translated again with a stand-in name that is then swapped back. A name such as Light is still translated in "turn on the light".
4. Argos Translate models translate one sentence at a time with CTranslate2.
5. Letters are erased only inside the balloon. Captions drawn over artwork are repainted.
6. Lettering keeps close to its original size. It uses free space elsewhere in the balloon and may break a very long word with a hyphen. If that is not enough, it may cross the balloon's edge slightly, but not a panel border or a neighboring balloon's text, and always has an outline.

Sound effects, slanted lettering, page numbers, credits and lone names are left alone.

`books/imaging/translator_setup.py` installs it. Direct downloads are pinned by SHA-256, packages by `assets/translator/requirements.txt`, and uv checks the Python build it fetches. `app/settings/translation_ui.py` holds the switch, `presentation/translation_offer.py` the offer and `discovery/character_names.py` the name lookup.

## Relationship to The;Speed

[The;Speed](https://github.com/delolimancer/The-Speed) inspired this feature. It is GPL-3.0 and MangaAnkā is MIT, so none of its code, models or fonts are used here.

## Licenses

Downloaded during setup: PaddleOCR models and RapidOCR package (Apache-2.0), SymSpell word list package (MIT), CTranslate2 (MIT), ONNX Runtime (MIT), OpenCV (Apache-2.0), SentencePiece (Apache-2.0), NumPy (BSD), Pillow (MIT-CMU), uv (MIT or Apache-2.0) and Argos Translate language packs. Review the terms of the language packs before redistributing them. Sriracha is included under the SIL Open Font License 1.1.
