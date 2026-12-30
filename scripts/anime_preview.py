"""Render original 9:16 anime loops with Pillow and FFmpeg."""
import argparse
import math
import random
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

SCENES = {
    "ember": ("39245d", "ff8768", "#fff1af", "#ff4e44", "The last train left.", "I stayed for the sunrise."),
    "tide": ("101335", "407da3", "#affff3", "#18c5bd", "The city fell silent.", "Then the stars answered."),
}
INK = "#14132c"
FPS = 24
N = FPS * 6


def frame(scene, i, lines=None):
    top, base, light, accent, *default = SCENES[scene]
    t = math.tau * i / N
    wind = math.sin(t)
    rng = random.Random(73)
    im = ImageOps.colorize(Image.linear_gradient("L"), "#" + top, "#" + base).resize((720, 920))
    canvas = Image.new("RGB", (720, 1280), INK)
    canvas.paste(im)
    d = ImageDraw.Draw(canvas)

    def poly(color, *coords):
        d.polygon(coords, fill=color)

    def disc(x, y, r, color):
        d.ellipse((x-r, y-r, x+r, y+r), fill=color)

    for j in range(85):
        disc(rng.randrange(720), rng.randrange(540), 1 + math.sin(j+t), light)
    disc(491 + wind*6, 341, 166, light)
    for j in range(11):
        x = rng.randrange(-200, 700) + wind * 28
        y = rng.randrange(180, 510)
        poly("#9880ae" if scene == "tide" else "#ffad81", x,y,x+135,y-6,x+270,y+2,x+90,y+3)
    for layer, color in enumerate(("#544871", "#323155", "#201e3e")):
        for k in range(-1, 19):
            x = k*45 + wind*(layer+1)*7
            y = rng.randrange(470, 720) + layer*85
            d.rectangle((x,y,x+46,950), color)
            d.line((x+23,y,x+23,y-rng.randrange(70)), color, 3)
            for h in range(y+12, 930, 21):
                if rng.random() < .45:
                    d.rectangle((x+9,h,x+15,h+4), light)
    for y in (774, 897):
        d.rectangle((0,y,720,y+14), INK)
    # Windblown scarf, jacket and a right-facing courier.
    a = 32 * math.sin(2*t)
    poly(accent,330,728,140,663+a,0,682-a,0,724-a,142,704+a,301,806)
    poly(INK,63,1030,122,855,253,762,447,769,556,870,631,1070,42,1090)
    poly("#343253",89,1020,149,865,264,793,359,886,215,851)
    poly("#514665",153,863,247,799,305,833,230,819)
    poly(accent,476,811,551,878,592,993,527,887)
    poly(INK,129,709,184,567,189,437,255,348,386,314,502,357,554,455,521,547,435,787,239,805)
    poly("#ef937c",290,555,489,590,412,703,421,776,283,757)
    poly("#ffcfaa",292,434,503,427,500,540,511,579,546,618,515,628,510,651,501,658,507,668,481,711,462,720,362,682,282,607)
    poly("#ed8876",309,487,502,466,474,521,427,555,393,599,341,617,393,695,302,646)
    poly("#fff1cb",506,565,546,618,532,618)
    d.line((483,654,505,651), "#893e54", 3)
    # Blink twice per loop.
    eye = min(1, abs((i+12) % 72 - 36)/4)
    poly("#fffbea",414,554,479,553-17*eye,474,554+21*eye,442,554+15*eye)
    if eye:
        d.ellipse((449,554-17*eye,475,554+19*eye), INK)
        disc(463,554+10*eye,7*eye,accent)
        disc(469,554-7*eye,4*eye,"white")
    d.line((397,543,421,554-6*eye,479,553-17*eye), INK, 7)
    d.line((418,513,477,521), INK, 5)
    b = 16*wind
    poly(INK,91,515+b,194,446,122,448-b,253,340,214,327,365,311,426,275+b,417,315,511,351,571,439,600,457+b,512,442,551,509+b,463,459,482,508,411,463,373,604+b,356,539,302,695,272,665,201,758+b,213,670,91,730+b,186,582,77,632-b,177,488)
    poly("#393556",151,475+b,302,351,395,332,473,365,371,354,258,425,310,376)
    poly("#343052",119,597-b,269,449,232,558,322,472,204,660,231,543)
    poly(light,402,316,497,349,566,427,488,365)
    poly(accent,281,433,379,392,351,414)
    disc(332,613,31,"#f2a185")
    disc(336,617,17,"#c36066")
    d.line((334,633,334,695),light,4)
    disc(334,698,7,light)
    poly(accent,191,707,438,744,484,723,467,805,381,857,212,798)
    poly("#742e53" if scene=="ember" else "#12516c",192,729,394,796,462,768,410,824,218,787)
    poly(light,210,709,441,741,478,727,443,752)
    for j in range(38):
        x = (rng.randrange(720) - i*720/N) % 720
        y = rng.randrange(960) + 28*math.sin(t+j)
        r = rng.randrange(2,10)
        poly(light,x-r,y+r,x,y-r/2,x+r,y-r,x,y+r/2)
    font = ImageFont.load_default(size=36)
    line = (lines or default)[i//(N//2)]
    if d.textlength(line,font=font)>650:
        raise ValueError("Shorten the caption to fit the frame")
    d.text((360,1110),line,font=font,anchor="mm",fill="white")
    d.text((360,1190),"Y A S G U    /    "+scene.upper(),font=ImageFont.load_default(size=20),anchor="mm",fill=light)
    return canvas


def render(scene, lines):
    folder = Path("output/anime")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (scene + ".mp4")
    with subprocess.Popen(["ffmpeg","-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgb24",
                           "-s","720x1280","-r",str(FPS),"-i","-","-c:v","libx264","-preset","veryfast",
                           "-crf","17","-pix_fmt","yuv420p","-movflags","+faststart",str(path)],
                          stdin=subprocess.PIPE) as encoder:
        for i in range(N):
            im = frame(scene,i,lines)
            if i == 0:
                im.save(path.with_suffix(".png"))
            encoder.stdin.write(im.tobytes())
    if encoder.returncode:
        raise RuntimeError("Video encoding failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", choices=SCENES)
    parser.add_argument("--lines", nargs=2)
    args = parser.parse_args()
    for name in [args.scene] if args.scene else SCENES:
        render(name,args.lines)
