"""Draws docs/architecture.png and docs/cover.png (run: python docs/arch.py)."""
import math
import os
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(__file__)
FP = '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'
F = lambda s: ImageFont.truetype(FP, s)
INK, SUB, ACC = '#141413', '#4a4a46', '#D9480F'


def box(d, x, y, w, h, title, sub, fill):
    d.rounded_rectangle((x, y, x + w, y + h), 18, fill=fill, outline=INK, width=3)
    d.text((x + 20, y + 16), title, font=F(29), fill=INK)
    yy = y + 60
    for line in sub:
        d.text((x + 20, yy), line, font=F(21), fill=SUB)
        yy += 30


def arrow(d, x1, y1, x2, y2, label='', off=(0, -22)):
    d.line((x1, y1, x2, y2), fill=INK, width=4)
    a = math.atan2(y2 - y1, x2 - x1)
    for s in (2.6, -2.6):
        d.line((x2, y2, x2 - 22 * math.cos(a + s / 6), y2 - 22 * math.sin(a + s / 6)), fill=INK, width=4)
    if label:
        d.text(((x1 + x2) / 2 + off[0], (y1 + y2) / 2 + off[1]), label, font=F(19), fill=ACC, anchor='mm')


def architecture():
    W, H = 1800, 1000
    im = Image.new('RGB', (W, H), '#F7F5F0')
    d = ImageDraw.Draw(im)
    d.text((60, 40), 'Refund Boss — architecture', font=F(44), fill=INK)
    d.text((60, 100), 'The characters are an LLM. Who wins is decided by a rules engine, never by the model.', font=F(23), fill='#6b6b66')
    box(d, 40, 200, 260, 150, 'Caller', ['any phone', 'keypad 0 hint, 9 skip'], '#FFFFFF')
    box(d, 420, 180, 500, 230, 'Twilio Voice', ['<Say> host + case', 'ConversationRelay per desk', '(own voice, STT/TTS, DTMF,', 'interruptions)'], '#FFEFE6')
    box(d, 1060, 180, 400, 230, 'Game server (FastAPI)', ['POST /voice  /next/{game}', 'WS /ws/{game}/{desk}', 'score, hints, scoreboard'], '#FFFFFF')
    box(d, 1060, 500, 400, 210, 'Desk agents (LLM)', ['Margo · Dale · Priya', 'personality + tactic', 'must call check_claim'], '#FFFFFF')
    box(d, 1520, 500, 260, 210, 'Referee', ['rules engine', 'EU 261 · UK 261', 'APPR · US DOT'], '#E9F6EE')
    box(d, 420, 500, 500, 210, 'Desk change', ['referee: correct', '-> end + handoffData', '-> <Connect action> scores,', '   next desk, new voice'], '#FFFFFF')
    box(d, 1060, 800, 400, 150, 'Scoreboard (web)', ['"Passenger 14C"', 'no phone numbers'], '#FFFFFF')
    arrow(d, 300, 275, 420, 275, 'call')
    arrow(d, 920, 295, 1060, 295, 'webhook / WS')
    arrow(d, 1260, 410, 1260, 500)
    arrow(d, 1460, 605, 1520, 605, 'claim')
    arrow(d, 1060, 605, 920, 605, 'won')
    arrow(d, 670, 500, 670, 410)
    arrow(d, 1260, 710, 1260, 800)
    im.save(os.path.join(HERE, 'architecture.png'))


def cover():
    W, H = 1500, 1000
    im = Image.new('RGB', (W, H), '#15161A')
    d = ImageDraw.Draw(im)
    d.text((90, 120), 'REFUND', font=F(170), fill='#F7F5F0')
    d.text((90, 300), 'BOSS', font=F(170), fill='#FF6B35')
    d.text((95, 520), 'Beat three stubborn airline agents', font=F(46), fill='#F7F5F0')
    d.text((95, 585), 'by naming the right rule and amount.', font=F(46), fill='#F7F5F0')
    y = 720
    for n, (who, rule) in enumerate([('Margo', 'EU / UK 261'), ('Dale', 'Canada APPR'), ('Priya', 'US DOT refund')], 1):
        x = 95 + (n - 1) * 445
        d.rounded_rectangle((x, y, x + 410, y + 150), 22, outline='#FF6B35', width=4)
        d.text((x + 28, y + 22), f'Desk {n} · {who}', font=F(38), fill='#F7F5F0')
        d.text((x + 28, y + 86), rule, font=F(32), fill='#B9B9B2')
    d.text((W - 95, 70), 'a phone game', font=F(34), fill='#B9B9B2', anchor='ra')
    im.save(os.path.join(HERE, 'cover.png'))


if __name__ == '__main__':
    architecture()
    cover()
