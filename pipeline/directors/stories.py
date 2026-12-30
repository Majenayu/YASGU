"""Story definitions: narration segments, character sheets and per-scene plans.

A story is plain data. Director-specific plans sit next to the narration segment they illustrate.
Cues are anchored to a spoken word (`on`), resolved to seconds from the real word timings, so
animation actions land on the word they illustrate.
"""

CHARACTERS = [
    {"id": "mia", "name": "Mia", "kind": "stickman",
     "design": {"ink": "#1b1f3b", "scarf": "#ff7a45", "hair": "tuft of three strokes", "head_radius": 46,
                "note": "Same proportions, scarf and hair tuft in every scene."}},
    {"id": "bram", "name": "Bram", "kind": "brain",
     "design": {"body": "#f4a6c0", "ink": "#1b1f3b", "note": "Pink two-lobed brain with eyes, tiny arms and legs."}},
]

PROCRASTINATION = {
    "slug": "why-your-brain-loves-procrastination",
    "topic": "Why Your Brain Loves Procrastination",
    "voice": "en-US-GuyNeural",
    "target_seconds": 20.0,
    "segments": [
        {
            "id": "s1",
            "text": "Why does your brain love procrastination?",
            "stickman": {"setting": "desk", "template": "hook", "cues": [
                {"id": "brain_pop", "on": "brain"},
                {"id": "love", "on": "love"},
                {"id": "later_note", "on": "procrastination"}]},
            "footage": {"queries": ["brain"], "keywords": ["brain"], "exclude": ["ai", "animation"], "start": 78},
        },
        {
            "id": "s2",
            "text": "Starting a hard task feels uncomfortable, so your brain hunts for relief.",
            "stickman": {"setting": "desk", "template": "task", "cues": [
                {"id": "task_drop", "on": "hard"},
                {"id": "wince", "on": "uncomfortable"},
                {"id": "offer_phone", "on": "hunts"}]},
            "footage": {"queries": ["typing"], "keywords": ["typing"], "exclude": ["typewriter", "calculator", "types", "touch typing"]},
        },
        {
            "id": "s3",
            "text": "Scrolling pays you instantly, while the deadline waits for later.",
            "stickman": {"setting": "desk", "template": "scroll", "cues": [
                {"id": "grab_phone", "on": "Scrolling"},
                {"id": "reward", "on": "instantly"},
                {"id": "deadline", "on": "deadline"},
                {"id": "later", "on": "later"}]},
            "footage": {"queries": ["using two computer screens", "person laptop", "computer screens"], "keywords": ["computer screens"], "exclude": [], "start": 236},
        },
        {
            "id": "s4",
            "text": "Each delay feels good, so the habit grows.",
            "stickman": {"setting": "desk", "template": "loop", "cues": [
                {"id": "loop_start", "on": "Each"},
                {"id": "feels_good", "on": "good"},
                {"id": "habit_grows", "on": "habit"}]},
            "footage": {"queries": ["clock"], "keywords": ["clock"], "exclude": ["treinstel", "nist", "kremlin"]},
        },
        {
            "id": "s5",
            "text": "Break the loop. Work for just two minutes, and momentum begins.",
            "stickman": {"setting": "desk", "template": "start", "cues": [
                {"id": "break", "on": "Break"},
                {"id": "timer", "on": "two"},
                {"id": "momentum", "on": "momentum"}]},
            "footage": {"queries": ["morning espresso"], "keywords": ["espresso"], "exclude": []},
        },
    ],
}

STORIES = {PROCRASTINATION["slug"]: PROCRASTINATION}



