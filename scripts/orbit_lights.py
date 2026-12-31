"""December 31 screening cut. Use the recorded flight in chronological order."""
from pathlib import Path
from scripts.footage_preview import main, run
import subprocess

folder=Path("output/2026-12-31-orbit-lights")
clip="iss028_nighttime_20110819_720p.mp4"
lines=[
    (.02, ["Which lights are moving in this nighttime view of Earth?", "Keep your eye on the coastline as it comes into view."]),
    (.20, ["These pictures came from the International Space Station.", "Its camera was looking down as the crew flew along the Pacific coast."]),
    (.40, ["Watch the clusters of lights slide across the frame.", "Each cluster travels with the ground around it. The camera is the part that's moving."]),
    (.62, ["Farther south, look for a different kind of light.", "Along the coast beyond Baja, storms briefly light up the clouds."]),
    (.82, ["City lights persist from one photograph to the next.", "Lightning changes the brightness in a burst."]),
    (.96, ["The station recorded this pass over roughly twenty six minutes.", "In a time lapse, you can compare those two patterns in seconds."]),
]
if __name__=="__main__":
    main(folder,Path("models"),shots=[(clip,t,speech) for t,speech in lines],
         hosts=("https://assets.science.nasa.gov/content/dam/science/cds/svs/a030000/a030100/a030180/",
                "https://svs.gsfc.nasa.gov/vis/a030000/a030100/a030180/"),
         title="Spot the storm from orbit",credit_label="NASA Johnson Space Center   /   ISS Expedition 28",
         rights="Footage and flight account: Earth Science and Remote Sensing Unit, NASA Johnson Space Center. https://svs.gsfc.nasa.gov/30180/\nEducational use under https://www.nasa.gov/nasa-brand-center/images-and-media/ . Original narration and edit. No source audio or music. Voice: Kokoro-82M af_heart, https://huggingface.co/hexgrad/Kokoro-82M . Pending human review.")
    duration=float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",folder/"final.mp4"]))
    if not 35<=duration<=55:
        raise ValueError(f"Review runtime: {duration}")
    run("ffmpeg","-v","error","-y","-ss",9,"-i",folder/"final.mp4","-frames:v","1",folder/"thumbnail.jpg")
