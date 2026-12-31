"""MangaAnka local worker. All inputs are job-owned files. No network clients."""
from pathlib import Path
import json
import re
import sys
import cv2
import ctranslate2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import sentencepiece
import tesserocr

ROOT = Path(__file__).resolve().parent


def read_lines(ocr, gray, isolated=False):
    # Overlap tall-strip tiles, assigning each line to its centre tile.
    height, width = gray.shape
    scale = max(0.5, min(2.5, 2400 / width))
    for top in range(0, height, 1800):
        origin = max(0, top - 140)
        tile = gray[origin:top + 1940]
        roi = cv2.resize(tile, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        ocr.SetImage(Image.fromarray(roi))
        ocr.Recognize()
        it = ocr.GetIterator()
        level = tesserocr.RIL.TEXTLINE
        while it:
            box = it.BoundingBox(level)
            if box:
                text = ' '.join((it.GetUTF8Text(level) or '').split())
                l, t, r, b = (round(i / scale) for i in box)
                t += origin
                b += origin
                # Comic art often produces one-letter OCR noise. Require text evidence
                # outside balloons before touching any pixels.
                words = re.findall('[A-Za-z]+', text)
                plausible = any(len(word) >= (2 if isolated else 3) for word in words) or text.upper() in ('I','A','NO!','GO!')
                if not isolated:
                    plausible = (plausible and it.Confidence(level) >= 75 and
                                 sum(map(len,words)) >= len(text)*.6 and
                                 b-t <= min(150,width*.13))
                if '©' in text or (isolated and b-t > height*.68):
                    plausible = False
                if top <= (t+b)/2 < top+1800 and plausible:
                    yield (l, t, min(width,r), min(height,b)), text
            if not it.Next(level):
                break


def groups(gray, lines, ocr):
    # A closed light area is a strong cue for joining adjacent lines.
    height, width = gray.shape
    masks = cv2.threshold(gray, 235, 255, cv2.THRESH_BINARY)[1]
    contours = cv2.findContours(masks, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]
    regions = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w >= 30 and h >= 20 and w*h < width*height*.65 and -cv2.contourArea(contour,oriented=True) > w*h*.45:
            regions.append((x,y,x+w,y+h,contour))
    # Re-read closed balloons in isolation to recover dialogue missed by sparse OCR.
    lines = list(lines)
    for x,y,X,Y,c in regions:
        if (X-x)*(Y-y) > 3000000:
            continue
        patch = gray[y:Y,x:X].copy()
        mask = np.zeros_like(patch)
        cv2.drawContours(mask,[c],0,255,-1,offset=(-x,-y))
        patch[cv2.erode(mask,np.ones((5,5),np.uint8))==0] = 255
        if not 25 <= np.count_nonzero(patch < 155) <= patch.size*.34:
            continue
        ocr.SetPageSegMode(tesserocr.PSM.SINGLE_BLOCK)
        try:
            local = list(read_lines(ocr,patch,isolated=True))
            if local:
                lines = [(box,text) for box,text in lines if not
                         (x <= (box[0]+box[2])/2 <= X and y <= (box[1]+box[3])/2 <= Y)]
                lines.extend(((l+x,t+y,r+x,b+y),text) for (l,t,r,b),text in local)
        finally:
            ocr.SetPageSegMode(tesserocr.PSM.SPARSE_TEXT)
    blocks = []
    for box, text in sorted(lines, key=lambda item:item[0][1]):
        l,t,r,b = box
        key = next((i for i,(x,y,X,Y,c) in enumerate(regions)
                    if x <= l+2 and r <= X+2 and y <= t+2 and b <= Y+2
                    and cv2.pointPolygonTest(c, ((r+l)/2,(t+b)/2),False)>=0), None)
        for other, block in reversed(blocks):
            a,u,z,v = block[-1][0]
            if (other == key and ((key is not None)
                    or (0 <= t-v <= .8*max(b-t,v-u) and min(r,z)-max(l,a) > .35*min(r-l,z-a)))):
                block.append((box,text))
                break
        else:
            blocks.append((key, [(box,text)]))
    for key, block in blocks:
        left, top, right, bottom = zip(*(box for box,_ in block))
        rect = min(left), min(top), max(right), max(bottom)
        pad = max(2, int(np.median(np.subtract(bottom,top))*.4))
        l,t,r,b = rect
        bounds = max(0,l-pad), max(0,t-pad), min(width,r+pad), min(height,b+pad)
        if key is not None:
            x,y,X,Y,_ = regions[key]
            # Keep a margin inside oval balloons, including room for the outline.
            dx,dy = int((X-x)*.15),int((Y-y)*.16)
            if x+dx <= l and X-dx >= r:
                bounds = x+dx,bounds[1],X-dx,bounds[3]
        yield block, bounds


def typeset(text, bounds, height):
    x,y,r,b = bounds
    center = ((x+r)//2,(y+b)//2)
    for size in range(min(100,max(10,round(height*1.4))),6,-1):
        font = ImageFont.truetype('arialbd.ttf',size)
        stroke = max(1, round(size/14))
        lines = ['']
        for word in text.split():
            trial = (lines[-1]+' '+word).strip()
            if lines[-1] and font.getlength(trial) > r-x-2*stroke:
                lines.append(word)
            else:
                lines[-1] = trial
        value = '\n'.join(lines)
        args = dict(font=font, anchor='mm', align='center', spacing=stroke+1, stroke_width=stroke)
        l1,t1,r1,b1 = ImageDraw.Draw(Image.new('L',(1,1))).multiline_textbbox(center,value,**args)
        if r1-l1 <= r-x and b1-t1 <= b-y:
            return (center[0]+(x+r-l1-r1)//2,center[1]+(y+b-t1-b1)//2), value, args


def translate_page(src, ocr, tok, model):
    pixels = np.array(src.convert('RGB'))
    gray = cv2.cvtColor(pixels,cv2.COLOR_RGB2GRAY)
    candidates = list(groups(gray, read_lines(ocr,gray), ocr))
    inputs = []
    spans = []
    for block,_ in candidates:
        text = ' '.join(s for _,s in block)
        if text.isupper():
            text = re.sub(r'(^|[.!?] +)([a-z])',lambda m:m[0].upper(),text.lower())
        # Short imperatives can disappear when fed to a sentence model with the next line.
        start = len(inputs)
        for sentence in re.split(r'(?<=[!?])\s+',text):
            inputs.append(tok.encode(sentence,out_type=str))
        spans.append((start,len(inputs)))
    outputs = model.translate_batch(inputs,beam_size=3,max_batch_size=16) if inputs else []
    labels = []
    for (block,bounds), (start,end) in zip(candidates,spans):
        parts = [tok.decode(result.hypotheses[0]).strip() for result in outputs[start:end]]
        message = ' '.join(parts) if all(parts) else ''
        height = np.median([b-t for (l,t,r,b),_ in block])
        label = typeset(message,bounds,height) if message else None
        if not label:
            continue
        for (l,t,r,b),_ in block:
            pad = max(2,round((b-t)*.13))
            sl = np.s_[max(0,t-pad):b+pad,max(0,l-pad):r+pad]
            crop = gray[sl]
            bg = np.median(crop)
            mask = cv2.threshold(crop,0,255,(cv2.THRESH_BINARY_INV if bg>127 else cv2.THRESH_BINARY)
                                 | cv2.THRESH_OTSU)[1]
            mask = cv2.dilate(mask,np.ones((3,3),np.uint8))
            pixels[sl] = cv2.inpaint(pixels[sl],mask,3,cv2.INPAINT_TELEA)
        labels.append(label)
    out = Image.fromarray(pixels)
    draw = ImageDraw.Draw(out)
    for pos,msg,args in labels:
        draw.multiline_text(pos,msg,fill='black',stroke_fill='white',**args)
    return out, len(labels), len(candidates)-len(labels)


def run(target):
    if target not in ('de','es','fr'):
        raise ValueError('Unsupported language')
    pack = ROOT / ('en_'+target)
    tok = sentencepiece.SentencePieceProcessor(model_file=str(pack/'sentencepiece.model'))
    model = ctranslate2.Translator(str(pack/'model'),device='cpu',compute_type='int8',intra_threads=4)
    cv2.setNumThreads(1)
    with tesserocr.PyTessBaseAPI(path=str(ROOT),lang='eng',psm=tesserocr.PSM.SPARSE_TEXT) as ocr:
        for path in sorted(Path.cwd().glob('*.input')):
            with Image.open(path) as src:
                out, count, skipped = translate_page(src,ocr,tok,model)
                if count:
                    out.save(path.with_suffix('.png'),compress_level=2)
            print(json.dumps([path.stem,count,skipped]),flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
