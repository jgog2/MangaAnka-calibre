# Kindle (AZW3) support — experimental

Unreleased 1.1 work for [issue #3](https://github.com/jgog2/MangaAnka-calibre/issues/3). Choose **AZW3 · Kindle (experimental)** under **Finalization → Output Format**. It works for online volumes and chapters and for imported CBZ, PDF and EPUB books.

**Not yet checked on a physical Kindle.** Conversion, page order and Calibre import are tested. Appearance on a device, including the extra borders reported for sideloaded comics since firmware 5.19.2, is not.

## How it works

`books/output/kindle_export.py` writes the normal EPUB with one shared page size, then runs Calibre's own converter in a separate process with zero margins and no added contents page. Calibre writes a reflowable book, so the exporter then adds the KF8 comic and fixed-layout records (122, 123, 124, 126, 127, 128). There is no new dependency.

- Page images are stored without re-encoding and in reading order.
- Reading direction, title, author and language are written to the file. Calibre keeps the series in its library; AZW3 has no standard field for it.
- The most common page size becomes the canvas. Other pages are centered on it in proportion.
- Without cover artwork, a copy of page one becomes the cover and is not added as a page.
- Cancelling stops the converter and keeps any previous file.

## Why there is no MOBI option

Calibre's older MOBI format loses the right-to-left flag and fixed page layout. Amazon also announced in 2022 that Send to Kindle would stop accepting MOBI.

## Tests

```text
python tools/run_source_tests.py --calibre-debug calibre-debug --modules test_kindle_export,test_epub_support
```
