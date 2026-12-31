# Offline translation (experimental)

**Book Customization → Offline translation** turns English pages into French, German or Spanish. It works for downloads and imported books, and the live preview uses the same pages as the export. This is experimental machine translation. In a review of comic pages it had not seen, roughly one line in five was wrong or awkward, so check the preview.

## Setup

Choose a language and press **Set up translator**. This downloads about 255 to 340 MB once. Another language adds its own pack. Afterwards translation runs without internet (finding character names is the one optional online step), an account or a GPU. Supported on 64-bit Windows and Linux, and Apple Silicon Macs with macOS 14 or newer.

Everything goes into `plugins/MangaAnka-translator` in Calibre's configuration folder. Delete that folder to remove it. Calibre and any installed Python are not changed.

## Options

The first two are under **Advanced options**.

- **Do not translate:** characters, places and attacks that stay untranslated. MangaAnkā fills this in from AniList and saves it per series. You can edit the list. Only the series title or its AniList ID is sent, never pages. If online search details are turned off, use **Find names** instead.
- **Lettering font:** the included font is Sriracha. You can choose a comic font you own.
- **Show original in preview only:** compare pages without changing the export.

## How it works

`assets/translator/engine.py` runs in its own Python process, one job folder at a time.

1. PaddleOCR models find and read the text. Tall strips are read in overlapping tiles.
2. Lines are joined into balloons, and missed spaces, lost apostrophes and single misread letters are repaired. A sentence that runs across balloons ("I've come to..." / "...take your life.") is translated once and divided between them.
3. Names are protected. If a model rewords one, the sentence is translated again with a stand-in name that is then swapped back. A name such as Light is still translated in "turn on the light".
4. Argos Translate models translate one sentence at a time with CTranslate2.
5. Letters are erased only inside the balloon. Captions drawn over artwork are repainted.
6. Lettering keeps close to its original size. It may cross a balloon edge slightly, but not a panel border or a neighboring balloon's text, and always has an outline.

Sound effects, slanted lettering, page numbers, credits and lone names are left alone.

`books/imaging/translator_setup.py` installs it. Direct downloads are pinned by SHA-256, packages by `assets/translator/requirements.txt`, and uv checks the Python build it fetches. `app/settings/translation_ui.py` holds the controls and `discovery/character_names.py` looks up names.

## Relationship to The;Speed

[The;Speed](https://github.com/delolimancer/The-Speed) inspired this feature. It is GPL-3.0 and MangaAnkā is MIT, so none of its code, models or fonts are used here.

## Licenses

Downloaded during setup: PaddleOCR models and RapidOCR package (Apache-2.0), SymSpell word list package (MIT), CTranslate2 (MIT), ONNX Runtime (MIT), OpenCV (Apache-2.0), SentencePiece (Apache-2.0), NumPy (BSD), Pillow (MIT-CMU), uv (MIT or Apache-2.0) and Argos Translate language packs. Review the terms of the language packs before redistributing them. Sriracha is included under the SIL Open Font License 1.1.
