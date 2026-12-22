-- Client helpers for finding an avatar's meshes inside a character's visual tree
-- and driving their blend shapes.

VRA.Visuals = VRA.Visuals or {}
local V = VRA.Visuals

local function modelName(renderable)
    local ok, name = pcall(function()
        local m = renderable.Model
        if m == nil then return "" end
        return tostring(m.Name or "") .. "|" .. tostring(m.Id or "")
    end)
    return ok and name or ""
end

local function walk(visual, fn, depth)
    if visual == nil or depth > 6 then return end
    local ok, descs = pcall(function() return visual.ObjectDescs end)
    if ok and descs then
        for _, od in ipairs(descs) do
            if od.Renderable then fn(od.Renderable, visual) end
        end
    end
    local ok2, atts = pcall(function() return visual.Attachments end)
    if ok2 and atts then
        for _, att in ipairs(atts) do walk(att.Visual, fn, depth + 1) end
    end
end

-- Why an avatar might be invisible: did the game load its resources at all?
function V.ResourceReport(cvId, folder, uuid)
    local out = {}
    if uuid then
        local names, n = {}, 0
        walk(V.RootVisual(uuid), function(r)
            n = n + 1
            if #names < 8 then names[#names + 1] = modelName(r) end
        end, 0)
        out[#out + 1] = "meshes shown on the character: " .. n .. (n > 0 and (" (" .. table.concat(names, ", ") .. ")") or "")
    end
    local ok, err = pcall(function()
        if type(Ext.Resource.GetPackages) == "function" then
            local packs = {}
            for _, name in ipairs(Ext.Resource.GetPackages() or {}) do
                if folder and tostring(name):find(folder, 1, true) then packs[#packs + 1] = tostring(name) end
            end
            out[#out + 1] = "resource packages of this pack: " .. (#packs > 0 and table.concat(packs, ", ") or "NONE")
        end
        if cvId then
            local cv = Ext.Resource.Get(cvId, "CharacterVisual")
            out[#out + 1] = "character visual " .. cvId .. ": " .. (cv and "loaded" or "MISSING")
            if cv then
                local base = Ext.Resource.Get(cv.BaseVisual, "Visual")
                out[#out + 1] = "base visual " .. tostring(cv.BaseVisual) .. ": " .. (base and "loaded" or "MISSING")
                if base then
                    local function get(k) local ok2, v = pcall(function() return base[k] end) return ok2 and v or "?" end
                    out[#out + 1] = "model file: " .. tostring(get("SourceFile")) .. " (" .. tostring(get("Template")) .. ")"
                end
            end
        end
    end)
    if not ok then out[#out + 1] = "resource check failed: " .. tostring(err) end
    return table.concat(out, "; ")
end

-- Two rigs at once: the character's own rig keeps animating; everything it would draw
-- (its head, hair, gear: any mesh that isn't the avatar's) is hidden by clearing the
-- ShowMesh flag of that visual. Nothing is removed, so the rig is untouched.
local SHOW_MESH = 0x1000
V.Hidden = V.Hidden or {}

local function setShowMesh(visual, on)
    local ok, err = pcall(function()
        local flags = visual.VisualFlags
        if type(flags) == "number" then
            visual.VisualFlags = on and (flags | SHOW_MESH) or (flags & ~SHOW_MESH)
        else
            local out, has = {}, false
            for _, f in ipairs(flags or {}) do
                if f == "ShowMesh" then has = true end
                if f ~= "ShowMesh" then out[#out + 1] = f end
            end
            if on then out[#out + 1] = "ShowMesh" end
            if has ~= on then visual.VisualFlags = out end
        end
    end)
    if not ok then V.LastHideError = tostring(err) end
    return ok
end

local function flagText(visual)
    local ok, t = pcall(function()
        local f = visual.VisualFlags
        if type(f) == "table" then return table.concat(f, "+") end
        return tostring(f)
    end)
    return ok and t or "?"
end

local function resourceId(visual)
    local ok, id = pcall(function() return visual.VisualResource and visual.VisualResource.Guid end)
    return ok and id and tostring(id) or ""
end

-- Hide every visual of the character that has meshes and isn't one of `ours` (set of IDs).
function V.HideOriginal(uuid, ours)
    local hidden = V.Hidden[uuid] or {}
    V.Hidden[uuid] = hidden
    local count = 0
    local function visit(visual, depth)
        if visual == nil or depth > 6 then return end
        local ok, descs = pcall(function() return visual.ObjectDescs end)
        if ok and descs and #descs > 0 and not ours[resourceId(visual)] then
            if setShowMesh(visual, false) then
                hidden[visual] = true
                count = count + 1
            end
        end
        local ok2, atts = pcall(function() return visual.Attachments end)
        if ok2 and atts then
            for _, att in ipairs(atts) do visit(att.Visual, depth + 1) end
        end
    end
    visit(V.RootVisual(uuid), 0)
    if not V.Reported then V.Reported = {} end
    if not V.Reported[uuid] then
        V.Reported[uuid] = true
        local root = V.RootVisual(uuid)
        VRA.Log("Hiding the character's own meshes on " .. uuid .. ": " .. count .. " visual(s) hidden"
                .. (V.LastHideError and ("; error: " .. V.LastHideError) or "")
                .. "; character visual flags now " .. (root and flagText(root) or "?"))
    end
    return count
end

function V.ShowOriginal(uuid)
    for visual in pairs(V.Hidden[uuid] or {}) do setShowMesh(visual, true) end
    V.Hidden[uuid] = nil
end

function V.RootVisual(uuid)
    local e = Ext.Entity.Get(uuid)
    if e == nil then return nil end
    local ok, vis = pcall(function() return e.Visual and e.Visual.Visual end)
    return ok and vis or nil
end

-- All renderables whose model name contains `prefix`.
function V.FindRenderables(uuid, prefix)
    local found = {}
    walk(V.RootVisual(uuid), function(r)
        if prefix == nil or modelName(r):find(prefix, 1, true) then found[#found + 1] = r end
    end, 0)
    return found
end

-- Names of every mesh on a character (diagnostics).
function V.ListModels(uuid)
    local names = {}
    walk(V.RootVisual(uuid), function(r)
        local hasShapes = false
        pcall(function() hasShapes = r.BlendShape ~= nil end)
        names[#names + 1] = modelName(r) .. (hasShapes and " [blend shapes]" or "")
    end, 0)
    return names
end

-- Blend-shape capable avatar renderables, cached per character for a short time.
local cache = {}
function V.FaceRenderables(uuid, avatar)
    local now = Ext.Utils.MonotonicTime()
    local c = cache[uuid]
    if c and now - c.Time < 2000 then return c.List end
    local list = {}
    for _, r in ipairs(V.FindRenderables(uuid, avatar.ModelPrefix)) do
        local ok, bs = pcall(function() return r.BlendShape end)
        if ok and bs ~= nil then list[#list + 1] = r end
    end
    cache[uuid] = { Time = now, List = list }
    return list
end

function V.ForgetCache(uuid) cache[uuid] = nil end

-- Write shape weights, sending only values that changed noticeably.
local lastWeights = setmetatable({}, { __mode = "k" })
function V.SetWeights(renderables, weights)
    for _, r in ipairs(renderables) do
        local last = lastWeights[r]
        if last == nil then last = {}; lastWeights[r] = last end
        for shape, w in pairs(weights) do
            if last[shape] == nil or math.abs(last[shape] - w) > 0.01 then
                pcall(r.SetBlendShapeWeight, r, shape, w)
                last[shape] = w
            end
        end
    end
end

function V.ClearWeights(renderables, shapes)
    for _, r in ipairs(renderables) do
        for _, shape in ipairs(shapes) do pcall(r.ClearBlendShapeWeights, r, shape) end
        lastWeights[r] = nil
    end
end
