"""Bind the final arm/contact transport checkpoint to exact local evidence."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from animation_mcp import kinematics as K
from animation_mcp.compiler import compile_plan
from animation_mcp.engine_fallback import FallbackEngine
from animation_mcp.library import Library
from animation_mcp.schemas import Plan
from animation_mcp.sessions import IMPLEMENTATION_HASH


def main():
    root=Path(__file__).resolve().parents[1];out=root/'exports/quality_upgrade/arm_contacts'
    def read(path):return json.loads(path.read_text(encoding='utf-8'))
    def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
    native=read(out/'protocol_r4/report.json');package=read(root/'exports/quality_upgrade/package/report.json')
    assert native['status']=='passed' and native['implementation_hash']==IMPLEMENTATION_HASH
    assert package['status']=='passed' and package['tool_count']==72 and package['source_files_compared']==73
    assert sha(Path(package['wheel']))==package['sha256']
    tests=(out/'unit_tests_final.txt').read_text(encoding='utf-8')
    assert re.search(r'Ran 123 tests',tests) and tests.strip().endswith('OK')
    inspector=read(out/'inspector_regressions_r1/report.json')
    assert inspector['status']=='passed' and len(inspector['checks'])==10
    assert inspector['inspector_sha256']==sha(root/'blender/contact_inspection.py')
    plan=Plan.from_dict(read(out/'probe_r7/plan.json'));lib=Library();rig=lib.rig(plan.rig)
    prog=compile_plan(plan,lib);engine=FallbackEngine();engine.new_scene(rig.raw,plan.fps);engine.solve(prog)
    bake=engine.bake();saved=read(out/'probe_r7/bake.json')
    pose_error=max(K.q_angle_deg(q,saved['local_quats'][j][f]) for j,qs in bake.local_quats.items() for f,q in enumerate(qs))
    root_error=max(K.vdist(p,saved['root_pos'][f]) for f,p in enumerate(bake.root_pos))
    assert pose_error<1e-5 and root_error<1e-9
    assert all(c['status']=='passed' for c in bake.diagnostics)
    frames=read(out/'self_inspection/frames.json');assert frames['total_frames']==158 and len(frames['sheets'])==4
    inspection=dict(kind='primary_agent_offline_self_inspection',frames_inspected=158,
        views=['three_quarter','right'],range_per_view=[0,78],independent_critic_round=False,independent_rounds_already_used=3,
        material_override='Neutral side colors for visibility; existing mesh geometry and UVs retained',
        observations=['The outward approach makes the hand route easier to distinguish from the torso.',
            'The upper body remains hunched and the bent arms read as held/stiff.',
            'The character remains perched near the front of the low bench rather than settling into a relaxed sit.',
            'No large discontinuous elbow flip was apparent in these consecutive frames.',
            'Measured torso intersections and limited weight transfer remain unresolved.'],
        limitations=['Consecutive offline stills, not observed real-time gameplay.',
            'Head is a measured bound proxy; source textures and final avatar appearance are unavailable.',
            'No independent score, fourth critic round, final VFX art or AAA acceptance.'],
        selected='probe_r7',rejected_later_candidate='probe_r8: right hand unreachable by 0.060634 studs')
    (out/'self_inspection/receipt.json').write_text(json.dumps(inspection,indent=2),encoding='utf-8')
    before=read(out/'baseline_corrected/report.json')['result'];after=read(out/'measure_r7/report.json')['result']
    def pair_max(report,pairs):return max(p['max_vertex_depth'] for p in report['pairs'] if set(p['objects']) in pairs)
    hand_pairs=[{side+'Hand_box',side+'UpperLeg_box'} for side in ('Left','Right')]
    arm_pairs=[{side+'LowerArm_box','UpperTorso_box'} for side in ('Left','Right')]
    artifacts=[out/name for name in ['unit_tests_final.txt','inspector_regressions_r1/report.json',
        'baseline_corrected/report.json','measure_r7/report.json','before_transport_error.json','protocol_r4/report.json',
        'probe_r7/plan.json','probe_r7/program.json','probe_r7/bake.json','probe_r7/rig.json','probe_r7/geometry.json',
        'probe_r7/bench_support.json','probe_r7/report.json','probe_r8/report.json','playback_r7/report.json',
        'self_inspection/frames.json','self_inspection/receipt.json']]
    artifacts += [Path(row['path']) for row in frames['sheets']]
    artifacts += [Path(v) for v in read(out/'playback_r7/report.json')['result']['videos']]
    artifacts += [root/'exports/quality_upgrade/package/report.json',Path(package['wheel']),root/'docs/QUALITY_UPGRADE_REPORT.md']
    for row in native['cases']:
        artifacts += [Path(row['native']['receipt']),Path(row['export']['files']['anim_json']),Path(row['export']['files']['cues_json'])]
        assert not row['native']['missing_markers']
    record=dict(status='verified_technical_checkpoint',created_at=datetime.now(timezone.utc).isoformat(),
        implementation_hash=IMPLEMENTATION_HASH,native_implementation_hash=native['implementation_hash'],
        python_tests=123,blender_inspector_checks=10,tool_count=72,packaged_source_files=73,package=package,
        source_candidate_reproduction=dict(max_pose_error_deg=pose_error,max_root_error=root_error),
        collision_comparison=dict(frames=after['frames'],tolerance=after['tolerance'],
            hand_own_thigh=dict(before=pair_max(before,hand_pairs),after=pair_max(after,hand_pairs)),
            forearm_upper_torso=dict(before=pair_max(before,arm_pairs),after=pair_max(after,arm_pairs)),
            remaining_intersections=True,metric='Sampled interior vertex depth, not exact penetration depth or continuous clearance'),
        native_cases=[dict(label=row['label'],**row['native']) for row in native['cases']],
        studio_cleanup=dict(studio_id='8628ee46-f98d-43dc-8f24-93ec91b58894',place_id=126793210818305,
            state='Edit',remaining_preview_clones=0,verification='Studio MCP readbacks after final native run'),
        visual=dict(independent_reviews_used=3,new_independent_review=False,aaa_accepted=False,
            scope='Primary self-inspection of 158 consecutive rendered frames; final gameplay and consistent AAA quality unverified'),
        artifacts=[dict(path=str(path.relative_to(root)),sha256=sha(path),size=path.stat().st_size) for path in artifacts])
    destination=out/'validation.json';assert not destination.exists(),'Preserve the validation checkpoint'
    destination.write_text(json.dumps(record,indent=2),encoding='utf-8')
    assert all(sha(root/a['path'])==a['sha256'] for a in record['artifacts'])
    print(json.dumps(dict(status=record['status'],implementation_hash=IMPLEMENTATION_HASH,artifacts=len(artifacts),
        source_candidate_reproduction=record['source_candidate_reproduction'],collision=record['collision_comparison']),indent=2))


if __name__=='__main__':main()
