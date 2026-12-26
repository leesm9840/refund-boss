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
    d.text((60, 40), 'Refund Boss: how a call works', font=F(44), fill=INK)
    d.text((60, 100), 'The model only acts. Plain code hears the claim, a rules engine decides, and every line is checked before it is spoken.', font=F(23), fill='#6b6b66')
    box(d, 40, 220, 270, 190, 'Caller', ['any phone', '0 hint, 9 skip', 'can talk over the agent'], '#FFFFFF')
    box(d, 470, 200, 480, 240, 'Twilio ConversationRelay', ['one session per desk, own voice', 'speech hints: EU 261, APPR', 'streamed speech, interruptions', 'keypad, handoffData', 'interim words, played tokens'], '#FFEFE6')
    box(d, 1240, 200, 500, 240, '1  Listen (plain code)', ["rule, amount, currency, refund", "from the caller's own words", '"six hundred" -> 600', 'rules before the turn ends'], '#FFFFFF')
    box(d, 1240, 540, 500, 210, '2  Referee (rules engine)', ['EU 261, UK 261, APPR, US DOT', 'verdict, mood, score, hints'], '#E9F6EE')
    box(d, 640, 540, 460, 210, '3  Actor (language model)', ['Margo, Dale or Priya', 'improvises on a stage direction', 'Claude Haiku 5.5, Groq as backup'], '#FFFFFF')
    box(d, 40, 540, 450, 210, '4  Check each sentence', ['gave in? leaked the answer?', 'too slow? -> written line'], '#FFFFFF')
    box(d, 40, 830, 1060, 130, 'Desk won, lost or skipped', ['end + handoffData -> <Connect action> scores it, <Say> tells the lesson, next desk picks up'], '#FFFFFF')
    box(d, 1240, 830, 500, 130, 'Live board (web)', ["referee's decisions, no words, no numbers"], '#FFFFFF')
    arrow(d, 310, 310, 470, 310)
    arrow(d, 950, 310, 1240, 310, 'words (WebSocket)')
    arrow(d, 1490, 440, 1490, 540)
    arrow(d, 1240, 645, 1100, 645, 'direction')
    arrow(d, 640, 645, 490, 645, 'stream')
    arrow(d, 265, 540, 560, 440, 'safe sentences', (-120, -4))
    arrow(d, 1490, 750, 1490, 830)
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
