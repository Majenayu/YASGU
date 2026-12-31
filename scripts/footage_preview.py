"""Edit a sequence of real recordings to timed, locally synthesized narration."""
import argparse
import json
import subprocess
import textwrap
from pathlib import Path

import numpy as np
import soundfile as sf
from kokoro_onnx import Kokoro

BASE = "https://svs.gsfc.nasa.gov/vis/a000000/a004300/a004323/"
MIRROR = "https://assets.science.nasa.gov/content/dam/science/cds/svs/a000000/a004300/a004323/"
RED = "June2015LimbLoops_304A_1080p.mp4"
GOLD = "June2015LimbLoops_171A_1080p30.mp4"
SHOTS = [
    (RED, .12, ["Watch the bright loop on the edge of the Sun.", "You're seeing an eruption in ultraviolet light."]),
    (GOLD, .12, ["Here is the same event through a different filter.", "Notice how the bright arches stand out."]),
    (RED, .56, ["The red view highlights relatively cool solar material.", "Follow its edge as it rises above the surface."]),
    (GOLD, .56, ["The gold view reveals much hotter plasma.", "Those thin arches trace the shape of magnetic fields."]),
    (RED, .8, ["Neither color is visible to your eyes.", "Scientists assign colors to compare the telescope's measurements."]),
    (GOLD, .8, ["Watch the arches again.", "One eruption. Two ways to see what the gas is doing."]),
]


def run(*args):
    subprocess.run(list(map(str,args)),check=True)


def timestamp(seconds):
    t=round(seconds*1000)
    return f"{t//3600000:02}:{t//60000%60:02}:{t//1000%60:02},{t%1000:03}"


def main(folder, models, *, shots=SHOTS, hosts=(BASE,MIRROR), title="One Sun. Two wavelengths.",
         credit_label="NASA / SDO   •   June 18\\, 2015", rights=None):
    if json.loads(Path("data/kill_switch.json").read_text())["on"]:
        raise SystemExit("Production paused")
    folder.mkdir(parents=True,exist_ok=True)
    voice=Kokoro(str(models/"kokoro-v1.0.int8.onnx"),str(models/"voices-v1.0.bin"))
    parts=[]
    elapsed=0
    subs=[]
    for index,(source,position,lines) in enumerate(shots):
        recording=folder/source
        if not recording.exists():
            for host in hosts:
                result=subprocess.run(["curl","-fsSL","--retry","2","-o",str(recording),host+source])
                if result.returncode==0:
                    break
            else:
                recording.unlink(missing_ok=True)
                raise RuntimeError("Footage unavailable")
        samples=[]
        start=elapsed
        for line in lines:
            pcm,rate=voice.create(line,voice="af_heart",speed=.98,lang="en-us")
            pcm=np.trim_zeros(pcm)
            if not pcm.size:
                raise ValueError("Empty voice segment")
            samples.extend([pcm,np.zeros(round(.22*rate))])
            end=elapsed+len(pcm)/rate
            subs.append(f"{len(subs)+1}\n{timestamp(elapsed)} --> {timestamp(end)}\n"+textwrap.fill(line,33)+"\n")
            elapsed=end+round(.22*rate)/rate
        wav=folder/f"voice{index}.wav"
        sf.write(wav,np.concatenate(samples),rate)
        duration=float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",recording]))
        clip=folder/f"cut{index}.mp4"
        length=elapsed-start
        seek=max(0,(duration-length)*position)
        run("ffmpeg","-loglevel","error","-y","-ss",seek,"-i",recording,"-i",wav,"-map","0:v:0","-map","1:a:0",
            "-t",length,"-vf","scale=1080:-2,pad=1080:1920:0:(oh-ih)/2:color=0x101820,setsar=1,fps=30",
            "-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p","-c:a","aac","-ar","48000",clip)
        parts.append(f"file '{clip.name}'")
    (folder/"cuts.txt").write_text("\n".join(parts))
    (folder/"captions.srt").write_text("\n".join(subs))
    heading=f"drawtext=text='{title}':fontsize=60:fontcolor=white:x=(w-tw)/2:y=430"
    credits=f"drawtext=text='{credit_label}':fontsize=32:fontcolor=white:x=(w-tw)/2:y=1350"
    filters=heading+","+credits+",subtitles=captions.srt:force_style='FontName=DejaVu Sans,FontSize=12,MarginV=42,Outline=1'"
    subprocess.run(["ffmpeg","-v","error","-y","-f","concat","-safe","1","-i","cuts.txt","-vf",filters,
        "-af","highpass=f=65,loudnorm=I=-16:TP=-2:LRA=8","-c:v","libx264","-preset","veryfast","-c:a","aac",
        "-b:a","160k","-ar","48000","-movflags","+faststart","final.mp4"],cwd=folder,check=True)
    run("ffmpeg","-v","error","-xerror","-i",folder/"final.mp4","-f","null","-")
    (folder/"credits.txt").write_text(rights or "Tom Bridgman / NASA GSFC / SDO. https://svs.gsfc.nasa.gov/4323/\nNarration: Kokoro-82M, af_heart.\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--models",type=Path,default=Path("models"))
    parser.add_argument("--output",type=Path,default=Path("output/real-footage"))
    args=parser.parse_args()
    main(args.output,args.models)
