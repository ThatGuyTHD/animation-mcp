"""Package the UI and shared native adapter as one installable local Studio plugin."""
from pathlib import Path
import xml.etree.ElementTree as ET


def build(output=None):
    root=Path(__file__).resolve().parents[1]
    output=Path(output) if output else root/'roblox'/'AnimMCPImporter.rbxmx'
    document=ET.Element('roblox',version='4')
    plugin=ET.SubElement(document,'Item',{'class':'Script','referent':'AnimMCPPlugin'})
    props=ET.SubElement(plugin,'Properties')
    ET.SubElement(props,'string',name='Name').text='AnimMCPImporter'
    ET.SubElement(props,'ProtectedString',name='Source').text=(root/'roblox'/'AnimMCPImporter.luau').read_text(encoding='utf-8')
    for name in ('AnimationIO','CuePlayer','CueBindingsExample'):
        module=ET.SubElement(plugin,'Item',{'class':'ModuleScript','referent':name})
        props=ET.SubElement(module,'Properties')
        ET.SubElement(props,'string',name='Name').text=name
        ET.SubElement(props,'ProtectedString',name='Source').text=(root/'roblox'/(name+'.luau')).read_text(encoding='utf-8')
    output.parent.mkdir(parents=True,exist_ok=True)
    ET.ElementTree(document).write(output,encoding='utf-8',xml_declaration=True)
    return output


if __name__=='__main__':
    print(build())
