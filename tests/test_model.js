// node tests/test_model.js — unit checks for Model.js (the panel's pure view logic).
const fs = require("fs")
const path = require("path")
const assert = require("assert")
const src = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8").replace(".pragma library", "")
const M = {}
new Function("M", src + "\nObject.assign(M, {AGENTS, matchAgent, initials, agentColor, worksOf, ring, dropAction, liveSeconds, clock, hm, localDay, dayBlocks, dailyBars, collect, signature})")(M)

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
const running = M.dayBlocks([{ started_at: at(10, 0), ended_at: null, agent: "claude" }], day, new Date(2026, 11, 5, 16, 0).getTime())
assert.ok(Math.abs(running[0].to - 16 / 24) < 1e-9)

// Daily bars: last N days, stacked parts, max.
const bars = M.dailyBars([
  { day: "a", active_seconds: 10, by_agent: {} },
  { day: "b", active_seconds: 300, by_agent: { "claude-code": 200, goose: 100, zero: 0 } },
  { day: "c", active_seconds: 50, by_agent: { goose: 50 } },
], 2)
assert.deepStrictEqual(bars.bars.map(b => b.day), ["b", "c"])
assert.strictEqual(bars.max, 300)
assert.deepStrictEqual(bars.bars[0].parts.map(p => p.agent), ["claude-code", "goose"])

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
