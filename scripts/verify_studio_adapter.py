"""Native read-only Studio validation with unparented disposable fixtures."""

import argparse
import asyncio
import json
from pathlib import Path
from animation_mcp.studio_adapter import studio_call, operation_code
from animation_mcp.rigging import validate_rig

FIXTURE_CODE = r"""
local made={}
local function fixture(kind)
    local model=Instance.new('Model');model.Name='AnimMCPFixture_'..kind;table.insert(made,model)
    local a=Instance.new('Part');a.Name='Root';a.CFrame=CFrame.new(2,3,-1);a.Parent=model;model.PrimaryPart=a
    local b=Instance.new('Part');b.Name='Link';b.Parent=model
    local c0=CFrame.new(0,1,.2)*CFrame.Angles(.1,.2,.6)
    local c1=CFrame.new(.2,-.5,0)*CFrame.Angles(.15,0,.1)
    b.CFrame=a.CFrame*c0*c1:Inverse()
    if kind=='Motor6D' then
        local j=Instance.new('Motor6D');j.Name='Joint';j.Part0=a;j.Part1=b;j.C0=c0;j.C1=c1;j.Parent=b
    else
        local at0=Instance.new('Attachment');at0.CFrame=c0;at0.Parent=a
        local at1=Instance.new('Attachment');at1.CFrame=c1;at1.Parent=b
        local j=Instance.new('AnimationConstraint');j.Name='Joint';j.Attachment0=at0;j.Attachment1=at1;j.Parent=b
    end
    assert(model.Parent==nil,'Fixture must not enter the place')
    return IO.inspectRig(model,'fixture_'..kind)
end
local ok,value=xpcall(function()
    local motor=fixture('Motor6D');local constraint=fixture('AnimationConstraint')
    for i,v in ipairs(motor.joints.Link.pivot) do assert(math.abs(v-constraint.joints.Link.pivot[i])<1e-5,'pivot mismatch') end
    for i,v in ipairs(motor.joints.Link.basis_quaternion) do assert(math.abs(v-constraint.joints.Link.basis_quaternion[i])<1e-5,'basis mismatch') end
    local boneModel=Instance.new('Model');boneModel.Name='BoneFixture';table.insert(made,boneModel)
    local mesh=Instance.new('MeshPart');mesh.Name='Mesh';mesh.Parent=boneModel;boneModel.PrimaryPart=mesh
    local bone=Instance.new('Bone');bone.Name='RootBone';bone.CFrame=CFrame.new(0,1,0)*CFrame.Angles(0,.4,0);bone.Parent=mesh
    local child=Instance.new('Bone');child.Name='TipBone';child.CFrame=CFrame.new(0,1,0);child.Parent=bone
    local bones=IO.inspectRig(boneModel,'fixture_bones')
    local data={format='animmcp-keyframes/1',name='FixtureSequence',loop=false,priority='Action',
        pose_container='Root',hierarchy={},joints={'Link'},keys={Link={{t=0,q={0,0,0,1}},{t=1,q={0,0,math.sin(math.pi/4),math.cos(math.pi/4)}}}},
        markers={{t=.5,name='InspectMidpoint',value='fixture'}}}
    local seq=IO.buildSequence(data);table.insert(made,seq)
    local middle=nil
    for _,kf in ipairs(seq:GetKeyframes()) do if kf.Time==.5 then middle=kf end end
    assert(middle,'marker frame not constructed')
    local pose=middle:FindFirstChild('Link',true)
    local _,angle=pose.CFrame:ToAxisAngle()
    assert(math.abs(angle-math.pi/4)<1e-5,'reduced-key interpolation incorrect at marker')
    assert(#middle:GetMarkers()==1,'marker missing')
    local temporary=game:GetService('KeyframeSequenceProvider'):RegisterKeyframeSequence(seq)
    assert(type(temporary)=='string' and #temporary>0,'temporary id not returned')
    return {motor=motor,constraint=constraint,bones=bones,native={registered=true,marker_interpolation_error=math.abs(angle-math.pi/4),fixture_parented=false}}
end,debug.traceback)
for _,instance in ipairs(made) do instance:Destroy() end
if not ok then error(value) end
return game:GetService('HttpService'):JSONEncode(value)
"""


async def main(studio_id):
    result = await studio_call(
        "execute_luau",
        dict(studio_id=studio_id, datamodel_type="Edit", code=operation_code({}, FIXTURE_CODE)),
        studio_id,
    )
    for key in ("motor", "constraint", "bones"):
        validate_rig(result[key])
    report = dict(
        status="passed",
        studio_id=studio_id,
        checks=[
            "Motor6D rest bases",
            "AnimationConstraint equivalent rest bases",
            "Bone hierarchy and bases",
            "native KeyframeSequence construction",
            "marker-only frame interpolation",
            "temporary playtest registration",
        ],
        evidence_scope="Unparented disposable fixtures; no place changes or gameplay playback",
        native=result["native"],
    )
    out = (
        Path(__file__).resolve().parents[1]
        / "exports"
        / "workbench-validation"
        / "studio-report.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--studio-id", required=True)
    asyncio.run(main(parser.parse_args().studio_id))
