"""Draw idealized machines at a shared scale, then compose for phone or TV."""
import math
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont

BG, INK, GOLD, MINT, STEEL = "#091523", "#f4f6ee", "#ffbc45", "#43e2c5", "#526a80"
LABELS = {
    "lever": ("The wrench", "2× radius", "½ force"),
    "ramp": ("The ramp", "3 m along", "1 m up"),
    "pulley": ("The moving pulley", "2 m pulled", "1 m lifted"),
    "hydraulics": ("The hydraulic press", "4 cm down", "1 cm up"),
    "wheel": ("The winch", "3× radius", "3× force"),
}


@lru_cache(None)
def font(size):
    return ImageFont.truetype("DejaVuSans-Bold.ttf", size)


def machine(key, t):
    im = Image.new("RGB", (640,480), BG)
    d = ImageDraw.Draw(im)
    for x in range(0,640,32):
        for y in range(0,480,32):
            d.point((x,y), STEEL)

    def line(points,c=STEEL,w=5):
        d.line(points,c,w,joint="curve")

    def dot(x,y,r,c):
        d.ellipse((x-r,y-r,x+r,y+r),fill=c)

    def box(x,y,w,h,c):
        d.rounded_rectangle((x,y,x+w,y+h),6,c)

    def label(x,y,s,c=INK):
        d.text((x,y),s,c,font(22),anchor="mm")

    def polar(x,y,r,a):
        return x+r*math.cos(a),y+r*math.sin(a)

    p = .5-.5*math.cos(t*math.pi/4)
    if key == "lever":
        a = -.42+p*.96
        for r in (195,390):
            d.arc((147-r,239-r,147+r,239+r),-25,31,STEEL,3)
        line([(147,239),polar(147,239,390,a)],INK,26)
        dot(147,239,67,STEEL)
        d.regular_polygon((147,239,46),6,rotation=-math.degrees(a),fill=MINT)
        dot(147,239,15,BG)
        for r,c,s in [(195,MINT,"10 cm"),(390,GOLD,"20 cm")]:
            x,y=polar(147,239,r,a)
            dot(x,y,20,c)
            label(x,y-46,s,c)
    elif key == "pulley":
        y=312-160*p
        box(120,23,397,18,STEEL)
        line([(231,42),(231,y)],INK,6)
        line([(369,y),(369,54-320*p)],GOLD,6)
        d.arc((231,y-69,369,y+69),0,180,INK,6)
        dot(300,y,62,STEEL)
        line([polar(300,y,52,2.32*p),polar(300,y,-52,2.32*p)],BG,9)
        line([(300,y),(300,y+92)],MINT,10)
        dot(300,y,14,MINT)
        box(207,y+83,186,68,MINT)
        label(300,y+117,"100 N",BG)
        label(170,101,"50 N")
        label(438,101,"50 N",GOLD)
        for j in range(16):
            dot(369,y-j*32-(160*p)%32,5,INK)
    elif key == "ramp":
        d.polygon([(62,365),(571,185),(571,365)],"#20374b")
        line([(62,365),(571,185)],GOLD,7)
        x,y=62+509*p,361-180*p
        a=-math.asin(1/3)
        d.polygon([polar(*polar(x,y,u,a),v,a-math.pi/2) for u,v in
                   [(-46,0),(46,0),(46,85),(-46,85)]],MINT)
        label(324,388,"3 m along the slope",GOLD)
        label(516,319,"1 m",MINT)
        label(162,117,"100 N push",GOLD)
    elif key == "hydraulics":
        for x,w,y,c in [(105,76,115+160*p,GOLD),(351,174,195-40*p,MINT)]:
            box(x-7,99,w+14,289,STEEL)
            box(x,97,w,280,BG)
            box(x,y,w,379-y,"#137b9d")
            box(x,y,w,17,c)
            box(x+w/2-8,y-70,16,77,c)
            box(x,y-77,w,13,c)
        box(142,333,305,36,"#137b9d")
        label(143,420,"10 N",GOLD)
        label(439,420,"40 N",MINT)
        label(438,43,"4× area",MINT)
    else:
        a=t*math.pi/4
        dot(282,238,187,GOLD)
        dot(282,238,168,BG)
        for j in range(6):
            line([(282,238),polar(282,238,172,a+j*math.pi/3)],STEEL,11)
        dot(282,238,60,MINT)
        dot(282,238,45,BG)
        for r,c in [(180,GOLD),(60,MINT)]:
            dot(*polar(282,238,r,a),15,c)
            dot(*polar(282,238,r,a),7,INK)
        label(529,108,"Rim",GOLD)
        label(530,339,"Shaft",MINT)
    return im


STEPS = {
    "lever": ["Where to grip?", "10 cm × 20 N", "20 cm × 10 N", "Same torque"],
    "pulley": ["Follow the rope", "Two strands", "50 N + 50 N", "Twice the travel"],
    "ramp": ["300 N × 1 m", "300 joules", "100 N × 3 m", "Friction matters"],
    "hydraulics": ["Two cylinders", "Same pressure rise", "4× the area", "¼ the travel"],
    "wheel": ["One full turn", "Two circles", "3× the distance", "Watch the radius"],
}


def frame(key, t, caption, progress, wide=False, section=0):
    w,h = (960,540) if wide else (540,960)
    im = Image.new("RGB",(w,h),BG)
    d=ImageDraw.Draw(im)
    name,left,right=LABELS[key]
    x=38
    d.text((x,32),"FIELD NOTES    /    MECHANICS",MINT,font(16))
    title_size = 37
    while d.textlength(name,font(title_size)) > (354 if wide else 458):
        title_size -= 1
    d.text((x,75),name,INK,font(title_size))
    art=machine(key,t)
    if wide:
        im.paste(art.resize((540,405)),(410,17))
        d.text((x,343),STEPS[key][min(3,int(section*4))],INK,font(28))
        for i in range(4):
            d.rectangle((x+i*79,317,x+i*79+68,321),MINT if i<=section*4 else STEEL)
    else:
        im.paste(art.resize((540,405)),(0,179))
    for j,(s,c) in enumerate([(left,GOLD),(right,MINT)]):
        pos=(x,191+64*j) if wide else (x+226*j,599)
        d.text(pos,s,c,font(27))
    size=32 if wide else 30
    while True:
        lines=[""]
        for word in caption.split():
            trial=(lines[-1]+" "+word).strip()
            if d.textlength(trial,font(size))>w-(100 if wide else 130):
                lines.append(word)
            else:
                lines[-1]=trial
        if len(lines)<=2 or size<=20:
            break
        size-=1
    d.multiline_text((w//2 if wide else 245,462 if wide else 738),
                     "\n".join(lines),INK,font(size),anchor="mm",align="center",spacing=8)
    d.rectangle((0,h-6,w*progress,h),MINT)
    return im
