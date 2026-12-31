"""MangaAnka offline translation worker. Reads job-owned files; never uses the network."""
from pathlib import Path
import json
import math
import re
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
TARGETS = ('de', 'es', 'fr')
TILE, OVERLAP = 2000, 300
CONTRACTION = re.compile(r"'(?:m|d|s|re|ll|ve|t|em)$")
SKIP = re.compile(r'©|https?:|www\.|\.(?:com|net|org|io)\b', re.I)


# ---------------------------------------------------------------- reading

class Reader:
    """PaddleOCR text detection and recognition models, run directly with ONNX Runtime."""
    def __init__(self, detector, recognizer, threads=0):
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        options.enable_cpu_mem_arena = False
        options.intra_op_num_threads = threads
        load = lambda path: onnxruntime.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])
        self.detector, self.recognizer = load(detector), load(recognizer)
        characters = self.recognizer.get_modelmeta().custom_metadata_map['character'].splitlines()
        self.characters = [''] + characters + [' ']

    def find(self, pixels):
        height, width = pixels.shape[:2]
        ratio = max(1.0, 736 / min(height, width))
        if max(height, width) * ratio > 2400:
            ratio = 2400 / max(height, width)
        size = [max(32, round(side * ratio / 32) * 32) for side in (width, height)]
        data = cv2.resize(pixels, size).astype(np.float32) / 127.5 - 1
        heat = self.detector.run(None, {self.detector.get_inputs()[0].name: data.transpose(2, 0, 1)[None]})[0][0, 0]
        mask = cv2.dilate((heat > .3).astype(np.uint8), np.ones((2, 2), np.uint8))
        scale = np.array([width / heat.shape[1], height / heat.shape[0]])
        for contour in cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0][:1000]:
            center, (w, h), angle = cv2.minAreaRect(contour)
            if min(w, h) < 3:
                continue
            region = np.zeros(heat.shape, np.uint8)
            cv2.fillPoly(region, [cv2.boxPoints((center, (w, h), angle)).astype(np.int32)], 1)
            if heat[region > 0].mean() < .5:
                continue
            # The detector marks the core of a line; grow it back to the full letters.
            grow = 2 * 1.6 * w * h / (2 * (w + h))
            yield self.ordered(cv2.boxPoints((center, (w + grow, h + grow), angle)) * scale)

    @staticmethod
    def ordered(points):
        points = points[np.argsort(points[:, 0])]
        left, right = points[:2], points[2:]
        left, right = left[np.argsort(left[:, 1])], right[np.argsort(right[:, 1])]
        return np.array([left[0], right[0], right[1], left[1]], np.float32)

    def __call__(self, pixels):
        """Return [(four corners, text, confidence)] for a BGR image."""
        crops, boxes = [], []
        for box in self.find(pixels):
            box = np.clip(box, 0, [pixels.shape[1], pixels.shape[0]]).astype(np.float32)
            width = int(max(np.linalg.norm(box[0] - box[1]), np.linalg.norm(box[3] - box[2])))
            height = int(max(np.linalg.norm(box[0] - box[3]), np.linalg.norm(box[1] - box[2])))
            if width < 4 or height < 4 or height > 1.5 * width and height > 60:
                continue
            corners = np.array([[0, 0], [width, 0], [width, height], [0, height]], np.float32)
            crops.append(cv2.warpPerspective(pixels, cv2.getPerspectiveTransform(box, corners), (width, height),
                                             flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE))
            boxes.append(box)
        found = [None] * len(crops)
        order = sorted(range(len(crops)), key=lambda i: crops[i].shape[1] / crops[i].shape[0])
        for start in range(0, len(order), 6):
            batch = order[start:start + 6]
            widths = [max(1, int(np.ceil(48 * crops[i].shape[1] / crops[i].shape[0]))) for i in batch]
            data = np.zeros((len(batch), 3, 48, max(320, *widths)), np.float32)
            for row, (index, width) in enumerate(zip(batch, widths)):
                data[row, :, :, :width] = (cv2.resize(crops[index], (width, 48)).astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)
            output = self.recognizer.run(None, {self.recognizer.get_inputs()[0].name: data})[0]
            for index, line in zip(batch, output):
                best = line.argmax(1)
                keep = (best > 0) & np.concatenate(([True], best[1:] != best[:-1]))
                text = ''.join(self.characters[i] for i in best[keep])
                found[index] = boxes[index], text, float(line.max(1)[keep].mean()) if keep.any() else 0.0
        return found


def read_lines(reader, pixels):
    """Yield (left, top, right, bottom), text, score. Tall strips use overlapping tiles."""
    height = pixels.shape[0]
    top = 0
    while True:
        bottom = min(height, top + TILE)
        for box, text, score in reader(pixels[top:bottom]):
            x, y = box[:, 0], box[:, 1] + top
            middle = float(y.mean())
            # The tile holding more surrounding context owns a shared line.
            if (top and middle < top + OVERLAP / 2) or (bottom < height and middle >= bottom - OVERLAP / 2):
                continue
            # Slanted text is nearly always a sound effect or part of the art.
            if abs(box[1][1] - box[0][1]) > .25 * max(1, abs(box[1][0] - box[0][0])):
                continue
            yield (int(x.min()), int(y.min()), int(np.ceil(x.max())), int(np.ceil(y.max()))), text.strip(), float(score)
        if bottom == height:
            return
        top = bottom - OVERLAP


def group(lines):
    """Join stacked lines of similar size into one balloon or caption."""
    blocks = []
    for line in sorted(lines, key=lambda item: item[0][1]):
        l, t, r, b = line[0]
        best = None
        for block in blocks:
            L, T, R, B = block[-1][0]
            tall, other = b - t, B - T
            gap = t - B
            shared = min(r, R) - max(l, L)
            if (max(tall, other) <= 1.7 * min(tall, other) and -.55 * other <= gap <= .6 * min(tall, other)
                    and t > T and shared > .4 * min(r - l, R - L)
                    and abs((l + r) - (L + R)) < .8 * max(r - l, R - L)):
                distance = abs((l + r) - (L + R)) + abs(gap)
                if best is None or distance < best[0]:
                    best = distance, block
        if best:
            best[1].append(line)
        else:
            blocks.append([line])
    return blocks


# ---------------------------------------------------------------- language

class Words:
    """English word frequencies, used to repair spacing and recognize names."""
    SHORT = frozenset('i a am an as at be by do go he if in is it me my no of oh on or so to up us we'.split())

    def __init__(self, path):
        self.score = {}
        with open(path, encoding='utf-8-sig') as source:
            for row in source:
                word, _, count = row.partition(' ')
                if len(word) > 2 or word in self.SHORT:
                    self.score[word] = math.log10(float(count)) - 12

    @staticmethod
    def base(word):
        return CONTRACTION.sub('', word.lower().strip("'"))

    def known(self, word):
        return self.base(word) in self.score

    def split(self, word):
        """YOUDON'T becomes YOU DON'T; names and known words are untouched."""
        if self.known(word) or len(word) < 4:
            return word
        best = None
        for cut in range(1, len(word)):
            left, right = word[:cut], word[cut:]
            if left.isalpha() and right[0].isalpha() and self.known(left) and self.known(right):
                halves = self.score[self.base(left)], self.score[self.base(right)]
                value = sum(halves)
                if min(halves) > -4.7 and (best is None or value > best[0]):
                    best = value, left + ' ' + right
        # Two uncommon halves are more likely an unknown name.
        return best[1] if best and best[0] > -8.2 else word


def repair(word, words):
    """Undo one common misread letter, such as ACTLALLY, when the result is an ordinary word."""
    if len(word) < 6 or words.known(word):
        return word
    best = None
    for index, letter in enumerate(word.upper()):
        for group in ('ILUJT', 'OQDC', 'VUY', 'EFB', 'MNH', 'PR'):
            if letter in group:
                for other in group:
                    option = word[:index] + other + word[index + 1:]
                    value = words.score.get(option.lower(), -99)
                    if other != letter and value > -5.5 and (best is None or value > best[0]):
                        best = value, option
    return best[1] if best else word


def source_text(block, words, names=()):
    text = ''
    for _box, line, _score in block:
        line = ' '.join(line.replace('’', "'").replace('…', '...').split())
        if text.endswith('-') and not text.endswith('--') and line[:1].isalpha():
            text = text[:-1] + line      # PRO- / TECTING
        else:
            text = (text + ' ' + line).strip()
    protected = {name.upper() for name in names}
    text = re.sub(r"(?i)\b([a-z]{3,}in)'(?![a-z])", lambda m: m[1] + ('G' if m[1].isupper() else 'g'), text)      # KILLIN' reads as KILLING.
    text = re.sub(r"[A-Za-z']+", lambda match: match[0] if words.base(match[0]).upper() in protected
                  else words.split(repair(match[0], words)), text)
    upper = sum(c.isupper() for c in text) > .7 * max(1, sum(c.isalpha() for c in text))
    if upper:
        # Sentence models expect ordinary capitalization.
        kept = {name.lower(): name for name in names}

        def natural(match):
            word = match[0]
            low = word.lower()
            base = CONTRACTION.sub('', low)
            if base in kept:
                return kept[base] + low[len(base):]
            if base == 'i':
                return 'I' + low[1:]
            if len(base) > 2 and not words.known(low):
                return low[0].upper() + low[1:]
            return low
        text = re.sub(r"[A-Za-z][A-Za-z']*", natural, text)
        text = re.sub(r'(^\W*|[.!?]+["\']? +)([a-z])', lambda m: m[1] + m[2].upper(), text)
    return text, upper


def worth_translating(block, text, words, in_balloon):
    letters = [part for part in re.findall(r"[A-Za-z']+", text) if part.strip("'")]
    if not letters or SKIP.search(text):
        return False
    known = [part for part in letters if words.known(part)]
    score = float(np.mean([line[2] for line in block]))
    if len(letters) == 1:
        # Lone words on the artwork are sound effects; lone unknown words are names or noise.
        return in_balloon and bool(known) and score > .8
    return score > .7 and len(known) >= .4 * len(letters)


def translate(texts, tokenizer, model):
    """Translate sentence by sentence so short exclamations are not dropped."""
    inputs, spans = [], []
    for text in texts:
        parts = [part for part in re.split(r'(?<=[!?])\s+|(?<=[^.]\.)\s+', text) if part]
        spans.append((len(inputs), len(inputs) + len(parts)))
        inputs += parts
    lead = [re.match(r'^[.\s]*', part)[0].strip() for part in inputs]
    encoded = [tokenizer.encode(part[len(re.match(r'^[.\s]*', part)[0]):] or part, out_type=str) for part in inputs]
    results = model.translate_batch(encoded, beam_size=4, max_batch_size=16, no_repeat_ngram_size=4,
                                    max_decoding_length=120) if inputs else []
    # Joining pieces directly also handles markers missing from an older vocabulary.
    done = [' '.join(''.join(result.hypotheses[0]).replace('\u2581', ' ').replace('<unk>', '').split()) for result in results]
    for start, end in spans:
        parts = done[start:end]
        message = ' '.join(mark + part for mark, part in zip(lead[start:end], parts)) if parts and all(parts) else ''
        # French punctuation must stay with the word before it.
        yield re.sub(r' (?=[?!:;»]|\.\.\.)', '\u00a0', message).replace('« ', '«\u00a0')


# ---------------------------------------------------------------- lettering

def balloon(gray, block):
    """Find the plain area around the text: (window, filled mask, paper value) or None."""
    height, width = gray.shape
    boxes = np.array([line[0] for line in block])
    l, t, r, b = boxes[:, 0].min(), boxes[:, 1].min(), boxes[:, 2].max(), boxes[:, 3].max()
    size = float(np.median(boxes[:, 3] - boxes[:, 1]))
    dx, dy = int(.45 * (r - l) + 1.6 * size), int(.3 * (b - t) + 1.6 * size)
    x, y, X, Y = max(0, l - dx), max(0, t - dy), min(width, r + dx), min(height, b + dy)
    view = gray[y:Y, x:X]
    text = np.zeros(view.shape, bool)
    for a, u, c, v in boxes:
        text[max(0, u - y):v - y, max(0, a - x):c - x] = True
    values = view[text]
    dark = np.median(values) < 110
    paper = float(np.percentile(values, 12 if dark else 88))
    plain = np.abs(view.astype(np.int16) - paper) < 26
    if plain[text].mean() < .4:
        return None
    count, labels = cv2.connectedComponents(plain.astype(np.uint8), connectivity=4)
    if count < 2:
        return None
    label = int(np.bincount(labels[text & plain], minlength=count)[1:].argmax()) + 1
    area = (labels == label).astype(np.uint8)
    # Letters are islands inside the balloon; fill them but nothing larger.
    filled, letters = area.copy(), np.zeros_like(area)
    holes, marks, stats, _ = cv2.connectedComponentsWithStats(1 - area, connectivity=8)
    for index in range(1, holes):
        a, u, w, h = stats[index][:4]
        inside = text[marks == index].mean()
        letter = h <= 1.6 * size and w <= 2 * size
        if inside > (.3 if letter else .55) and h <= 1.6 * size and w <= 4 * size + .4 * (r - l):
            filled[marks == index] = 1
            letters[marks == index] = 1
    # Screentone and artwork have no continuous paper around the letters.
    if filled[text].mean() < .9:
        return None
    return (x, y, X, Y), filled.astype(bool), paper, cv2.dilate(letters, np.ones((5, 5), np.uint8)).astype(bool)


def spans_in(mask, center):
    """For every row, the clear run containing the center column."""
    height, width = mask.shape
    left = np.full(height, center)
    right = np.full(height, center)
    for row in range(height):
        if mask[row, center]:
            blocked = np.flatnonzero(~mask[row])
            before, after = blocked[blocked < center], blocked[blocked > center]
            left[row] = before[-1] + 1 if before.size else 0
            right[row] = after[0] if after.size else width
    return left, right


def wrap(text, widths, measure):
    """Greedy wrap into the given line widths, or None."""
    words = text.split(' ')
    lines = []
    for width in widths:
        line = ''
        while words and measure((line + ' ' + words[0]).strip()) <= width:
            line = (line + ' ' + words.pop(0)).strip()
        if not line:
            return None
        lines.append(line)
        if not words:
            return lines
    return None


def fit(text, mask, middle, limit, font_path):
    """Largest lettering that stays inside the mask. Returns (font, stroke, [(x, y, text)])."""
    center, row = middle
    left, right = spans_in(mask, center)
    for size in range(max(9, int(limit)), 7, -1):
        font = ImageFont.truetype(font_path, size)
        stroke = max(2, round(size / 9))
        step = int(round(size * 1.06))
        for count in range(1, 15):
            total = count * step
            for shift in (0, -.5, .5, -1, 1, -1.5, 1.5):
                top = int(row - total / 2 + shift * step)
                if top < 0 or top + total > mask.shape[0]:
                    continue
                widths = []
                for index in range(count):
                    rows = slice(top + index * step, top + (index + 1) * step)
                    widths.append(2 * min(center - int(left[rows].max()), int(right[rows].min()) - center) - 2 * stroke)
                lines = wrap(text, widths, font.getlength)
                if lines and len(lines) == count:
                    return font, stroke, [(center, top + (index + .5) * step, line) for index, line in enumerate(lines)]
    return None


def fit_balloon(text, mask, middle, size, font_path):
    """Keep the lettering close to its original size.

    Try inside the balloon first, then up to its edge, then slightly past it.
    The outline keeps the few letters that cross a border readable.
    """
    column, row = middle
    target = max(10, .92 * size)
    margin = max(2, round(size * .22))
    best = None
    for tier in (-margin, 0, round(.45 * size), round(.9 * size)):
        kernel = np.ones((1 if tier > 0 else 2 * abs(tier) + 1, 2 * abs(tier) + 1), np.uint8)
        room = np.pad(mask, 1).astype(np.uint8)
        room = (cv2.erode if tier < 0 else cv2.dilate)(room, kernel)[1:-1, 1:-1].astype(bool)
        columns = [column]
        band = room[max(0, row - int(size)):row + int(size)]
        if band.size and 0 <= column < room.shape[1]:
            left, right = spans_in(band, column)
            clear = right > left
            if clear.any():
                columns.append(int((np.median(left[clear]) + np.median(right[clear])) / 2))
        for candidate in columns:
            label = fit(text, room, (candidate, row), target, font_path)
            if label and (best is None or label[0].size > best[0].size + 1):
                best = label
        if best and best[0].size >= .88 * target:
            break
    return best


def erase_on_art(pixels, gray, block):
    for l, t, r, b in (line[0] for line in block):
        pad = max(2, round((b - t) * .12))
        area = np.s_[max(0, t - pad):b + pad, max(0, l - pad):r + pad]
        crop = gray[area]
        # Letters are the minority tone inside their own line.
        _, mask = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
        if np.count_nonzero(mask) > mask.size / 2:
            mask = 255 - mask
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=max(1, round((b - t) / 24)))
        pixels[area] = cv2.inpaint(pixels[area], mask, 3, cv2.INPAINT_TELEA)


def translate_page(image, reader, words, tokenizer, model, font_path, names=()):
    pixels = np.array(image.convert('RGB'))
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    lines = [line for line in read_lines(reader, cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)) if line[1] and line[2] > .5]
    found = []
    for block in group(lines):
        text, upper = source_text(block, words, names)
        area = balloon(gray, block)
        if worth_translating(block, text, words, area is not None):
            found.append((block, text, upper, area))
    placed, missed = [], 0
    for (block, text, upper, area), message in zip(found, translate([row[1] for row in found], tokenizer, model)):
        if not message:
            missed += 1
            continue
        if message.strip(' .!?¡¿').lower() == text.strip(' .!?').lower():
            continue        # Already the same, usually a name.
        if upper:
            message = message.upper()
        boxes = np.array([line[0] for line in block])
        l, t, r, b = boxes[:, 0].min(), boxes[:, 1].min(), boxes[:, 2].max(), boxes[:, 3].max()
        size = float(np.median(boxes[:, 3] - boxes[:, 1]))
        label = None
        if area:
            (x, y, X, Y), mask, paper, letters = area
            label = fit_balloon(message, mask, (int((l + r) / 2 - x), int((t + b) / 2 - y)), size, font_path)
        origin = area[0][:2] if area else (0, 0)
        if label is None:
            dx, dy = int(.2 * (r - l) + .9 * size), int(.15 * (b - t) + .6 * size)
            origin = max(0, l - dx), max(0, t - dy)
            room = np.ones((min(gray.shape[0], b + dy) - origin[1], min(gray.shape[1], r + dx) - origin[0]), bool)
            label = fit(message, room, (int((l + r) / 2 - origin[0]), int((t + b) / 2 - origin[1])), size * .92, font_path)
        if label is None:
            missed += 1
            continue
        if area:
            (x, y, X, Y), mask, paper, letters = area
            clear = np.zeros(mask.shape, bool)
            pad = max(2, round(size * .16))
            for a, u, c, v in boxes:
                clear[max(0, u - pad - y):v + pad - y, max(0, a - pad - x):c + pad - x] = True
            clear = (clear | letters) & mask
            view = pixels[y:Y, x:X]
            near = mask & ~clear & (np.abs(gray[y:Y, x:X].astype(np.int16) - paper) < 14)
            view[clear] = np.median(view[near], axis=0) if near.any() else paper
        else:
            erase_on_art(pixels, gray, block)
        dark = area is not None and area[2] < 110
        placed.append((label, origin, dark))
    result = Image.fromarray(pixels)
    draw = ImageDraw.Draw(result)
    for (font, stroke, rows), (x, y), dark in placed:
        ink, edge = ('white', 'black') if dark else ('black', 'white')
        for px, py, line in rows:
            draw.text((x + px, y + py), line, font=font, anchor='mm', fill=ink, stroke_width=stroke, stroke_fill=edge)
    return result, len(placed), missed


def run(target, options):
    if target not in TARGETS:
        raise ValueError('Unsupported language')
    if sys.platform == 'win32':
        # The packaged Visual C++ libraries sit beside the environment's Python.
        import os
        os.add_dll_directory(str(Path(sys.prefix) / 'Scripts'))
    import ctranslate2
    import sentencepiece
    pack = ROOT / ('en_' + target)
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(pack / 'sentencepiece.model'))
    model = ctranslate2.Translator(str(pack / 'model'), device='cpu', compute_type='int8')
    reader = Reader(ROOT / 'detect.onnx', ROOT / 'read.onnx')
    words = Words(ROOT / 'words.txt')
    names = tuple(options.get('names') or ())
    font_path = options.get('font') or str(ROOT / 'lettering.ttf')
    try:
        ImageFont.truetype(font_path, 20)
    except OSError:
        font_path = str(ROOT / 'lettering.ttf')
    for path in sorted(Path.cwd().glob('*.input')):
        with Image.open(path) as image:
            result, count, missed = translate_page(image, reader, words, tokenizer, model, font_path, names)
        if count:
            result.save(path.with_suffix('.png'), compress_level=2)
        print(json.dumps([path.stem, count, missed]), flush=True)


if __name__ == '__main__':
    run(sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else {})
