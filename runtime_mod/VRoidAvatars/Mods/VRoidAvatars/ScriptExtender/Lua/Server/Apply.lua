-- Server side: swapping a character's visual for an avatar combination.
--
-- Two independent methods are implemented. "Auto" tries them in order and asks
-- the client to confirm that the avatar meshes really appeared before settling.
--   CacheTemplate : gives the character a private copy of its root template
--                   (ServerCharacter:CreateCacheTemplate, SE v32+) and points its
--                   CharacterVisualResourceID at the avatar's character visual.
--                   AppearanceOverride is set so that character-creation head/hair
--                   visuals are dropped, then the visual is replicated.
--   VisualTemplate: switches GameObjectVisual.RootTemplateId to the avatar's
--                   visual-only root template and replicates it.

VRA.Apply = VRA.Apply or {}
VRA.Applied = VRA.Applied or {} -- [uuid] = { Avatar, Mask, Method, Original = {...} }
VRA.MethodOrder = { "CacheTemplate", "VisualTemplate" }

local NULL_GUID = "00000000-0000-0000-0000-000000000000"

local function getEntity(uuid)
    local e = Ext.Entity.Get(uuid)
    if e == nil then error("character " .. tostring(uuid) .. " not found") end
    return e
end

local function replicateVisual(e)
    -- Re-sending these components makes clients rebuild the character's visual.
    pcall(function() e:Replicate("GameObjectVisual") end)
    if e.AppearanceOverride then pcall(function() e:Replicate("AppearanceOverride") end) end
    pcall(function() e:Replicate("CharacterCreationAppearance") end)
end

local function saveOriginal(state, key, value)
    if state.Original[key] == nil then state.Original[key] = value == nil and false or value end
end

local function setAppearanceOverride(e, state)
    local hadOverride = e.AppearanceOverride ~= nil
    saveOriginal(state, "HadAppearanceOverride", hadOverride)
    if not hadOverride then
        e:CreateComponent("AppearanceOverride")
    elseif state.Original.OverrideVisuals == nil then
        local prev = {}
        for i, g in ipairs(e.AppearanceOverride.Visual.Visuals) do prev[i] = g end
        state.Original.OverrideVisuals = prev
    end
    -- An empty visual list removes character-creation heads, hair, beards and so on.
    e.AppearanceOverride.Visual.Visuals = {}
    e.AppearanceOverride.Visual.Elements = {}
end

local methods = {}

methods.CacheTemplate = {
    Apply = function(e, combo, avatar, state)
        local sc = e.ServerCharacter
        if sc == nil or sc.CreateCacheTemplate == nil then error("CreateCacheTemplate needs Script Extender v32 or newer") end
        if not combo.CharacterVisual then error("avatar has no character visual for this combination") end
        local tmpl = sc:CreateCacheTemplate()
        saveOriginal(state, "CharacterVisualResourceID", tmpl.CharacterVisualResourceID)
        tmpl.CharacterVisualResourceID = combo.CharacterVisual
        if VRA.Settings.HideGameEquipment then
            saveOriginal(state, "EquipmentRace", tmpl.EquipmentRace)
            tmpl.EquipmentRace = avatar.EquipmentRace or NULL_GUID
        end
        setAppearanceOverride(e, state)
        replicateVisual(e)
    end,
    Revert = function(e, state)
        local sc = e.ServerCharacter
        if sc and sc.CreateCacheTemplate then
            local tmpl = sc:CreateCacheTemplate()
            if state.Original.CharacterVisualResourceID then tmpl.CharacterVisualResourceID = state.Original.CharacterVisualResourceID end
            if state.Original.EquipmentRace then tmpl.EquipmentRace = state.Original.EquipmentRace end
        end
    end,
}

methods.VisualTemplate = {
    Apply = function(e, combo, _avatar, state)
        if not combo.Template then error("avatar has no visual template for this combination") end
        local gov = e.GameObjectVisual
        if gov == nil then error("character has no GameObjectVisual") end
        saveOriginal(state, "RootTemplateId", gov.RootTemplateId)
        gov.RootTemplateId = combo.Template
        setAppearanceOverride(e, state)
        replicateVisual(e)
    end,
    Revert = function(e, state)
        if state.Original.RootTemplateId and e.GameObjectVisual then
            e.GameObjectVisual.RootTemplateId = state.Original.RootTemplateId
        end
    end,
}

local function revertOverride(e, state)
    if state.Original.HadAppearanceOverride == false then
        pcall(function() e:RemoveComponent("AppearanceOverride") end)
    elseif state.Original.OverrideVisuals and e.AppearanceOverride then
        e.AppearanceOverride.Visual.Visuals = state.Original.OverrideVisuals
    end
end

-- Equipment state of a character, keyed by Osiris slot name.
function VRA.Apply.GetEquipped(uuid)
    local equipped = {}
    for _, slot in ipairs(VRA.Slots) do
        local ok, item = pcall(Osi.GetEquippedItem, uuid, slot)
        equipped[slot] = ok and item ~= nil and item ~= "" and item ~= NULL_GUID
    end
    return equipped
end

function VRA.Apply.MethodsToTry(state)
    local m = VRA.Settings.Method
    if m ~= nil and m ~= "Auto" and methods[m] then return { m } end
    if state and state.Method then
        -- keep the method that already worked first
        local list = { state.Method }
        for _, x in ipairs(VRA.MethodOrder) do if x ~= state.Method then list[#list + 1] = x end end
        return list
    end
    return VRA.MethodOrder
end

-- Apply (or refresh) the avatar on one character. Returns ok, message.
function VRA.Apply.Character(uuid, avatarId, methodIndex)
    uuid = VRA.Guid(uuid)
    local avatar = VRA.GetAvatar(avatarId)
    if avatar == nil then return false, "avatar '" .. tostring(avatarId) .. "' is not installed" end

    local state = VRA.Applied[uuid]
    if state and state.Avatar ~= avatarId then
        VRA.Apply.Revert(uuid)
        state = nil
    end
    state = state or { Avatar = avatarId, Original = {} }
    VRA.Applied[uuid] = state

    local rules = VRA.GetPartRules(avatarId)
    local mask = VRA.ComputeMask(avatar, rules, VRA.Apply.GetEquipped(uuid))
    local combo, usedMask = VRA.FindCombo(avatar, mask)
    if combo == nil then return false, "avatar pack has no visual combinations" end

    local order = VRA.Apply.MethodsToTry(state)
    local idx = methodIndex or 1
    local method = order[idx]
    if method == nil then return false, "every visual swap method failed" end

    local ok, err = pcall(function() methods[method].Apply(getEntity(uuid), combo, avatar, state) end)
    if not ok then
        VRA.Warn("Method " .. method .. " failed on " .. uuid .. ": " .. tostring(err))
        if idx < #order then return VRA.Apply.Character(uuid, avatarId, idx + 1) end
        return false, tostring(err)
    end

    state.Mask = usedMask
    state.Method = method
    state.MethodIndex = idx
    state.Token = (state.Token or 0) + 1
    VRA.Log("Applied avatar " .. avatar.Name .. " to " .. uuid .. " with " .. method .. " (parts mask " .. usedMask .. ")")
    if VRA.Server and VRA.Server.RequestVerify then VRA.Server.RequestVerify(uuid, state) end
    return true, method
end

function VRA.Apply.Revert(uuid)
    uuid = VRA.Guid(uuid)
    local state = VRA.Applied[uuid]
    if state == nil then return true end
    local ok, err = pcall(function()
        local e = getEntity(uuid)
        for _, m in pairs(methods) do pcall(m.Revert, e, state) end
        revertOverride(e, state)
        replicateVisual(e)
    end)
    VRA.Applied[uuid] = nil
    if not ok then VRA.Warn("Revert failed for " .. uuid .. ": " .. tostring(err)) end
    return ok
end

-- Called after the client reported that the avatar did not show up.
function VRA.Apply.TryNextMethod(uuid)
    local state = VRA.Applied[uuid]
    if state == nil then return end
    local order = VRA.Apply.MethodsToTry(nil)
    local nextIdx = (state.MethodIndex or 1) + 1
    if order[nextIdx] == nil then
        VRA.Warn("The avatar did not appear on " .. uuid .. " with any method. See the Diagnostics tab.")
        return
    end
    local e = Ext.Entity.Get(uuid)
    if e then pcall(methods[state.Method].Revert, e, state) end
    state.Method = nil
    VRA.Apply.Character(uuid, state.Avatar, nextIdx)
end
