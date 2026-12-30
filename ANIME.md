# Anime previews

Open anime.html in the repository root after rendering. Both six-second silent videos loop independently. The generator draws the same original courier in two palettes. It uses no API keys, stock footage, upload credentials or queue entries.

With Python 3.10+, Pillow 10.1+ and FFmpeg on PATH, run from the repository root

```sh
python scripts/anime_preview.py
python scripts/anime_preview.py --scene tide --lines "The signal faded." "I kept listening."
```

Each render replaces the selected MP4 and PNG in output/anime. Use two short English lines, one per three-second shot. The default font has limited character coverage.

On developer, pushing changes to the renderer, its tests or the preview workflow runs Anime previews. Download and extract the anime-previews artifact into output/anime to use the same viewer without installing the renderer.
