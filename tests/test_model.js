// node tests/test_model.js — unit checks for Model.js (the panel's pure view logic).
const fs = require("fs")
const path = require("path")
const assert = require("assert")
const src = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8").replace(".pragma library", "")
const M = {}
new Function("M", src + "\nObject.assign(M, {AGENTS, GROUP_ICONS, GROUP_PALETTE, UNCATEGORISED_COLOR, REGEX_TOO_COMPLEX, groupIconGlyph, codePointLength, cleanRuleText, validateRegex, matchAgent, initials, agentColor, worksOf, ring, mapGeometry, dropAction, liveSeconds, clock, hm, localDay, dayBlocks, dayTickFractions, dailyBars, estimateImpact, weeklyBars, collect, topicGroupsSignature, signature, topicKey, groupWorksByTopicCluster, clusterTopicStats, safeRepoUrl, shortGitRange, formatHandoffText})")(M)

// Agent names as MCP clients report them.
const names = {
  "claude-code": "claude", "Claude Code": "claude", "antigravity": "agy", "agy": "agy",
  "Antigravity (agy)": "agy", "gemini-cli": "gemini", "Gemini CLI": "gemini", "opencode": "opencode",
  "OpenCode": "opencode", "copilot": "copilot", "GitHub Copilot CLI": "copilot", "LM Studio": "lmstudio",
  "lmstudio": "lmstudio", "lms": "lmstudio", "codex-mcp-client": "codex", "Codex": "codex", "goose": "goose",
  "antigravity-client": "agy", "gemini-cli-mcp-client": "gemini",
  "": "", "unknown-thing": "", "agyle": "", "helms": "",
}
for (const [name, id] of Object.entries(names)) assert.strictEqual(M.matchAgent(name), id, name)
assert.strictEqual(M.matchAgent(null), "")

assert.strictEqual(M.initials("claude", "Claude Code"), "Cl")
assert.strictEqual(M.initials("x", "Zed Editor"), "ZE")
assert.strictEqual(M.initials("x", "zed"), "Ze")
assert.strictEqual(M.agentColor("Claude Code"), M.AGENTS.claude.color)
assert.strictEqual(M.agentColor("zed"), M.agentColor("zed"))
assert.match(M.agentColor("zed"), /^#[0-9a-f]{6}$/)

const live = [{ id: "1", agent: "claude-code" }, { id: "2", agent: "goose" }, { id: "3", agent: null }]
assert.deepStrictEqual(M.worksOf(live, "claude").map(w => w.id), ["1"])
assert.deepStrictEqual(M.worksOf(undefined, "claude"), [])

// Ring: first point on top, clockwise, all at the radius.
const pts = M.ring(4, 100, 100, 50)
assert.ok(Math.abs(pts[0].x - 100) < 1e-9 && Math.abs(pts[0].y - 50) < 1e-9)
assert.ok(Math.abs(pts[1].x - 150) < 1e-9 && Math.abs(pts[1].y - 100) < 1e-9)
assert.deepStrictEqual(M.ring(0, 0, 0, 1), [])

// Drops: on the hub connects, pulled out disconnects, in between springs back.
assert.strictEqual(M.dropAction(105, 100, 100, 100, 30, 110, false), "connect")
assert.strictEqual(M.dropAction(105, 100, 100, 100, 30, 110, true), "none")
assert.strictEqual(M.dropAction(100, 230, 100, 100, 30, 110, true), "disconnect")
assert.strictEqual(M.dropAction(100, 230, 100, 100, 30, 110, false), "none")
assert.strictEqual(M.dropAction(100, 170, 100, 100, 30, 110, true), "none")
// With reach, the pull-away line is capped so a drag can always get there.
assert.strictEqual(M.dropAction(100, 230, 100, 100, 30, 110, true, 120), "disconnect")
assert.strictEqual(M.dropAction(100, 218, 100, 100, 30, 110, true, 120), "disconnect")
assert.strictEqual(M.dropAction(100, 215, 100, 100, 30, 110, true, 120), "none")
assert.strictEqual(M.dropAction(100, 215, 100, 100, 30, 110, true, 0), "none")

// Map geometry: today's size keeps the old circles; bigger maps grow them up to a
// maximum; at every size an agent fits, its name fits below the lowest one, and
// both drops stay reachable inside the map.
const g0 = M.mapGeometry(410, 300, 1)
assert.strictEqual(g0.hubR, 36)
assert.ok(g0.nodeD >= 40 && g0.nodeD < 41)
assert.ok(Math.abs(g0.cx - 205) < 1e-9 && Math.abs(g0.cy - 150) < 1e-9)
assert.strictEqual(g0.height, 300)
const gBig = M.mapGeometry(900, 900, 1)
assert.strictEqual(gBig.hubR, 56)
assert.strictEqual(gBig.nodeD, 54)
assert.strictEqual(gBig.ringR, 180)
assert.ok(M.mapGeometry(410, 300, 2).hubR === 72, "minimums follow the shell's scale")
// Fit mode (narrow auto-height): height wraps the ring tightly with equal top/bottom pad.
const gFit = M.mapGeometry(400, 0, 1, 19, true)
assert.strictEqual(gFit.nodeD, 54)
assert.strictEqual(gFit.hubR, 48)
assert.ok(Math.abs(gFit.ringR - 119) < 1e-6, `expected ringR ~119, got ${gFit.ringR}`)
assert.ok(Math.abs(gFit.height - 343.4) < 1e-6, `expected height ~343.4, got ${gFit.height}`)
assert.ok(Math.abs(gFit.cy - 162.2) < 1e-6, `expected cy ~162.2, got ${gFit.cy}`)
assert.ok(Math.abs((gFit.cy - gFit.ringR - gFit.nodeD / 2) - gFit.pad) < 1e-6, "top node top === pad")
assert.ok(Math.abs((gFit.cy + gFit.ringR + gFit.nodeD / 2 + 19) - (gFit.height - gFit.pad)) < 1e-6, "bottom label fits inside pad")
// Tall wide pane & 4K maximized screens: ringR stays capped at 180 * u, centered vertically.
const gWide = M.mapGeometry(700, 800, 1, 19, false)
assert.strictEqual(gWide.ringR, 180)
assert.strictEqual(gWide.cy, 390.5)
assert.strictEqual(gWide.height, 800)
const g4k = M.mapGeometry(2000, 1800, 1, 19, false)
assert.strictEqual(g4k.ringR, 180)
assert.strictEqual(g4k.cy, 890.5)
assert.strictEqual(g4k.height, 1800)
// Wide panel & fixed-height sizes: agents, labels and pull-away stay inside.
for (const [w, h] of [[340, 300], [410, 300], [560, 380], [860, 585], [860, 900], [600, 1000], [300, 300],
                      [374, 340], [496, 460], [496, 520], [374, 900],
                      // exact left-pane sizes: auto height at 680/790/900 px, a set height (square)
                      [374, 344], [435, 400], [496, 456], [374, 374], [496, 496]]) {
  const label = 16
  const g = M.mapGeometry(w, h, 1, 2 + label)
  assert.ok(g.ringR > g.hubR + g.nodeD / 2, `ring clear of the hub at ${w}x${h}`)
  assert.ok(g.cy + g.ringR + g.nodeD / 2 + 2 + label <= h, `name below the lowest agent fits at ${w}x${h}`)
  assert.ok(g.cy - g.ringR - g.nodeD / 2 >= 0, `top agent inside at ${w}x${h}`)
  // Straight up from the top agent: the furthest point a drag reaches disconnects.
  assert.strictEqual(M.dropAction(g.cx, g.cy - g.reach, g.cx, g.cy, g.hubR, g.ringR, true, g.reach), "disconnect", `pull-away reachable at ${w}x${h}`)
  // Its own place on the ring does nothing; the hub connects.
  assert.strictEqual(M.dropAction(g.cx, g.cy - g.ringR, g.cx, g.cy, g.hubR, g.ringR, true, g.reach), "none")
  assert.strictEqual(M.dropAction(g.cx + g.hubR, g.cy, g.cx, g.cy, g.hubR, g.ringR, false, g.reach), "connect")
}
assert.deepStrictEqual(M.mapGeometry(0, 0, 1).cx, 0)

// Live seconds count only for active works.
assert.strictEqual(M.liveSeconds({ status: "active", active_seconds: 60 }, 1000, 31000), 90)
assert.strictEqual(M.liveSeconds({ status: "paused", active_seconds: 60 }, 1000, 31000), 60)
assert.strictEqual(M.liveSeconds({ status: "active", active_seconds: 60 }, 5000, 1000), 60)
assert.strictEqual(M.clock(3725), "1:02:05")
assert.strictEqual(M.clock(-4), "0:00:00")
assert.deepStrictEqual(M.hm(3900), { h: 1, m: 5, mm: "05" })
assert.deepStrictEqual(M.hm(59), { h: 0, m: 0, mm: "00" })

// Timeline blocks for a local day.
const day = "2026-12-05"
const at = (h, m) => new Date(2026, 11, 5, h, m).toISOString()
const blocks = M.dayBlocks([
  { started_at: at(6, 0), ended_at: at(12, 0), agent: "claude" },
  { started_at: new Date(2026, 11, 4, 23, 0).toISOString(), ended_at: at(1, 0), agent: "goose" },
  { started_at: at(18, 0), ended_at: at(18, 0), agent: "codex" },
  { started_at: "nonsense", agent: "x" },
], day, Date.now())
assert.strictEqual(blocks.length, 3)
assert.ok(Math.abs(blocks[0].from - 0.25) < 1e-9 && Math.abs(blocks[0].to - 0.5) < 1e-9)
assert.strictEqual(blocks[0].color, M.AGENTS.claude.color)
assert.strictEqual(blocks[1].from, 0)  // cut at midnight
assert.ok(blocks[2].to > blocks[2].from)  // minimum width
assert.deepStrictEqual(M.dayBlocks([], "bad", 0), [])
// A running work (no end) reaches "now".
const running = M.dayBlocks([{ status: "active", started_at: at(10, 0), ended_at: null, agent: "claude" }], day, new Date(2026, 11, 5, 16, 0).getTime())
assert.ok(Math.abs(running[0].to - 16 / 24) < 1e-9)

// Lanes: without splitLanes all in lane 0; with it, overlapping works split in two.
assert.ok(blocks.every(b => b.lane === 0 && b.lanes === 1))
const laneWorks = [
  { started_at: at(9, 0), ended_at: at(11, 0), agent: "claude" },   // A
  { started_at: at(10, 0), ended_at: at(12, 0), agent: "goose" },   // B overlaps A
  { started_at: at(11, 30), ended_at: at(13, 0), agent: "codex" },  // C: A has ended, B not
  { started_at: at(14, 0), ended_at: at(15, 0), agent: "agy" },     // D: free again
]
const lanes = M.dayBlocks(laneWorks, day, Date.now(), true)
assert.deepStrictEqual(lanes.map(b => b.work.agent), ["claude", "goose", "codex", "agy"])  // input order kept
assert.deepStrictEqual(lanes.map(b => b.lane), [0, 1, 0, 0])
assert.ok(lanes.every(b => b.lanes === 2))
assert.deepStrictEqual(M.dayBlocks(laneWorks, day, Date.now(), false).map(b => b.lane), [0, 0, 0, 0])
// No overlap: one lane even when splitting; back-to-back works do not overlap.
const seq = M.dayBlocks([
  { started_at: at(8, 0), ended_at: at(9, 0), agent: "claude" },
  { started_at: at(9, 0), ended_at: at(10, 0), agent: "claude" },
], day, Date.now(), true)
assert.deepStrictEqual(seq.map(b => [b.lane, b.lanes]), [[0, 1], [0, 1]])
// Three at once: the third takes the lane that frees up first.
const three = M.dayBlocks([
  { started_at: at(9, 0), ended_at: at(12, 0), agent: "claude" },
  { started_at: at(9, 30), ended_at: at(10, 0), agent: "goose" },
  { started_at: at(9, 45), ended_at: at(11, 0), agent: "codex" },
], day, Date.now(), true)
assert.deepStrictEqual(three.map(b => b.lane), [0, 1, 1])
// Unsorted input gets the same lanes as sorted input.
const rev = M.dayBlocks(laneWorks.slice().reverse(), day, Date.now(), true)
assert.deepStrictEqual(rev.map(b => b.lane), [0, 0, 1, 0])
assert.deepStrictEqual(M.dayBlocks([laneWorks[0]], day, Date.now(), true).map(b => [b.lane, b.lanes]), [[0, 1]])

// Daily bars: last N days, stacked parts, max.
const bars = M.dailyBars([
  { day: "a", active_seconds: 10, by_agent: {} },
  { day: "b", active_seconds: 300, by_agent: { "claude-code": 200, goose: 100, zero: 0 } },
  { day: "c", active_seconds: 50, by_agent: { goose: 50 } },
], 2)
assert.deepStrictEqual(bars.bars.map(b => b.day), ["b", "c"])
assert.strictEqual(bars.max, 300)
assert.deepStrictEqual(bars.bars[0].parts.map(p => p.agent), ["claude-code", "goose"])
// The 30-day series of stats (30d / all) gives 30 bars; fewer days give what there is.
const month = Array.from({ length: 30 }, (_, i) => ({ day: "d" + i, active_seconds: i * 60, by_agent: { claude: i * 60 } }))
assert.strictEqual(M.dailyBars(month, 30).bars.length, 30)
assert.strictEqual(M.dailyBars(month, 30).max, 29 * 60)
assert.strictEqual(M.dailyBars(month.slice(0, 5), 30).bars.length, 5)

// Filter choices: distinct, case-insensitive, merged, sorted.
const days = [{ works: [{ topic: "Web" }, { topic: "web" }, { topic: "Api" }, { topic: "" }] }]
assert.deepStrictEqual(M.collect(days, "topic", ["Zeta"]), ["Api", "Web", "Zeta"])

// Signature ignores running clocks.
const s1 = { today: { day: "d", live: [{ id: "w1", status: "active", active_seconds: 5 }], done: [] }, stats7: { totals: { works: 1, active_seconds: 5 } } }
const s2 = JSON.parse(JSON.stringify(s1)); s2.today.live[0].active_seconds = 99; s2.stats7.totals.active_seconds = 99
assert.strictEqual(M.signature(s1), M.signature(s2))
s2.today.live[0].status = "paused"
assert.notStrictEqual(M.signature(s1), M.signature(s2))
assert.strictEqual(typeof M.signature(null), "string")

console.log("Model.js: all checks passed")

// Topic keys (Settings → Topics): spaces collapsed, trimmed, lower case; empty = General.
assert.strictEqual(M.topicKey("  Holiday \t TRIP "), "holiday trip")
assert.strictEqual(M.topicKey(""), "general")
assert.strictEqual(M.topicKey(null), "general")
assert.strictEqual(M.topicKey("Tax & Finance"), "tax finance")

// Topic groups helpers: icons, regex validation, group-mode dailyBars & weeklyBars.
assert.strictEqual(M.GROUP_ICONS.length, 16)
assert.ok(M.groupIconGlyph("code").length > 0)
assert.strictEqual(M.groupIconGlyph("unknown-icon"), M.groupIconGlyph("folder"))

// Shared regex subset fixture (docs/topic_groups_cases.json regex_syntax, §8.6, §9.2, §11).
const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "docs", "topic_groups_cases.json"), "utf8"))
assert.ok(Array.isArray(fixture.regex_syntax) && fixture.regex_syntax.length >= 55)
for (const entry of fixture.regex_syntax) {
  const err = M.validateRegex(entry.pattern)
  assert.strictEqual(err === "", entry.ok, `regex_syntax ${JSON.stringify(entry.pattern)} expected ok=${entry.ok}, got err=${JSON.stringify(err)}`)
}
assert.notStrictEqual(M.validateRegex("a".repeat(81)), "")

// Round 4 (§11.1–§11.7, §9.2): final regex safety rule, error text, timing, emojis, lone surrogates, code point length.
const expectedTooComplex = "Too complex: use at most one ?, *, + or {n,m}, and only after a single character or class."
assert.strictEqual(M.REGEX_TOO_COMPLEX, expectedTooComplex)
for (const bad of ["(?:ab)+", "((a|aa))+b", "(ab){2}", "(ab){1,1}", "(a)?", "(a|a)*b", "(a|aa)*c", "(a\\|b)*", ".?".repeat(26) + "!", "a{0,100}".repeat(4) + "b", "a?b?", "^v\\d{1,3}\\.\\d+", "v\\d+\\.\\d+", ".*.*.*.*.*x", ".*x.+", "a{2,}b*", "a+|b+", "(a|b)(c|d)", "(?:a|b)x(?:c|d)", "((a|b)|c)", "(a|a)".repeat(15) + ".*!", ".*.{100}.{100}!", "\\d{60}\\d{60}", "(?:a|b|c).*.{99}!", "(?:" + Array(32).fill("a").join("|") + ").*.{50}!", "a|b|c|(?:d|e).{40}"]) {
  assert.strictEqual(M.validateRegex(bad), expectedTooComplex, `expected §11.4 refusal for ${bad}`)
}
for (const bad of ["a{0005}", "a{1,0100}", "[🙏-😀]"]) {
  assert.notStrictEqual(M.validateRegex(bad), "", `expected refusal for ${bad}`)
}
for (const good of ["(gimp|krita) .*", "^v\\d+", "photo|image|picture", "(a|b)x|c|d", "x{3}y{2}z*", "a{3,3}b{2,2}c+", "a{3}?b{2}c?", "[a-c]x{2,3}?", "a+?", "a??", "fix(ed|es) bug", "a\\d{4}-\\d{2}", "x{100}", "\\d{50}\\d{50}", "[^!]*[a-z]{100}!", "(?:a|a).*.{99}!", "a{005}", "[a|b]*", "🚀", "[😀-🙏]", "🚀".repeat(80)]) {
  assert.strictEqual(M.validateRegex(good), "", `expected acceptance for ${good}`)
}
assert.notStrictEqual(M.validateRegex("🚀".repeat(81)), "")
assert.strictEqual(M.codePointLength("🚀".repeat(80)), 80)
assert.strictEqual(M.codePointLength("🚀"), 1)

// Worst accepted patterns on a 200-char subject stay fast.
const subj200 = "a".repeat(200)
for (const pat of ["(?:a|a).*.{99}!", "(a|aa).*.{99}!", "[^!]*[a-z]{100}!", ".*" + "a".repeat(77) + "!", "a{0,50}a{50}b", "(a|aa|aaa|aaaa).*a{49}!", "(" + Array(20).fill("a").join("|") + ").*a{9}!"]) {
  assert.strictEqual(M.validateRegex(pat), "")
  const rx = new RegExp(pat, "iu")
  const t0 = performance.now()
  assert.strictEqual(rx.test(subj200), false)
  assert.ok(performance.now() - t0 < 200, `${pat} exceeded 200 ms`)
}

// Lone surrogates and §9.2 control/format characters refused in regex, folded to space in cleanRuleText.
for (const ch of ["\x00", "\x1f", "\x7f", "\x9f", "\u200b", "\u200e", "\u200f", "\u2028", "\u2029", "\u202a", "\u202e", "\u2060", "\u2066", "\u2069", "\ufeff", "\ufff9", "\ufffb", "\ud800", "\ud83d", "\udfff"]) {
  assert.notStrictEqual(M.validateRegex("a" + ch + "b"), "", `expected ctrl refusal for U+${ch.charCodeAt(0).toString(16)}`)
  assert.strictEqual(M.cleanRuleText("smart" + ch + "home"), "smart home")
}
assert.strictEqual(M.cleanRuleText("\u200b\u202e\ufeff"), "")
assert.strictEqual(M.cleanRuleText("  🚀\u200b🚀  "), "🚀 🚀")

// Signature & topicGroupsSignature change on any topic_groups content change (rule text/match/field, pinned topic, custom flag).
const sgBase = {
  today: { day: "2026-12-06", live: [], done: [] },
  stats7: { totals: { works: 1 } },
  topic_groups_custom: true,
  topic_groups: [{ id: "coding", name: "Vibe coding", color: "#4dd6c8", icon: "code",
    topics: [{ id: "61", key: "alpha" }], rules: [{ field: "topic", match: "contains", text: "foo" }] }],
}
const sgSame = JSON.parse(JSON.stringify(sgBase))
assert.strictEqual(M.signature(sgBase), M.signature(sgSame))
assert.strictEqual(M.topicGroupsSignature(sgBase), M.topicGroupsSignature(sgSame))
const sgRuleText = JSON.parse(JSON.stringify(sgBase)); sgRuleText.topic_groups[0].rules[0].text = "bar"
assert.notStrictEqual(M.signature(sgBase), M.signature(sgRuleText))
assert.notStrictEqual(M.topicGroupsSignature(sgBase), M.topicGroupsSignature(sgRuleText))
const sgRuleMatch = JSON.parse(JSON.stringify(sgBase)); sgRuleMatch.topic_groups[0].rules[0].match = "is"
assert.notStrictEqual(M.signature(sgBase), M.signature(sgRuleMatch))
const sgPinSwap = JSON.parse(JSON.stringify(sgBase)); sgPinSwap.topic_groups[0].topics[0] = { id: "62", key: "beta" }
assert.notStrictEqual(M.signature(sgBase), M.signature(sgPinSwap))
const sgCustom = JSON.parse(JSON.stringify(sgBase)); sgCustom.topic_groups_custom = false
assert.notStrictEqual(M.signature(sgBase), M.signature(sgCustom))
assert.notStrictEqual(M.topicGroupsSignature(sgBase), M.topicGroupsSignature(sgCustom))
assert.strictEqual(M.topicGroupsSignature({}), "")

const gbars = M.dailyBars([
  { day: "2026-12-05", active_seconds: 600, by_agent: { claude: 600 }, by_group: { coding: 400, mail: 200 } },
], 7, "group", id => id === "coding" ? "#4dd6c8" : "#f5a97f")
assert.strictEqual(gbars.max, 600)
assert.deepStrictEqual(gbars.bars[0].parts, [
  { group: "coding", seconds: 400, color: "#4dd6c8" },
  { group: "mail", seconds: 200, color: "#f5a97f" },
])

const wbars = M.weeklyBars([
  { week: "2026-W48", active_seconds: 300, by_group: { coding: 300 } },
  { week: "2026-W49", active_seconds: 900, by_group: { coding: 600, mail: 300 } },
], id => id === "coding" ? "#4dd6c8" : "#f5a97f")
assert.strictEqual(wbars.max, 900)
assert.strictEqual(wbars.bars.length, 2)
assert.strictEqual(wbars.bars[1].parts.length, 2)

// Topic clustering parity with maprisma-ai-monitor (Today/History + Stats by_topic).
const workClusters = M.groupWorksByTopicCluster([
  { id: "w1", topic: "Maprisma Settings", group: "system", agent: "Antigravity", active_seconds: 180, started_at: "2026-12-11T15:00:00Z" },
  { id: "w2", topic: "Maprisma Settings Release", group: "coding", agent: "Antigravity", active_seconds: 60, started_at: "2026-12-11T14:00:00Z" },
  { id: "w3", topic: "Maprisma Screenshot", group: "coding", agent: "Claude Code", active_seconds: 1200, started_at: "2026-12-11T13:00:00Z" },
  { id: "w4", topic: "Gaming", group: "uncategorised", agent: "Antigravity", active_seconds: 60, started_at: "2026-12-11T16:00:00Z" },
  { id: "w5", topic: "Linux Gaming", group: "uncategorised", agent: "Antigravity", active_seconds: 480, started_at: "2026-12-11T14:30:00Z" },
  { id: "w6", topic: "Pi CLI", group: "uncategorised", agent: "Antigravity", active_seconds: 30, started_at: "2026-12-11T12:00:00Z" },
  { id: "w7", topic: "Pi Review", group: "uncategorised", agent: "Antigravity", active_seconds: 60, started_at: "2026-12-11T11:00:00Z" },
  { id: "w8", topic: "Home Assistant", group: "home", agent: "Antigravity", active_seconds: 100, started_at: "2026-12-11T10:00:00Z" },
  { id: "w9", topic: "Home Renovation", group: "personal", agent: "Antigravity", active_seconds: 100, started_at: "2026-12-11T09:00:00Z" },
])
assert.deepStrictEqual(
  workClusters.map(c => c.label),
  ["Gaming", "Maprisma", "Pi", "Home Assistant", "Home Renovation"],
)
assert.strictEqual(workClusters[0].totalWorks, 2)
assert.strictEqual(workClusters[0].totalSeconds, 540)
assert.strictEqual(workClusters[1].totalWorks, 3)
assert.strictEqual(workClusters[1].group, "coding")
assert.strictEqual(workClusters[2].totalWorks, 2)

// Unicode topicKey parity (Straße == Strasse) + id desc tie-break.
const uniClusters = M.groupWorksByTopicCluster([
  { id: "w1", topic: "Straße", started_at: "2026-12-11T10:00:00Z" },
  { id: "w2", topic: "Strasse", started_at: "2026-12-11T10:00:00Z" },
])
assert.strictEqual(uniClusters.length, 1)
assert.deepStrictEqual(uniClusters[0].works.map(w => w.id), ["w2", "w1"])

// Stats clustering handles missing topic_key/group (clean_groups output) and zero-duration share fallback.
const statClusters = M.clusterTopicStats([
  { key: "Maprisma", works: 79, active_seconds: 77760, group: "coding", color: "#4dd6c8" },
  { key: "Maprisma Kit", works: 31, active_seconds: 23940, group: "coding", color: "#4dd6c8" },
  { key: "Maprisma kits", works: 3, active_seconds: 2400 },
  { key: "AI Monitor", works: 32, active_seconds: 18480, group: "coding", color: "#4dd6c8" },
])
assert.strictEqual(statClusters.length, 2)
assert.strictEqual(statClusters[0].label, "Maprisma")
assert.strictEqual(statClusters[0].works, 113)
assert.strictEqual(statClusters[0].rows.length, 3)
assert.ok(Math.abs(statClusters[0].share - 104100 / (104100 + 18480)) < 1e-6)

const zeroStats = M.clusterTopicStats([
  { key: "Maprisma Settings", works: 3, active_seconds: 0 },
  { key: "Maprisma Mail", works: 1, active_seconds: 0 },
  { key: "Research", works: 4, active_seconds: 0 },
])
assert.strictEqual(zeroStats.length, 2)
assert.ok(Math.abs(zeroStats[0].share - 0.5) < 1e-6)
assert.ok(Math.abs(zeroStats[1].share - 0.5) < 1e-6)

// safeRepoUrl, shortGitRange, formatHandoffText (AI Journal Everyday/Developer modes)
assert.strictEqual(M.safeRepoUrl("https://github.com/uBruckhaus/omarchy-ai-monitor"), "https://github.com/uBruckhaus/omarchy-ai-monitor")
assert.strictEqual(M.safeRepoUrl("https://gitlab.com/org/repo/-/commit/abc1234"), "https://gitlab.com/org/repo/-/commit/abc1234")
assert.strictEqual(M.safeRepoUrl("javascript:alert(1)"), "")
assert.strictEqual(M.safeRepoUrl("https://evil.example/a/b"), "")
assert.strictEqual(M.safeRepoUrl("https://github.com/a/b/../c"), "")

assert.strictEqual(M.shortGitRange({ git_base_sha: "abcdef123456", git_head_sha: "9876543210ff" }), "abcdef1..9876543")
assert.strictEqual(M.shortGitRange({ git_head_sha: "9876543210ff" }), "9876543")
assert.strictEqual(M.shortGitRange({}), "")

const sampleWork = {
  title: "Plan summer trip",
  topic: "Travel",
  agent: "Claude",
  summary: "Compared night trains from Munich to Rome.",
  highlights: ["Booked flexible ticket", "Saved hotel shortlist"],
  repo_name: "trip-notes",
  repo_branch: "main",
  git_base_sha: "1111111aaaa",
  git_head_sha: "2222222bbbb",
  github_url: "https://github.com/uBruckhaus/trip-notes",
}
const everydayHandoff = M.formatHandoffText(sampleWork, false)
assert.ok(everydayHandoff.includes("Previous task: Plan summer trip [Travel] — via Claude"))
assert.ok(everydayHandoff.includes("Summary: Compared night trains"))
assert.ok(everydayHandoff.includes("- Booked flexible ticket"))
assert.ok(!everydayHandoff.includes("Repository:"))
assert.ok(!everydayHandoff.includes("https://github.com"))

const devHandoff = M.formatHandoffText(sampleWork, true)
assert.ok(devHandoff.includes("Repository: trip-notes @main (1111111..2222222)"))
assert.ok(devHandoff.includes("Link: https://github.com/uBruckhaus/trip-notes"))

// Phase B: paused cutoff, true-timestamp lanes, overflowed, DST ticks, metrics, impact.
{
  const d = "2026-12-19"
  const mk = (h, m, s = 0) => new Date(2026, 11, 19, h, m, s).toISOString()
  // Two consecutive 1-minute tasks should NOT falsely overlap on visual min width.
  const bSeq = M.dayBlocks([
    { id: "a", status: "done", started_at: mk(10, 0), ended_at: mk(10, 1), agent: "claude" },
    { id: "b", status: "done", started_at: mk(10, 1), ended_at: mk(10, 2), agent: "codex" },
  ], d, new Date(2026, 11, 19, 12, 0).getTime(), true)
  assert.strictEqual(bSeq[0].lanes, 1)
  assert.strictEqual(bSeq[0].overflowed, false)

  // Paused work cuts off at paused_at, not nowMs.
  const bPaused = M.dayBlocks([
    { id: "p", status: "paused", started_at: mk(9, 0), paused_at: mk(9, 30), agent: "claude" },
  ], d, new Date(2026, 11, 19, 18, 0).getTime(), true)
  assert.ok(bPaused[0].rawTo < 0.41, `paused block should stop at 09:30, got ${bPaused[0].rawTo}`)

  // 3 concurrent tasks mark overflowed on the 3rd.
  const bOv = M.dayBlocks([
    { id: "1", status: "done", started_at: mk(10, 0), ended_at: mk(11, 0), agent: "claude" },
    { id: "2", status: "done", started_at: mk(10, 10), ended_at: mk(11, 0), agent: "codex" },
    { id: "3", status: "done", started_at: mk(10, 20), ended_at: mk(11, 0), agent: "gemini" },
  ], d, new Date(2026, 11, 19, 12, 0).getTime(), true)
  assert.strictEqual(bOv[2].overflowed, true)

  const ticks = M.dayTickFractions(d)
  assert.strictEqual(ticks.length, 5)
  assert.strictEqual(ticks[0].fraction, 0)
  assert.strictEqual(ticks[4].fraction, 1)

  const db = M.dailyBars([{
    day: d, active_seconds: 600, by_agent: { claude: 600 },
    tokens: 1500, tokens_by_agent: { claude: 1500 },
    cost_usd: 0.25, cost_by_agent: { claude: 0.25 },
  }], 7, "agent", null, "tokens")
  assert.strictEqual(db.max, 1500)
  assert.strictEqual(db.bars[0].parts[0].value, 1500)

  const dbCost = M.dailyBars([{
    day: d, active_seconds: 600, by_agent: { claude: 600 },
    tokens: 1500, tokens_by_agent: { claude: 1500 },
    cost_usd: 0.25, cost_by_agent: { claude: 0.25 },
  }], 7, "agent", null, "cost")
  assert.strictEqual(dbCost.max, 0.25)

  const imp = M.estimateImpact({
    works: 4, works_with_tokens: 2,
    input_tokens: 1000, output_tokens: 500, cache_read_tokens: 10000, cache_write_tokens: 500,
    reasoning_tokens: 5000,
  }, {
    version: "2026.12-default", updated_at: "2026-12-19", cache_read_weight: 0.1,
    energy_wh_per_1k_tokens: { low: 0.3, mid: 1.0, high: 2.5 },
    direct_water_ml_per_1k_tokens: { low: 0.05, mid: 0.6, high: 3.5 },
    indirect_water_ml_per_1k_tokens: { low: 0.5, mid: 2.8, high: 9.0 },
  })
  assert.strictEqual(imp.activeTokens, 3000)
  assert.ok(Math.abs(imp.energyWh.mid - 3.0) < 1e-6)
  assert.ok(Math.abs(imp.totalWaterMl.mid - 10.2) < 1e-6)
  assert.strictEqual(M.estimateImpact({ works: 1, works_with_tokens: 0 }, {}), null)
}
