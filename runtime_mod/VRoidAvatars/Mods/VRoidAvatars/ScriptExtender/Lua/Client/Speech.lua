-- Text-driven lip sync and mood. Builds a viseme timeline from a subtitle line
-- (vowels map to the VRM visemes aa/ih/ou/ee/oh, lip-closing consonants close the
-- mouth, punctuation adds pauses) and estimates an expression from the words.
-- Pure Lua with no game calls, so it can be unit tested outside the game.

VRA.Speech = VRA.Speech or {}
local Sp = VRA.Speech

local LETTER = {
    a = { "aa", 1.0 }, e = { "ee", 0.9 }, i = { "ih", 0.9 }, y = { "ih", 0.7 },
    o = { "oh", 1.0 }, u = { "ou", 0.9 }, w = { "ou", 0.6 }, q = { "ou", 0.5 },
    m = { "closed", 0 }, b = { "closed", 0 }, p = { "closed", 0 },
    f = { "ih", 0.3 }, v = { "ih", 0.3 },
}
local CONSONANT = { "aa", 0.25 }
local PAUSE = { [","] = 0.22, [";"] = 0.25, [":"] = 0.25, ["."] = 0.38, ["!"] = 0.38, ["?"] = 0.38, ["-"] = 0.12 }

Sp.Visemes = { "aa", "ih", "ou", "ee", "oh" }

function Sp.Clean(text)
    text = tostring(text or "")
    text = text:gsub("<[^>]*>", ""):gsub("%[[^%]]*%]", ""):gsub("%*[^%*]*%*", "")
    text = text:gsub("^%s*[%w%s'%-]+:%s+", "") -- drop a leading "Speaker: " label
    return text
end

-- Returns timeline = { duration, events = { {t0, t1, viseme, strength}, ... } }
function Sp.BuildTimeline(text, charsPerSecond)
    local cps = charsPerSecond or 14
    local step = 1 / cps
    local t = 0.08 -- small lead-in
    local events = {}
    local last
    for ch in Sp.Clean(text):lower():gmatch(".") do
        if PAUSE[ch] then
            t = t + PAUSE[ch]
            last = nil
        elseif ch == " " or ch == "\n" or ch == "\t" then
            t = t + step * 0.35
            last = nil
        elseif ch:match("%a") then
            local m = LETTER[ch] or CONSONANT
            if last and last[3] == m[1] then
                last[2] = t + step -- extend a repeated viseme
                last[4] = math.max(last[4], m[2])
            else
                last = { t, t + step, m[1], m[2] }
                events[#events + 1] = last
            end
            t = t + step
        elseif ch:byte() and ch:byte() >= 128 then
            -- non-ASCII letters (localised text): treat as a neutral open sound
            if not last then
                last = { t, t + step, "aa", 0.5 }
                events[#events + 1] = last
            else
                last[2] = t + step
            end
            t = t + step * 0.5
        end
    end
    return { duration = t + 0.1, events = events }
end

-- Smooth weights for every viseme at time `t` (seconds from the line start).
function Sp.Sample(timeline, t)
    local out = { aa = 0, ih = 0, ou = 0, ee = 0, oh = 0 }
    if timeline == nil or t < 0 or t > timeline.duration then return out end
    local blend = 0.06
    for _, ev in ipairs(timeline.events) do
        local t0, t1 = ev[1] - blend, ev[2] + blend
        if t >= t0 and t <= t1 and ev[3] ~= "closed" then
            local mid = (ev[1] + ev[2]) * 0.5
            local half = (t1 - t0) * 0.5
            local env = 1 - math.abs(t - mid) / half
            env = math.min(1, env * 1.8)
            if env > 0 then
                local w = ev[4] * env
                if w > out[ev[3]] then out[ev[3]] = w end
            end
        end
    end
    return out
end

local MOOD_WORDS = {
    happy = { "haha", "ha!", "hah", "laugh", "glad", "love", "wonderful", "excellent", "great", "delight", "thank",
              "beautiful", "perfect", "fun", "yes!", "lovely", "sweet", "darling", "happy", "joy", "smile" },
    angry = { "damn", "bastard", "kill", "die", "fool", "idiot", "enough", "how dare", "curse", "hate", "furious",
              "shut up", "never", "rage", "blood", "traitor", "liar", "get out" },
    sad = { "sorry", "sad", "grief", "lost", "dead", "mourn", "alone", "forgive", "miss", "tears", "cry", "pain",
            "regret", "afraid", "fear", "please", "hurt" },
    surprised = { "what?", "what!", "oh!", "wait", "impossible", "really?", "how?", "gods", "by the", "unbelievable",
                  "no way", "huh" },
    relaxed = { "hmm", "well", "perhaps", "rest", "calm", "peace", "quiet", "easy" },
}

-- Returns { happy=, angry=, sad=, surprised=, relaxed= } in 0..1.
function Sp.MoodFromText(text)
    local s = " " .. Sp.Clean(text):lower() .. " "
    local scores = { happy = 0, angry = 0, sad = 0, surprised = 0, relaxed = 0 }
    for mood, words in pairs(MOOD_WORDS) do
        for _, w in ipairs(words) do
            local start = 1
            while true do
                local i = s:find(w, start, true)
                if not i then break end
                scores[mood] = scores[mood] + 1
                start = i + #w
            end
        end
    end
    local exclaim = select(2, s:gsub("!", ""))
    local question = select(2, s:gsub("%?", ""))
    if exclaim > 0 then
        if scores.angry >= scores.happy and scores.angry > 0 then scores.angry = scores.angry + exclaim
        elseif scores.happy > 0 then scores.happy = scores.happy + exclaim
        else scores.surprised = scores.surprised + 0.5 * exclaim end
    end
    if question > 0 and scores.surprised == 0 then scores.surprised = 0.3 end
    local best, bestScore = nil, 0
    for mood, v in pairs(scores) do if v > bestScore then best, bestScore = mood, v end end
    local out = { happy = 0, angry = 0, sad = 0, surprised = 0, relaxed = 0 }
    if best then out[best] = math.min(1, 0.45 + 0.2 * bestScore) end
    return out
end

-- Expression weights from the server's character state.
function Sp.MoodFromState(m)
    local out = { happy = 0, angry = 0, sad = 0, surprised = 0, relaxed = 0, blink = 0 }
    if m == nil then return out end
    if m.Dead or m.Down or m.Sleep then out.blink = 1; return out end
    if m.Angry then out.angry = math.max(out.angry, 0.8) end
    if m.Fear then out.sad = math.max(out.sad, 0.5); out.surprised = math.max(out.surprised, 0.4) end
    if m.Happy then out.happy = math.max(out.happy, 0.6) end
    if m.Pain then out.sad = math.max(out.sad, 0.4); out.angry = math.max(out.angry, 0.2) end
    if m.Combat then out.angry = math.max(out.angry, 0.35) end
    if m.Hp and m.Hp < 0.35 then out.sad = math.max(out.sad, 0.6 * (1 - m.Hp / 0.35) + 0.2) end
    if not m.Combat and next(m) ~= nil and out.angry == 0 and out.sad == 0 and out.happy == 0 then out.relaxed = 0.15 end
    return out
end

-- Turn expression weights into blend shape weights using the avatar's VRM binds.
-- expressions = { aa = 0.7, happy = 0.3, ... }; binds = avatar.Expressions
function Sp.ShapeWeights(expressions, binds)
    local shapes = {}
    for expr, w in pairs(expressions) do
        local list = binds[expr]
        if list and w > 0 then
            for _, b in ipairs(list) do
                local v = (shapes[b.Shape] or 0) + w * (b.Weight or 1)
                shapes[b.Shape] = v > 1 and 1 or v
            end
        end
    end
    -- every bound shape gets a value so that released expressions go back to 0
    for _, list in pairs(binds) do
        for _, b in ipairs(list) do if shapes[b.Shape] == nil then shapes[b.Shape] = 0 end end
    end
    return shapes
end
