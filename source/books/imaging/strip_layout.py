"""Page planning for vertically scrolling comics. No rescaling or dropped rows."""
from io import BytesIO
from threading import Lock
from PIL import Image


def _open(record, load):
    data = load(record)
    if isinstance(data, Image.Image):
        return data, False
    return Image.open(BytesIO(data)), True


def boundaries(image, check):
    """Prefer horizontal gutters near balanced 3:4 pages, then the least busy cut."""
    width, height = image.size
    if height <= width * 2:
        return [0, height]
    count = max(2, round(height / (width * 4 / 3)))
    # Preserve vertical resolution. Compare nearby rows as well as each row's
    # horizontal contrast to avoid cutting on an edge between two panels.
    check()
    with image.resize((min(width, 80), height), Image.Resampling.BOX) as small:
        values = small.convert('L').tobytes()
        stride = small.width
    cuts = [0]
    for i in range(1, count):
        check()
        ideal = round(height * i / count)
        radius = max(1, int(height / count * .20))
        def cost(y):
            band = values[(y-2)*stride:(y+2)*stride]
            return max(band) - min(band) + 24 * abs(y - ideal) / radius
        lo, hi = max(cuts[-1]+1, 2, ideal-radius), min(height-2, ideal+radius)
        cuts.append(min(range(lo, hi+1), key=cost) if lo <= hi else ideal)
    return cuts + [height]


class _Strip:
    """Share one decoded strip between concurrent jobs, then release it."""
    def __init__(self, record, load, count):
        self.record, self.load, self.remaining = record, load, count
        self.image = None
        self.lock = Lock()

    def crop(self, box):
        with self.lock:
            if self.image is None:
                self.image, self.owned = _open(self.record, self.load)
            piece = self.image.crop(box)
            self.remaining -= 1
            if not self.remaining:
                if self.owned:
                    self.image.close()
                self.image = None
            return piece


def strip_jobs(records, load, check_cancel=None):
    check = check_cancel or (lambda: None)
    jobs = []
    for record in records:
        check()
        width, height = record['image'].size if record.get('image') is not None else record['size']
        if height <= 2 * width:
            jobs.append(dict(kind='INDIVIDUAL', records=(record,)))
            continue
        image, owned = _open(record, load)
        try:
            cuts = boundaries(image, check)
        finally:
            if owned:
                image.close()
        strip = _Strip(record, load, len(cuts) - 1)
        for top, bottom in zip(cuts, cuts[1:]):
            jobs.append(dict(kind='INDIVIDUAL', records=(record,), strip=strip,
                             crop=(0, top, width, bottom), size=(width, bottom - top)))
    return jobs, dict(individuals=len(jobs), spreads=0, pairs=0, isolated=0)
