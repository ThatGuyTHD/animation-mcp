"""Separate native interpolation from source-curve and floor errors."""
import argparse
import asyncio
from bisect import bisect_right
import copy
import json
from pathlib import Path
from animation_mcp import kinematics as K
from animation_mcp.curves import Curve
from animation_mcp.studio_adapter import studio_call,literal
from compare_native_payload import compare
from verify_sequence_objects_protocol import read,write


async def main(args):
    folder=args.case.resolve();profile=read(folder/'rig.json');receipt=read(folder/'receipt.json')
    animation=read(next((folder.parent/'exports').rglob(read(folder/'plan.json')['name']+'.anim.json')))
    landmarks={'arm_r':dict(joint=profile['chains']['arm_r']['effector'],offset=profile['chains']['arm_r'].get('effector_offset',[0,0,0]))}
    item=dict(label='case',profile=profile,landmarks=landmarks,animation=animation)
    times=sorted({key['t'] for keys in animation['keys'].values() for key in keys}|{m['t'] for m in animation['markers']})
    queries=[]
    for j,keys in animation['keys'].items():
        keys_times=[k['t'] for k in keys]
        for t in times:
            i=max(0,min(len(keys)-2,bisect_right(keys_times,t)-1));a,b=keys[i:i+2]
            u=max(0,min(1,(t-a['t'])/(b['t']-a['t'])))
            queries.append(dict(joint=j,t=t,a=a,b=b,u=u))
    nodes=copy.deepcopy(animation);nodes['keys']={j:[] for j in animation['keys']}
    for start in range(0,len(queries),48):
        data=queries[start:start+48]
        code="""
local rows=game:GetService('HttpService'):JSONDecode("""+literal(data)+""")
local result={}
local function cf(k) local p=k.p or {0,0,0};local q=k.q return CFrame.new(p[1],p[2],p[3],q[1],q[2],q[3],q[4]) end
for _,r in ipairs(rows) do
 local c=cf(r.a):Lerp(cf(r.b),r.u);local axis,angle=c:ToAxisAngle();local s=math.sin(angle/2)
 table.insert(result,{joint=r.joint,t=r.t,p={c.X,c.Y,c.Z},q={axis.X*s,axis.Y*s,axis.Z*s,math.cos(angle/2)}})
end
return game:GetService('HttpService'):JSONEncode(result)
"""
        result=await studio_call('execute_luau',dict(studio_id=args.studio_id,datamodel_type='Server',code=code),args.studio_id)
        assert isinstance(result,list) and len(result)==len(data)
        for row in result:nodes['keys'][row.pop('joint')].append(row)
    outcomes={'direct_export_slerp':compare([item],{'case':receipt})['case']}
    union_item={**item,'animation':nodes}
    outcomes['native_materialized_nodes_slerp']=compare([union_item],{'case':receipt})['case']
    original=Curve.sample
    def nlerp(self,t):
        if not self.rotation or not self.keys or t<=self.times[0] or t>=self.times[-1]:return original(self,t)
        i=bisect_right(self.times,t)-1;a,b=self.keys[i],self.keys[i+1]
        u=(t-a[0])/(b[0]-a[0]);qa,qb=a[1],b[1]
        if sum(x*y for x,y in zip(qa,qb))<0:qb=tuple(-x for x in qb)
        return K.qnorm(tuple(x+(y-x)*u for x,y in zip(qa,qb)))
    Curve.sample=nlerp
    try:
        outcomes['native_materialized_nodes_nlerp']=compare([union_item],{'case':receipt})['case']
        outcomes['direct_export_nlerp']=compare([item],{'case':receipt})['case']
    finally:Curve.sample=original
    write(args.output,dict(outcomes=outcomes,native_materialized_nodes=nodes,scope='Direct CFrame:Lerp union keys from current Studio; interpolation hypotheses compared with the preserved runtime receipt'))
    print(json.dumps(outcomes,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--case',type=Path,required=True);p.add_argument('--studio-id',required=True);p.add_argument('--output',type=Path,required=True)
    asyncio.run(main(p.parse_args()))
