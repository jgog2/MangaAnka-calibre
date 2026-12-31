# EPUB support — development test build

EPUB support is part of the unreleased 1.1 work. It is **not included in the published 1.0.0 release**. The internal plugin name and configuration storage remain compatible with that release. For Kindle output see [KINDLE_SUPPORT.md](KINDLE_SUPPORT.md).

## Create an EPUB

Select manga volumes or chapters, or import a local book, then choose **EPUB** under **Finalization → Output Format**. The same page processing, pairing, metadata edits, Series # overrides and Calibre destination apply. Each requested output produces a fixed-layout EPUB 3 book, with one reading document per rendered page. Page aspect ratios are preserved. PNG/JPEG page images are retained; other rendered raster formats are converted to lossless PNG for reader compatibility.

The **Reading Direction** control under Book Customization also controls EPUB page progression, including individual-page output. Select EPUB first, then return to Book Customization if you need to change that setting. Paired output already contains paired pages, so automatic extra spread pairing is disabled in the EPUB metadata.

Title, author, language, series, numeric Series # and available source/provenance metadata are written into the book. Optional metadata cover artwork stays outside the reading spine, avoiding an extra reading page. Exact output ownership and Calibre duplicate policy work across CBZ, PDF and EPUB; adding another format belongs to the same acquisition, while distinct acquisitions remain distinct even when titles match.

## Import an EPUB

Use **Import → Browse CBZ / PDF / EPUB…**. Supported inputs are unencrypted **image-based manga EPUBs**, including EPUB 2/3 books with a single raster image per XHTML/SVG page wrapper. The EPUB spine determines reading order, not ZIP entry order or image filenames. Repeated reading pages remain repeated. A separate OPF cover image is available to cover handling without being inserted into the reading sequence.

Supported EPUB imports can be processed into **CBZ, PDF or EPUB**. Existing CBZ/PDF inputs can also produce EPUB. The selected output settings determine the new layout and reading direction.

Reflowable novels, text/caption pages, multi-image compositions, vector-only pages, interactive content, externally loaded images, encrypted/DRM books and complex visual CSS are rejected with an explanation. They require page rendering rather than image extraction. This version does not silently drop their text, flatten an arbitrary layout, bypass DRM, or assume that every ZIP image is a reading page. XML documents are bounded to 4 MiB and individual image members to 256 MiB during EPUB inspection.

## Testing and development

Build a uniquely named package from this source directory:

```text
python -c "from tools.build_plugin import build_plugin; print(build_plugin('MangaAnka-epub-local-test.zip'))"
python tools/run_source_tests.py --calibre-debug calibre-debug --modules test_epub_support,test_local_import_export,test_output_identity_integrity,test_output_series_metadata,test_native_crash_lifecycle
```

Use a disposable Calibre profile/library. Do not overwrite the published ZIP. The existing runtime reference file describes the published 1.0.0 baseline; the new EPUB modules and intentional modified entries will differ from that reference.

The implementation uses Python's standard library, Calibre's existing Qt/Pillow environment and the existing PDF tools. It adds no runtime dependency. EPUBCheck is a separate development validator, not bundled with the plugin.

References: [W3C EPUB 3.3](https://www.w3.org/TR/epub-33/), [official EPUBCheck](https://github.com/w3c/epubcheck).
