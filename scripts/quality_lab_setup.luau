-- Run with the repository's AnimationIO module supplied as local IO.
assert(game.PlaceId==126793210818305,'Expected Animation MCP Testing Place')
local existing=workspace:FindFirstChild('AnimMCPQualityLab')
assert(not existing,'Quality lab already exists; inspect it before creating another')
local folder=Instance.new('Folder')
folder.Name='AnimMCPQualityLab'
folder:SetAttribute('Owner','Animation MCP quality validation')
local rigs={}
local made={folder}
local ok,result=xpcall(function()
    for _,entry in ipairs({{'R6',-5},{'R15',5}}) do
        local description=Instance.new('HumanoidDescription')
        local model=game:GetService('Players'):CreateHumanoidModelFromDescriptionAsync(description,Enum.HumanoidRigType[entry[1]])
        description:Destroy()
        table.insert(made,model)
        model.Name=entry[1]
        model.PrimaryPart=model:FindFirstChild('HumanoidRootPart')
        model:PivotTo(CFrame.new(entry[2],0,0))
        local box,size=model:GetBoundingBox()
        model:PivotTo(model:GetPivot()+Vector3.new(0,-box.Position.Y+size.Y/2,0))
        for _,part in ipairs(model:GetDescendants()) do
            if part:IsA('BasePart') then part.CanCollide=false;part.Anchored=part==model.PrimaryPart end
            if part:IsA('Script') or part:IsA('LocalScript') then part:Destroy() end
        end
        model.Humanoid.DisplayDistanceType=Enum.HumanoidDisplayDistanceType.None
        model.Parent=folder
        local profile=IO.inspectRig(model,'measured_'..string.lower(entry[1]))
        local box2,size2=model:GetBoundingBox()
        profile.ground_y=model:GetPivot():PointToObjectSpace(Vector3.new(box2.Position.X,box2.Position.Y-size2.Y/2,box2.Position.Z)).Y
        rigs[entry[1]]=profile
    end
    folder.Parent=workspace
    return {place_id=game.PlaceId,folder=folder:GetFullName(),rigs=rigs}
end,debug.traceback)
if not ok then for _,i in ipairs(made) do i:Destroy() end;error(result) end
return game:GetService('HttpService'):JSONEncode(result)
