"""Render the reviewed series without access to upload credentials."""
import argparse
import json
import math
import re
import subprocess as sp
from pathlib import Path
from pipeline import budget, queue, render, voice
from pipeline.fieldnotes import STORIES, TITLE, MECHANICS, FLUID
from pipeline.machines import frame

VOICE = "en-US-GuyNeural"
FPS = 24


def cues(words, offset, script):
    tokens = script.split()
    # Preserve punctuation even when TTS splits contractions across events.
    letters = lambda s: re.sub("[^a-z0-9]", "", s.lower())
    if "".join(map(letters,tokens)) == "".join(letters(w["word"]) for w in words):
        aligned = []
        spans = []
        for w in words:
            length = len(letters(w["word"]))
            for i in range(length):
                step = (w["end"]-w["start"])/length
                spans.append((w["start"]+step*i,w["start"]+step*(i+1)))
        j = 0
        for token in tokens:
            size = len(letters(token))
            if size:
                aligned.append(dict(word=token,start=spans[j][0],end=spans[j+size-1][1]))
                j += size
        words = aligned
    batch = []
    for w in words:
        if not batch:
            begin = w["start"]
        batch.append(w["word"])
        if len(batch)>=6 or w["word"].endswith((".", "?", "!")) or (len(batch)>=3 and w["word"].endswith(",")) or w is words[-1]:
            yield offset+begin, offset+w["end"], " ".join(batch)
            batch=[]


def stamp(t):
    minutes, ms = divmod(round(t*1000),60000)
    return f"00:{minutes:02}:{ms//1000:02},{ms%1000:03}"


def build(name, edition=None):
    wide = edition.WIDE if edition else name=="film"
    stories = edition.STORIES if edition else [s for s in STORIES if wide or s[0]==name]
    title = edition.TITLE if edition else TITLE if wide else stories[0][1]
    draw_frame = edition.frame if edition else frame
    folder = Path("output/fieldnotes")/name
    folder.mkdir(exist_ok=True, parents=True)
    script, timeline, captions, audio = [], [], [], []
    seconds=0
    for key,_,short,chapter in stories:
        text=chapter if wide else short
        script.append(text)
        path=folder/(key+".mp3")
        voice.make_voice(text,VOICE,path,rate="-7%")
        words=voice.load_words(path)
        length=render.duration(path)
        if not words or len(words)<len(text.split())*.8 or words[-1]["end"]>length+1:
            raise ValueError("Missing or inconsistent speech timestamps")
        timeline.append((seconds,key))
        captions.extend(cues(words,seconds,text))
        audio.append("file '"+path.name+"'")
        seconds+=length
    if not (350<=seconds<=(1200 if getattr(edition,"SPECIAL",False) else 600) if wide else 28<=seconds<=58):
        raise ValueError(f"Review narration pace: {seconds}")
    (folder/"audio.txt").write_text("\n".join(audio))
    (folder/"script.txt").write_text("\n\n".join(script))
    (folder/"captions.srt").write_text("".join(
        f"{j}\n{stamp(a)} --> {stamp(b)}\n{s}\n\n" for j,(a,b,s) in enumerate(captions,1)))
    video=folder/"final.mp4"
    cmd=["ffmpeg","-y","-loglevel","error","-f","rawvideo","-pix_fmt","rgb24",
         "-s","960x540" if wide else "540x960","-r",str(FPS),"-i","-",
         "-f","concat","-safe","1","-i",str(folder/"audio.txt"),
         "-vf","scale="+("1920:1080" if wide else "1080:1920")+":flags=lanczos",
         "-c:v","libx264","-preset","veryfast","-crf","19","-pix_fmt","yuv420p",
         "-af","loudnorm=I=-16:TP=-2:LRA=9","-c:a","aac","-b:a","160k",
         "-movflags","+faststart",str(video)]
    j=0
    with sp.Popen(cmd,stdin=sp.PIPE) as enc:
        for i in range(math.ceil(seconds*FPS)):
            t=i/FPS
            start,key=next(item for item in reversed(timeline) if t>=item[0])
            while j+1<len(captions) and captions[j+1][0]<=t:
                j+=1
            a,b,label=captions[j]
            stop=next((at for at,_ in timeline if at>t),seconds)
            im=draw_frame(key,t-start,label if a-.15<=t<b+.24 else "",t/seconds,wide,(t-start)/(stop-start))
            if im.mode != "RGB" or im.size != ((960,540) if wide else (540,960)):
                raise ValueError("Frame dimensions or pixel format inconsistent")
            if i==FPS:
                draw_frame(key,1,title if edition else "Where does the extra force come from?" if wide else title,0,wide,0).resize(
                    (1280,720) if wide else (1080,1920)).save(folder/"thumbnail.jpg",quality=94)
            enc.stdin.write(im.tobytes())
    if enc.returncode:
        raise RuntimeError("Encoding failed")
    streams=json.loads(sp.check_output(["ffprobe","-v","error","-show_streams","-of","json",video]))["streams"]
    v,a=streams
    assert (v["width"],v["height"])==((1920,1080) if wide else (1080,1920))
    assert a["codec_type"]=="audio" and abs(float(a["duration"])-float(v["duration"]))<.5
    report=sp.run(["ffmpeg","-xerror","-i",video,"-vf","blackdetect=d=0.5:pix_th=0.02",
                   "-af","silencedetect=n=-45dB:d=3,volumedetect","-f","null","-"],
                  check=True,capture_output=True,text=True).stderr
    if "black_start:" in report or "silence_start:" in report or not re.search(r"mean_volume: -(?:[1-2]?\d)\.",report):
        raise ValueError("Review silence, image or volume")
    sources=[MECHANICS,FLUID] if wide else [FLUID if name=="hydraulics" else MECHANICS]
    if edition:
        sources=edition.SOURCES
    chapters="\n".join(f"{int(t)//60:02}:{int(t)%60:02} {k.title()}" for t,k in timeline) if wide else ""
    intro=edition.SUMMARY if edition else "Idealized machines explained with original diagrams."
    meta=dict(title=title,description=intro+"\n"+chapters+
              "\nSources\n"+"\n".join(sources)+"\nSynthetic narration. Illustrations are schematic.",
              tags=edition.TAGS if edition else ["engineering","physics","simple machines"],category_id="27",made_for_kids=False,
              sources=sources,series_key=name,visuals="Original animated diagrams",music=None)
    (folder/"metadata.json").write_text(json.dumps(meta,indent=2))
    print(title,seconds,flush=True)
    return folder,meta,seconds


def schedule():
    from scripts.daily_render import _set_output
    state=budget.status()
    if state["kill_switch"] or state["videos_today"]>=state["daily_video_target"]:
        return
    existing={i.get("topic") for i in queue.list_items()}
    choices=[(s[0],s[1]) for s in STORIES]+[("film",TITLE)]
    for name,title in choices:
        if title in existing:
            continue
        with budget.session("fieldnotes") as guard:
            folder,meta,seconds=build(name)
            guard.check()
            item=queue.add(title,"facts",(folder/"script.txt").read_text(),str(folder/"final.mp4"),
                           checks={"pass":True},duration=seconds,language="en",voice=VOICE,
                           thumbnail_path=str(folder/"thumbnail.jpg"),metadata=meta)
            queue.set_status(item["id"],"needs_preview")
            budget.add_video()
            _set_output(item_id=item["id"],out_dir=folder,topic=title,niche="facts",language="en",duration=seconds)
        return
    print("All reviewed scripts used. Holding for new material.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("episode", choices=[s[0] for s in STORIES]+["film","daily"])
    episode=parser.parse_args().episode
    if episode=="daily":
        schedule()
    else:
        build(episode)
