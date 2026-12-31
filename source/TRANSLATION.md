# Offline translation

**Book Customization → Offline translation** turns English pages into French, German or Spanish. It works for downloads and imported books, and the live preview uses the same pages as the export. Machine translation makes mistakes, so check the preview.

## Setup

Choose a language and press **Set up translator**. This downloads about 255 to 340 MB once. Another language adds its own pack. Afterwards translation runs without internet, an account or a GPU. Supported on 64-bit Windows and Linux, and Apple Silicon Macs with macOS 14 or newer.

Everything goes into `plugins/MangaAnka-translator` in Calibre's configuration folder. Delete that folder to remove it. Calibre and any installed Python are not changed.

## Options

- **Names to keep:** character names that are also ordinary words, such as Guts or Light.
- **Lettering font:** the included font is Sriracha. You can choose a comic font you own.
- **Show original in preview only:** compare pages without changing the export.

## How it works

`assets/translator/engine.py` runs in its own Python process, one job folder at a time.

1. PaddleOCR models find and read the text. Tall strips are read in overlapping tiles.
2. Lines are joined into balloons, and missed spaces and split words are repaired.
3. Argos Translate models translate one sentence at a time with CTranslate2.
4. Letters are erased only inside the balloon. Captions drawn over artwork are repainted.
5. Lettering keeps close to its original size. It may cross a balloon edge slightly and always has an outline.

Sound effects, slanted lettering, page numbers, credits and lone names are left alone.

`books/imaging/translator_setup.py` installs it. Direct downloads are pinned by SHA-256, packages by `assets/translator/requirements.txt`, and uv checks the Python build it fetches. `app/settings/translation_ui.py` holds the controls.

## Relationship to The;Speed

[The;Speed](https://github.com/delolimancer/The-Speed) inspired this feature. It is GPL-3.0 and MangaAnkā is MIT, so none of its code, models or fonts are used here.

## Licenses

Downloaded during setup: PaddleOCR models and RapidOCR package (Apache-2.0), SymSpell word list package (MIT), CTranslate2 (MIT), ONNX Runtime (MIT), OpenCV (Apache-2.0), SentencePiece (Apache-2.0), NumPy (BSD), Pillow (MIT-CMU), uv (MIT or Apache-2.0) and Argos Translate language packs. Review the terms of the language packs before redistributing them. Sriracha is included under the SIL Open Font License 1.1.
