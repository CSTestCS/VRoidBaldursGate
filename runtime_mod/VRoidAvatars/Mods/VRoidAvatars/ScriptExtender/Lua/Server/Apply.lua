-- Server side: putting an avatar on ONE character without changing the character.
--
-- The avatar pack defines its parts as character-creation appearance visuals (like
-- heads and hairstyles), each with a skeleton of its own that the engine drives from
-- the character's animated rig. Applying an avatar only edits the character's
-- AppearanceOverride list of such visuals (starting from its own look); the client
-- hides the character's remaining meshes. The character's template, visual template
-- and rig are never touched. Versions before 1.8 swapped templates; undoLegacy puts
-- those back from the values recorded at the time.
--
-- Original values are kept in a mod variable (stored in the save file), so an
-- avatar can be removed again after reloading.

VRA.Apply = VRA.Apply or {}
VRA.Applied = VRA.Applied or {} -- [uuid] = { Avatar, Mask, Method, MethodIndex, Token, Verified }
VRA.MethodOrder = { "Appearance" }

local NULL_GUID = "00000000-0000-0000-0000-000000000000"

Ext.Vars.RegisterModVariable(VRA.ModUUID, "Originals", { Server = true, Client = false, SyncToClient = false })

-- Originals[uuid] = { RootTemplateId, HadAppearanceOverride, OverrideVisuals,
--                     TemplateId, CharacterVisualResourceID, EquipmentRace }
local function originals()
    local vars = Ext.Vars.GetModVariables(VRA.ModUUID)
    return vars.Originals or {}
end

local function storeOriginals(all)
    Ext.Vars.GetModVariables(VRA.ModUUID).Originals = all -- reassign so it is persisted
end

local function getOriginal(uuid)
    return originals()[uuid] or {}
end

local function setOriginal(uuid, key, value)
    local all = originals()
    local o = all[uuid] or {}
    if o[key] == nil then
        o[key] = value == nil and false or value
        all[uuid] = o
        storeOriginals(all)
    end
end

-- The method that showed the avatar on this character, remembered across loads.
function VRA.Apply.RememberMethod(uuid, method)
    local all = originals()
    local o = all[uuid] or {}
    o.LastMethod = method
    all[uuid] = o
    storeOriginals(all)
end

local function forgetOriginals(uuid)
    local all = originals()
    all[uuid] = nil
    storeOriginals(all)
end

-- Every character-visual and template id made by any installed avatar pack.
function VRA.Apply.AvatarIds()
    local ids = {}
    for _, avatar in pairs(VRA.Avatars) do
        for _, id in ipairs(avatar.Legacy or {}) do ids[id] = true end  -- ids older versions used
        for _, combo in pairs(avatar.Combos or {}) do
            if combo.CharacterVisual then ids[combo.CharacterVisual] = true end
            if combo.Template then ids[combo.Template] = true end
        end
    end
    return ids
end

local function isAvatarId(id)
    return id ~= nil and VRA.Apply.AvatarIds()[tostring(id)] == true
end

local function getEntity(uuid)
    local e = Ext.Entity.Get(uuid)
    if e == nil then error("character " .. tostring(uuid) .. " not found") end
    return e
end

local function replicateVisual(e)
    -- Re-sending these components makes clients rebuild this character's visual.
    pcall(function() e:Replicate("GameObjectVisual") end)
    if e.AppearanceOverride then pcall(function() e:Replicate("AppearanceOverride") end) end
    pcall(function() e:Replicate("CharacterCreationAppearance") end)
end

local function setAppearanceOverride(e, uuid)
    local hadOverride = e.AppearanceOverride ~= nil
    setOriginal(uuid, "HadAppearanceOverride", hadOverride)
    if not hadOverride then
        e:CreateComponent("AppearanceOverride")
    elseif getOriginal(uuid).OverrideVisuals == nil then
        local prev = {}
        for i, g in ipairs(e.AppearanceOverride.Visual.Visuals) do prev[i] = tostring(g) end
        setOriginal(uuid, "OverrideVisuals", prev)
    end
    -- An empty visual list removes character-creation heads, hair, beards and so on.
    e.AppearanceOverride.Visual.Visuals = {}
    e.AppearanceOverride.Visual.Elements = {}
end

-- All server characters as { uuid, entity }.
local function allCharacters()
    local list = {}
    local ok = pcall(function()
        for _, e in ipairs(Ext.Entity.GetAllEntitiesWithComponent("ServerCharacter")) do
            local u = e.Uuid and e.Uuid.EntityUuid
            if u then list[#list + 1] = { tostring(u), e } end
        end
    end)
    return ok and list or nil
end

local function templateOf(e)
    local ok, t = pcall(function() return e.ServerCharacter.Template end)
    return ok and t or nil
end

-- How many characters use the template with this id (nil = could not tell).
function VRA.Apply.TemplateUsers(id)
    local chars = allCharacters()
    if chars == nil then return nil end
    local n = 0
    for _, c in ipairs(chars) do
        local t = templateOf(c[2])
        if t and t.Id == id then n = n + 1 end
    end
    return n
end

local function isCacheType(t)
    local ok, s = pcall(function() return tostring(t.TemplateStorageType) end)
    if not ok or s == nil then return false end
    return s == "CacheTemplate" or s == "LevelCacheTemplate" or s == "3" or s == "5"
end

-- The character's own template copy, or an error if it would be shared.
local function privateTemplate(e)
    local sc = e.ServerCharacter
    if sc == nil or sc.CreateCacheTemplate == nil then error("CreateCacheTemplate needs Script Extender v32 or newer") end
    local tmpl = sc:CreateCacheTemplate()
    if tmpl == nil or not isCacheType(tmpl) then
        error("could not give this character a template of its own")
    end
    local users = VRA.Apply.TemplateUsers(tmpl.Id)
    if users ~= 1 then
        error("this character's template is shared with " .. tostring(users or "an unknown number of")
              .. " characters; not editing it")
    end
    return tmpl
end

-- Undo what versions before 1.8 changed on a character (its template or visual
-- template), using the values recorded at the time. Returns true if anything changed.
local function undoLegacy(e, uuid)
    local all = originals()
    local o = all[uuid]
    if o == nil then return false end
    local changed = false
    pcall(function()
        local gov = e.GameObjectVisual
        if o.RootTemplateId and gov and tostring(gov.RootTemplateId) ~= tostring(o.RootTemplateId) then
            gov.RootTemplateId = o.RootTemplateId
            changed = true
        end
    end)
    pcall(function()
        local tmpl = templateOf(e)
        if o.TemplateId and tmpl and tmpl.Id == o.TemplateId and isCacheType(tmpl)
                and VRA.Apply.TemplateUsers(tmpl.Id) == 1 then
            if o.CharacterVisualResourceID and tmpl.CharacterVisualResourceID ~= o.CharacterVisualResourceID then
                tmpl.CharacterVisualResourceID = o.CharacterVisualResourceID
                changed = true
            end
            if o.EquipmentRace then tmpl.EquipmentRace = o.EquipmentRace end
        end
    end)
    if o.RootTemplateId or o.TemplateId then
        o.RootTemplateId, o.TemplateId, o.CharacterVisualResourceID, o.EquipmentRace = nil, nil, nil, nil
        all[uuid] = o
        storeOriginals(all)
    end
    if changed then VRA.Log("Restored " .. uuid .. "'s own template (changed by an older version of this mod)") end
    return changed
end
VRA.Apply.UndoLegacy = function(uuid)
    local e = Ext.Entity.Get(uuid)
    return e ~= nil and undoLegacy(e, uuid)
end

-- Every character an older version changed, put back (called at level start).
function VRA.Apply.UndoAllLegacy()
    for uuid, o in pairs(originals()) do
        if o.RootTemplateId or o.TemplateId then
            local e = Ext.Entity.Get(uuid)
            if e and undoLegacy(e, uuid) then replicateVisual(e) end
        end
    end
end

local function slotOf(appearanceId)
    local ok, res = pcall(Ext.StaticData.Get, appearanceId, "CharacterCreationAppearanceVisual")
    if ok and res then
        local ok2, slot = pcall(function() return tostring(res.SlotName) end)
        if ok2 then return slot end
    end
    return nil
end

local function copyList(list)
    local out = {}
    for i, g in ipairs(list or {}) do out[i] = tostring(g) end
    return out
end

local APPEARANCE_FIELDS = { "Visuals", "Elements", "AdditionalChoices", "SkinColor", "EyeColor",
                            "SecondEyeColor", "HairColor", "AccessorySet" }

local methods = {}

-- The only method: the avatar is added to the character's look the way a
-- character-creation head or hairstyle is (each part in its own appearance slot,
-- replacing the character's own head and hair in those slots). The character's
-- template, visual and rig are not changed; the client hides its remaining meshes.
methods.Appearance = {
    Apply = function(e, uuid, combo, avatar)
        local ids = combo.Appearance
        if ids == nil or #ids == 0 then
            error("this avatar pack was made by an older version of the avatar maker: build it again")
        end
        for _, id in ipairs(ids) do
            if slotOf(id) == nil then
                VRA.Warn("The game did not load the avatar's appearance entry " .. id
                         .. " (CharacterCreationAppearanceVisual); trying anyway")
            end
        end
        local cca = e.CharacterCreationAppearance
        if e.AppearanceOverride == nil then
            setOriginal(uuid, "HadAppearanceOverride", false)
            e:CreateComponent("AppearanceOverride")
            for _, f in ipairs(APPEARANCE_FIELDS) do  -- start from the character's own look
                pcall(function() e.AppearanceOverride.Visual[f] = cca[f] end)
            end
        elseif getOriginal(uuid).HadAppearanceOverride == nil then
            setOriginal(uuid, "HadAppearanceOverride", true)
            setOriginal(uuid, "OverrideVisuals", copyList(e.AppearanceOverride.Visual.Visuals))
        end
        local o = getOriginal(uuid)
        local own = (o.HadAppearanceOverride and o.OverrideVisuals) or (cca and copyList(cca.Visuals)) or {}
        local slots, ours = {}, {}
        for _, x in ipairs(avatar.Slots or {}) do slots[x] = true end
        for _, x in ipairs(avatar.Appearance or {}) do ours[x] = true end
        local list = {}
        for _, g in ipairs(own) do
            local slot = slotOf(g)
            if not ours[g] and not (slot and slots[slot]) then list[#list + 1] = g end
        end
        for _, id in ipairs(ids) do list[#list + 1] = id end
        e.AppearanceOverride.Visual.Visuals = list
        replicateVisual(e)
    end,
    Revert = function(e, uuid)
        local o = getOriginal(uuid)
        if o.HadAppearanceOverride == false then
            pcall(function() e:RemoveComponent("AppearanceOverride") end)
        elseif o.OverrideVisuals and e.AppearanceOverride then
            e.AppearanceOverride.Visual.Visuals = o.OverrideVisuals
        end
    end,
}

local function revertOverride(e, uuid)
    methods.Appearance.Revert(e, uuid)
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
    if state and state.Method and methods[state.Method] then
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
    if avatar == nil then
        return false, "avatar pack '" .. tostring(avatarId) .. "' is not loaded by the game (switched off in "
            .. "its mod list). Close the game, open the avatar maker and press 'Check game', then 'Switch them on'"
    end

    local state = VRA.Applied[uuid]
    if state and state.Avatar ~= avatarId then
        VRA.Apply.Revert(uuid)
        state = nil
    end
    local last = getOriginal(uuid).LastMethod
    state = state or { Avatar = avatarId, Method = methods[last or ""] and last or nil }
    VRA.Applied[uuid] = state

    local rules = VRA.GetPartRules(avatarId)
    local mask = VRA.ComputeMask(avatar, rules, VRA.Apply.GetEquipped(uuid))
    local combo, usedMask = VRA.FindCombo(avatar, mask)
    if combo == nil then return false, "avatar pack has no visual combinations" end

    local order = (methodIndex and state.Order) or VRA.Apply.MethodsToTry(state)
    state.Order = order
    local idx = methodIndex or 1
    local method = order[idx]
    if method == nil then return false, "every visual swap method failed" end

    pcall(undoLegacy, getEntity(uuid), uuid)
    local ok, err = pcall(function() methods[method].Apply(getEntity(uuid), uuid, combo, avatar) end)
    if not ok then
        VRA.Warn("Method " .. method .. " not used on " .. uuid .. ": " .. tostring(err))
        if idx < #order then return VRA.Apply.Character(uuid, avatarId, idx + 1) end
        return false, tostring(err)
    end
    -- Undo whatever the other method may have left on this character.
    local e = getEntity(uuid)
    for name, m in pairs(methods) do if name ~= method then pcall(m.Revert, e, uuid) end end

    state.Mask = usedMask
    state.Method = method
    state.MethodIndex = idx
    state.Token = (state.Token or 0) + 1
    VRA.Log("Applied avatar " .. avatar.Name .. " to " .. uuid .. " with " .. method .. " (parts mask " .. usedMask .. ")")
    if VRA.Server and VRA.Server.RequestVerify then VRA.Server.RequestVerify(uuid, state) end
    return true, method
end

local function revertEntity(e, uuid)
    pcall(undoLegacy, e, uuid)
    revertOverride(e, uuid)
    replicateVisual(e)
end

function VRA.Apply.Revert(uuid)
    uuid = VRA.Guid(uuid)
    local ok, err = pcall(function() revertEntity(getEntity(uuid), uuid) end)
    VRA.Applied[uuid] = nil
    if ok then forgetOriginals(uuid) else VRA.Warn("Revert failed for " .. uuid .. ": " .. tostring(err)) end
    return ok
end

-- The template a cache/global copy was made from, for repairs.
local function sourceTemplate(t)
    local found
    pcall(function()
        found = Ext.Template.GetLocalTemplate(t.Id)
        if (found == nil or found == t) and t.TemplateName and t.TemplateName ~= "" then
            found = Ext.Template.GetRootTemplate(t.TemplateName)
        end
    end)
    if found == t then return nil end
    return found
end

-- Puts back the look of every character that shows an avatar it was not given
-- (for example after an older version of this mod changed a shared template).
-- `wanted(uuid)` returns true for characters that are meant to have an avatar.
function VRA.Apply.Repair(wanted)
    local chars = allCharacters()
    if chars == nil then return 0 end
    local ids = VRA.Apply.AvatarIds()
    if next(ids) == nil then return 0 end
    local fixedTemplates, repaired = {}, 0
    for _, c in ipairs(chars) do
        local uuid, e = VRA.Guid(c[1]), c[2]
        local t = templateOf(e)
        local badTemplate = t ~= nil and ids[tostring(t.CharacterVisualResourceID)] == true
        local badVisual = false
        pcall(function() badVisual = ids[tostring(e.GameObjectVisual.RootTemplateId)] == true end)
        local shared = badTemplate and VRA.Apply.TemplateUsers(t.Id) ~= 1
        if (badTemplate or badVisual) and (shared or not wanted(uuid)) then
            local ok = pcall(function()
                if badTemplate and not fixedTemplates[t.Id] then
                    fixedTemplates[t.Id] = true
                    local o = getOriginal(uuid)
                    local src = sourceTemplate(t)
                    local cv = (o.TemplateId == t.Id and o.CharacterVisualResourceID) or (src and src.CharacterVisualResourceID)
                    local race = (o.TemplateId == t.Id and o.EquipmentRace) or (src and src.EquipmentRace)
                    if cv and not ids[tostring(cv)] then t.CharacterVisualResourceID = cv end
                    if race then t.EquipmentRace = race end
                end
                revertEntity(e, uuid)
                if badVisual and t and ids[tostring(e.GameObjectVisual.RootTemplateId)] then
                    -- nothing recorded: back to the character's own template
                    e.GameObjectVisual.RootTemplateId = (t.TemplateName ~= nil and t.TemplateName ~= "")
                        and t.TemplateName or t.Id
                    replicateVisual(e)
                end
            end)
            VRA.Applied[uuid] = nil
            forgetOriginals(uuid)
            repaired = repaired + 1
            if not ok then VRA.Warn("Could not fully repair " .. uuid) end
        end
    end
    if repaired > 0 then VRA.Log("Restored the original look of " .. repaired .. " character(s) that showed an avatar they were not given") end
    return repaired
end

-- Called after the client reported that the avatar did not show up.
function VRA.Apply.TryNextMethod(uuid)
    local state = VRA.Applied[uuid]
    if state == nil then return end
    local order = state.Order or VRA.Apply.MethodsToTry(nil)
    local nextIdx = (state.MethodIndex or 1) + 1
    if order[nextIdx] == nil then
        VRA.Warn("The avatar did not appear on " .. uuid .. " with any method. See the Diagnostics tab.")
        return
    end
    local e = Ext.Entity.Get(uuid)
    if e and state.Method then pcall(methods[state.Method].Revert, e, uuid) end
    state.Method = nil
    VRA.Apply.Character(uuid, state.Avatar, nextIdx)
end
