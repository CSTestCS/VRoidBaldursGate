-- Drives each avatar's VRoid blend shapes: lip sync from subtitles, expressions
-- from the words being said and from the character's state, and blinking.

VRA.Face = VRA.Face or {}
local F = VRA.Face
local Sp = VRA.Speech

F.States = {}      -- [uuid] = runtime face state
F.Moods = {}       -- [uuid] = server mood flags
F.InDialog = {}    -- [uuid] = dialog instance
F.Names = {}       -- [uuid] = display name

local EXPRESSIONS = { "aa", "ih", "ou", "ee", "oh", "happy", "angry", "sad", "surprised", "relaxed", "blink" }

local function state(uuid)
    local s = F.States[uuid]
    if s == nil then
        s = { Current = {}, NextBlink = Ext.Utils.MonotonicTime() + math.random(1500, 4000) }
        for _, e in ipairs(EXPRESSIONS) do s.Current[e] = 0 end
        F.States[uuid] = s
    end
    return s
end

local function normalize(s)
    return (tostring(s or ""):lower():gsub("[^%w]", ""))
end

local UI_WORDS = { continue = true, skip = true, back = true, ["end"] = true, leave = true, listen = true,
                   close = true, ok = true, cancel = true, accept = true, decline = true }

function F.LooksLikeName(t)
    t = tostring(t or "")
    if #t < 2 or #t > 32 or t:find("[%.!%?]%s*$") then return false end
    if not t:match("^%u") then return false end
    local words = select(2, t:gsub("%S+", ""))
    if words > 4 then return false end
    return not UI_WORDS[t:lower():gsub("%s", "")]
end

-- Work out which avatar characters speak a new subtitle line.
function F.SpeakersFor(line, nearby, applied)
    local speakers = {}
    local candidates = {}
    for uuid, info in pairs(applied) do
        if info.Avatar then candidates[#candidates + 1] = uuid end
    end
    if #candidates == 0 then return speakers end

    -- 1) the speaker name is shown next to the line, or as "Name: line"
    local labels = {}
    for _, t in ipairs(nearby or {}) do labels[normalize(t)] = true end
    local prefix = line:match("^%s*([^:]+):%s")
    if prefix then labels[normalize(prefix)] = true end
    for _, uuid in ipairs(candidates) do
        local n = normalize(F.Names[uuid])
        if n ~= "" and labels[n] then speakers[#speakers + 1] = uuid end
    end
    if #speakers > 0 then return speakers end
    -- an explicit "Name: line" label naming someone without an avatar
    if prefix and #normalize(prefix) > 1 and #prefix <= 40 then return speakers end
    -- a short capitalised text next to the line is most likely the speaker's name
    for _, t in ipairs(nearby or {}) do
        if F.LooksLikeName(t) then return speakers end
    end

    -- 2) no label: fall back to the setting
    local mode = VRA.Settings.Face.UncertainSpeaker
    if mode == "None" then return speakers end
    local inDialog = {}
    for _, uuid in ipairs(candidates) do
        if F.InDialog[uuid] then inDialog[#inDialog + 1] = uuid end
    end
    if mode == "All" then return #inDialog > 0 and inDialog or candidates end
    if #inDialog == 1 then return inDialog end
    if #inDialog == 0 and #candidates == 1 then return candidates end
    return speakers
end

function F.OnLine(line, nearby, applied)
    local fs = VRA.Settings.Face
    for _, uuid in ipairs(F.SpeakersFor(line, nearby, applied)) do
        local s = state(uuid)
        if fs.LipSync then
            s.Timeline = Sp.BuildTimeline(line, fs.CharsPerSecond)
            s.LineStart = Ext.Utils.MonotonicTime()
        end
        if fs.TextMood then
            s.TextMood = Sp.MoodFromText(line)
            s.TextMoodUntil = Ext.Utils.MonotonicTime() + math.floor(((s.Timeline and s.Timeline.duration) or 2) * 1000) + 1500
        end
    end
end

local function approach(cur, target, rate, dt)
    local k = 1 - math.exp(-rate * dt)
    return cur + (target - cur) * k
end

function F.Update(uuid, avatar, dt)
    local fs = VRA.Settings.Face
    local s = state(uuid)
    local now = Ext.Utils.MonotonicTime()
    local target = {}
    for _, e in ipairs(EXPRESSIONS) do target[e] = 0 end

    -- mood from state, then text mood on top while the line lasts
    if fs.StateMood then
        local m = Sp.MoodFromState(F.Moods[uuid])
        for k, v in pairs(m) do target[k] = math.max(target[k] or 0, v * (k == "blink" and 1 or fs.MoodStrength)) end
    end
    if s.TextMood and s.TextMoodUntil and now < s.TextMoodUntil then
        for k, v in pairs(s.TextMood) do target[k] = math.max(target[k], v * fs.MoodStrength) end
    end

    -- visemes
    local mouthOpen = 0
    if s.Timeline and s.LineStart then
        local t = (now - s.LineStart) / 1000
        if t > s.Timeline.duration then
            s.Timeline = nil
        else
            local vis = Sp.Sample(s.Timeline, t)
            local moodDamp = 1 - 0.45 * math.max(target.happy, target.angry, target.sad, target.surprised)
            for k, v in pairs(vis) do
                target[k] = v * fs.MouthStrength * moodDamp
                mouthOpen = math.max(mouthOpen, target[k])
            end
        end
    end

    -- blinking (suppressed while eyes are closed by state)
    if fs.Blink and target.blink < 0.5 then
        if now >= s.NextBlink then
            s.BlinkUntil = now + 120
            s.NextBlink = now + math.random(2200, 6000)
        end
        if s.BlinkUntil and now < s.BlinkUntil then target.blink = 1 end
    end
    -- VRoid "happy" closes the eyes a lot; do not stack a blink on top of it
    if target.happy > 0.5 then target.blink = math.min(target.blink, 1 - target.happy) end

    for _, e in ipairs(EXPRESSIONS) do
        local rate = (e == "blink") and 30 or ((#e == 2) and 22 or 5)
        s.Current[e] = approach(s.Current[e], target[e] or 0, rate, dt)
    end

    local renderables = VRA.Visuals.FaceRenderables(uuid, avatar)
    if #renderables > 0 then
        VRA.Visuals.SetWeights(renderables, Sp.ShapeWeights(s.Current, avatar.Expressions))
    end
    return #renderables
end

function F.Reset(uuid, avatar)
    F.States[uuid] = nil
    if avatar then
        local shapes = {}
        for _, list in pairs(avatar.Expressions or {}) do
            for _, b in ipairs(list) do shapes[#shapes + 1] = b.Shape end
        end
        VRA.Visuals.ClearWeights(VRA.Visuals.FaceRenderables(uuid, avatar), shapes)
    end
    VRA.Visuals.ForgetCache(uuid)
end
