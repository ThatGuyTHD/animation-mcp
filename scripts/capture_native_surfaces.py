"""Read original MeshPart geometry from the owned lab; never synthesize model shapes."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid

from animation_mcp.studio_adapter import literal, studio_call


CAPTURE = r'''
assert(game.PlaceId==126793210818305,'Expected Animation MCP Testing Place')
local lab=workspace:FindFirstChild('AnimMCPQualityLab')
assert(lab and lab:GetAttribute('Owner')=='Animation MCP quality validation','Expected owned lab')
local part=lab.R15:FindFirstChild(DATA.part)
assert(part and part:IsA('MeshPart'),'Expected existing MeshPart')
local loaded,mesh=pcall(function()
    return game:GetService('AssetService'):CreateEditableMeshAsync(part.MeshContent,{FixedSize=true})
end)
if not loaded or not mesh then
    return game:GetService('HttpService'):JSONEncode({status='unavailable',part=part.Name,mesh_id=part.MeshId,
        reason=loaded and 'EditableMesh allocation failed' or tostring(mesh)})
end
local ok,result=xpcall(function()
    local vertices,faces,ids={}, {}, {}
    local scale=part.Size/part.MeshSize
    for index,id in ipairs(mesh:GetVertices()) do
        ids[id]=index-1
        local p=mesh:GetPosition(id)*scale
        table.insert(vertices,{p.X,p.Y,p.Z})
    end
    for _,id in ipairs(mesh:GetFaces()) do
        local fv,fn,fu=mesh:GetFaceVertices(id),mesh:GetFaceNormals(id),mesh:GetFaceUVs(id)
        local row={vertices={},normals={},uvs={}}
        for i,vertex in ipairs(fv) do
            table.insert(row.vertices,ids[vertex])
            local n=mesh:GetNormal(fn[i])/scale
            if n.Magnitude>0 then n=n.Unit end
            local uv=mesh:GetUV(fu[i])
            table.insert(row.normals,{n.X,n.Y,n.Z});table.insert(row.uvs,{uv.X,uv.Y})
        end
        table.insert(faces,row)
    end
    local p=part:GetPivot()
    return {name=part.Name,mesh_id=part.MeshId,texture_id=part.TextureID,vertices=vertices,faces=faces,
        size={part.Size.X,part.Size.Y,part.Size.Z},mesh_size={part.MeshSize.X,part.MeshSize.Y,part.MeshSize.Z},
        color={part.Color.R,part.Color.G,part.Color.B},material=part.Material.Name,
        coordinate_space='MeshPart local center; native Size/MeshSize applied; normals inverse-transpose scaled',
        mesh_geometry='Existing source topology and vertex attributes copied through EditableMesh; no edits'}
end,debug.traceback)
mesh:Destroy()
assert(ok,result)
local encoded=game:GetService('HttpService'):JSONEncode(result)
local record=Instance.new('Folder');record.Name=DATA.record;record:SetAttribute('Owner','Animation MCP surface transfer')
record.Parent=game:GetService('ServerStorage')
local count=0
-- Mesh IDs and numerical geometry are ASCII, so these byte boundaries are UTF-8 safe.
for first=1,#encoded,50000 do
    count+=1
    local chunk=Instance.new('StringValue');chunk.Name=tostring(count)
    chunk.Value=encoded:sub(first,first+49999);chunk.Parent=record
end
return game:GetService('HttpService'):JSONEncode({record=record.Name,chunks=count,bytes=#encoded,
    vertices=#result.vertices,faces=#result.faces,mesh_id=result.mesh_id})
'''


async def main(studio_id, output, skip=()):
    output.mkdir(parents=True,exist_ok=False)
    async def call(code):
        return await studio_call('execute_luau',dict(studio_id=studio_id,datamodel_type='Edit',code=code),studio_id)
    names=await call(r'''
assert(game.PlaceId==126793210818305,'Expected Animation MCP Testing Place')
local lab=workspace:FindFirstChild('AnimMCPQualityLab')
assert(lab and lab:GetAttribute('Owner')=='Animation MCP quality validation','Expected owned lab')
local result={}
for _,p in ipairs(lab.R15:GetChildren()) do if p:IsA('MeshPart') then table.insert(result,p.Name) end end
table.sort(result)
return game:GetService('HttpService'):JSONEncode(result)
''')
    records=[];unavailable=[]
    for name in names:
        if name in skip:
            unavailable.append(dict(name=name,reason='Skipped after an earlier AssetService permission rejection; not retried'))
            continue
        args=dict(part=name,record='AnimMCPSurface_'+uuid.uuid4().hex)
        header=await call('local DATA=game:GetService("HttpService"):JSONDecode('+literal(args)+')\n'+CAPTURE)
        (output/(name+'_transfer.json')).write_text(json.dumps(header,indent=2),encoding='utf-8')
        if header.get('status')=='unavailable':
            unavailable.append(header);print(json.dumps(header),flush=True);continue
        chunks=[]
        for index in range(1,header['chunks']+1):
            code=('local p=game:GetService("HttpService"):JSONDecode('+literal(dict(record=header['record'],index=str(index)))+')\n'
                  'local r=game:GetService("ServerStorage"):FindFirstChild(p.record)\n'
                  'assert(r and r:GetAttribute("Owner")=="Animation MCP surface transfer")\n'
                  'return game:GetService("HttpService"):JSONEncode({chunk=r[p.index].Value})')
            chunks.append((await call(code))['chunk'])
        encoded=''.join(chunks)
        assert len(encoded.encode('utf-8'))==header['bytes']
        data=json.loads(encoded)
        assert data['name']==name and len(data['vertices'])==header['vertices'] and len(data['faces'])==header['faces']
        file=output/(name+'.json')
        file.write_text(json.dumps(data,separators=(',',':')),encoding='utf-8')
        await call('local name=game:GetService("HttpService"):JSONDecode('+literal(header['record'])+')\n'
                   'local r=game:GetService("ServerStorage"):FindFirstChild(name)\n'
                   'assert(r and r:GetAttribute("Owner")=="Animation MCP surface transfer")\nr:Destroy()\nreturn true')
        records.append(dict(name=name,file=str(file),sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                            mesh_id=data['mesh_id'],vertices=header['vertices'],faces=header['faces']))
        print(json.dumps({k:records[-1][k] for k in ('name','vertices','faces')}),flush=True)
    manifest=dict(status='partial' if unavailable else 'complete',recorded_at=datetime.now(timezone.utc).isoformat(),studio_id=studio_id,
                  place_id=126793210818305,source_model='Workspace.AnimMCPQualityLab.R15',parts=records,
                  unavailable=unavailable,
                  source='Existing Roblox avatar MeshPart assets loaded by the Studio factory',
                  limitations=['Static source geometry; internal facial or skinned deformation not captured.',
                               'Roblox platform assets; this capture does not establish redistribution rights.',
                               'Textures are identified but not captured. Native engine rendering remains separate evidence.'])
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=manifest['status'],parts=len(records),unavailable=unavailable,output=str(output))))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--studio-id',required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--skip',nargs='*',default=[])
    args=parser.parse_args();asyncio.run(main(args.studio_id,args.output.resolve(),args.skip))
