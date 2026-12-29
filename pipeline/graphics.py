"""Original, key-free motion illustrations for scenes with no reliable stock.
No external image, music, account or network connection is required.
"""
import hashlib
import math
import pathlib
import re
from PIL import Image, ImageDraw, ImageFont
from pipeline import config, render

W,H=720,1280
PALETTES=[((11,20,42),(36,66,96),(78,226,191)),((27,12,44),(71,30,78),(255,171,120)),((9,34,40),(15,72,78),(110,218,255)),((34,24,11),(78,46,25),(255,208,90))]
def descriptor(query,topic,idx):
    return {"source":"original_motion_graphic","id":str(idx),"title":"Original illustrated scene: "+query,
            "query":query,"topic":topic,"duration":None,"width":W,"height":H,"vertical":True,
            "creator":"YASGU Studio","license":"Original illustration"}
def _font(n):
    path=render._font_file()
    return ImageFont.truetype(path,n) if path else ImageFont.load_default()
def _center(d, txt, y, font, fill):
    box=d.textbbox((0,0),txt,font=font)
    d.text(((W-box[2]+box[0])/2,y),txt,font=font,fill=fill)
def _wrap(text,n=20):
    words=str(text).split(); lines=[]; line=""
    for word in words:
        if line and len(line+" "+word)>n:
            lines.append(line); line=word
        else: line=(line+" "+word).strip()
    if line: lines.append(line)
    return lines[:3]
def _symbol(query):
    q=query.lower()
    for kind,words in (
        ("phone","phone mobile laptop computer screen online tablet"),
        ("money","money coin rupee savings bank wallet cash shopping finance payment"),
        ("water","water ocean sea wave coral fish octopus glass"),
        ("clock","clock time watch wait hour"),
        ("book","book notebook writing paper reading pen"),
        ("sky","sky sunset sun sunlight weather earth moon space mountain"),
        ("brain","brain thinking focus mind head memory"),
        ("person","man woman person people walking worker hiker kid human"),
        ("door","door room hallway dark shadow"),
    ):
        if any(re.search(r"\b"+w+r"\b",q) for w in words.split()): return kind
    return "orbit"
def _icon(d, kind, c, light):
    # Stylized vector glyphs, intentionally illustrative rather than stock footage.
    if kind=="phone":
        d.rounded_rectangle((232,410,488,750),radius=42,outline=c,width=15,fill=(14,24,43))
        d.rounded_rectangle((260,455,460,678),radius=20,fill=(42,70,85),outline=light,width=4)
        for y in range(485,635,44): d.rounded_rectangle((286,y,432,y+14),radius=7,fill=c)
        d.ellipse((340,698,380,738),fill=c)
    elif kind=="money":
        for x,y,r in [(285,630,95),(435,510,83),(425,680,66)]:
            d.ellipse((x-r,y-r,x+r,y+r),fill=(33,49,65),outline=c,width=13)
            d.ellipse((x-r+21,y-r+21,x+r-21,y+r-21),outline=light,width=3)
            d.line((x,y-31,x,y+31),fill=c,width=11)
            d.line((x-24,y-10,x+24,y-10),fill=c,width=8)
            d.line((x-24,y+13,x+24,y+13),fill=c,width=8)
    elif kind=="water":
        d.polygon([(360,386),(262,541),(235,613),(247,675),(291,720),(360,743),(429,720),(473,675),(485,613),(458,541)],fill=(32,77,104),outline=c,width=10)
        for y in (580,620,660):
            pts=[(x,y+int(10*math.sin((x-240)/24))) for x in range(258,464,4)]
            d.line(pts,fill=light,width=7)
    elif kind=="clock":
        d.ellipse((222,420,498,696),fill=(25,45,68),outline=c,width=13)
        for k in range(12):
            a=k*math.tau/12; x,y=360+112*math.sin(a),558-112*math.cos(a)
            d.ellipse((x-5,y-5,x+5,y+5),fill=light)
        d.line((360,558,360,470),fill=c,width=13); d.line((360,558,430,591),fill=light,width=13)
        d.ellipse((348,546,372,570),fill=c)
    elif kind=="book":
        for a in ((210,455,355,710),(365,455,510,710)):
            d.rounded_rectangle(a,radius=20,fill=(35,57,74),outline=c,width=9)
        for x in (237,392):
            for y in range(490,680,40): d.line((x,y,x+90,y),fill=light,width=7)
    elif kind=="sky":
        d.ellipse((292,431,428,567),fill=c)
        d.polygon([(155,726),(290,520),(385,660),(458,566),(565,726)],fill=(37,75,95),outline=light,width=6)
        d.line((155,726,565,726),fill=c,width=9)
    elif kind in ("brain","person"):
        d.ellipse((272,416,448,592),fill=(44,76,94),outline=c,width=12)
        if kind=="brain":
            for x,y in [(310,470),(376,464),(346,522),(410,527)]:
                d.ellipse((x-15,y-15,x+15,y+15),fill=light)
            d.line((310,470,376,464,410,527,346,522,310,470),fill=c,width=6)
        d.rounded_rectangle((227,610,493,741),radius=64,fill=(44,76,94),outline=c,width=12)
    elif kind=="door":
        d.rounded_rectangle((239,410,481,745),radius=20,fill=(17,31,55),outline=c,width=15)
        d.polygon([(260,428),(428,465),(428,710),(260,735)],fill=(52,72,102),outline=light,width=5)
        d.ellipse((391,580,410,599),fill=c)
    else:
        for r in (60,105,150):
            d.ellipse((360-r,575-r,360+r,575+r),outline=c,width=5)
        for k in range(6):
            a=k*math.tau/6; x,y=360+150*math.sin(a),575+150*math.cos(a)
            d.ellipse((x-13,y-13,x+13,y+13),fill=light)
        d.ellipse((324,539,396,611),fill=c)
def make_scene(meta, out, seconds):
    out=pathlib.Path(out); out.parent.mkdir(parents=True,exist_ok=True)
    query=str(meta.get("query") or "Daily discovery")
    topic=str(meta.get("topic") or "Daily discovery")
    idx=int(meta.get("id") or 0)
    p=int(hashlib.sha256(topic.encode()).hexdigest()[:6],16)
    dark,glow,accent=PALETTES[(p+idx)%len(PALETTES)]
    light=(232,244,252)
    im=Image.new("RGB",(W,H)); d=ImageDraw.Draw(im)
    for y in range(H):
        mix=0.65*(1-abs(y-H*0.43)/(H*0.66)); mix=max(0,mix)
        col=tuple(int(a*(1-mix)+b*mix) for a,b in zip(dark,glow))
        d.line((0,y,W,y),fill=col)
    for y in range(90,H,44):
        for x in range(40,W,44):
            d.ellipse((x,y,x+2,y+2),fill=tuple(min(255,v+24) for v in dark))
    # Keep important imagery clear of YouTube edge/UI overlays and burned-in captions.
    d.rounded_rectangle((66,160,654,905),radius=42,outline=accent,width=4,fill=None)
    d.rounded_rectangle((85,180,635,885),radius=35,outline=glow,width=3)
    d.text((112,215),f"DISCOVERY  /  {idx+1:02d}",font=_font(23),fill=accent)
    for i,line in enumerate(_wrap(topic.upper(),20)):
        _center(d,line,260+i*40,_font(34),light)
    d.ellipse((185,390,535,740),outline=glow,width=5)
    _icon(d,_symbol(query),accent,light)
    keywords=[w for w in re.findall(r"[A-Za-z0-9]+",query.upper()) if w not in {"PERSON","PEOPLE","CLOSE","UP","VIEW","SHOT","THE","AND","WITH","ON","IN","OF"}]
    label=" ".join(keywords[:4]) or "DAILY DISCOVERY"
    for i,line in enumerate(_wrap(label,22)):
        _center(d,line,776+i*36,_font(29),light)
    d.rounded_rectangle((110,862,610,870),radius=4,fill=glow)
    d.rounded_rectangle((110,862,110+int(500*((idx%7)+1)/7),870),radius=4,fill=accent)
    d.text((112,920),"ORIGINAL ILLUSTRATION",font=_font(17),fill=accent)
    still=out.with_suffix(".png"); im.save(still)
    fps=30; frames=max(45,int(math.ceil(float(seconds)*fps)))
    # Animated slow camera push on a high-resolution original illustration.
    vf="scale=1440:2560,zoompan=z='min(zoom+0.00035,1.055)':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d="+str(frames)+":s=720x1280:fps=30,format=yuv420p"
    render._run([config.ffmpeg_bin(),"-hide_banner","-loglevel","error","-y","-i",str(still),"-vf",vf,
                 "-frames:v",str(frames),"-an","-c:v","libx264","-preset","veryfast","-crf","20","-threads","2",str(out)],timeout=180)
    return str(out)
