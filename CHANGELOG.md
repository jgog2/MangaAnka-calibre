# Changelog

## 1.1.0

### Added
- Manga details in your language: MangaDex's own title and description when it has them, translated status and genres, and otherwise a machine-translated description once the translator is installed.
- MangaAnkā asks once which language you read in: English, Spanish, French or German. Menus, titles, search and downloads follow it, and it can be changed in Settings.
- Search by a manga's Spanish, French, German or other local title. English-only sources are searched again by the English title. With a non-English interface, search results show the local title when one is known.
- Alternate Titles names more languages instead of listing them as Unknown.
- Experimental offline translation of English pages into French, German or Spanish, offered when a manga is not available in your language. Free, without an account.
- Optional Amilova source, off by default. Turn it on in Manga Sources.
- A Ko-fi support button beside Settings.
- EPUB output and import for image-based manga EPUBs.
- Experimental AZW3 output for Kindle.
- Mixed-language chapter lists now flag numbers available only in other languages and exclude differently tagged releases.
- New-chapter inbox for bookmarks: a mailbox beside Settings, with a blue dot for unread updates. Bookmarks are checked about every 6 hours while MangaAnkā is open. This can be turned off, or started by hand.

### Changed
- Removed the tagline from the Calibre plugin listing.
- Webtoons are hidden from search, because their long scrolling pages do not fit an eReader. Listings with no format information can still appear.
- Downloads are available in English, Spanish, French and German. Version 1.0 also listed Italian, Portuguese, Russian, Polish and several Asian languages, which are no longer offered.
- Spanish is one choice. The Spain or Latin America version with more chapters is used.
- Search results show whether a manga is in your language instead of listing every language.
- Releases no longer have codenames.

### Known limits
- A webtoon opened from a link or bookmark downloads as it is, without being split into pages.
- Offline translation is machine translation and makes mistakes. It reads English pages only and is not available on Intel Macs.
- Translating a volume takes longer than downloading it, usually 2 to 10 minutes, and older computers need longer. MangaAnkā shows the time left and, after the first translation, an estimate for your computer.
- Bookmarks are not checked while the MangaAnkā window is closed. The first check of a bookmark only records its existing chapters.
- MangaDex and the optional Amilova source offer chapters in multiple languages. Availability varies by title. MangaPill, WeebCentral, MangaK and Atsu offer English chapters.
- Detailed log entries and messages from external sites may still appear in English.
- AZW3 output has not been checked on a physical Kindle.
