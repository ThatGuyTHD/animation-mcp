"""Cue data and executable transport must remain a usable, lossless export pair."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

from animation_mcp.compiler import compile_plan
from animation_mcp.cue_runtime import timeline_module
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.paths import resource_dir
from animation_mcp.roblox_export import export_all
from animation_mcp.schemas import Beat, MarkerSpec, Plan
from animation_mcp.timeline import build_cue_timeline


class CueExportTests(unittest.TestCase):
    def setUp(self):
        self.library = Library()
        self.text = ']===] ]=] ]==] \\" \\n 炎\n\x01'
        self.plan = Plan(name='cue_export', rig='r6_classic', beats=[
            Beat('a', t=0, dur=0), Beat('b', t=.5, dur=0), Beat('z', t=1, dur=0)],
            markers=[MarkerSpec('a', '_AnimMCP_CueEnd', 'authored'),
                     MarkerSpec('b', 'VFX', self.text), MarkerSpec('b', 'VFX', self.text),
                     MarkerSpec('z', 'VFX', 'end')])
        self.program = compile_plan(self.plan, self.library)

    def test_native_end_transport_cannot_collide_or_replace_user_cues(self):
        rig = self.library.rig(self.plan.rig)
        engine = FallbackEngine()
        engine.new_scene(rig.raw, self.plan.fps)
        engine.solve(self.program)
        with tempfile.TemporaryDirectory() as folder:
            files = export_all(folder, engine.bake(), self.program, self.plan, self.library, rig)
            cues = json.loads(Path(files['cues_json']).read_text(encoding='utf-8'))
            animation = json.loads(Path(files['anim_json']).read_text(encoding='utf-8'))
            self.assertEqual(len(cues['cues']), 4)
            self.assertEqual(cues['cues'][1]['value'], self.text)
            self.assertEqual(cues['cues'][1], cues['cues'][2])
            self.assertEqual(cues['end_marker'], animation['cue_end_marker'])
            marker = [m for m in animation['markers'] if m['name'] == cues['end_marker']['name']]
            self.assertEqual(len(marker), 1)
            self.assertEqual(marker[0]['t'], 1)
            self.assertNotEqual(cues['end_marker']['name'], '_AnimMCP_CueEnd')
            kit = ET.parse(files['cue_runtime_rbxmx'])
            classes = [item.get('class') for item in kit.findall('.//Item')]
            self.assertEqual(classes, ['Folder', 'ModuleScript', 'ModuleScript', 'ModuleScript'])
            sources = [item.text for item in kit.findall(".//ProtectedString[@name='Source']")]
            self.assertEqual(sources[0], (resource_dir('roblox')/'CuePlayer.luau').read_text(encoding='utf-8'))
            self.assertEqual(sources[1], Path(files['cue_timeline_luau']).read_text(encoding='utf-8'))

    def test_data_module_handles_delimiters_unicode_and_control_characters(self):
        timeline = build_cue_timeline(self.program)
        source = timeline_module(timeline)
        match = re.search(r'JSONDecode\(\[(=+)\[', source)
        self.assertIsNotNone(match)
        equals = match[1]
        payload = source[match.end():].rsplit(']'+equals+']', 1)[0]
        self.assertNotIn(']'+equals+']', payload)
        self.assertEqual(json.loads(payload), timeline)

    @unittest.skipUnless(shutil.which('lune'), 'Install Lune to run Luau lifecycle regressions')
    def test_luau_lifecycle_regressions(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([shutil.which('lune'), 'run', 'scripts/test_cue_runtime.luau'],
                                cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['failed'], 0, report)
        self.assertGreaterEqual(report['passed'], 27)


if __name__ == '__main__':
    unittest.main(verbosity=2)
