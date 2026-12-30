"""Animal-inspired engineering. Original schematic, not a CFD simulation."""
from PIL import Image, ImageDraw
from pipeline.machines import font, BG, GOLD, MINT, INK, STEEL

WIDE=False
TITLE="Why a bullet train borrowed a bird's beak"
SUMMARY="A kingfisher, a pressure wave and the shape of a train nose. Qualitative demonstration, not measured data."
TAGS=["kingfisher","bullet train","engineering","biomimicry"]
SOURCES=["https://asknature.org/innovation/high-speed-train-inspired-by-the-kingfisher/",
         "https://www.rtri.or.jp/eng/publish/ascent/sdd6bj0000009sow-att/ascent09-all.pdf#page=10"]
STORIES=[("train",TITLE,
"""A bird helped quiet a bullet train. But the noise came from the far end of a tunnel. As the train enters, it squeezes air ahead of it. A pressure wave races down the tunnel. At the exit, that wave can produce a sudden boom. An engineer in Japan found inspiration in the kingfisher. Watch how its narrow beak enters the water before its wider head. Now compare these trains. A long, tapered nose pushes air aside more gradually. That gentler pressure change helps soften the boom, before the train even reaches the other end.""","")]


def frame(key,t,caption,progress,wide,section):
    im=Image.new("RGB",(540,960),BG)
    d=ImageDraw.Draw(im)
    def text(x,y,s,c=INK,n=24):
        d.text((x,y),s,c,font(n),anchor="mm")
    def train(x,y,length):
        d.polygon([(x-400,y-59),(x-length,y-59),(x-length*.65,y-48),
                   (x-3,y-12),(x,y),(x-400,y)],INK)
        d.polygon([(x-length-12,y-50),(x-length,y-50),(x-length*.4,y-27),(x-length-12,y-27)],STEEL)
        for i in range(6):
            a=x-length-54-46*i
            d.rounded_rectangle((a,y-44,a+29,y-27),5,BG)
        d.line((x-400,y-10,x-15,y-10),"#0782a9",6)
        d.line((0,y+4,540,y+4),STEEL,5)
    def bird(x,y):
        d.polygon([(x-180,y-38),(x-50,y-52),(x-48,y+32),(x-112,y+10)],"#146892")
        d.ellipse((x-89,y-59,x+20,y+40),"#199cc5")
        d.polygon([(x-60,y+8),(x+4,y-3),(x-27,y+43),(x-73,y+48)],"#ff893e")
        d.polygon([(x-10,y-16),(x+145,y+3),(x-16,y+8)],GOLD)
        d.ellipse((x-33,y-32,x-6,y-5),BG)
        d.ellipse((x-24,y-26,x-18,y-20),INK)
    text(238,72,"FIELD NOTES    /    BIOLOGY + DESIGN",MINT,16)
    text(243,136,"A beak on rails",INK,43)
    if section<.1 or section==0:
        bird(228,303+15*t)
        train(342+14*t,560,176)
    elif section<.47:
        u=(t%5)/5
        for y in [318,458]:
            d.rectangle((172,y,414,y+23),STEEL)
        train(102+262*u,442,54)
        text(282,270,"TUNNEL",MINT,19)
        for j in range(3):
            x=166+max(0,u-.24)*480-j*16
            if x>170:
                d.arc((x-45,345,x+14,452),-65,65,GOLD,4)
        text(242,566,"Pressure travels ahead",GOLD)
    elif section<.72:
        layer=Image.new("RGBA",(540,960))
        old=d
        d=ImageDraw.Draw(layer)
        bird(245,352)
        d=old
        layer=layer.rotate(-69,center=(245,352),resample=Image.Resampling.BICUBIC)
        im.paste(layer,(0,int((t%3)*79-110)),layer)
        d.rectangle((0,464,540,629),fill="#147d9d")
        d.line((0,464,540,464),MINT,5)
        text(245,570,"Kingfisher",INK,29)
    else:
        for j,length in enumerate((40,176)):
            y=334+219*j
            text(232,y-119,["Blunt nose","Tapered nose"][j],GOLD if not j else MINT)
            train(209+(t%4)*53,y,length)
            d.line((300,y-90,300,y+25),GOLD,3)
    lines=[""]
    for word in caption.split():
        test=(lines[-1]+" "+word).strip()
        if d.textlength(test,font(28))>422:
            lines.append(word)
        else:
            lines[-1]=test
    d.multiline_text((245,746),"\n".join(lines),INK,font(28),anchor="mm",align="center",spacing=6)
    d.rectangle((0,954,540*progress,960),MINT)
    return im
