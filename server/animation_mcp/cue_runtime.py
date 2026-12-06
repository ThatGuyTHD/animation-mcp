"""Self-contained cosmetic cue kit; authoring and playback share the same timeline."""
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from .paths import resource_dir


def timeline_module(timeline):
    """Use a collision-free Luau long string, including for user-authored cue text."""
    encoded = json.dumps(timeline, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    equals = "="
    while "]" + equals + "]" in encoded:
        equals += "="
    return ('-- Generated ordered cosmetic cues. Edit the source plan and re-export.\n'
            'return game:GetService("HttpService"):JSONDecode([' + equals + '['
            + encoded + ']' + equals + '])\n')


def write_cue_runtime(directory, timeline, name="Animation"):
    """Write editable modules, documentation and an inert Studio import folder."""
    output = Path(directory)
    output.mkdir(parents=True, exist_ok=True)
    sources = {
        "CuePlayer": (resource_dir("roblox") / "CuePlayer.luau").read_text(encoding="utf-8"),
        "CueTimeline": timeline_module(timeline),
        "CueBindingsExample": (resource_dir("roblox") / "CueBindingsExample.luau").read_text(encoding="utf-8"),
    }
    files = {}
    document = ET.Element("roblox", version="4")
    folder = ET.SubElement(document, "Item", {"class": "Folder", "referent": "CueRuntime"})
    properties = ET.SubElement(folder, "Properties")
    ET.SubElement(properties, "string", name="Name").text = name + "_CueRuntime"
    for module_name, source in sources.items():
        path = output / (module_name + ".luau")
        path.write_text(source, encoding="utf-8")
        files[{"CuePlayer": "cue_player_luau", "CueTimeline": "cue_timeline_luau",
               "CueBindingsExample": "cue_bindings_example_luau"}[module_name]] = str(path)
        module = ET.SubElement(folder, "Item", {"class": "ModuleScript", "referent": module_name})
        properties = ET.SubElement(module, "Properties")
        ET.SubElement(properties, "string", name="Name").text = module_name
        ET.SubElement(properties, "ProtectedString", name="Source").text = source
    kit = output / "CueRuntime.rbxmx"
    ET.ElementTree(document).write(kit, encoding="utf-8", xml_declaration=True)
    files["cue_runtime_rbxmx"] = str(kit)
    guide = output / "cue_runtime.md"
    guide.write_text((resource_dir("assets") / "docs" / "cue_runtime.md").read_text(encoding="utf-8"), encoding="utf-8")
    files["cue_runtime_guide"] = str(guide)
    return files
