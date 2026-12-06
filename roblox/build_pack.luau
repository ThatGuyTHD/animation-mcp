-- Build an animation pack as a Roblox model file, offline, with Lune:
--     lune run roblox/build_pack.luau <spec.json>
-- spec: { name, out, animations_dir?, manifest_source, runtime: {Name = path}, io_source, clips: [{name, anim_json}] }
-- Writes <out> (.rbxm): Folder <name> { AnimPack, Manifest (ModuleScripts), Sequences (KeyframeSequences) }
-- and, with animations_dir, one <clip>.rbxm per KeyframeSequence (the file Roblox takes as an Animation asset).
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")

local spec = serde.decode("json", fs.readFile(process.args[1]))

-- AnimationIO is written for Studio, where Instance, CFrame and Enum are globals.
local environment = setmetatable({
	Instance = roblox.Instance, CFrame = roblox.CFrame, Enum = roblox.Enum, Vector3 = roblox.Vector3,
	-- services are only touched by the Studio-side functions; buildSequence needs none
	game = { GetService = function() return {} end },
}, { __index = _G })
local IO = luau.load(fs.readFile(spec.io_source), { debugName = "AnimationIO", environment = environment })()

local pack = roblox.Instance.new("Folder")
pack.Name = spec.name

for name, path in spec.runtime do
	local module = roblox.Instance.new("ModuleScript")
	module.Name = name
	module.Source = fs.readFile(path)
	module.Parent = pack
end
local manifest = roblox.Instance.new("ModuleScript")
manifest.Name = "Manifest"
manifest.Source = fs.readFile(spec.manifest_source)
manifest.Parent = pack

local sequences = roblox.Instance.new("Folder")
sequences.Name = "Sequences"
sequences.Parent = pack

local built = {}
for _, clip in spec.clips do
	local data = serde.decode("json", fs.readFile(clip.anim_json))
	data.name = clip.name
	local sequence = IO.buildSequence(data)
	sequence.Name = clip.name
	local keyframes = 0
	for _, child in sequence:GetChildren() do
		if child.ClassName == "Keyframe" then keyframes += 1 end
	end
	table.insert(built, { name = clip.name, keyframes = keyframes })
	if spec.animations_dir then
		fs.writeFile(spec.animations_dir .. "/" .. clip.name .. ".rbxm", roblox.serializeModel({ sequence }))
	end
	sequence.Parent = sequences
end

fs.writeFile(spec.out, roblox.serializeModel({ pack }))
print(serde.encode("json", { out = spec.out, clips = built }))
