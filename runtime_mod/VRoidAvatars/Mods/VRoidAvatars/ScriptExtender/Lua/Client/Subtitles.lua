-- Reads the dialogue subtitle text from the game's Noesis UI, so avatars can lip
-- sync to what is being said. Nothing is hard-coded to one UI layout: text blocks
-- are found by searching the UI tree for elements inside containers whose names
-- match the patterns below (editable in the Diagnostics tab).

VRA.Subtitles = VRA.Subtitles or {}
local Sub = VRA.Subtitles

Sub.Patterns = { "[Dd]ialog", "[Ss]ubtitle", "[Cc]inematic" }
Sub.Listeners = {}
Sub.CachedPaths = nil   -- list of child-index paths to subtitle text blocks
Sub.LastText = ""
Sub.LastScan = 0

local MAX_NODES = 8000

local function prop(el, name)
    local ok, v = pcall(function() return el:GetProperty(name) end)
    if ok then return v end
    return nil
end

local function typeName(el)
    local ok, t = pcall(function() return tostring(el.Type) end)
    return ok and t or ""
end

local function isVisible(el)
    local v = prop(el, "Visibility")
    return v == nil or tostring(v) == "Visible" or v == 0
end

local function childCount(el)
    local ok, n = pcall(function() return el.ChildrenCount end)
    return ok and n or 0
end

local function child(el, i)
    local ok, c = pcall(function() return el:Child(i) end)
    return ok and c or nil
end

local function matchesPattern(name)
    if name == nil or name == "" then return false end
    for _, p in ipairs(Sub.Patterns) do
        if tostring(name):find(p) then return true end
    end
    return false
end

-- Walk the whole visible tree once; returns every visible text block with its path.
function Sub.Collect(onlyDialog)
    local results = {}
    local okRoot, root = pcall(Ext.UI.GetRoot)
    if not okRoot or root == nil then return results end
    local count = 0
    local function visit(el, path, inDialog, names, depth)
        count = count + 1
        if count > MAX_NODES or depth > 60 or not isVisible(el) then return end
        local name = prop(el, "Name")
        local dialogHere = inDialog or matchesPattern(name)
        local myNames = names
        if name and name ~= "" then myNames = names .. "/" .. tostring(name) end
        if typeName(el):find("TextBlock") then
            local text = prop(el, "Text")
            if text and tostring(text) ~= "" and (dialogHere or not onlyDialog) then
                results[#results + 1] = { Path = path, Text = tostring(text), Names = myNames, Dialog = dialogHere }
            end
        end
        for i = 0, childCount(el) - 1 do
            local c = child(el, i)
            if c then
                local p = { table.unpack(path) }
                p[#p + 1] = i
                visit(c, p, dialogHere, myNames, depth + 1)
            end
        end
    end
    visit(root, {}, false, "", 0)
    return results
end

local function resolve(path)
    local okRoot, el = pcall(Ext.UI.GetRoot)
    if not okRoot then return nil end
    for _, i in ipairs(path) do
        if el == nil then return nil end
        el = child(el, i)
    end
    return el
end

function Sub.OnLine(fn) Sub.Listeners[#Sub.Listeners + 1] = fn end

local function emit(text, nearby)
    for _, fn in ipairs(Sub.Listeners) do pcall(fn, text, nearby) end
end

-- Poll the subtitle text. Called by Client/Main from the tick handler.
function Sub.Poll(now)
    local texts
    if Sub.CachedPaths then
        texts = {}
        for _, p in ipairs(Sub.CachedPaths) do
            local el = resolve(p)
            if el == nil or not isVisible(el) then Sub.CachedPaths = nil; break end
            local t = prop(el, "Text")
            texts[#texts + 1] = t and tostring(t) or ""
        end
    end
    if texts == nil then
        if now - Sub.LastScan < 1500 then return end -- full scans are throttled
        Sub.LastScan = now
        local found = Sub.Collect(true)
        if #found == 0 then return end
        Sub.CachedPaths = {}
        texts = {}
        for _, r in ipairs(found) do
            Sub.CachedPaths[#Sub.CachedPaths + 1] = r.Path
            texts[#texts + 1] = r.Text
        end
    end
    -- The spoken line is the longest text; short ones are speaker names / labels.
    local line, nearby = "", {}
    for _, t in ipairs(texts) do
        if #t > #line then line = t end
    end
    for _, t in ipairs(texts) do
        if t ~= line and #t > 0 and #t <= 40 then nearby[#nearby + 1] = t end
    end
    if line ~= "" and line ~= Sub.LastText and #line >= 2 then
        Sub.LastText = line
        emit(line, nearby)
    elseif line == "" then
        Sub.LastText = ""
    end
end
