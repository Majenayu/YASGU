"""New Year's Day preview using SDO instrument recordings of the 2012 transit."""
from pathlib import Path
import subprocess

from scripts.footage_preview import main, run

FOLDER = Path("output/2027-01-01-venus-transit")
VISIBLE = "HMIintensity_WholeSun.mp4"
ULTRAVIOLET = "AIA171A_WholeSun.mp4"
SHOTS = [
    (VISIBLE, .19, ["Can you find a planet in this picture of the Sun?", "Look for a small, round dot near the upper edge."]),
    (VISIBLE, .37, ["Follow that dot for a moment. It glides across the bright surface.", "You're seeing Venus pass between the telescope and the Sun."]),
    (ULTRAVIOLET, .44, ["Now switch to ultraviolet light. The solar background looks completely different.", "Watch what happens to the planet."]),
    (ULTRAVIOLET, .60, ["The same round silhouette is still there.", "Venus blocks the light coming from the Sun behind it."]),
    (VISIBLE, .72, ["Back in visible light, notice how small the planet looks against the solar disk.", "Both objects fit inside the same telescope frame."]),
    (VISIBLE, .89, ["Astronomers call this crossing a transit.", "These observations captured the June twenty twelve transit of Venus."]),
]

if __name__ == "__main__":
    main(FOLDER, Path("models"), shots=SHOTS,
         hosts=("https://assets.science.nasa.gov/content/dam/science/cds/svs/a000000/a003900/a003940/",
                "https://svs.gsfc.nasa.gov/vis/a000000/a003900/a003940/"),
         title="Find Venus on the Sun", credit_label="NASA / GSFC Scientific Visualization Studio",
         rights="Original educational edit using SDO HMI and AIA observations. Credit: NASA/Goddard Space Flight Center Scientific Visualization Studio. Footage and science: https://svs.gsfc.nasa.gov/3940/ and https://svs.gsfc.nasa.gov/10965/ . Media terms: https://www.nasa.gov/nasa-brand-center/images-and-media/ . Original audio: Kokoro-82M af_heart (https://huggingface.co/hexgrad/Kokoro-82M). Source audio omitted. Pending review.")
    duration = float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",FOLDER/"final.mp4"]))
    if not 35 <= duration <= 55:
        raise ValueError(f"Review runtime of {duration} seconds")
    run("ffmpeg","-v","error","-y","-ss",3,"-i",FOLDER/"final.mp4","-frames:v","1",FOLDER/"thumbnail.jpg")
