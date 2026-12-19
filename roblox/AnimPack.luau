--!strict
-- AnimPack: play the clips of an Animation MCP pack by name.
--
--   local Pack = require(ReplicatedStorage.M1Pack.AnimPack)
--   local anims = Pack.load(character)                 -- loads every clip on the character's Animator
--   local track = anims:play("M1_1_Jab")               -- { fade = 0.05, speed = 1, weight = 1 } optional
--   anims:onHit("M1_1_Jab", function(hit)              -- where to put the hitbox and the effects, in the world:
--       spark(hit.cframe)                              --   where it lands, looking the way the blow goes
--       if hit.slash then crescent(hit.slash) end      --   a cut: a flat crescent in its XZ plane lies in the swing
--   end)
--   anims:onMarker("M1_1_Jab", "Hit", function() ... end)
--   task.wait(Pack.info.M1_1_Jab.hit)                  -- seconds from the start to the first Hit marker
--   anims:stop("M1_1_Jab", 0.1)   anims:stopAll(0.1, { keep = track })
--   anims:locomotion({ idle = "Idle", walk = "Walk", run = "Run" })   -- replaces the default Animate script
--
-- Pack.info[name] comes from the Manifest module beside this one: length, loop, priority, markers
-- (name -> list of seconds), hit (first Hit), hits (every Hit: time, part, and in HumanoidRootPart space
-- at, direction, and for a cut slash, radius and sweep), strike (the first one's arm, point and
-- direction), travelSpeed (studs per second a loop's feet treadmill at), travel (the path
-- of a dash, lunge or turn that the game makes: play moves the character along it, walls still stop it,
-- and the character ends where the animation does instead of snapping back. Play such a clip on the side
-- that owns the character: its player's client, or the server for an NPC. { travel = false } leaves it out).
--
-- Asset ids. A published game plays uploaded animations: put their ids in Manifest.assetIds (or call
-- Pack.setAssetIds). Without an id a clip is registered from the KeyframeSequence in Sequences, which
-- only works in Studio; in a live game that clip warns once and does not play.

local KeyframeSequenceProvider = game:GetService("KeyframeSequenceProvider")
local RunService = game:GetService("RunService")

local root = script.Parent :: Instance
local manifest = require(root:WaitForChild("Manifest")) :: any

export type Hit = {
	index: number,
	time: number, -- seconds from the clip's start
	part: string, -- the body part that lands it
	at: CFrame, -- where, looking the way the blow goes
	direction: Vector3,
	slash: CFrame?, -- the plane a cut swings in: -Z is the middle of it, +Y out of it
	radius: number?, -- how far out it reaches
	sweep: { number }?, -- from and to, degrees to the right of its middle
}
export type ClipInfo = {
	length: number,
	loop: boolean,
	priority: string,
	markers: { [string]: { number } },
	hit: number?,
	hits: { Hit },
	strike: { part: string, point: Vector3, direction: Vector3 }?,
	travelSpeed: number?,
	travel: { { number } }?, -- { seconds, right, forward, degrees turned right }
}

local function vector(v: { number }): Vector3
	return Vector3.new(v[1], v[2], v[3])
end

local function hitsOf(list: { any }?): { Hit }
	local hits: { Hit } = {}
	for index, hit in list or {} do
		local slash = hit.slash
		hits[index] = {
			index = index,
			time = hit.time,
			part = hit.part,
			at = CFrame.lookAlong(vector(hit.point), vector(hit.direction)),
			direction = vector(hit.direction),
			slash = if slash then CFrame.lookAlong(vector(slash.center), vector(slash.look), vector(slash.up)) else nil,
			radius = if slash then slash.radius else nil,
			sweep = if slash then slash.sweep else nil,
		}
	end
	return hits
end

local AnimPack = {}
AnimPack.name = manifest.name :: string
AnimPack.rig = manifest.rig :: string
AnimPack.info = {} :: { [string]: ClipInfo }
AnimPack.assetIds = table.clone(manifest.assetIds or {}) :: { [string]: number | string }

for name, clip in manifest.clips do
	local strike = clip.strike
	AnimPack.info[name] = {
		length = clip.length,
		loop = clip.loop,
		priority = clip.priority,
		markers = clip.markers or {},
		hit = clip.hit,
		hits = hitsOf(clip.hits),
		strike = if strike then {
			part = strike.part,
			point = vector(strike.point),
			direction = vector(strike.direction),
		} else nil,
		travelSpeed = clip.travelSpeed,
		travel = clip.travel,
	}
end

local animations: { [string]: Animation } = {}
local warned: { [string]: boolean } = {}

function AnimPack.setAssetIds(ids: { [string]: number | string })
	for name, id in ids do
		AnimPack.assetIds[name] = id
		animations[name] = nil
	end
end

local function contentId(id: number | string): string
	return if type(id) == "number" then "rbxassetid://" .. tostring(id) else id
end

-- The Animation instance for a clip: its uploaded asset, or in Studio a temporary id made from the
-- pack's KeyframeSequence.
function AnimPack.animation(name: string): Animation?
	local made = animations[name]
	if made then
		return made
	end
	if not AnimPack.info[name] then
		error(`AnimPack {AnimPack.name}: no clip named "{name}"`, 2)
	end
	local id = AnimPack.assetIds[name]
	local animationId: string? = nil
	if id and id ~= 0 and id ~= "" then
		animationId = contentId(id)
	elseif RunService:IsStudio() then
		local sequences = root:FindFirstChild("Sequences")
		local sequence = sequences and sequences:FindFirstChild(name)
		if sequence and sequence:IsA("KeyframeSequence") then
			animationId = KeyframeSequenceProvider:RegisterKeyframeSequence(sequence)
		end
	end
	if not animationId then
		if not warned[name] then
			warned[name] = true
			warn(`AnimPack {AnimPack.name}: "{name}" has no asset id, so it only plays in Studio. Upload it and set Manifest.assetIds.{name}.`)
		end
		return nil
	end
	local animation = Instance.new("Animation")
	animation.Name = name
	animation.AnimationId = animationId
	animations[name] = animation
	return animation
end

-- Seconds from a clip's start to the first marker of that name.
function AnimPack.time(name: string, marker: string): number?
	local info = AnimPack.info[name]
	local times = info and info.markers[marker]
	return times and times[1]
end

export type PlayOptions = { fade: number?, speed: number?, weight: number?, keep: AnimationTrack?, travel: boolean? }

local Player = {}
Player.__index = Player

local function animatorOf(target: Instance): Animator
	if target:IsA("Animator") then
		return target
	end
	local controller = if target:IsA("Humanoid") or target:IsA("AnimationController")
		then target
		else (target:FindFirstChildOfClass("Humanoid") or target:FindFirstChildOfClass("AnimationController"))
	assert(controller, "AnimPack.load needs an Animator, a Humanoid, or a character model")
	local animator = controller:FindFirstChildOfClass("Animator")
	if not animator then
		animator = Instance.new("Animator")
		animator.Parent = controller
	end
	return animator :: Animator
end

-- Load every clip of the pack (or just `names`) on an Animator, Humanoid or character.
function AnimPack.load(target: Instance, names: { string }?)
	local self = setmetatable({}, Player)
	self.animator = animatorOf(target)
	self.tracks = {} :: { [string]: AnimationTrack }
	self._locomotion = nil :: any
	self._stopCarry = nil :: (() -> ())?
	local list = names
	if not list then
		list = {}
		for name in AnimPack.info do
			table.insert(list :: { string }, name)
		end
	end
	for _, name in list :: { string } do
		self:track(name)
	end
	return self
end

function Player.track(self: any, name: string): AnimationTrack?
	local track = self.tracks[name]
	if track then
		return track
	end
	local animation = AnimPack.animation(name)
	if not animation then
		return nil
	end
	local info = AnimPack.info[name]
	track = self.animator:LoadAnimation(animation)
	local priority = (Enum.AnimationPriority :: any)[info.priority]
	if priority then
		track.Priority = priority
	end
	track.Looped = info.loop
	self.tracks[name] = track
	return track
end

function Player.play(self: any, name: string, options: PlayOptions?): AnimationTrack?
	local track = self:track(name)
	if not track then
		return nil
	end
	local o: PlayOptions = options or {}
	track:Play(o.fade or 0.1, o.weight or 1, o.speed or 1)
	if o.travel ~= false and AnimPack.info[name].travel then
		self:_carry(track, AnimPack.info[name].travel)
	end
	return track
end

-- Where a travel path is at a time: right, forward, degrees.
local function along(path: { { number } }, t: number): (number, number, number)
	local last = path[#path]
	if t >= last[1] then
		return last[2], last[3], last[4]
	end
	local a = path[1]
	for _, b in path do
		if t <= b[1] then
			local u = if b[1] > a[1] then (t - a[1]) / (b[1] - a[1]) else 1
			return a[2] + (b[2] - a[2]) * u, a[3] + (b[3] - a[3]) * u, a[4] + (b[4] - a[4]) * u
		end
		a = b
	end
	return last[2], last[3], last[4]
end

-- Move the character along a clip's path while it plays: by velocity, so it collides like anything else.
function Player._carry(self: any, track: AnimationTrack, path: { { number } })
	if self._stopCarry then
		self._stopCarry()
	end
	local humanoid = self.animator.Parent
	local body: BasePart? = humanoid and humanoid:IsA("Humanoid") and humanoid.RootPart or nil
	if not body then
		return
	end
	local look = body.CFrame.LookVector * Vector3.new(1, 0, 1)
	local start = CFrame.lookAlong(Vector3.zero, if look.Magnitude > 0.01 then look.Unit else Vector3.new(0, 0, -1))
	local attachment = Instance.new("Attachment")
	attachment.Name = "AnimPackTravel"
	attachment.Parent = body
	local push = Instance.new("LinearVelocity")
	push.Attachment0 = attachment
	push.RelativeTo = Enum.ActuatorRelativeTo.World
	push.VelocityConstraintMode = Enum.VelocityConstraintMode.Vector
	push.ForceLimitMode = Enum.ForceLimitMode.PerAxis
	push.MaxAxesForce = Vector3.new(1e7, 0, 1e7) -- gravity keeps the third axis
	push.VectorVelocity = Vector3.zero
	push.Parent = body
	local turns = false
	for _, point in path do
		turns = turns or math.abs(point[4] - path[1][4]) > 1
	end
	local aim: AlignOrientation? = nil
	local rotated = humanoid.AutoRotate
	if turns then
		local align = Instance.new("AlignOrientation")
		align.Mode = Enum.OrientationAlignmentMode.OneAttachment
		align.Attachment0 = attachment
		align.RigidityEnabled = true
		align.CFrame = start
		align.Parent = body
		aim = align
	end
	humanoid.AutoRotate = false

	local connections: { RBXScriptConnection } = {}
	local function stop()
		if self._stopCarry ~= stop then
			return
		end
		self._stopCarry = nil
		for _, connection in connections do
			connection:Disconnect()
		end
		push:Destroy()
		if aim then
			aim:Destroy()
		end
		attachment:Destroy()
		humanoid.AutoRotate = rotated
	end
	self._stopCarry = stop
	table.insert(connections, RunService.PreSimulation:Connect(function(dt: number)
		if not track.IsPlaying or not body.Parent then
			stop()
			return
		end
		local t = track.TimePosition
		local x0, z0 = along(path, t)
		local x1, z1, degrees = along(path, t + dt * track.Speed)
		push.VectorVelocity = start:VectorToWorldSpace(Vector3.new(x1 - x0, 0, z0 - z1)) / math.max(dt, 1 / 240)
		if aim then
			aim.CFrame = start * CFrame.Angles(0, -math.rad(degrees), 0)
		end
	end))
	table.insert(connections, track.Stopped:Connect(stop))
end

function Player.stop(self: any, name: string, fade: number?)
	local track = self.tracks[name]
	if track and track.IsPlaying then
		track:Stop(fade or 0.1)
	end
end

-- Stop every pack clip playing on this animator except options.keep.
function Player.stopAll(self: any, fade: number?, options: PlayOptions?)
	local keep = options and options.keep
	for _, track in self.tracks do
		if track ~= keep and track.IsPlaying then
			track:Stop(fade or 0.1)
		end
	end
end

function Player.isPlaying(self: any, name: string): boolean
	local track = self.tracks[name]
	return track ~= nil and track.IsPlaying
end

-- Call back every time a clip passes a marker (for example "Hit").
function Player.onMarker(self: any, name: string, marker: string, callback: (value: string) -> ()): RBXScriptConnection?
	local track = self:track(name)
	if not track then
		return nil
	end
	return track:GetMarkerReachedSignal(marker):Connect(callback)
end

export type WorldHit = { index: number, part: string, cframe: CFrame, direction: Vector3, slash: CFrame?, radius: number?, sweep: { number }? }

-- Call back on every hit of a clip with where it is in the world at that moment, so that hitboxes, effects and
-- knockback go the way the animation does.
function Player.onHit(self: any, name: string, callback: (hit: WorldHit) -> ()): RBXScriptConnection?
	local track = self:track(name)
	if not track then
		return nil
	end
	return track:GetMarkerReachedSignal("Hit"):Connect(function()
		local hit: Hit? = nil
		for _, one in AnimPack.info[name].hits do -- the one it has just reached
			if not hit or math.abs(one.time - track.TimePosition) < math.abs(hit.time - track.TimePosition) then
				hit = one
			end
		end
		local humanoid = self.animator.Parent
		local body: BasePart? = humanoid and humanoid:IsA("Humanoid") and humanoid.RootPart or nil
		if hit and body then
			local here = body.CFrame
			callback({
				index = hit.index,
				part = hit.part,
				cframe = here * hit.at,
				direction = here:VectorToWorldSpace(hit.direction),
				slash = if hit.slash then here * hit.slash else nil,
				radius = hit.radius,
				sweep = hit.sweep,
			})
		end
	end)
end

export type Locomotion = {
	idle: string?, walk: string?, run: string?, jump: string?, fall: string?,
	runAbove: number?, -- studs per second; faster than this plays run (default 14)
	fade: number?,
}

-- Drive idle / walk / run from the Humanoid's own movement and stop the default Animate script.
-- Walk and run play at (speed / the clip's travelSpeed), so the feet match the ground. Call on
-- the client that owns the character (animations a client plays on its own character replicate).
-- Returns a function that undoes it.
function Player.locomotion(self: any, clips: Locomotion): () -> ()
	if self._locomotion then
		self._locomotion()
	end
	local humanoid = self.animator.Parent
	assert(humanoid and humanoid:IsA("Humanoid"), "locomotion needs a Humanoid's Animator")
	local character = humanoid.Parent
	local animate = character and character:FindFirstChild("Animate")
	local wasDisabled = false
	if animate and animate:IsA("LocalScript") then
		wasDisabled = animate.Disabled
		animate.Disabled = true
		for _, track in self.animator:GetPlayingAnimationTracks() do
			local owned = false
			for _, mine in self.tracks do
				if mine == track then
					owned = true
					break
				end
			end
			if not owned then
				track:Stop(0.1)
			end
		end
	end
	local fade = clips.fade or 0.15
	local runAbove = clips.runAbove or 14
	local current: string? = nil
	local speed = 0
	local airborne = false

	local function show(name: string?, playbackSpeed: number)
		if name ~= current then
			if current then
				self:stop(current, fade)
			end
			current = name
			if name then
				self:play(name, { fade = fade, speed = playbackSpeed })
			end
		elseif name then
			local track = self.tracks[name]
			if track then
				track:AdjustSpeed(playbackSpeed)
			end
		end
	end

	local function update()
		if airborne then
			local name = if humanoid:GetState() == Enum.HumanoidStateType.Jumping then (clips.jump or clips.fall) else (clips.fall or clips.jump)
			show(name or clips.idle, 1)
			return
		end
		if speed < 0.5 then
			show(clips.idle, 1)
			return
		end
		local name = if speed > runAbove and clips.run then clips.run else (clips.walk or clips.run)
		local info = name and AnimPack.info[name]
		local travel = info and info.travelSpeed
		show(name, if travel and travel > 0.05 then speed / travel else 1)
	end

	local connections = {
		humanoid.Running:Connect(function(s: number)
			speed = s
			update()
		end),
		humanoid.StateChanged:Connect(function(_, new)
			airborne = new == Enum.HumanoidStateType.Jumping or new == Enum.HumanoidStateType.Freefall
			update()
		end),
	}
	speed = (humanoid.RootPart and (humanoid.RootPart.AssemblyLinearVelocity * Vector3.new(1, 0, 1)).Magnitude) or 0
	update()

	local function undo()
		for _, connection in connections do
			connection:Disconnect()
		end
		if current then
			self:stop(current, fade)
			current = nil
		end
		if animate and animate:IsA("LocalScript") then
			animate.Disabled = wasDisabled
		end
		self._locomotion = nil
	end
	self._locomotion = undo
	return undo
end

function Player.destroy(self: any)
	if self._locomotion then
		self._locomotion()
	end
	if self._stopCarry then
		self._stopCarry()
	end
	for _, track in self.tracks do
		track:Stop(0)
		track:Destroy()
	end
	table.clear(self.tracks)
end

return AnimPack
