-- Finds avatar packs. Every pack made by the VRoid Avatar Builder is a normal mod
-- whose folder contains Mods/<Folder>/VRoidAvatar.json describing the avatar.

VRA.Avatars = VRA.Avatars or {}
VRA.AvatarOrder = VRA.AvatarOrder or {}

local function validate(desc, source)
    if type(desc) ~= "table" or desc.Format ~= 1 or type(desc.Id) ~= "string" then
        VRA.Warn("Ignoring invalid avatar descriptor " .. source)
        return false
    end
    desc.OptionalParts = desc.OptionalParts or {}
    desc.Combos = desc.Combos or {}
    desc.Expressions = desc.Expressions or {}
    desc.Name = desc.Name or desc.Id
    return true
end

function VRA.ScanAvatars()
    VRA.Avatars = {}
    VRA.AvatarOrder = {}
    local ok, order = pcall(Ext.Mod.GetLoadOrder)
    if not ok or order == nil then return end
    for _, uuid in ipairs(order) do
        local mod = Ext.Mod.GetMod(uuid)
        local dir = mod and mod.Info and mod.Info.Directory
        if dir and dir ~= "" then
            local path = "Mods/" .. dir .. "/VRoidAvatar.json"
            local desc = VRA.LoadJson(path, "data")
            if desc and validate(desc, path) then
                desc.SourceMod = uuid
                if VRA.Avatars[desc.Id] == nil then
                    table.insert(VRA.AvatarOrder, desc.Id)
                end
                VRA.Avatars[desc.Id] = desc
            end
        end
    end
    VRA.Log("Found " .. #VRA.AvatarOrder .. " avatar pack(s)")
end

function VRA.GetAvatar(id)
    if id == nil then return nil end
    if next(VRA.Avatars) == nil then VRA.ScanAvatars() end
    return VRA.Avatars[id]
end

-- Pick the pre-built visual combination for a part-visibility mask. If the exact
-- combination was not built, use the closest one (fewest differing parts).
function VRA.FindCombo(avatar, mask)
    local exact = avatar.Combos[tostring(mask)]
    if exact then return exact, mask end
    local best, bestMask, bestDist = nil, nil, math.huge
    for key, combo in pairs(avatar.Combos) do
        local m = tonumber(key)
        if m then
            local x, d = m ~ mask, 0
            while x ~= 0 do d = d + (x & 1); x = x >> 1 end
            if d < bestDist then best, bestMask, bestDist = combo, m, d end
        end
    end
    return best, bestMask
end

Ext.Events.SessionLoaded:Subscribe(function() VRA.ScanAvatars() end)
