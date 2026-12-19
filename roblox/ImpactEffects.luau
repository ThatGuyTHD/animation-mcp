--!nocheck
-- Seekable, pooled effects. The authored event defines the lifetime. No task.delay or wall-clock tweens.
local Effects={}
local V,C,A=Vector3.new,CFrame.new,CFrame.Angles
local rgb=Color3.fromRGB
local pi=math.pi
local neon=Enum.Material.Neon
local slate=Enum.Material.Slate
local function mix(a,b,u) return a+(b-a)*u end
local function sat(u) return math.clamp(u,0,1) end
local function hash(n) return (math.sin(n*413.27+31.8)*45861.47)%1 end
local function radial(a,r,y) return V(math.sin(a)*r,y,math.cos(a)*r) end

function Effects.new(player,container,options)
    options=options or {}
    local folder=Instance.new("Folder")
    folder.Name="MotionEffects"
    folder.Parent=container
    local pools,live,sounds={},{},{}
    local self={folder=folder, enabled=true, audio=options.audio~=false, shake=CFrame.identity, count=0, sounds=0}
    local bright=options.color or rgb(255,119,43)
    local rim=options.rim or rgb(255,222,140)
    local hot=options.core or rgb(255,249,205)
    local dark=options.stone or rgb(65,63,76)
    local poolIndex={}
    local glow=Instance.new("Part")
    glow.Name="Emitter"
    glow.Size=V(.04,.04,.04) glow.Anchored=true glow.CanCollide=false glow.CanQuery=false glow.CanTouch=false glow.Transparency=1
    glow.Parent=folder
    local light=Instance.new("PointLight")
    light.Color=bright light.Range=12 light.Brightness=0 light.Parent=glow

    local function draw(kind,cf,size,col,alpha,material)
        alpha=sat(alpha or 0)
        if alpha>.996 then return end
        local list=pools[kind]
        if not list then list={} pools[kind]=list end
        local n=(poolIndex[kind] or 0)+1
        poolIndex[kind]=n
        local b=list[n]
        if not b then
            b=Instance.new(kind=="wedge" and "WedgePart" or "Part")
            b.Name=kind b.Anchored=true b.CanQuery=false b.CanTouch=false b.CanCollide=false b.CastShadow=false
            if kind=="orb" then b.Shape=Enum.PartType.Ball end
            b.Parent=folder
            list[n]=b
        end
        b.Material=material or neon b.Size=size b.CFrame=cf b.Color=col b.Transparency=alpha
        self.count+=1
    end
    local function line(p,q,w,col,t,h)
        local d=(q-p).Magnitude
        if d<.004 or w<.002 then return end
        draw("ray",CFrame.lookAt((p+q)*.5,q),V(w,h or w,d+.01),col,t)
    end
    local function dot(p,r,col,t) draw("orb",C(p),V(r,r,r),col,t) end
    local function ring(p,r,w,col,t,theta,span,plane,n)
        local prior
        n=n or 32
        plane=plane or CFrame.identity
        for i=0,n do
            local a=theta+span*i/n
            local point=p+plane:VectorToWorldSpace(radial(a,r,0))
            if prior then line(prior,point,w,col,t) end
            prior=point
        end
    end
    local function star(at,r,t,seed)
        dot(at,.38*r,hot,t)
        for i=0,3 do
            local q=at+A(0,seed,.5*pi*i+.38):VectorToWorldSpace(V(0,r*(i%2==0 and 1 or .48),0))
            line(at,q,.046*r,hot,t)
        end
    end
    local function lightAt(p,power)
        if power>light.Brightness then glow.Position=p light.Brightness=power end
    end
    local function floorAt(ctx)
        local p=ctx.start.Position
        local y=options.floor or (player:Base(ctx.event.frame).Position.Y+player.score.floor)
        return V(p.X,y+.041,p.Z)
    end
    local function burst(ctx,u,small)
        local p=floorAt(ctx)
        local k=small and (ctx.data.size or .5) or (ctx.data.power or 1)
        local wave=1-(1-u)^3
        local t=sat(u*1.26)
        lightAt(p+V(0,1,0),k*6*(1-u)^4)
        local r=k*(.28+5.8*wave)
        ring(p,r,.024+.11*k*(1-u)^3,hot,t^.8,0,pi*2,nil,42)
        for j=0,2 do
            ring(p+V(0,.03,0),r*.84,.07*k*(1-u),bright,t,j*2.094+u,1.18,nil,10)
        end
        if not small then
            for i=1,10 do
                local a=pi*2*i/10+.15*hash(i)
                local at=p
                for j=1,4 do
                    local to=p+radial(a+(hash(i*5+j)-.5)*.32,math.min(r,j*(.67+hash(i)*.51)),.005)
                    if (to-p).Magnitude>(at-p).Magnitude+.01 then
                        line(at,to,.088*(1-u)*(1.2-j*.18),bright,t*.93)
                        at=to
                    end
                end
            end
        end
        for i=1,small and 12 or 40 do
            local seed=hash(i+23)
            local a=i*2.399+seed
            local x=sat(u/(.5+.48*hash(i+2)))
            local height=(.28+2.55*seed^2)*k*4*x*(1-x)
            local radius=k*(.39+(.9+hash(i)*3.6)*(1-(1-x)^2))
            local here=p+radial(a,radius,height)
            if i%3==0 then
                local size=(.08+.32*hash(i+1))*k*(1-sat((x-.82)/.18))
                draw("rock",C(here)*A(a+7*x,a,9*x),V(size*1.46,size,size*.75),dark,sat(x^6),slate)
            else
                local dir=radial(a,.5,(.5-x)*2.7).Unit
                line(here,here+dir*k*(.11+seed*.7)*(1-x),(.018+hash(i)*.042)*k,i%2==0 and rim or hot,x*x)
            end
        end
        if not small then
            for i=1,14 do
                local a=i*2.399
                local seed=hash(i)
                local here=p+radial(a,k*wave*(2+seed*2.6),(.15+.62*seed)*wave*k)
                local scale=k*(.28+seed*.56)*wave
                draw("orb",C(here),V(1.6,.74,1.25)*scale,dark,.42+.58*u,Enum.Material.SmoothPlastic)
            end
        end
    end

    local function wake(ctx,u)
        local f,e=ctx.frame,ctx.event
        local length=ctx.data.length or 9
        local w=ctx.data.width or .42
        local n=math.floor(length*2)
        local previous,edge
        for i=0,n do
            local a=i/n
            local f0=math.max(e.frame,f-length*a)
            local cf=player:At(e.hook,f0)
            local p=cf.Position
            local thick=w*(1-a)^.72*(1-sat((u-.78)/.22))
            local side=cf.RightVector*thick
            if previous then
                local blur=math.min(.96,.16+.72*a)
                line(previous,p,math.max(.004,thick*.74),bright,blur)
                line(previous,p,thick*.21,hot,a^.9)
                line(edge,p+side*.76,thick*.085,rim,blur)
            end
            previous=p edge=p+side*.76
        end
        dot(ctx.position.Position,.2*(1-u),hot,u*.7)
    end
    local function halo(ctx,u)
        local at=ctx.position.Position
        local span=math.sin(pi*u)^.55
        local plane=A(.35+u*1.7,.32,-.46-u)
        for i=1,3 do
            local radius=1.9+.41*i+.48*math.sin(pi*u)
            local angle=pi*2*i/3+u*4.9
            ring(at,radius,.066*span,i==1 and hot or bright,1-.93*span,angle,span*1.86,plane,23)
            ring(at,radius+.14,.028*span,rim,1-.79*span,angle-.07,span*1.21,plane,16)
            local head=at+plane:VectorToWorldSpace(radial(angle,radius,0))
            star(head,.78*span,1-span,1.5)
        end
        lightAt(at,2.6*span)
    end
    local function charge(ctx,u)
        local p=ctx.position.Position
        local intensity=math.sin(pi*u)^.6*(ctx.data.strength or 1)
        for i=1,14 do
            local a=2.399*i+u*2
            local d=(u*1.2+hash(i))%1
            local v=radial(a,.35+hash(i),hash(40+i)*2-1)
            line(p+v*d*1.35,p+v*(d+.18)*1.35,.039*intensity,i%2==0 and bright or rim,1-intensity*(1-d))
        end
        dot(p,.67*intensity,bright,.48)
        star(p,.7*intensity,1-intensity,1.1)
        lightAt(p,4*intensity)
    end
    local function echo(ctx,u)
        if not options.body then return end
        for i=1,ctx.data.count or 2 do
            local parts=player:Pose(math.max(ctx.event.frame,ctx.frame-2.65*i))
            local t=1-math.max(0,.23-.052*i)*math.sin(pi*u)
            for name,size in pairs(options.body) do
                if parts[name] then
                    draw("ghost",parts[name],size*.975,i==1 and bright or rim,t,Enum.Material.SmoothPlastic)
                end
            end
        end
    end
    local function audio(ctx)
        if not self.enabled or not self.audio or ctx.reason~="play" then return end
        local spec=(options.sounds or {})[ctx.data.clip]
        if not spec then return end
        local tone=sounds[ctx.event.id]
        if not tone then
            local point=Instance.new("Part")
            point.Name="SoundOrigin" point.Anchored=true point.Transparency=1 point.CanCollide=false point.CanTouch=false point.CanQuery=false
            point.Parent=folder
            tone=Instance.new("Sound")
            tone.SoundId=spec.id tone.Volume=spec.volume or .2 tone.PlaybackSpeed=spec.speed or 1 tone.Parent=point
            sounds[ctx.event.id]=tone
        end
        tone.Parent.Position=ctx.position.Position
        tone.TimePosition=0 tone:Play()
        self.sounds+=1
    end
    local disconnect=player:On("*",function(ctx)
        if ctx.phase=="sample" then live[ctx.event.id]=ctx end
        if ctx.phase=="exit" then live[ctx.event.id]=nil end
        if ctx.phase=="pulse" and ctx.event.name=="Sound" then audio(ctx) end
    end)
    function self:Draw()
        self.count=0
        self.shake=CFrame.identity
        light.Brightness=0
        table.clear(poolIndex)
        if self.enabled then
            for _,e in ipairs(player.score.events) do
                local ctx=live[e.id]
                if not ctx then continue end
                local u=ctx.progress
                if e.name=="Wake" then wake(ctx,u)
                elseif e.name=="Load" then charge(ctx,u)
                elseif e.name=="Footfall" then burst(ctx,u,true)
                elseif e.name=="Impact" then burst(ctx,u,false)
                elseif e.name=="Halo" then halo(ctx,u)
                elseif e.name=="Echo" then echo(ctx,u)
                elseif e.name=="Flash" then
                    local r=(1-u)^2
                    star(ctx.start.Position,3.4*r,u,.7)
                    ring(ctx.start.Position,.2+u*2.5,.08*r,hot,u,.2,pi*2,A(1.3,.1,-.7))
                    lightAt(ctx.start.Position,5*r)
                elseif e.name=="Camera" then
                    local a=(ctx.data.amplitude or .12)*(1-u)^2
                    self.shake=C(a*math.sin(27*u),a*math.cos(34*u),-.8*a)*A(.025*a,.04*a*math.cos(19*u),.19*a*math.sin(25*u))
                end
            end
        end
        for kind,list in pairs(pools) do
            for i=(poolIndex[kind] or 0)+1,#list do
                if list[i].Transparency~=1 then list[i].Transparency=1 end
            end
        end
    end
    function self:Mute()
        for _,sound in pairs(sounds) do sound:Stop() end
    end
    function self:Destroy() disconnect() folder:Destroy() end
    return self
end
return Effects
