-- AnimPack's travel (moving the character along a clip's own path) and hits, outside Roblox.
--   lune run scripts/test_anim_pack.luau
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")

local Vector3, RealCFrame = roblox.Vector3, roblox.CFrame
local passed, failed = 0, {} :: { string }

local function check(name: string, ok: boolean, detail: any?)
	if ok then
		passed += 1
	else
		table.insert(failed, name .. (if detail ~= nil then ": " .. tostring(detail) else ""))
	end
end

local function signal(): any
	local list: { any } = {}
	local s = {}
	function s.Connect(_: any, f: any)
		local connection: any = { Connected = true }
		function connection.Disconnect()
			connection.Connected = false
		end
		table.insert(list, { f = f, c = connection })
		return connection
	end
	function s.Fire(_: any, ...: any)
		for _, entry in table.clone(list) do
			if entry.c.Connected then
				entry.f(...)
			end
		end
	end
	return s
end

local made: { any } = {}
local function instance(class: string): any
	local object: any = { ClassName = class, alive = true }
	function object.Destroy(self: any)
		self.alive = false
	end
	table.insert(made, object)
	return object
end

local function living(class: string): any
	for _, object in made do
		if object.ClassName == class and object.alive then
			return object
		end
	end
	return nil
end

local enums = setmetatable({}, {
	__index = function(_, kind)
		return setmetatable({}, {
			__index = function(_, item)
				return kind .. "." .. item
			end,
		})
	end,
})
local step = signal()
local services = {
	RunService = {
		PreSimulation = step,
		IsStudio = function()
			return true
		end,
	},
	KeyframeSequenceProvider = {},
}
local manifest = {
	name = "Test",
	rig = "R6",
	assetIds = { Dash = 1, Still = 2, Cut = 3 },
	clips = {
		Cut = {
			length = 1,
			loop = false,
			priority = "Action",
			markers = { Hit = { 0.2, 0.6 } },
			hit = 0.2,
			hits = {
				{ time = 0.2, part = "Right Arm", point = { 0, 1, -3 }, direction = { 0, 0, -1 } },
				{
					time = 0.6,
					part = "Right Arm",
					point = { 0, 0, -5 },
					direction = { -1, 0, 0 },
					slash = { center = { 0, 0.5, -1 }, look = { 0, 0, -1 }, up = { 0, 1, 0 }, sweep = { 80, -80 }, radius = 5 },
				},
			},
		},
		Dash = { length = 1, loop = false, priority = "Action", markers = {}, travel = { { 0, 0, 0, 0 }, { 0.5, 0, 4, 90 }, { 1, 1, 4, 180 } } },
		Still = { length = 1, loop = false, priority = "Action", markers = {} },
	},
}
local environment = {
	game = {
		GetService = function(_: any, name: string)
			return (services :: any)[name]
		end,
	},
	script = {
		Parent = {
			WaitForChild = function(_: any, name: string)
				return name
			end,
		},
	},
	require = function()
		return manifest
	end,
	Instance = { new = instance },
	Enum = enums,
	Vector3 = Vector3,
	CFrame = setmetatable({
		lookAlong = function(at: any, direction: any, up: any)
			return if up then RealCFrame.lookAt(at, at + direction, up) else RealCFrame.lookAt(at, at + direction)
		end,
	}, {
		__index = function(_, key)
			return (RealCFrame :: any)[key]
		end,
	}),
	warn = function() end,
}

local AnimPack = luau.load(fs.readFile("roblox/AnimPack.luau"), { debugName = "AnimPack", environment = environment :: any })()

local tracks: { [string]: any } = {}
local function newTrack(): any
	local track: any = { TimePosition = 0, Speed = 1, IsPlaying = false, Stopped = signal(), markers = {} }
	function track.GetMarkerReachedSignal(self: any, name: string)
		self.markers[name] = self.markers[name] or signal()
		return self.markers[name]
	end
	function track.Play(self: any)
		self.IsPlaying, self.TimePosition = true, 0
	end
	function track.Stop(self: any)
		self.IsPlaying = false
		self.Stopped:Fire()
	end
	function track.Destroy() end
	return track
end

local body: any = { CFrame = RealCFrame.new(10, 3, 20) * RealCFrame.Angles(0, math.rad(90), 0), Parent = {} }
local humanoid: any = { RootPart = body, AutoRotate = true }
function humanoid.IsA(_: any, class: string)
	return class == "Humanoid"
end
local animator: any = { Parent = humanoid }
function animator.IsA(_: any, class: string)
	return class == "Animator"
end
function animator.LoadAnimation(_: any, animation: any)
	tracks[animation.Name] = newTrack()
	return tracks[animation.Name]
end

local player = AnimPack.load(animator)

-- a clip with no path moves nothing
player:play("Still")
check("a still clip pushes nothing", living("LinearVelocity") == nil)

-- one with a path carries the character along it, in the direction it faced when it began
local track = player:play("Dash")
local push, aim = living("LinearVelocity"), living("AlignOrientation")
check("a dash pushes", push ~= nil)
check("a turning dash turns", aim ~= nil)
check("the character does not steer during it", humanoid.AutoRotate == false)
local moved = Vector3.new(0, 0, 0)
local dt = 1 / 60
for _ = 1, 60 do
	step:Fire(dt)
	moved += push.VectorVelocity * dt
	track.TimePosition += dt
end
local start = RealCFrame.Angles(0, math.rad(90), 0)
local want = start:VectorToWorldSpace(Vector3.new(1, 0, -4))
check("it ends where the path ends", (moved - want).Magnitude < 0.05, tostring(moved) .. " not " .. tostring(want))
check("gravity is left alone", push.MaxAxesForce.Y == 0)
local facing = aim.CFrame:VectorToWorldSpace(Vector3.new(0, 0, -1))
local turned = (start * RealCFrame.Angles(0, -math.pi, 0)):VectorToWorldSpace(Vector3.new(0, 0, -1))
check("it ends facing where the path says", (facing - turned).Magnitude < 0.05, tostring(facing))

-- and lets go when it stops
track:Stop()
check("stopping lets go", living("LinearVelocity") == nil and living("AlignOrientation") == nil and living("Attachment") == nil)
check("and steering comes back", humanoid.AutoRotate == true)
step:Fire(dt)

-- starting another while one is going leaves only one push
player:play("Dash")
player:play("Dash")
local count = 0
for _, object in made do
	if object.ClassName == "LinearVelocity" and object.alive then
		count += 1
	end
end
check("only one push at a time", count == 1, count)
check("steering is remembered across both", (function()
	tracks.Dash:Stop()
	return humanoid.AutoRotate == true
end)())

-- unless the game moves it itself
player:play("Dash", { travel = false })
check("travel = false pushes nothing", living("LinearVelocity") == nil)

-- a hit says where it is in the world, wherever the character is and whichever way it faces
local got: any = nil
player:onHit("Cut", function(hit)
	got = hit
end)
local cut = player:play("Cut")
cut.TimePosition = 0.21
cut.markers.Hit:Fire("1")
check("a hit calls back", got ~= nil and got.index == 1)
local where = body.CFrame:PointToWorldSpace(Vector3.new(0, 1, -3))
check("where the animation lands it", got and (got.cframe.Position - where).Magnitude < 0.01, got and tostring(got.cframe.Position))
check("going the way it goes", got and (got.direction - body.CFrame:VectorToWorldSpace(Vector3.new(0, 0, -1))).Magnitude < 0.01)
check("a punch is no cut", got and got.slash == nil)
cut.TimePosition = 0.6
cut.markers.Hit:Fire("whatever it is called")
check("the second hit is the second", got and got.index == 2)
check("a cut has a plane", got and got.slash ~= nil and (got.slash.Position - body.CFrame:PointToWorldSpace(Vector3.new(0, 0.5, -1))).Magnitude < 0.01)
check("and a size", got and got.radius == 5 and got.sweep[1] == 80)

-- a character that is removed mid-dash does not leave it running
player:play("Dash")
body.Parent = nil
step:Fire(dt)
check("a removed character is let go", living("LinearVelocity") == nil)
player:destroy()

print(serde.encode("json", { passed = passed, failed = #failed, failures = failed }))
