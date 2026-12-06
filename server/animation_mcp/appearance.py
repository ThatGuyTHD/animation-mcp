"""An avatar's look on the rendered R6 body: body colours, classic shirt and pants, face.

Grey boxes read differently from the real character (white printed sleeves on a black
shirt change what a pose says), so engine renders can wear the avatar. Each part gets a
texture atlas of its six faces composited from the body colour, the pants template, the
shirt template over it, and the face decal on the head's front. Templates use Roblox's
classic clothing layout (585 x 559): torso in the middle row, the right limb's strips on
the left of the image, the left limb's on the right; shirts dress the torso and arms,
pants the torso and legs.
"""

from __future__ import annotations

import os
from typing import Any, Optional

TEMPLATE_SIZE = (585, 559)
TILE = 128
# Faces in the part's own axes: +X right, -X left, +Y up, -Y down, +Z back, -Z front.
TORSO = {"+X": (165, 74, 64, 128), "-Z": (231, 74, 128, 128), "-X": (361, 74, 64, 128), "+Z": (427, 74, 128, 128),
         "+Y": (231, 8, 128, 64), "-Y": (231, 204, 128, 64)}
RIGHT_LIMB = {"-X": (19, 355, 64, 128), "+Z": (85, 355, 64, 128), "+X": (151, 355, 64, 128), "-Z": (217, 355, 64, 128),
              "+Y": (217, 289, 64, 64), "-Y": (217, 485, 64, 64)}
LEFT_LIMB = {"-Z": (308, 355, 64, 128), "-X": (374, 355, 64, 128), "+Z": (440, 355, 64, 128), "+X": (506, 355, 64, 128),
             "+Y": (308, 289, 64, 64), "-Y": (308, 485, 64, 64)}
# Which template regions dress which R6 part.
DRESS = {"Torso": ("shirt", "pants", TORSO), "Right Arm": ("shirt", None, RIGHT_LIMB),
         "Left Arm": ("shirt", None, LEFT_LIMB), "Right Leg": ("pants", None, RIGHT_LIMB),
         "Left Leg": ("pants", None, LEFT_LIMB)}
FACES = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")  # atlas order: 3 columns x 2 rows
# Each face's image axes (right, up) in the part's own axes, seen from outside.
FACE_AXES = {"-Z": ((-1, 0, 0), (0, 1, 0)), "+Z": ((1, 0, 0), (0, 1, 0)), "+X": ((0, 0, -1), (0, 1, 0)),
             "-X": ((0, 0, 1), (0, 1, 0)), "+Y": ((-1, 0, 0), (0, 0, 1)), "-Y": ((-1, 0, 0), (0, 0, -1))}
DEFAULT_COLOR = (0.64, 0.64, 0.66)


def parse_color(value: Any) -> tuple[float, float, float]:
    """[r, g, b] in 0..1 or 0..255, or '#RRGGBB'."""
    if isinstance(value, str) and len(value) == 7 and value.startswith("#"):
        try:
            return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]
        except ValueError:
            pass
    if isinstance(value, (list, tuple)) and len(value) == 3 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
        scale = 255.0 if max(value) > 1.0 else 1.0
        if all(0 <= v <= scale for v in value):
            return tuple(float(v) / scale for v in value)  # type: ignore[return-value]
    raise ValueError("a colour is [r, g, b] (0..1 or 0..255) or '#RRGGBB'")


def _load(path: Optional[str], what: str):
    from PIL import Image

    if not path:
        return None
    if not os.path.isfile(path):
        raise ValueError(f"{what}: no image at {path}")
    try:
        image = Image.open(path).convert("RGBA")
    except (OSError, ValueError) as e:  # PIL's UnidentifiedImageError is an OSError
        raise ValueError(f"{what}: {path} is not an image PIL can read ({e})") from e
    if what in ("shirt", "pants") and image.size != TEMPLATE_SIZE:
        image = image.resize(TEMPLATE_SIZE)  # classic templates are 585 x 559; others are scaled to it
    return image


def build_atlases(rig_raw: dict[str, Any], appearance: dict[str, Any], out_dir: str) -> dict[str, str]:
    """Write one atlas PNG per part (six faces, 3 x 2 tiles) and return {part: path}."""
    from PIL import Image

    os.makedirs(out_dir, exist_ok=True)
    colors = {k: parse_color(v) for k, v in (appearance.get("body_colors") or {}).items()}
    shirt = _load(appearance.get("shirt"), "shirt")
    pants = _load(appearance.get("pants"), "pants")
    face = _load(appearance.get("face"), "face")
    out = {}
    for part in rig_raw.get("parts", {}):
        base = tuple(int(round(c * 255)) for c in colors.get(part, DEFAULT_COLOR))
        atlas = Image.new("RGBA", (3 * TILE, 2 * TILE), (*base, 255))
        dress = DRESS.get(part)
        for i, name in enumerate(FACES):
            tile = Image.new("RGBA", (TILE, TILE), (*base, 255))
            if dress:
                first, second, regions = dress
                # pants first, the shirt over it (a shirt covers the pants on the torso)
                for layer in ((pants if second == "pants" else None), (shirt if first == "shirt" else pants)):
                    if layer is not None:
                        x, y, w, h = regions[name]
                        piece = layer.crop((x, y, x + w, y + h)).resize((TILE, TILE))
                        tile.alpha_composite(piece)
            if part == "Head" and name == "-Z" and face is not None:
                tile.alpha_composite(face.resize((TILE, TILE)))
            atlas.paste(tile, ((i % 3) * TILE, (i // 3) * TILE))
        path = os.path.join(out_dir, f"{part.replace(' ', '_')}.png")
        atlas.save(path)
        out[part] = path
    return out


def face_uv(name: str, point, size) -> tuple[float, float]:
    """Atlas UV (0..1, origin bottom-left) of a part-space corner ``point`` on face ``name``
    of a box of ``size``: the face's tile, oriented as seen from outside."""
    right, up = FACE_AXES[name]
    u = 0.5 + sum(p * r for p, r in zip(point, right)) / sum(abs(r) * s for r, s in zip(right, size))
    v = 0.5 + sum(p * w for p, w in zip(point, up)) / sum(abs(w) * s for w, s in zip(up, size))
    i = FACES.index(name)
    col, row = i % 3, i // 3
    return (col + u) / 3, 1.0 - (row + (1.0 - v)) / 2
