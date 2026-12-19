-- Run from the repository root using lune run scripts/test_performance.luau
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local r = require("@lune/roblox")
local source = fs.readFile("roblox/Performance.luau")
local P = luau.load("local CFrame = require('@lune/roblox').CFrame\n"..source)()
local C = r.CFrame.new
local function row(x,y)
    return {x,y,0,0,0,0,1}
end
local poses={}
for f=0,6 do table.insert(poses,row(f,0)) end
local s={schema="animmcp-performance/1",fps=10,last=6,endMarker="End",
    bones={{name="Chest",parent="",bind=row(0,1),frames=poses}},
    hooks={palm={joint="Chest",cf=row(0,2)}},
    events={
        {name="Sound",id="a",frame=0,hook="palm"},
        {name="A",id="b",frame=1,finish=3,hook="palm"},
        {name="B",id="c",frame=3,finish=6,hook="Chest"},
        {name="Sound",id="d",frame=6,hook="palm"}
    }}
local p=P.new(s,function(f,cycle) return C(cycle*10,f,0) end)
local observed={}
local unsub=p:On("*",function(c)
    if c.phase~="sample" then
        table.insert(observed,c.event.name.."/"..c.phase.."/"..c.reason)
    end
    assert(math.abs(c.position.X-(10*c.cycle+c.frame))<.00001)
end)
p:Advance(4)
assert(table.concat(observed,",")=="Sound/pulse/play,A/enter/play,A/exit/play,B/enter/play")
p:Advance(4)
assert(#observed==4)
p:Seek(2)
assert(observed[5]=="B/exit/seek" and observed[6]=="A/enter/seek")
p:Seek(3)
assert(p.active.c and not p.active.b)
assert(math.abs(p:At("palm",2.5).Y-4.5)<.00001)
local parts,joints=p:Pose(2.5)
assert(math.abs(parts.Chest.Y-3.5)<.00001 and math.abs(joints.Chest.Y-2.5)<.00001)
local count=0
p:On("Sound",function(c) count+=1 end)
p:Advance(0,3)
assert(count==6 and p.cycle==3)
p:Advance(4,3)
p:Destroy()
assert(observed[#observed]=="B/exit/cancel" and not next(p.active))
assert(#p.errors==0)
unsub()
local function signal()
    local obj={}
    function obj:Connect(fn)
        obj.fn=fn
        return {Disconnect=function() obj.fn=nil end}
    end
    function obj:fire() if obj.fn then obj.fn() end end
    return obj
end
local beat,stop,wrap,last=signal(),signal(),signal(),signal()
local track={TimePosition=0,Speed=1,IsPlaying=false,Looped=true,DidLoop=wrap,Stopped=stop,
    GetMarkerReachedSignal=function(_,name) assert(name=="End") return last end}
local pl=P.new(s):BindTrack(track,beat)
local pulse=0
pl:On("Sound",function() pulse+=1 end)
track.IsPlaying=true
track.TimePosition=.5 beat:fire()
assert(pulse==1 and pl.frame==5)
track.TimePosition=.01 beat:fire()
wrap:fire() beat:fire()
assert(pl.cycle==1 and pulse==3)
wrap:fire() wrap:fire()
track.TimePosition=.21 beat:fire()
assert(pl.cycle==3 and pulse==7)
pl:Seek(4)
assert(track.TimePosition==.4)
track.Speed=-1 track.TimePosition=.2 beat:fire()
assert(pl.frame==2 and pl.active.b and pulse==7)
track.Speed=1 track.Looped=false last:fire()
assert(pulse==8)
stop:fire()
assert(pl.closed and not beat.fn and not stop.fn and not wrap.fn and not last.fn)
print("Passed ordered edges, fractional FK, historical origin, repeats, seeks, reverse, skipped cycles, end marker and cleanup")
