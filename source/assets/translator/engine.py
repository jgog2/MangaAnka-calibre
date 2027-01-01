"""MangaAnka offline translation worker. Reads job-owned files; never uses the network."""
from pathlib import Path
import json
import math
import re
import sys
import unicodedata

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
            corners = cv2.boxPoints((center, (w, h), angle)).astype(np.int32)
            x, y = np.maximum(corners.min(0), 0)
            part = heat[y:max(0, corners[:, 1].max()) + 1, x:max(0, corners[:, 0].max()) + 1]
            region = np.zeros(part.shape, np.uint8)
            cv2.fillPoly(region, [corners - (x, y)], 1)
            if not region.any() or part[region > 0].mean() < .5:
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

    NEGATIVE = frozenset(word + "n't" for word in 'do does did is are was were has have had ca wo would could should must need ai might'.split())

    @staticmethod
    def base(word):
        return CONTRACTION.sub('', word.lower().strip("'"))

    def value(self, word):
        """How common a word is, or None."""
        low = word.lower().strip("'")
        if low in self.NEGATIVE:
            return -4.0
        base = self.base(word)
        found = self.score.get(base)
        if found is None and base.endswith(('or', 'ors', 'ored')):
            found = self.score.get(re.sub(r'or(s|ed)?$', r'our\1', base))       # Rumor and rumour.
        return found

    def known(self, word):
        return self.value(word) is not None

    def split(self, word):
        """YOUDON'T becomes YOU DON'T and SEENIFIRIP becomes SEEN IF I RIP; names stay whole."""
        if self.known(word) or len(word) < 3:
            return word
        best = [(0.0, ())] + [None] * len(word)
        for end in range(1, len(word) + 1):
            for start in range(max(0, end - 14), end):
                part = word[start:end]
                value = self.value(part) if part[0].isalpha() else None
                if best[start] is None or value is None or value < (-6.8 if len(part) > 7 else -5.6) or (len(part) < 3 and part.lower() not in self.SHORT):
                    continue
                total = best[start][0] + value
                if best[end] is None or total > best[end][0]:
                    best[end] = total, best[start][1] + (part,)
        if best[-1] is None:
            return word
        if word[0] in 'Aa' and len(word) > 4 and (self.value(word[1:]) or -9) > -5.4:
            return word[0] + ' ' + word[1:]
        total, parts = best[-1]
        # Several rare or tiny pieces are more likely an unknown name.
        if len(parts) == 2 and total > -8.2 and all(self.value(part) > -4.7 for part in parts):
            return ' '.join(parts)
        limit = 1.05 if len(parts) == 2 and len(word) > 4 else 1.45
        return ' '.join(parts) if total > -limit * len(word) - .6 and total / len(parts) > -4.4 else word


def repair(word, words):
    """Undo one misread letter, such as ACTLALLY or HUINDRED, when the result is an ordinary word."""
    if len(word) < 6 or words.known(word):
        return word
    best = None
    for index, letter in enumerate(word.upper()):
        options = [word[:index] + word[index + 1:]] if letter in 'ILJT' or word[index - 1:index].upper() == letter else []
        for group in ('ILUJT', 'OQDCG', 'VUY', 'EFB', 'MNH', 'PR'):
            if letter in group:
                options += [word[:index] + other + word[index + 1:] for other in group if other != letter]
        for option in options:
            value = words.score.get(option.lower(), -99)
            if value > -5.5 and (best is None or value > best[0]):
                best = value, option
    return best[1] if best else word


# Apostrophes the reader loses. WERE, WELL, ILL, HELL and WONT are words of their own.
LOST = {'IVE': "I'VE", 'IM': "I'M", 'DONT': "DON'T", 'CANT': "CAN'T", 'DIDNT': "DIDN'T", 'DOESNT': "DOESN'T", 'ISNT': "ISN'T",
        'WASNT': "WASN'T", 'COULDNT': "COULDN'T", 'WOULDNT': "WOULDN'T", 'SHOULDNT': "SHOULDN'T", 'YOURE': "YOU'RE",
        'THEYRE': "THEY'RE", 'THATS': "THAT'S", 'WHATS': "WHAT'S", 'YOUVE': "YOU'VE", 'YOULL': "YOU'LL", 'HES': "HE'S", 'SHES': "SHE'S"}


def clean(text, words):
    """Repair spacing, apostrophes and single letters the reader commonly gets wrong."""
    match_case = lambda new, old: new if old.isupper() else new.capitalize() if old[0].isupper() else new.lower()
    text = re.sub(r"(?i)(?<![\w'])'M\b", "I'M", text)                    # ...'M NOT SURE
    text = re.sub(r"(?i)('s)s\b", r'\1', text)                          # IT'SS
    text = re.sub(r"(?i)(n't)(?=[a-z]{3})", r'\1 ', text)               # HASN'TFORGOTTEN
    text = re.sub(r"[A-Za-z']+", lambda m: match_case(LOST[m[0].upper()], m[0]) if m[0].upper() in LOST else m[0], text)
    text = re.sub(r'\b[0258](?=[A-Za-z]{3,}\b)', lambda m: {'0': 'O', '2': 'Z', '5': 'S', '8': 'B'}[m[0]], text)      # 2ODD
    text = re.sub(r'(?<=[A-Za-z])0(?=[A-Za-z0-])', lambda m: 'O' if text.isupper() else 'o', text)

    def fix(match):
        word = words.split(match[0])
        return word if word != match[0] else repair(word, words)
    return re.sub(r"[A-Za-z']+", fix, text)


def fold(word):
    """Compare names without accents, case or long-vowel spelling (Sousuke and Sosuke)."""
    word = ''.join(c for c in unicodedata.normalize('NFKD', word) if not unicodedata.combining(c)).lower()
    return re.sub('ou|oo', 'o', word.replace('uu', 'u'))


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


class Names:
    """Character names, held as single private characters so nothing can reword them."""
    FIRST, LAST = 0xE100, 0xF8FF
    MARK = '\ue100-\uf8ff'
    # Names the models copy unchanged; they stand in for names the models try to translate.
    STAND_INS = ('Kenji', 'Marcus', 'Tanaka', 'Oliver', 'Robert'), ('Thomas', 'Akira', 'Daniel', 'Victor', 'Martin')
    TITLES = frozenset('captain commander general lord lady king queen prince princess mr mrs miss ms sir master '
                       'doctor dr professor boss chief brother sister uncle aunt mister saint'.split())
    HONORIFICS = frozenset('san kun chan sama sensei senpai dono'.split())
    # An ordinary word follows these: "the light", "your guts", "I hope".
    BEFORE = frozenset("a an the my your his her its our their this that these those some any no every each much more "
                       "most enough such i you we they he she it dont don't let's lets can could would should will "
                       "might must to not in on by of with very so too only".split())
    # A verb or ordinary word precedes these at the start of a sentence: "Hope you…"
    AFTER = frozenset('i you we they he she it the a an my your his her our their this that no one everyone'.split())

    def __init__(self, names, words, minor=()):
        self.words, self.table, self.phrases, self.single = words, [], {}, {}
        # A background character called Gross must not keep the word "gross" in English.
        names = [*names, *(name for name in minor if not all(words.known(part) for part in name.split()))]
        for name in names:
            parts = [fold(part) for part in re.findall(r'[^\W\d_]+', name)]
            if parts and parts not in (['a'], ['i']):
                self.phrases.setdefault(parts[0], []).append((parts, name))
                if len(parts) == 1:
                    self.single[parts[0]] = name
        for rows in self.phrases.values():
            rows.sort(key=lambda row: -len(row[0]))

    def ordinary(self, text, tokens, index):
        """Whether this name is used as an everyday word here."""
        token = tokens[index]
        value = self.words.score.get(token[0].lower())
        if value is None or value < -6.5:
            return False
        before = tokens[index - 1] if index else None
        after = tokens[index + 1] if index + 1 < len(tokens) else None
        lead = text[before[2] if before else 0:token[1]]
        tail = text[token[2]:after[1] if after else len(text)]
        starts = before is None or bool(re.search(r'[.!?,"]', lead))
        ends = after is None or bool(re.search(r'[.!?,"]', tail))
        previous = before[0].lower() if before and not starts else ''
        following = after[0].lower() if after and not ends else ''
        if previous in self.TITLES or following in self.HONORIFICS or (starts and ends):
            return False
        # "Guts' sword" and "Light's here", but not "the light's out".
        if re.match(r"['’](?:s\b|\s|$)", text[token[2]:], re.I) and previous not in self.BEFORE:
            return False
        if previous == 'to' and ends:
            return False                # "Thanks to Guts."
        if value > -3.7:
            return True                 # Will, may and law are nearly always ordinary.
        return previous in self.BEFORE or (starts and following in self.AFTER)

    def close(self, word):
        """Protect a word that is almost a known name, such as a variant or misread spelling."""
        if len(word) < 5 or self.words.known(word):
            return None
        key = fold(word)
        found = sorted((distance(key, name), name) for name in self.single
                       if len(name) >= 5 and name[0] == key[0] and abs(len(name) - len(key)) < 3)
        if found and found[0][0] <= (2 if len(found[0][1]) > 7 else 1) and (len(found) < 2 or found[1][0] > found[0][0]):
            return word.title() if word.isupper() else word     # Keep the page's own spelling.

    def lock(self, text):
        if not self.phrases:
            return text
        tokens = [(match[0], match.start(), match.end()) for match in re.finditer(r'[^\W\d_]+', text)]
        output, position, index = '', 0, 0
        while index < len(tokens):
            word, start, end = tokens[index]
            size, name = 1, None
            if not text[max(0, start - 1):start] in ("'", '’'):         # Not the S of IT'S.
                for parts, original in self.phrases.get(fold(word), ()):
                    run = tokens[index:index + len(parts)]
                    if [fold(row[0]) for row in run] == parts and all(
                            re.fullmatch(r"[ .'’-]+", text[a[2]:b[1]]) for a, b in zip(run, run[1:])):
                        if len(parts) > 1 or not self.ordinary(text, tokens, index):
                            size, end = len(parts), run[-1][2]
                            page = text[start:end]
                            # Keep the page's own spelling when it differs, such as Sosuke.
                            name = original if page.lower() == original.lower() else page.title()
                            break
                else:
                    name = self.close(word)
            if name and len(self.table) < self.LAST - self.FIRST:
                if name not in self.table:
                    self.table.append(name)
                output += text[position:start] + chr(self.FIRST + self.table.index(name))
                position = end
            index += size
        return output + text[position:]

    def show(self, text):
        return re.sub('[' + self.MARK + ']', lambda match: self.table[ord(match[0]) - self.FIRST], text)

    def inside(self, text):
        return list(dict.fromkeys(re.findall('[' + self.MARK + ']', text)))

    @staticmethod
    def kept(name, text):
        flags = 0 if len(name) < 3 else re.I
        return re.search(r'(?<!\w)' + re.escape(name) + r's?(?!\w)', text, flags)


def source_text(block, words, names):
    text = ''
    for _box, line, _score in block:
        line = ' '.join(line.replace('’', "'").replace('…', '...').split())
        if text.endswith('-') and not text.endswith('--') and line[:1].isalpha():
            text = text[:-1] + line      # PRO- / TECTING
        else:
            text = (text + ' ' + line).strip()
    if 't' not in names.single:
        text = re.sub(r"(?<![\w'’-])T(?= [A-Za-z])", 'I', text)       # A misread I.
    text = re.sub(r'\b2(?=[A-Za-z]{3,}\b)', 'Z', text)
    text = names.lock(text)
    text = re.sub(r"(?i)\b([a-z]{3,}in)'(?![a-z])", lambda m: m[1] + ('G' if m[1].isupper() else 'g'), text)      # KILLIN' reads as KILLING.
    text = clean(text, words)
    upper = sum(c.isupper() for c in text) > .7 * max(1, sum(c.isalpha() for c in text))
    if upper:
        # Sentence models expect ordinary capitalization.
        def natural(match):
            word = match[0]
            low = word.lower()
            base = CONTRACTION.sub('', low)
            if base == 'i':
                return 'I' + low[1:]
            if len(base) > 2 and not words.known(low):
                return low[0].upper() + low[1:]
            return low
        text = re.sub(r"[A-Za-z][A-Za-z']*", natural, text)
        text = re.sub(r'(^[^\w' + names.MARK + r']*|[.!?]+["\']? +)([a-z])', lambda m: m[1] + m[2].upper(), text)
    return text, upper


def worth_translating(block, text, words, in_balloon):
    letters = [part for part in re.findall(r"[A-Za-z']+", text) if part.strip("'")]
    if not letters or SKIP.search(text):
        return False
    known = [part for part in letters if words.known(part)]
    score = float(np.mean([line[2] for line in block]))
    if len(letters) == 1 and not re.search('[' + Names.MARK + ']', text):
        # Lone words on the artwork are sound effects; lone unknown words are names or noise.
        return in_balloon and bool(known) and score > .8
    return score > .7 and len(known) >= .4 * len(letters)


def _models(parts, tokenizer, model):
    if not parts:
        return []
    encoded = [tokenizer.encode(part[len(re.match(r'^[.\s]*', part)[0]):] or part, out_type=str) for part in parts]
    results = model.translate_batch(encoded, beam_size=4, max_batch_size=16, no_repeat_ngram_size=4,
                                    max_decoding_length=120)
    # Joining pieces directly also handles markers missing from an older vocabulary.
    return [' '.join(''.join(result.hypotheses[0]).replace('\u2581', ' ').replace('<unk>', '').split()) for result in results]


def keep_names(parts, done, names, tokenizer, model):
    """Translate again with a stand-in wherever a name was reworded or dropped."""
    for stand_ins in names.STAND_INS:
        again = []
        for index, part in enumerate(parts):
            inside = names.inside(part)[:len(stand_ins)]
            lost = [mark for mark in inside if not names.kept(names.show(mark), done[index])]
            if lost:
                spare = [name for name in stand_ins if name not in names.show(part)]
                again.append((index, inside, dict(zip(lost, spare))))
        texts = []
        for index, _inside, swap in again:
            text = parts[index]
            for mark, name in swap.items():
                text = text.replace(mark, name)
            texts.append(names.show(text))
        for (index, inside, swap), result in zip(again, _models(texts, tokenizer, model)):
            if all(names.kept(swap.get(mark) or names.show(mark), result) for mark in inside):
                for mark, name in swap.items():
                    result = re.sub(r'(?<!\w)' + name, lambda _match, mark=mark: names.show(mark), result)
                done[index] = result
    return done


# The models guess badly at one-word exclamations. Order: Spanish, French, German.
EXCLAMATIONS = {
    'hey': ('Oye', 'Hé', 'Hey'), 'whoa': ('Vaya', 'Ouah', 'Wow'), 'wow': ('Vaya', 'Ouah', 'Wow'), 'ugh': ('Agh', 'Argh', 'Argh'),
    'argh': ('Agh', 'Argh', 'Argh'), 'rats': ('Maldición', 'Zut', 'Mist'), 'damn': ('Maldición', 'Bon sang', 'Verdammt'),
    'dammit': ('Maldición', 'Bon sang', 'Verdammt'), 'damn it': ('Maldición', 'Bon sang', 'Verdammt'), 'huh': ('Eh', 'Hein', 'Hä'),
    'eh': ('Eh', 'Hein', 'Hä'), 'oops': ('Uy', 'Oups', 'Ups'), 'yeah': ('Sí', 'Ouais', 'Ja'), 'yep': ('Sí', 'Ouais', 'Ja'),
    'nope': ('No', 'Non', 'Nein'), 'geez': ('Caray', 'Bon sang', 'Mensch'), 'jeez': ('Caray', 'Bon sang', 'Mensch'),
    'oh no': ('Oh, no', 'Oh non', 'Oh nein'), 'hmph': ('Hmpf', 'Hmpf', 'Hmpf'), 'oh': ('Oh', 'Oh', 'Oh'), 'ah': ('Ah', 'Ah', 'Ah'),
    'hmm': ('Hum', 'Hum', 'Hm'), 'hm': ('Hum', 'Hum', 'Hm'), 'yikes': ('Ay', 'Aïe', 'Oje'), 'phew': ('Uf', 'Ouf', 'Puh')}


def exclamation(part, target):
    match = re.fullmatch(r"([.\s]*)([A-Za-z ]+?)\s*([.!?,-]*)", part)
    if match and re.fullmatch('(?:a+h+|o+h+|u+h+|g?r+a+h+|g?r{2,}|w?a{2,}h*|e+k+|hah+a+)', match[2].lower()) and len(match[2]) > 2:
        return part         # Aaah and similar cries read the same everywhere.
    if match and re.fullmatch('no{2,}h?', match[2].lower()):
        long = {'es': 'Nooo', 'fr': 'Nooon', 'de': 'Neeein'}[target]
        return ('¡' if target == 'es' and '!' in match[3] else '') + long + (' ' if target == 'fr' and '!' in match[3] else '') + match[3]
    choices = EXCLAMATIONS.get(match[2].lower()) if match else None
    if not choices:
        return None
    word, end = choices[('es', 'fr', 'de').index(target)], match[3]
    if target == 'es':
        return ('¡' if '!' in end else '') + ('¿' if '?' in end else '') + word + end
    return word + (' ' if target == 'fr' and end[:1] in ('!', '?') else '') + end


def translate(texts, tokenizer, model, names, target=''):
    """Translate sentence by sentence so short exclamations are not dropped."""
    inputs, spans = [], []
    for text in texts:
        parts = [part for part in re.split(r'(?<=[!?])\s+|(?<=[^.]\.)\s+', text) if part]
        spans.append((len(inputs), len(inputs) + len(parts)))
        inputs += parts
    lead = [re.match(r'^[.\s]*', part)[0].strip() for part in inputs]
    done = keep_names(inputs, _models([names.show(part) for part in inputs], tokenizer, model), names, tokenizer, model)
    if target:
        done = [exclamation(part, target) or result for part, result in zip(inputs, done)]
    for start, end in spans:
        parts = done[start:end]
        message = ' '.join(mark + part for mark, part in zip(lead[start:end], parts)) if parts and all(parts) else ''
        # French punctuation must stay with the word before it.
        yield re.sub(r' (?=[?!:;»]|\.\.\.)', '\u00a0', message).replace('« ', '«\u00a0')


# A balloon that starts like this is a sentence of its own.
WHOLE = re.compile(r"\.\.+\s*(?:(?:i|you|he|she|it|we|they|there|this|these|those)\b|(?:as|if|because|when|while|so|then|what|who|how|why|where|or|but|yet)\b)", re.I)
# Words that cannot be followed by a name, and words that cannot be followed by a new clause.
ACTION = re.compile(r"\b(?:to|will|can|can't|won't|must|should|could|would|don't|didn't|let's)\s*\.\.+$", re.I)
# A balloon that stops on one of these needs the next one.
WAITING = re.compile(r"\b(?:to|will|can|can't|won't|must|should|could|would|don't|didn't|let's|no one|the|a|an|my|your|of|with|for)\s*\.\.+$", re.I)


def continued(boxes, texts, names):
    """Chains of balloons sharing a sentence: "I'VE COME TO..." then "...TAKE YOUR LIFE." """
    chains = {index: [index] for index in range(len(texts))}
    head = {index: index for index in range(len(texts))}
    order = sorted(range(len(texts)), key=lambda index: boxes[index][1])
    used = set()
    for index in order:
        if not re.match(r'\.\.+\s*\w|\.\.+[' + names.MARK + ']', texts[index]):
            continue
        if WHOLE.match(texts[index]) or texts[index].rstrip().endswith('?'):
            continue
        named = re.match(r'[.\s]*[' + names.MARK + ']', texts[index])
        l, t, r, b = boxes[index]
        best = None
        for other in range(len(texts)):
            if (other == index or other in used or head[other] == index or named and ACTION.search(texts[other])
                    or not re.search(r'[\w,' + names.MARK + r']\.\.+$', texts[other]) or re.search(r'\b(?:but|and|or)\W*$', texts[other], re.I)):
                continue
            L, T, R, B = boxes[other]
            # Earlier balloons sit above, or beside at a similar height.
            if (T + B) / 2 > b:
                continue
            distance = math.hypot(max(0, l - R, L - r), max(0, t - B, T - b))
            if not named and WAITING.search(texts[other]):
                distance *= .3          # "I'VE COME TO..." is waiting for its verb.
            if distance < 6 * max(b - t, B - T, 60) and (best is None or distance < best[0]):
                best = distance, other
        if best:
            first = head[best[1]]
            used.add(best[1])
            moved = chains.pop(head[index], [])
            chains[first] = chains[first] + moved
            for item in moved:
                head[item] = first
    return list(chains.values())


def join(texts, names):
    parts = [re.sub(r'^[.\s]+', '', text) if index else text for index, text in enumerate(texts)]
    parts = [re.sub(r'\s*\.\.+$', '', part) if index < len(parts) - 1 else part for index, part in enumerate(parts)]
    # The capital only marked the start of a balloon.
    parts[1:] = [part if re.match(r"I\b", part) else part[:1].lower() + part[1:] for part in parts[1:]]
    return ' '.join(parts)


def share(message, texts):
    """Divide one translation over its balloons in proportion to the original text."""
    words, sizes = message.split(' '), [max(1, len(text.strip('. '))) for text in texts]
    if len(words) < len(texts):
        return None
    total, parts, start = sum(sizes), [], 0
    for index in range(len(texts) - 1):
        goal = len(message) * sum(sizes[:index + 1]) / total
        choices = range(start + 1, len(words) - (len(texts) - index - 1) + 1)
        def cost(cut):
            place = len(' '.join(words[:cut]))
            # Prefer a pause, and do not strand a short word such as "to" or "the" at the end.
            return abs(place - goal) - (8 if words[cut - 1][-1:] in ',;:' else 0) + (5 if len(words[cut - 1]) < 4 else 0)
        cut = min(choices, key=cost)
        parts.append(' '.join(words[start:cut]))
        start = cut
    parts.append(' '.join(words[start:]))
    last = len(parts) - 1
    return [('...' if index else '') + part.rstrip(',') + ('...' if index < last else '') for index, part in enumerate(parts)]


def translate_balloons(boxes, texts, tokenizer, model, names, target=''):
    chains = continued(boxes, texts, names)
    results = [''] * len(texts)
    messages = translate([join([texts[index] for index in chain], names) for chain in chains], tokenizer, model, names, target)
    alone = []
    for chain, message in zip(chains, messages):
        parts = share(message, [texts[index] for index in chain]) if len(chain) > 1 and message else [message] * len(chain)
        if parts is None or (len(chain) > 1 and not message):
            alone += chain
            continue
        for index, part in zip(chain, parts):
            results[index] = part
    for index, message in zip(alone, translate([texts[index] for index in alone], tokenizer, model, names, target)):
        results[index] = message
    return results


# ---------------------------------------------------------------- lettering

def balloon(gray, block):
    """Find the plain area around the text: (window, filled mask, paper value) or None."""
    height, width = gray.shape
    boxes = np.array([line[0] for line in block])
    l, t, r, b = boxes[:, 0].min(), boxes[:, 1].min(), boxes[:, 2].max(), boxes[:, 3].max()
    size = float(np.median(boxes[:, 3] - boxes[:, 1]))
    # Look well above and below, where a balloon often has room to spare.
    dx, dy = int(.45 * (r - l) + 1.6 * size), int(.3 * (b - t) + 3 * size)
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


SOFT = '\u00ad'          # Marks where a long word may be broken.
JOINED = ('schl', 'schm', 'schn', 'schr', 'schw', 'chl', 'chr', 'phr', 'thr', 'sch', 'ch', 'ck', 'ph', 'th', 'qu', 'gn', 'll', 'rr') + tuple(
    a + b for a in 'bcdfgpt' for b in 'lr' if a + b not in ('tl', 'dl'))
VOWELS = 'aeiouyäöüáéíóúàâèêëîïôùûœ'


def broken_words(text):
    """The text with its longest word breakable, one version for each place, most even first."""
    words = text.split(' ')
    index = max(range(len(words)), key=lambda n: len(words[n]))
    letters = re.search(r'[^\W\d_]{10,}', words[index])
    if not letters:
        return []
    word, points = letters.group().lower(), []
    for cluster in re.finditer(f'[^{VOWELS}]+', word):
        start, end = cluster.span()
        if not start or end == len(word):
            continue
        # A syllable starts with the last consonant, or with a pair spoken as one.
        place = end - next((len(pair) for pair in JOINED if cluster.group().endswith(pair)), 1)
        if place >= 3 and len(word) - place >= 3:
            points.append(place)
    points.sort(key=lambda value: abs(value - len(word) / 2))
    results = []
    for place in points[:3]:
        cut = letters.start() + place
        broken = words[index][:cut] + SOFT + ' ' + words[index][cut:]
        results.append(' '.join(words[:index] + [broken] + words[index + 1:]))
    return results


class Lettering:
    """Word widths, measured once. Widths grow with the font size, so each size is only arithmetic."""
    SCALE = 200
    fonts, known = {}, {}

    @classmethod
    def font(cls, path, size):
        key = path, size
        if key not in cls.fonts:
            cls.fonts[key] = ImageFont.truetype(path, size)
        return cls.fonts[key]

    @classmethod
    def words(cls, text, path):
        font, widths = cls.font(path, cls.SCALE), []
        for word in text.split(' '):
            key = path, word
            if key not in cls.known:
                if len(cls.known) > 20000:
                    cls.known.clear()
                cls.known[key] = font.getlength(word.replace(SOFT, '-')) / cls.SCALE
            widths.append(cls.known[key])
        return widths, font.getlength(' ') / cls.SCALE


def wrap(widths, space, rows):
    """How many words go on each row, filling from the top, or None when they do not fit."""
    counts, index, total = [], 0, len(widths)
    for room in rows:
        used, start = -space, index
        while index < total and used + space + widths[index] <= room:
            used += space + widths[index]
            index += 1
        if index == start:
            return None
        counts.append(index - start)
        if index == total:
            return counts
    return None


def fit(text, mask, middle, limit, font_path, least=8):
    """Largest lettering that stays inside the mask. Returns (font, stroke, [(x, y, text)])."""
    center, row = middle
    left, right = spans_in(mask, center)
    room = 2 * np.minimum(center - left, right - center)
    words = text.split(' ')
    unit, gap = Lettering.words(text, font_path)
    longest, whole = max(unit), sum(unit) + gap * (len(unit) - 1)
    height = mask.shape[0]
    for size in range(max(9, int(limit)), max(8, int(least)) - 1, -1):
        stroke = max(2, round(size / 9))
        step = int(round(size * 1.06))
        if step > height:
            continue
        # The narrowest point of a line starting at each height.
        free = np.lib.stride_tricks.sliding_window_view(room, step).min(1) - 2 * stroke
        if free.max() < longest * size:
            continue
        free = free.tolist()
        widths, space = [value * size for value in unit], gap * size
        for count in range(1, min(14, len(words)) + 1):
            total = count * step
            for shift in (0, -.5, .5, -1, 1, -1.5, 1.5):
                top = int(row - total / 2 + shift * step)
                if top < 0 or top + total > height:
                    continue
                rows = [free[top + index * step] for index in range(count)]
                if sum(rows) + space * (count - 1) < whole * size:
                    continue
                counts = wrap(widths, space, rows)
                if counts and len(counts) == count:
                    font, lines, start = Lettering.font(font_path, size), [], 0
                    for used in counts:
                        line = ' '.join(words[start:start + used])
                        lines.append(line.replace(SOFT + ' ', '').replace(SOFT, '-'))
                        start += used
                    return font, stroke, [(center, top + (index + .5) * step, line) for index, line in enumerate(lines)]
    return None


def panel_lines(gray):
    """Ruled panel borders: long, straight, thin dark lines."""
    dark = cv2.dilate((gray < 110).astype(np.uint8), np.ones((3, 3), np.uint8))
    thick = cv2.morphologyEx(dark, cv2.MORPH_OPEN, np.ones((17, 17), np.uint8))
    length = max(90, min(gray.shape) // 9)
    lines = np.zeros_like(dark)
    for kernel in (np.ones((length, 1), np.uint8), np.ones((1, length), np.uint8)):
        lines |= cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel)
    return (lines & ~cv2.dilate(thick, np.ones((3, 3), np.uint8)) & 1).astype(bool)


def inside(versions, mask, middle, size, target, margin, font_path):
    """Good-sized lettering within the balloon: in place, or moved to free space."""
    column, row = middle
    kernel = np.ones((2 * margin + 1, 2 * margin + 1), np.uint8)
    rooms = [cv2.erode(np.pad(mask, 1).astype(np.uint8), kernel)[1:-1, 1:-1].astype(bool), mask]
    # Every step away from the original spot, nearest first.
    steps = sorted(((down, aside) for down in (0, -1, 1, -2, 2, -3, 3) for aside in (0, -.7, .7, -1.4, 1.4)),
                   key=lambda step: abs(step[0]) + 1.5 * abs(step[1]))
    for share in (.88, .8):
        least = int(np.ceil(share * target))
        for down, aside in steps:
            x, y = int(column + aside * size), int(row + down * size)
            for room in rooms:
                if not (0 <= x < room.shape[1] and 0 <= y < room.shape[0] and room[y, x]):
                    continue
                for version in versions:
                    label = fit(version, room, (x, y), target, font_path, least)
                    if label:
                        return label
    return None


def fit_balloon(text, mask, middle, size, font_path, limits=None, taken=None):
    """Keep the lettering close to its original size.

    Try inside the balloon first, then up to its edge, then slightly past it.
    The outline keeps the few letters that cross a border readable.
    """
    column, row = middle
    target = max(10, .92 * size)
    margin = max(2, round(size * .22))
    free = mask if taken is None else mask & ~taken
    best = inside((text,), free, middle, size, target, margin, font_path)
    if best:
        return best
    broken = broken_words(text)
    for tier in (-margin, 0, round(.45 * size), round(.9 * size), round(1.7 * size)):
        if tier > size and best and best[0].size >= .75 * target:
            break       # The widest step is only for text that would become tiny.
        if tier > .5 * size:
            # Breaking a long word beats covering the artwork.
            label = broken and inside(broken, free, middle, size, target, margin, font_path)
            if label:
                return label
            broken = ()
        kernel = np.ones((1 if tier > 0 else 2 * abs(tier) + 1, 2 * abs(tier) + 1), np.uint8)
        room = np.pad(mask, 1).astype(np.uint8)
        room = (cv2.erode if tier < 0 else cv2.dilate)(room, kernel)[1:-1, 1:-1].astype(bool)
        if tier > 0 and limits is not None:
            # Lettering may leave the balloon, but not the panel.
            _count, pieces = cv2.connectedComponents((room & ~limits).astype(np.uint8), connectivity=4)
            room &= np.isin(pieces, np.unique(pieces[mask & ~limits])) & (pieces > 0)
        if taken is not None:
            room &= ~taken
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
        if tier > 0 and (best is None or best[0].size < .88 * target):
            # Beside a panel border, moving sideways beats shrinking.
            for shift in (-.7, .7, -1.4, 1.4):
                candidate = int(column + shift * size)
                if 0 <= candidate < room.shape[1]:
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


def translate_page(image, reader, words, tokenizer, model, font_path, names=(), target='', minor=()):
    pixels = np.array(image.convert('RGB'))
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    borders = panel_lines(gray)
    names = Names(names, words, minor)
    lines = [line for line in read_lines(reader, cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR)) if line[1] and line[2] > .5]
    found = []
    for block in group(lines):
        text, upper = source_text(block, words, names)
        area = balloon(gray, block)
        if worth_translating(block, text, words, area is not None):
            found.append((block, text, upper, area))
    areas = [(min(line[0][0] for line in row[0]), min(line[0][1] for line in row[0]),
              max(line[0][2] for line in row[0]), max(line[0][3] for line in row[0])) for row in found]
    placed, missed = [], 0
    # Neighboring balloons may touch, so each keeps clear of the others' text.
    owner = np.zeros(gray.shape, np.int32)
    for l, t, r, b in (line[0] for line in lines):
        owner[max(0, t):b, max(0, l):r] = -1        # Includes text that stays in English.
    for number, (block, *_rest) in enumerate(found, 1):
        for l, t, r, b in (line[0] for line in block):
            owner[max(0, t):b, max(0, l):r] = number
    for number, ((block, text, upper, area), message) in enumerate(zip(found, translate_balloons(
            areas, [row[1] for row in found], tokenizer, model, names, target)), 1):
        if not message:
            missed += 1
            continue
        if message.strip(' .!?¡¿').lower() == names.show(text).strip(' .!?').lower():
            continue        # Already the same, usually a name.
        if upper:
            message = message.upper()
        boxes = np.array([line[0] for line in block])
        l, t, r, b = boxes[:, 0].min(), boxes[:, 1].min(), boxes[:, 2].max(), boxes[:, 3].max()
        size = float(np.median(boxes[:, 3] - boxes[:, 1]))
        others = (owner != 0) & (owner != number)
        label = None
        if area:
            (x, y, X, Y), mask, paper, letters = area
            label = fit_balloon(message, mask, (int((l + r) / 2 - x), int((t + b) / 2 - y)), size, font_path,
                                None if paper < 110 else borders[y:Y, x:X], others[y:Y, x:X])
        origin = area[0][:2] if area else (0, 0)
        if label is None:
            dx, dy = int(.2 * (r - l) + .9 * size), int(.15 * (b - t) + .6 * size)
            origin = max(0, l - dx), max(0, t - dy)
            room = np.ones((min(gray.shape[0], b + dy) - origin[1], min(gray.shape[1], r + dx) - origin[0]), bool)
            room &= ~others[origin[1]:origin[1] + room.shape[0], origin[0]:origin[0] + room.shape[1]]
            label = fit(message, room, (int((l + r) / 2 - origin[0]), int((t + b) / 2 - origin[1])), size * .92, font_path)
        if label is None:
            missed += 1
            continue
        font, stroke, rows = label
        for px, py, line in rows:
            half, tall = font.getlength(line) / 2 + stroke, .5 * font.size
            owner[max(0, int(origin[1] + py - tall)):int(origin[1] + py + tall),
                  max(0, int(origin[0] + px - half)):int(origin[0] + px + half)] = number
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
    threads = int(options.get('threads') or 0)
    cv2.setNumThreads(threads or 1)
    model = ctranslate2.Translator(str(pack / 'model'), device='cpu', compute_type='int8', intra_threads=threads)
    words = Words(ROOT / 'words.txt')
    names = tuple(options.get('names') or ())
    if options.get('text'):
        keeper = Names(names, words, tuple(options.get('minor') or ()))
        lines = json.loads(Path('text.json').read_text('ascii'))
        full = [index for index, line in enumerate(lines) if line.strip()]
        for index, message in zip(full, translate([keeper.lock(lines[index]) for index in full], tokenizer, model, keeper)):
            lines[index] = message or lines[index]
        print(json.dumps(lines))
        return
    reader = Reader(ROOT / 'detect.onnx', ROOT / 'read.onnx', threads)
    font_path = str(ROOT / 'lettering.ttf')
    waiting = sorted(Path.cwd().glob('*.input'))
    while waiting:
        # The page open in the preview goes first.
        try:
            first = Path('first.txt').read_text('ascii').split()
        except OSError:
            first = []
        path = next((item for item in waiting if item.stem in first), waiting[0])
        waiting.remove(path)
        try:
            # Several translators share the folder; whoever renames a page owns it.
            path = path.rename(path.with_suffix('.taken'))
        except OSError:
            continue
        with Image.open(path) as image:
            result, count, missed = translate_page(image, reader, words, tokenizer, model, font_path, names, target, tuple(options.get('minor') or ()))
        if count:
            result.save(path.with_suffix('.png'), compress_level=2)
        print(json.dumps([path.stem, count, missed]), flush=True)


if __name__ == '__main__':
    run(sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else {})
