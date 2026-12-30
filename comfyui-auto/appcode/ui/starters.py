"""The styles Iguana comes with, as data: eight looks, each for the model types in FOR.

A starter's id never changes: the page and pictures' settings remember it. `by` holds what is
worded differently for one type; phrases for SDXL are kept short, since CLIP reads 77 tokens at a time.

Words that name a thing get it drawn: "book cover" gave FLUX.2 pictures a title, "softbox" and "key light"
put the lamp in the picture. Say how the light falls, and what kind of painting it is.
"""
from __future__ import annotations

from ui.style_doc import SCHEMA, VERSION, check

FOR = ("FLUX.2", "Z-Image", "FLUX", "SDXL")
PORTRAIT, LANDSCAPE, SQUARE = (832, 1216), (1216, 832), (1024, 1024)
_NOT_A_PHOTO = "illustration, painting, 3D render, cartoon, plastic skin"

LOOKS = {
    "editorial-portrait": {
        "name": "Editorial portrait", "size": PORTRAIT,
        "medium": "editorial magazine portrait photograph", "shot": "head and shoulders shot", "angle": "eye level",
        "lens": "85mm lens", "depth": "shallow depth of field", "film": "fine natural grain",
        "setting": "a plain, softly graded grey background",
        "lighting": ["soft directional light from one side", "gentle shadow on the other"],
        "palette": ["muted neutrals"], "mood": ["composed", "direct"],
        "detail": ["natural skin texture", "sharp focus on the eyes"],
        "negative": _NOT_A_PHOTO + ", airbrushed skin, full body, harsh flash"},
    "full-body-fashion": {
        "name": "Full-body fashion", "size": PORTRAIT,
        "medium": "fashion editorial photograph", "shot": "full body shot, head to toe in frame, shoes visible",
        "angle": "slightly low angle", "lens": "50mm lens", "depth": "moderate depth of field",
        "setting": "a spacious minimal interior with a clean floor",
        "lighting": ["bright directional daylight", "crisp soft-edged shadows"],
        "palette": ["restrained tones", "one strong accent color"], "mood": ["confident", "poised"],
        "detail": ["visible fabric weave and folds", "clear full silhouette"],
        "negative": _NOT_A_PHOTO + ", close-up, cropped head, cropped feet, out of frame",
        "by": {"SDXL": {"shot": "full body shot, head to toe, shoes visible"}}},
    "street-documentary": {
        "name": "Street documentary", "size": LANDSCAPE,
        "medium": "candid street documentary photograph", "shot": "medium-wide shot with the surroundings visible",
        "angle": "eye level", "lens": "35mm lens", "depth": "deep focus", "film": "fine 35mm film grain",
        "setting": "an everyday city street", "lighting": ["available daylight"],
        "palette": ["true-to-life colors"], "mood": ["unposed", "observed"],
        "detail": ["worn surfaces", "small everyday objects"],
        "negative": _NOT_A_PHOTO + ", posed, studio lighting, studio backdrop, oversaturated"},
    "film-still": {
        "name": "Cinematic film still", "size": LANDSCAPE,
        "medium": "still frame from a feature film", "shot": "wide shot", "angle": "eye level",
        "lens": "anamorphic 40mm lens", "depth": "shallow depth of field with oval highlights",
        "film": "subtle film grain", "lighting": ["motivated practical lights", "soft haze", "low-key contrast"],
        "palette": ["teal shadows", "warm amber highlights"], "mood": ["tense", "atmospheric"],
        "detail": ["layered foreground and background"],
        "negative": _NOT_A_PHOTO + ", flat lighting, snapshot, black bars, subtitles"},
    "golden-landscape": {
        "name": "Golden-hour landscape", "size": LANDSCAPE,
        "medium": "fine art landscape photograph", "shot": "wide establishing shot",
        "angle": "slightly elevated viewpoint", "lens": "24mm wide-angle lens",
        "depth": "sharp from foreground to horizon",
        "lighting": ["low golden-hour sun", "long shadows", "light mist in the distance"],
        "palette": ["warm gold", "soft blue"], "mood": ["vast", "calm"],
        "detail": ["strong foreground interest", "clear layers of distance"],
        "negative": "illustration, painting, 3D render, oversaturated, tilted horizon, blurry foreground, close-up"},
    "product-macro": {
        "name": "Product macro", "size": SQUARE,
        "medium": "commercial product photograph", "shot": "close-up shot filling most of the frame",
        "angle": "three-quarter view, slightly above", "lens": "100mm macro lens",
        "depth": "product in focus, background falling away", "setting": "a seamless plain surface and background",
        "lighting": ["soft diffused light from above", "thin bright highlights along the edges"],
        "palette": ["neutral grey"], "mood": ["clean", "precise"],
        "detail": ["crisp material texture", "controlled reflections"],
        "negative": "illustration, painting, hands, people, clutter, dust, scratches, busy background, harsh glare"},
    "painted-fantasy": {
        "name": "Painted fantasy", "size": PORTRAIT,
        "medium": "painted fantasy illustration, oil on canvas", "shot": "full figure in its surroundings",
        "angle": "low heroic angle", "film": "visible brushwork",
        "setting": "a vast imagined landscape under a dramatic sky",
        "lighting": ["dramatic sunbeams through cloud", "glowing rim light"],
        "palette": ["deep greens", "burnished gold"], "mood": ["epic", "mysterious"],
        "detail": ["ornate materials", "loose edges away from the focal point"],
        "negative": "photograph, 3D render, anime, flat colors, modern objects, frame"},
    "anime-key-art": {
        "name": "Anime key art", "size": PORTRAIT,
        "medium": "anime key visual illustration", "shot": "three-quarter shot", "angle": "dynamic low angle",
        "film": "clean line art with cel shading", "setting": "a detailed painted background",
        "lighting": ["bright rim light", "soft bloom"], "palette": ["vivid saturated colors"],
        "mood": ["energetic", "hopeful"], "detail": ["expressive eyes", "wind-blown hair and cloth"],
        "negative": "photograph, realistic skin, 3D render, sketch, messy lines, muted colors"},
}


def starter_id(look: str, base: str) -> str:
    return f"starter-{look}-" + base.lower().replace(".", "").replace(" ", "")


def starters() -> list[dict]:
    out = []
    for base in FOR:
        for look, d in LOOKS.items():
            w, h = d["size"]
            fields = {k: v for k, v in d.items() if k not in ("size", "by")} | d.get("by", {}).get(base, {})
            out.append(check({"schema": SCHEMA, "v": VERSION, "id": starter_id(look, base), "look": look, "base": base,
                              **fields, "settings": {"width": w, "height": h}}))
    return out
