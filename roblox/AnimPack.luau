--!strict
-- AnimPack: play the clips of an Animation MCP pack by name.
--
--   local Pack = require(ReplicatedStorage.M1Pack.AnimPack)
--   local anims = Pack.load(character)                 -- loads every clip on the character's Animator
--   local track = anims:play("M1_1_Jab")               -- { fade = 0.05, speed = 1, weight = 1 } optional
--   anims:onMarker("M1_1_Jab", "Hit", function() ... end)
--   task.wait(Pack.info.M1_1_Jab.hit)                  -- seconds from the start to the first Hit marker
--   anims:stop("M1_1_Jab", 0.1)   anims:stopAll(0.1, { keep = track })
--   anims:locomotion({ idle = "Idle", walk = "Walk", run = "Run" })   -- replaces the default Animate script
--
-- Pack.info[name] comes from the Manifest module beside this one: length, loop, priority, markers
-- (name -> list of seconds), hit (first Hit), strike (which arm, where and which way at the hit, in
-- HumanoidRootPart space), travelSpeed (studs per second a loop's feet treadmill at).
--
-- Asset ids. A published game plays uploaded animations: put their ids in Manifest.assetIds (or call
-- Pack.setAssetIds). Without an id a clip is registered from the KeyframeSequence in Sequences, which
-- only works in Studio; in a live game that clip warns once and does not play.

local KeyframeSequenceProvider = game:GetService("KeyframeSequenceProvider")
local RunService = game:GetService("RunService")

local root = script.Parent :: Instance
local manifest = require(root:WaitForChild("Manifest")) :: any

export type ClipInfo = {
	length: number,
	loop: boolean,
	priority: string,
	markers: { [string]: { number } },
	hit: number?,
	strike: { part: string, point: Vector3, direction: Vector3 }?,
	travelSpeed: number?,
}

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
		strike = if strike then {
			part = strike.part,
			point = Vector3.new(strike.point[1], strike.point[2], strike.point[3]),
			direction = Vector3.new(strike.direction[1], strike.direction[2], strike.direction[3]),
		} else nil,
		travelSpeed = clip.travelSpeed,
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

export type PlayOptions = { fade: number?, speed: number?, weight: number?, keep: AnimationTrack? }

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
	return track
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
	for _, track in self.tracks do
		track:Stop(0)
		track:Destroy()
	end
	table.clear(self.tracks)
end

return AnimPack
