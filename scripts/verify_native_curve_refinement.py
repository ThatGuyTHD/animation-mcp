"""Check native pose sampling without creating any character or geometry."""
import argparse
import asyncio
import json
from pathlib import Path
from animation_mcp.sessions import IMPLEMENTATION_HASH
from animation_mcp.studio_adapter import studio_call,operation_code
from verify_sequence_objects_protocol import write


CODE=r"""
local function q(c)
 local a,v=c:ToAxisAngle();local s=math.sin(v/2)
 return {a.X*s,a.Y*s,a.Z*s,math.cos(v/2)}
end
local function data(first,last,duration,markers)
 return {format='animmcp-keyframes/1',name='NativeCurveCheck',loop=false,priority='Action',
  hierarchy={},joints={'Probe'},keys={Probe={{t=0,p={0,0,0},q=q(first)},{t=duration,p={1,2,3},q=q(last)}}},
  markers=markers or {}}
end
local made={}
local ok,result=xpcall(function()
 local first=CFrame.Angles(.3,-.5,.2);local last=CFrame.Angles(-1.1,1.5,2.4)
 local seq=IO.buildSequence(data(first,last,2,{{t=.37,name='VFX',value='pulse'},{t=.37,name='VFX',value='pulse'}}))
 table.insert(made,seq)
 local frames=seq:GetKeyframes();table.sort(frames,function(a,b)return a.Time<b.Time end)
 local angleMax,errorMax,positionMax,markers=0,0,0,0
 local previous=nil
 for _,frame in ipairs(frames) do
  local pose=frame:FindFirstChild('Probe');local expected=first:Lerp(CFrame.new(1,2,3)*last,frame.Time/2)
  local _,error=(expected:Inverse()*pose.CFrame):ToAxisAngle()
  errorMax=math.max(errorMax,math.abs(error));positionMax=math.max(positionMax,(expected.Position-pose.CFrame.Position).Magnitude)
  if previous then local _,a=(previous:Inverse()*pose.CFrame):ToAxisAngle();angleMax=math.max(angleMax,math.abs(a)) end
  previous=pose.CFrame;markers+=#frame:GetMarkers()
 end
 assert(frames[1].Time==0 and frames[#frames].Time==2 and markers==2)
 assert(angleMax<=math.rad(8)+1e-5 and errorMax<1e-5 and positionMax<1e-5)
 local static=data(first,first,20);static.keys.Probe[2].p={0,0,0}
 local hold=IO.buildSequence(static);table.insert(made,hold);assert(#hold:GetKeyframes()==2,'A static hold became dense')
 local opposite=data(first,first,20);opposite.keys.Probe[2].p={0,0,0}
 for i,v in ipairs(opposite.keys.Probe[2].q) do opposite.keys.Probe[2].q[i]=-v end
 local same=IO.buildSequence(opposite);table.insert(made,same);assert(#same:GetKeyframes()==2,'Antipodal quaternions are the same pose')
 return {status='passed',moving_keyframes=#frames,maximum_interval_angle_deg=math.deg(angleMax),
  maximum_curve_angle_error_deg=math.deg(errorMax),maximum_position_error=positionMax,
  duplicate_markers=markers,duration=frames[#frames].Time,static_keyframes=#hold:GetKeyframes(),antipodal_keyframes=#same:GetKeyframes()}
end,debug.traceback)
for _,value in ipairs(made) do value:Destroy() end
if not ok then error(result) end
return game:GetService('HttpService'):JSONEncode(result)
"""


async def main(args):
    report=await studio_call('execute_luau',dict(studio_id=args.studio_id,datamodel_type='Server',code=operation_code({},CODE)),args.studio_id)
    assert report['status']=='passed'
    report.update(implementation_hash=IMPLEMENTATION_HASH,studio_id=args.studio_id,
        scope='Unparented KeyframeSequence/Pose objects only; sampled curve, static holds, antipodal quaternions and duplicate cues')
    write(args.output,report);print(json.dumps(report,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--studio-id',required=True);p.add_argument('--output',type=Path,required=True)
    asyncio.run(main(p.parse_args()))
