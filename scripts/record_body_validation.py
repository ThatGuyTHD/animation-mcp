"""Bind current body-contact behavior to preserved geometry, playback and package evidence."""
import ast
import hashlib
import json
from pathlib import Path

from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.paths import resource_dir
from animation_mcp.schemas import Plan, BakeResult
from animation_mcp.sessions import IMPLEMENTATION_HASH
from fit_fixed_bench import measure, surfaces


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/body_contact'
    output=out/'validation.json';assert not output.exists(),'Preserve existing validation'
    protocol=json.loads((out/'protocol_r4/report.json').read_text(encoding='utf-8'))
    package_path=root/'exports/quality_upgrade/package/report.json';package=json.loads(package_path.read_text(encoding='utf-8'))
    assert protocol['status']=='passed' and package['status']=='passed'
    log=out/'test_output_final.txt';assert 'Ran 107 tests' in log.read_text(encoding='utf-8') and '\nOK' in log.read_text(encoding='utf-8')
    # The only production change after native verification clarified the tool
    # docstring. Reconstruct and hash the precise earlier bytes, then compare AST
    # with docstrings removed, rather than silently relabelling old evidence.
    workbench=root/'server/animation_mcp/workbench.py';current=workbench.read_bytes()
    previous=current.replace(b'        weight=0 disables the contact without constraining other contacts.\n',b'').replace(
        b'        external target; max_root_adjustment caps added contact-stage XYZ travel\n        after foot-support root fitting (default 0.5 studs).\n',
        b'        external target; max_root_adjustment caps added XYZ travel (default 0.5 studs).\n')
    source_files=list(workbench.parent.glob('*.py'))+list(resource_dir('blender').glob('*.py'))+[
        resource_dir('roblox')/name for name in ('AnimationIO.luau','CuePlayer.luau','CueBindingsExample.luau')]
    h=hashlib.sha256()
    for file in sorted(source_files,key=lambda p:p.name):
        h.update(file.name.encode());h.update(previous if file==workbench else file.read_bytes())
    assert h.hexdigest()==protocol['implementation_hash']
    def executable_ast(source):
        tree=ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node,(ast.Module,ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and node.body:
                first=node.body[0]
                if isinstance(first,ast.Expr) and isinstance(first.value,ast.Constant) and isinstance(first.value.value,str):node.body=node.body[1:]
        return ast.dump(tree,include_attributes=False)
    assert executable_ast(previous)==executable_ast(current)
    folder=out/'probe_r7/r15_aligned_fitted';plan=Plan.from_dict(json.loads((folder/'plan.json').read_text(encoding='utf-8')))
    old=json.loads((folder/'bake.json').read_text(encoding='utf-8'));lib=Library();rig=lib.rig(plan.rig)
    engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(compile_plan(plan,lib));now=engine.bake()
    pose_error=max(K.q_angle_deg(q,old['local_quats'][j][f]) for j,quats in now.local_quats.items() for f,q in enumerate(quats))
    root_error=max(K.vdist(a,b) for a,b in zip(now.root_pos,old['root_pos']))
    assert pose_error<.00001 and root_error<1e-10
    source_scene=json.loads((out/'probe_r1/scene.json').read_text(encoding='utf-8'))
    final_scene=json.loads((out/'probe_r7/scene.json').read_text(encoding='utf-8'))
    assert all(source_scene[k]==final_scene[k] for k in ('asset','sha256','scale','translation'))
    snapshot=Path('C:/AI/Local-3D-Models/Roblox-Native-R15/snapshot-20260913-r2')
    native_surfaces=surfaces(snapshot,rig)
    failed=BakeResult.from_dict(json.loads((out/'probe_r1/r15_native_fixed_bench/bake.json').read_text(encoding='utf-8')))
    original=measure(failed,rig,native_surfaces)
    (out/'original_mesh_failure.json').write_text(json.dumps(original,indent=2),encoding='utf-8')
    floor=json.loads((folder/'geometry.json').read_text(encoding='utf-8'))
    bench=json.loads((folder/'bench_support.json').read_text(encoding='utf-8'))
    assert floor['minimum_mesh']['minimum_mesh_y']>.001 and bench['worst']['clearance']>-.0001
    render=json.loads((out/'mesh_fitted_r2/report.json').read_text(encoding='utf-8'))
    assert render['result']['maximum_vertex_transform_error']<.00002
    evidence=[log,package_path,Path(package['wheel']),out/'protocol_r4/report.json',out/'protocol_r4/progress.json',
        out/'original_mesh_failure.json',folder/'plan.json',folder/'bake.json',folder/'geometry.json',folder/'bench_support.json',
        out/'probe_r7/scene.json',out/'mesh_fitted_r2/report.json',snapshot/'manifest.json',root/'docs/QUALITY_UPGRADE_REPORT.md']
    evidence += [Path(p) for p in render['result']['videos']]
    evidence += [Path(row['native']['receipt']) for row in protocol['cases']]
    evidence += list((out/'self_inspection').glob('*.png'))
    hashes={str(file):hashlib.sha256(file.read_bytes()).hexdigest() for file in evidence}
    assert hashes[package['wheel']]==package['sha256']
    report=dict(status='verified_capability_checkpoint',implementation_hash=IMPLEMENTATION_HASH,
        native_implementation_hash=protocol['implementation_hash'],native_followup_change='workbench tool docstring only; earlier complete source hash and executable AST equality verified',
        tests_passed=107,tool_count=71,source_files_compared=package['source_files_compared'],
        candidate_equivalence=dict(max_pose_error_deg=pose_error,max_root_error=root_error),
        original_mesh_minimum=original['minimum_mesh'],current_mesh_minimum=floor['minimum_mesh'],
        current_cushion_support=bench['worst'],prop_geometry_and_transform_unchanged=True,
        mesh_capture=dict(parts=14,vertices=4513,faces=3428,unavailable=['Head']),
        native_cases=[dict(label=r['label'],**r['native']) for r in protocol['cases']],
        native_curve_comparison=protocol['native_curve_comparison'],blender_parity=protocol['blender_parity'],
        native_cleanup=dict(place_id=126793210818305,remaining_preview_clones=0,studio_mode='Edit',
            evidence='Direct Studio tool observations after protocol completion'),
        self_inspection=dict(frames=158,views=['right','three_quarter'],scope='Every rendered frame inspected in consecutive montages; no real-time gameplay observation',
            findings=['Large shin/cushion contact defects reduced.','Character sits near the front edge.','Hands remain crowded and weight transfer remains limited.','Original dark materials obscure some body overlaps.']),
        acceptance=dict(aaa=False,goal_complete=False,independent_review_rounds=3,new_independent_review=False),
        artifact_sha256=hashes)
    output.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=report['status'],implementation_hash=IMPLEMENTATION_HASH,artifacts=len(hashes),
        pose_equivalence=report['candidate_equivalence'],original_min=original['minimum_mesh']['minimum_mesh_y'],report=str(output)),indent=2))


if __name__=='__main__':main()
