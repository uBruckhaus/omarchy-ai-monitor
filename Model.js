.pragma library
// Pure view logic for the AI Monitor panel (no QML types, testable with node:
// node tests/test_model.js). Every text that reaches here is already plain
// and length-capped by scripts/monitor.py.

// Known agents (connect.py ids): short initials for the map, a fixed colour for
// the timeline, stats bars and the map, and the names their MCP clients report
// (same table as AGENT_ALIASES in scripts/store.py).
var AGENTS = {
  claude:   { short: "Cl", color: "#d97757", pattern: /claude/i },
  agy:      { short: "Ag", color: "#5b8def", pattern: /antigravity|(^|[^a-z])agy([^a-z]|$)/i },
  gemini:   { short: "Ge", color: "#a78bfa", pattern: /gemini/i },
  opencode: { short: "Oc", color: "#9cba64", pattern: /open.?code/i },
  copilot:  { short: "Co", color: "#56b6c2", pattern: /copilot/i },
  lmstudio: { short: "LM", color: "#e0b45e", pattern: /lm.?studio|(^|[^a-z])lms([^a-z]|$)/i },
  codex:    { short: "Cx", color: "#5fb38f", pattern: /codex/i },
  goose:    { short: "Go", color: "#e06c75", pattern: /goose/i },
  pi:       { short: "Pi", color: "#4ec9b0", pattern: /^pi(?:[\s_-]+(?:coding[\s_-]*)?agent)?$/i }
}
// Checked in this order: Antigravity before Gemini (its client may mention Gemini).
var ORDER = ["agy", "claude", "gemini", "opencode", "copilot", "lmstudio", "codex", "goose", "pi"]
var EXTRA_COLORS = ["#c678dd", "#61afef", "#d19a66", "#98c379", "#be5046", "#7f848e"]

// Topic group icons (docs/TOPIC-GROUPS.md §5) -> Nerd Font MDI glyphs.
var GROUP_ICONS = [
  "code", "mail", "image", "computer", "edit", "school", "home", "event",
  "folder", "help", "chart", "music", "game", "work", "star", "build"
]
var GROUP_ICON_GLYPHS = {
  code:     "\u{F0174}",
  mail:     "\u{F01EE}",
  image:    "\u{F02E9}",
  computer: "\u{F0379}",
  edit:     "\u{F03EB}",
  school:   "\u{F0474}",
  home:     "\u{F02DC}",
  event:    "\u{F00ED}",
  folder:   "\u{F024B}",
  help:     "\u{F02D7}",
  chart:    "\u{F0128}",
  music:    "\u{F0387}",
  game:     "\u{F0297}",
  work:     "\u{F00D6}",
  star:     "\u{F04CE}",
  build:    "\u{F05B7}"
}
var GROUP_PALETTE = [
  "#4dd6c8", "#f5a97f", "#c6a0f6", "#8aadf4",
  "#eed49f", "#a6da95", "#f0c6c6", "#ee99a0",
  "#6e738d", "#b4befe", "#f9e2af", "#fab387"
]
var UNCATEGORISED_COLOR = "#6e738d"

function groupIconGlyph(name) {
  return GROUP_ICON_GLYPHS[String(name || "")] || GROUP_ICON_GLYPHS.folder
}

// Decode a JS string into Unicode code points (valid surrogate pairs -> single
// astral code point 0x10000..0x10FFFF; lone surrogates stay 0xD800..0xDFFF).
// Done explicitly rather than via Array.from() or /[\ud800-\udfff]/u because
// Qt6 QV4's Array.from and surrogate-range /u regexes miscount surrogate pairs.
function _codePoints(s) {
  var out = []
  for (var i = 0; i < s.length; i++) {
    var c = s.charCodeAt(i)
    if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) {
      var next = s.charCodeAt(i + 1)
      if (next >= 0xdc00 && next <= 0xdfff) {
        out.push(((c - 0xd800) << 10) + (next - 0xdc00) + 0x10000)
        i++
        continue
      }
    }
    out.push(c)
  }
  return out
}

// Shared §9.2 control-character set (plus lone surrogates, 0xD800..0xDFFF).
function _isRuleCtrl(cp) {
  if (cp <= 0x001f) return true
  if (cp >= 0x007f && cp <= 0x009f) return true
  if (cp >= 0xd800 && cp <= 0xdfff) return true
  if (cp === 0x200b || cp === 0x200e || cp === 0x200f) return true
  if (cp === 0x2028 || cp === 0x2029) return true
  if (cp >= 0x202a && cp <= 0x202e) return true
  if (cp === 0x2060) return true
  if (cp >= 0x2066 && cp <= 0x2069) return true
  if (cp === 0xfeff) return true
  if (cp >= 0xfff9 && cp <= 0xfffb) return true
  return false
}

function codePointLength(text) {
  if (typeof text !== "string" || text.length === 0) return 0
  return _codePoints(text).length
}

function cleanRuleText(text) {
  if (typeof text !== "string" || text.length === 0) return ""
  var cps = _codePoints(text)
  var parts = []
  for (var i = 0; i < cps.length; i++) {
    var cp = cps[i]
    parts.push(_isRuleCtrl(cp) ? " " : String.fromCodePoint(cp))
  }
  return parts.join("").replace(/\s+/g, " ").trim()
}

var _REGEX_SHORTHANDS = "dsDS"
var _REGEX_ESCAPED_PUNCT = ".\\()[]{}*+?|^$/"
var _REGEX_MAX_QUANT = 100
var _REGEX_MAX_BRANCH_BUDGET = 200
var REGEX_TOO_COMPLEX = "Too complex: use at most one ?, *, + or {n,m}, and only after a single character or class."

// Shared Dart/Python regex subset validator (docs/TOPIC-GROUPS.md §8.6, §9.2, §11).
function validateRegex(text) {
  if (typeof text !== "string" || text.length === 0) return "Pattern must not be empty."
  var s = text
  var cps = _codePoints(s)
  var n = cps.length
  if (n > 80) return "Pattern must be at most 80 characters."
  var chars = []
  for (var i = 0; i < n; i++) {
    if (_isRuleCtrl(cps[i])) return "Pattern contains unsupported characters."
    chars.push(String.fromCodePoint(cps[i]))
  }

  var pos = 0
  var variableCount = 0
  var braceTotal = 0
  var altGroupCount = 0
  var topAlts = 1
  var groupAlts = 1
  var tooComplex = false

  function parseClass() {
    if (pos < n && chars[pos] === "^") pos++
    var count = 0
    while (pos < n && chars[pos] !== "]") {
      var c = chars[pos]
      var isSingle = true
      var startCode = -1
      if (c === "[") return "POSIX classes and nested brackets are not supported."
      if (c === "\\") {
        pos++
        if (pos >= n) return "Trailing backslash in character class."
        var esc = chars[pos++]
        if (_REGEX_SHORTHANDS.indexOf(esc) >= 0) {
          isSingle = false
        } else if (_REGEX_ESCAPED_PUNCT.indexOf(esc) >= 0) {
          startCode = esc.charCodeAt(0)
        } else {
          return "Unsupported escape \\" + esc + "."
        }
      } else {
        startCode = cps[pos++]
      }
      count++
      if (pos < n && chars[pos] === "-" && pos + 1 < n && chars[pos + 1] !== "]") {
        if (!isSingle) return "Invalid range in character class."
        pos++
        var ec = chars[pos]
        var endCode = -1
        if (ec === "[") return "POSIX classes and nested brackets are not supported."
        if (ec === "\\") {
          pos++
          if (pos >= n) return "Trailing backslash in character class."
          var esc2 = chars[pos++]
          if (_REGEX_ESCAPED_PUNCT.indexOf(esc2) >= 0) {
            endCode = esc2.charCodeAt(0)
          } else {
            return "Invalid range endpoint in character class."
          }
        } else {
          endCode = cps[pos++]
        }
        if (startCode > endCode) return "Character range is out of order."
      }
    }
    if (pos >= n || chars[pos] !== "]") return "Unclosed character class."
    if (count === 0) return "Empty character class is not allowed."
    pos++
    return ""
  }

  function parseQuantifier() {
    if (pos >= n) return ""
    var c = chars[pos]
    var isVariable = false
    var braceAdd = 0
    if (c === "*" || c === "+" || c === "?") {
      pos++
      isVariable = true
    } else if (c === "{") {
      pos++
      var start = pos
      while (pos < n && chars[pos] >= "0" && chars[pos] <= "9") pos++
      if (pos === start || pos - start > 3) return "Invalid quantifier."
      var lo = Number(chars.slice(start, pos).join(""))
      if (lo > _REGEX_MAX_QUANT) return "Quantifier exceeds 100."
      if (pos < n && chars[pos] === ",") {
        pos++
        if (pos < n && chars[pos] === "}") {
          pos++
          isVariable = true
          braceAdd = lo
        } else {
          var mStart = pos
          while (pos < n && chars[pos] >= "0" && chars[pos] <= "9") pos++
          if (pos === mStart || pos - mStart > 3 || pos >= n || chars[pos] !== "}") {
            return "Invalid quantifier."
          }
          var hi = Number(chars.slice(mStart, pos).join(""))
          if (hi > _REGEX_MAX_QUANT) return "Quantifier exceeds 100."
          if (hi < lo) return "Quantifier range is out of order."
          pos++
          isVariable = hi > lo
          braceAdd = hi
        }
      } else if (pos < n && chars[pos] === "}") {
        pos++
        braceAdd = lo
      } else {
        return "Invalid quantifier."
      }
    } else {
      return ""
    }
    if (pos < n && chars[pos] === "?") pos++
    if (pos < n && (chars[pos] === "*" || chars[pos] === "+" || chars[pos] === "?" || chars[pos] === "{")) {
      return "Possessive or chained quantifiers are not supported."
    }
    if (braceAdd > 0) {
      braceTotal += braceAdd
      if (braceTotal > _REGEX_MAX_QUANT) tooComplex = true
    }
    if (isVariable) {
      variableCount++
      if (variableCount > 1) tooComplex = true
    }
    return ""
  }

  function parseAlternation(depth) {
    if (depth > 40) return "Pattern nesting is too deep."
    var alts = 1
    while (true) {
      while (pos < n && chars[pos] !== "|" && chars[pos] !== ")") {
        var c = chars[pos]
        if (c === "^" || c === "$") {
          pos++
          if (pos < n && (chars[pos] === "*" || chars[pos] === "+" || chars[pos] === "?" || chars[pos] === "{")) {
            return "Anchors cannot be quantified."
          }
        } else if (c === ".") {
          pos++
          var qDot = parseQuantifier()
          if (qDot !== "") return qDot
        } else if (c === "(") {
          pos++
          if (pos < n && chars[pos] === "?") {
            if (pos + 1 < n && chars[pos + 1] === ":") {
              pos += 2
            } else {
              return "Only (?:...) non-capturing groups are supported."
            }
          }
          var innerErr = parseAlternation(depth + 1)
          if (innerErr !== "") return innerErr
          if (pos >= n || chars[pos] !== ")") return "Unclosed group."
          pos++
          if (pos < n && (chars[pos] === "*" || chars[pos] === "+" || chars[pos] === "?" || chars[pos] === "{")) {
            // Quantified group: too complex (§11.1), but finish the syntax check first.
            tooComplex = true
            var groupQuantErr = parseQuantifier()
            if (groupQuantErr !== "") return groupQuantErr
          }
        } else if (c === "[") {
          pos++
          var clsErr = parseClass()
          if (clsErr !== "") return clsErr
          var qCls = parseQuantifier()
          if (qCls !== "") return qCls
        } else if (c === "\\") {
          pos++
          if (pos >= n) return "Trailing backslash."
          var esc = chars[pos++]
          if (_REGEX_SHORTHANDS.indexOf(esc) < 0 && _REGEX_ESCAPED_PUNCT.indexOf(esc) < 0) {
            return "Unsupported escape \\" + esc + "."
          }
          var qEsc = parseQuantifier()
          if (qEsc !== "") return qEsc
        } else if (c === "*" || c === "+" || c === "?" || c === "{" || c === "}") {
          return "Unexpected '" + c + "'."
        } else if (c === "]") {
          return "Unescaped ']' is not allowed."
        } else {
          pos++
          var qLit = parseQuantifier()
          if (qLit !== "") return qLit
        }
      }
      if (pos < n && chars[pos] === "|") {
        alts++
        pos++
        continue
      }
      break
    }
    if (depth === 0) {
      topAlts = alts
    } else if (alts > 1) {
      altGroupCount++
      if (altGroupCount > 1) tooComplex = true
      groupAlts = alts
    }
    return ""
  }

  var parsedErr = parseAlternation(0)
  if (parsedErr !== "") return parsedErr
  if (pos !== n) return "Unexpected ')' in pattern."
  if (tooComplex || topAlts * groupAlts * (braceTotal + 1) > _REGEX_MAX_BRANCH_BUDGET) {
    return REGEX_TOO_COMPLEX
  }
  try {
    new RegExp(s, "iu")
    return ""
  } catch (e) {
    return String(e && e.message ? e.message : "Invalid regular expression.")
  }
}

// The connect.py id for an agent name a work carries ("claude-code", "Claude Code",
// "antigravity" …), or "" when it is none of the known agents.
function matchAgent(name) {
  var text = String(name || "")
  if (text === "") return ""
  if (Object.prototype.hasOwnProperty.call(AGENTS, text)) return text
  for (var i = 0; i < ORDER.length; i++) if (AGENTS[ORDER[i]].pattern.test(text)) return ORDER[i]
  return ""
}

function initials(id, label) {
  if (Object.prototype.hasOwnProperty.call(AGENTS, id)) return AGENTS[id].short
  var words = String(label || id || "?").replace(/[^A-Za-z0-9 ]/g, " ").trim().split(/\s+/)
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase()
  var word = words[0] || "?"
  return word.slice(0, 1).toUpperCase() + word.slice(1, 2).toLowerCase()
}

// A stable colour per agent: the known ones fixed, others from a small hash.
function agentColor(name) {
  var id = matchAgent(name)
  if (id) return AGENTS[id].color
  var text = String(name || "")
  var hash = 0
  for (var i = 0; i < text.length; i++) hash = (hash * 31 + text.charCodeAt(i)) % 1000003
  return EXTRA_COLORS[hash % EXTRA_COLORS.length]
}

// Works (from today.live) that belong to the agent with this id.
function _agentSlug(name) {
  var text = String(name || "").trim().toLowerCase()
  if (!text) return ""
  return text.replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "")
}

function worksOf(works, id) {
  var target = String(id || "").toLowerCase()
  return (works || []).filter(function(w) {
    var matched = matchAgent(w.agent)
    if (matched) return matched === id
    var slug = _agentSlug(w.agent)
    return slug !== "" && slug === target
  })
}

// Points on a circle for n nodes, the first at the top, going clockwise.
function ring(n, cx, cy, radius) {
  var out = []
  for (var i = 0; i < n; i++) {
    var angle = -Math.PI / 2 + (2 * Math.PI * i) / Math.max(1, n)
    out.push({ x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) })
  }
  return out
}

function distance(ax, ay, bx, by) { return Math.sqrt((ax - bx) * (ax - bx) + (ay - by) * (ay - by)) }

// The map's sizes for a map area of width x height (unit = one Style.space step,
// so the minimums follow the shell's scale): hub and agent circles grow with the
// shorter side (or width in fit mode) between a minimum and a maximum; the ring
// fits horizontally with labelW and vertically with nodeD + labelH inside pad on
// every side, capped at maxR = 180 * u. In fit mode (fit = true), height is
// computed tightly around the ring so the top node sits at y = pad and the lowest
// label ends at height - pad. reach = how far an agent's centre can be dragged
// from the hub straight up/down/sideways before hitting the map edge.
function mapGeometry(width, height, unit, labelH, fit) {
  var u = unit > 0 ? unit : 1
  var lh = labelH > 0 ? labelH : 0
  var w = width > 0 ? width : 0
  var h = height > 0 ? height : 0
  var side = fit ? w : Math.min(w, h)
  var hubR = Math.max(36 * u, Math.min(56 * u, side * 0.12))
  var nodeD = Math.max(40 * u, Math.min(54 * u, side * 0.135))
  var labelW = Math.max(96 * u, 2.4 * nodeD)
  var pad = Math.max(14 * u, 0.3 * nodeD)
  var minR = hubR + nodeD
  var maxR = 180 * u
  var rW = (w - 2 * pad) / 2 - labelW / 2
  var rH = fit ? Infinity : (h - 2 * pad - nodeD - lh) / 2
  var ringR = Math.max(minR, Math.min(maxR, rW, rH))
  var outH = fit ? 2 * ringR + nodeD + lh + 2 * pad : h
  var cx = w / 2
  var cy = outH / 2 - lh / 2
  var reach = Math.max(0, Math.min(cx, w - cx, cy, outH - cy) - nodeD / 2)
  return {
    cx: cx, cy: cy, hubR: hubR, nodeD: nodeD,
    ringR: ringR, reach: reach, labelW: labelW, pad: pad, height: outH
  }
}

// What dropping a dragged agent means: "connect" when it lands on the hub,
// "disconnect" when a connected one is pulled clearly away from the hub (further out
// than its place on the ring), otherwise "none" (it springs back). Both thresholds
// follow the current hub and ring sizes; with `reach` (mapGeometry) the pull-away
// line never lies further out than a drag can get.
function dropAction(dropX, dropY, hubX, hubY, hubRadius, ringRadius, connected, reach) {
  var d = distance(dropX, dropY, hubX, hubY)
  if (d <= hubRadius * 1.25) return connected ? "none" : "connect"
  var away = ringRadius + hubRadius * 0.6
  var limit = Number(reach)
  if (limit > ringRadius) away = Math.min(away, ringRadius + (limit - ringRadius) * 0.8)
  if (connected && d >= away) return "disconnect"
  return "none"
}

// Seconds of a work right now: open active works keep counting from the
// snapshot's time; paused and finished ones are fixed.
function liveSeconds(work, snapshotAtMs, nowMs) {
  var base = Math.max(0, Number(work && work.active_seconds) || 0)
  if (!work || work.status !== "active") return base
  return base + Math.max(0, Math.floor((nowMs - snapshotAtMs) / 1000))
}

function pad2(n) { return (n < 10 ? "0" : "") + n }

// 3725 -> "1:02:05" (a running clock).
function clock(seconds) {
  var s = Math.max(0, Math.floor(Number(seconds) || 0))
  return Math.floor(s / 3600) + ":" + pad2(Math.floor((s % 3600) / 60)) + ":" + pad2(s % 60)
}

// {h, m} for the translated "1 h 05 min" texts; under a minute counts as 0 h 0 min.
function hm(seconds) {
  var m = Math.floor(Math.max(0, Number(seconds) || 0) / 60)
  return { h: Math.floor(m / 60), m: m % 60, mm: pad2(m % 60) }
}

function parseTime(iso) {
  if (!iso) return null
  var d = new Date(String(iso))
  return isNaN(d.getTime()) ? null : d
}

// "YYYY-MM-DD" of a Date in local time.
function localDay(date) {
  return date.getFullYear() + "-" + pad2(date.getMonth() + 1) + "-" + pad2(date.getDate())
}

// Blocks on a 24-hour bar for the works of one local day ("YYYY-MM-DD"):
// [{from, to (0..1), rawFrom, rawTo, color, work, lane, lanes, overflowed}], in the
// order of `works`. Paused works cut off at paused_at/updated_at; lanes are assigned
// using true timestamp bounds (rawFrom/rawTo), never the visual minimum width.
function dayBlocks(works, day, nowMs, splitLanes) {
  var parts = String(day || "").split("-")
  if (parts.length !== 3) return []
  var start = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])).getTime()
  var end = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]) + 1).getTime()
  var span = end - start
  if (!(span > 0)) return []
  var out = []
  ;(works || []).forEach(function(w) {
    var a = parseTime(w.started_at)
    if (!a) return
    var b = null
    if (w.status === "active") {
      b = new Date(nowMs)
    } else if (w.status === "paused") {
      b = parseTime(w.paused_at || w.updated_at || w.started_at) || a
    } else {
      b = parseTime(w.ended_at || w.updated_at || w.started_at) || a
    }
    var from = Math.max(start, a.getTime())
    var to = Math.min(end, Math.max(b.getTime(), a.getTime()))
    if (to < start || from > end) return
    if (to === start && a.getTime() < start) return
    var rawFrom = Math.max(0, Math.min(1, (from - start) / span))
    var rawTo = Math.max(rawFrom, Math.min(1, (to - start) / span))
    var visTo = Math.min(1, Math.max(rawFrom + 0.004, rawTo))
    out.push({
      from: rawFrom,
      to: visTo,
      rawFrom: rawFrom,
      rawTo: rawTo,
      color: agentColor(w.agent),
      work: w,
      lane: 0,
      lanes: 1,
      overflowed: false
    })
  })
  if (!splitLanes || out.length < 2) return out
  var order = out.slice().sort(function(x, y) { return x.rawFrom - y.rawFrom || x.rawTo - y.rawTo })
  var ends = [-1, -1]
  var used = 1
  order.forEach(function(blk) {
    var free0 = ends[0] <= blk.rawFrom
    var free1 = ends[1] <= blk.rawFrom
    var lane = 0
    if (free0) {
      lane = 0
    } else if (free1) {
      lane = 1
    } else {
      lane = ends[1] < ends[0] ? 1 : 0
      blk.overflowed = true
    }
    blk.lane = lane
    ends[lane] = Math.max(ends[lane], blk.rawTo)
    if (lane === 1) used = 2
  })
  out.forEach(function(blk) { blk.lanes = used })
  return out
}

// DST-accurate local clock tick fractions for a calendar day ("YYYY-MM-DD").
function dayTickFractions(day) {
  var parts = String(day || "").split("-")
  if (parts.length !== 3) return []
  var y = Number(parts[0]), m = Number(parts[1]) - 1, d = Number(parts[2])
  var start = new Date(y, m, d, 0, 0, 0, 0).getTime()
  var end = new Date(y, m, d + 1, 0, 0, 0, 0).getTime()
  var span = end - start
  if (!(span > 0)) return []
  var hours = [0, 6, 12, 18, 24]
  return hours.map(function(h) {
    var t = (h === 24) ? end : new Date(y, m, d, h, 0, 0, 0).getTime()
    return {
      hour: h,
      label: pad2(h) + ":00",
      fraction: Math.max(0, Math.min(1, (t - start) / span))
    }
  })
}

// The last `count` days of stats.daily as stacked bars:
// [{day, total, parts: [{agent|group, seconds, value, color}]}] plus the largest total.
// mode = "agent" (default) or "group"; metric = "time" (default), "tokens", or "cost".
function dailyBars(daily, count, mode, groupColorFn, metric) {
  var days = (daily || []).slice(-count)
  var byGroup = mode === "group"
  var met = (metric === "tokens" || metric === "cost") ? metric : "time"
  var max = 0
  var bars = days.map(function(d) {
    var parts = []
    var map
    var total
    if (met === "tokens") {
      map = (byGroup ? d.tokens_by_group : d.tokens_by_agent) || {}
      total = Math.max(0, Number(d.tokens) || 0)
    } else if (met === "cost") {
      map = (byGroup ? d.cost_by_group : d.cost_by_agent) || {}
      total = Math.max(0, Number(d.cost_usd) || 0)
    } else {
      map = (byGroup ? d.by_group : d.by_agent) || {}
      total = Math.max(0, Number(d.active_seconds) || 0)
    }
    Object.keys(map).sort().forEach(function(key) {
      var val = Math.max(0, Number(map[key]) || 0)
      if (val > 0) {
        if (byGroup) {
          var col = typeof groupColorFn === "function" ? groupColorFn(key) : UNCATEGORISED_COLOR
          parts.push({ group: key, seconds: val, value: val, color: col || UNCATEGORISED_COLOR })
        } else {
          parts.push({ agent: key, seconds: val, value: val, color: agentColor(key) })
        }
      }
    })
    if (total > max) max = total
    return { day: String(d.day || ""), total: total, parts: parts }
  })
  return { bars: bars, max: max }
}

// Opt-in energy & water scenario estimates from stats.totals and compact factor table.
// Never double-counts reasoning_tokens; weights cache_read_tokens by cache_read_weight.
function estimateImpact(totals, factors) {
  if (!totals || !factors) return null
  var nonNeg = function(v) {
    var n = Number(v)
    return (typeof v === "boolean" || !isFinite(n) || n <= 0) ? 0 : Math.floor(n)
  }
  var totalWorks = nonNeg(totals.works)
  var covered = nonNeg(totals.works_with_tokens)
  var inTok = nonNeg(totals.input_tokens)
  var outTok = nonNeg(totals.output_tokens)
  var crTok = nonNeg(totals.cache_read_tokens)
  var cwTok = nonNeg(totals.cache_write_tokens)
  var rTok = nonNeg(totals.reasoning_tokens)
  var w = Number(factors.cache_read_weight)
  if (!isFinite(w) || w < 0 || w > 1) w = 0.1
  var activeTokens = inTok + outTok + cwTok + Math.round(crTok * w)
  if (covered <= 0 || activeTokens <= 0) return null
  var k = activeTokens / 1000.0
  var scale = function(r) {
    if (!r) return { low: 0, mid: 0, high: 0 }
    return {
      low: Math.max(0, (Number(r.low) || 0) * k),
      mid: Math.max(0, (Number(r.mid) || 0) * k),
      high: Math.max(0, (Number(r.high) || 0) * k)
    }
  }
  var direct = scale(factors.direct_water_ml_per_1k_tokens)
  var indirect = scale(factors.indirect_water_ml_per_1k_tokens)
  return {
    coveredWorks: covered,
    totalWorks: totalWorks,
    activeTokens: activeTokens,
    cacheReadTokens: crTok,
    reasoningTokens: rTok,
    energyWh: scale(factors.energy_wh_per_1k_tokens),
    directWaterMl: direct,
    indirectWaterMl: indirect,
    totalWaterMl: {
      low: direct.low + indirect.low,
      mid: direct.mid + indirect.mid,
      high: direct.high + indirect.high
    },
    factorVersion: String(factors.version || ""),
    factorUpdatedAt: String(factors.updated_at || ""),
    cacheOverlapUncertain: (crTok > 0 || cwTok > 0)
  }
}

// Weekly stacked bars from stats.group_weekly:
// [{week, total, parts: [{group, seconds, color}]}] plus the largest total.
function weeklyBars(groupWeekly, groupColorFn) {
  var weeks = groupWeekly || []
  var max = 0
  var bars = weeks.map(function(w) {
    var parts = []
    var map = w.by_group || {}
    Object.keys(map).sort().forEach(function(gid) {
      var secs = Math.max(0, Number(map[gid]) || 0)
      if (secs > 0) {
        var col = typeof groupColorFn === "function" ? groupColorFn(gid) : UNCATEGORISED_COLOR
        parts.push({ group: gid, seconds: secs, color: col || UNCATEGORISED_COLOR })
      }
    })
    var total = Math.max(0, Number(w.active_seconds) || 0)
    if (total > max) max = total
    return { week: String(w.week || ""), total: total, parts: parts }
  })
  return { bars: bars, max: max }
}

// Sorted, distinct, non-empty values of one field over the works of history days,
// merged into an existing list (the filter choices grow as more is seen).
function collect(days, field, known) {
  var seen = {}
  var out = []
  function add(value) {
    var text = String(value || "").trim()
    if (text === "" || seen[text.toLowerCase()]) return
    seen[text.toLowerCase()] = true
    out.push(text)
  }
  ;(known || []).forEach(add)
  ;(days || []).forEach(function(d) { (d.works || []).forEach(function(w) { add(w[field]) }) })
  return out.sort(function(a, b) { return a.toLowerCase() < b.toLowerCase() ? -1 : a.toLowerCase() > b.toLowerCase() ? 1 : 0 })
}

// The form topics are compared in (store.topic_key: spaces collapsed, case ignored;
// an empty topic is "General"). Lower case stands in for Python's casefold here.
function topicKey(topic) {
  var text = String(topic || "").replace(/\s+/g, " ").trim()
  text = (text === "" ? "General" : text).toLowerCase().replace(/\u00df/g, "ss").slice(0, 60)
  return text.replace(/[<>&]/g, "").replace(/\s+/g, " ").trim()
}

function _hashStr(str) {
  var h1 = 0x811c9dc5
  var h2 = 0x9e3779b9
  for (var i = 0; i < str.length; i++) {
    var c = str.charCodeAt(i)
    h1 = Math.imul(h1 ^ c, 0x01000193) >>> 0
    h2 = Math.imul(h2 ^ c, 0x85ebca6b) >>> 0
  }
  return h1.toString(16) + ":" + h2.toString(16) + ":" + str.length
}

function topicGroupsSignature(obj) {
  if (!obj || !Array.isArray(obj.topic_groups)) return ""
  return _hashStr(JSON.stringify([obj.topic_groups, obj.topic_groups_custom === true]))
}

// Changes only when works start, finish or vanish (not when a clock runs on), or
// when any content of topic_groups changes, so a snapshot that answers one of our
// own commands does not trigger a new request.
function signature(snapshot) {
  var today = (snapshot && snapshot.today) || {}
  var ids = function(list) { return (list || []).map(function(w) { return w.id + ":" + w.status }).join(",") }
  var totals = ((snapshot && snapshot.stats7) || {}).totals || {}
  var tgroups = topicGroupsSignature(snapshot)
  return [today.day || "", ids(today.live), ids(today.done), totals.works || 0, tgroups].join("|")
}

// ------------------------------------------------------------------ topic clusters
function _makeSet(list) {
  var s = Object.create(null)
  for (var i = 0; i < list.length; i++) s[list[i]] = 1
  return s
}

var _PREFIX_STOPWORDS = _makeSet([
  "the", "a", "an", "my", "new", "old", "all",
  "fix", "add", "update", "general", "misc", "other",
  "local", "linux", "home"
])

var _SUFFIX_STOPWORDS = _makeSet([
  "the", "a", "an", "my", "new", "old", "all",
  "fix", "add", "update", "general", "misc", "other",
  "local", "linux", "home",
  "review", "release", "releases", "setup", "test", "tests",
  "monitor", "app", "apps", "cli", "ui", "bug", "task",
  "work", "help", "info", "tool", "tools"
])

function _normGroupId(raw) {
  var s = String(raw || "").trim()
  return s === "" ? "uncategorised" : s
}

function _displayTopic(raw) {
  var s = String(raw || "").trim()
  return s === "" ? "General" : s
}

function _compareWorkRecency(a, b) {
  var sa = String((a && a.started_at) || "")
  var sb = String((b && b.started_at) || "")
  if (sb !== sa) return sb < sa ? -1 : 1
  var ia = String((a && a.id) || "")
  var ib = String((b && b.id) || "")
  if (ib !== ia) return ib < ia ? -1 : 1
  return 0
}

function _standaloneKnownMap(knownTopics) {
  var out = Object.create(null)
  ;(knownTopics || []).forEach(function(raw) {
    var display = String(raw || "").trim()
    if (display === "") return
    var key = topicKey(display)
    var tokens = key.split(/\s+/)
    if (tokens.length === 1 && key.length >= 3 && !_SUFFIX_STOPWORDS[key]) {
      if (!out[key]) out[key] = display
    }
  })
  return out
}

function _buildTopicClusters(topicsMap, standaloneKnown) {
  var keys = Object.keys(topicsMap)
  var byFirst = Object.create(null)
  keys.forEach(function(key) {
    var tokens = key.split(/\s+/)
    var first = tokens[0] || ""
    if (first.length >= 2 && !_PREFIX_STOPWORDS[first]) {
      if (!byFirst[first]) byFirst[first] = []
      byFirst[first].push(key)
    }
  })

  var familyRoots = Object.create(null)
  Object.keys(byFirst).forEach(function(first) {
    if (byFirst[first].length >= 2) familyRoots[first] = true
  })

  var standalone = Object.assign(Object.create(null), standaloneKnown)
  keys.forEach(function(key) {
    var tokens = key.split(/\s+/)
    if (tokens.length === 1 && key.length >= 3 && !_SUFFIX_STOPWORDS[key]) {
      standalone[key] = topicsMap[key].display
    }
  })

  var keyToRoot = Object.create(null)
  var rootMembers = Object.create(null)
  keys.forEach(function(key) {
    var tokens = key.split(/\s+/)
    var first = tokens[0] || key
    var last = tokens[tokens.length - 1] || key
    var root = familyRoots[first]
      ? first
      : (tokens.length >= 2 && standalone[last] ? last : key)
    keyToRoot[key] = root
    if (!rootMembers[root]) rootMembers[root] = []
    rootMembers[root].push(key)
  })

  var rootLabel = Object.create(null)
  Object.keys(rootMembers).forEach(function(root) {
    var members = rootMembers[root]
    if (topicsMap[root]) {
      rootLabel[root] = topicsMap[root].display
    } else if (standalone[root] && members.length > 1) {
      rootLabel[root] = standalone[root]
    } else if (members.length === 1) {
      var only = members[0]
      rootLabel[root] = (root !== only && standalone[root])
        ? standalone[root]
        : topicsMap[only].display
    } else {
      members.sort(function(a, b) {
        var wa = topicsMap[a].weight
        var wb = topicsMap[b].weight
        if (wb !== wa) return wb - wa
        var da = topicsMap[a].display
        var db = topicsMap[b].display
        return da < db ? -1 : da > db ? 1 : 0
      })
      rootLabel[root] = topicsMap[members[0]].display.split(/\s+/)[0]
    }
  })

  var mapping = Object.create(null)
  keys.forEach(function(key) {
    var root = keyToRoot[key]
    mapping[key] = { rootKey: root, label: rootLabel[root] }
  })
  return mapping
}

function _dominantGroup(groupTotals) {
  var ids = Object.keys(groupTotals)
  if (ids.length === 0) return "uncategorised"
  ids.sort(function(a, b) {
    var ga = groupTotals[a]
    var gb = groupTotals[b]
    if (gb.secs !== ga.secs) return gb.secs - ga.secs
    if (gb.count !== ga.count) return gb.count - ga.count
    var aUncat = a === "uncategorised" ? 1 : 0
    var bUncat = b === "uncategorised" ? 1 : 0
    if (aUncat !== bUncat) return aUncat - bUncat
    return a < b ? -1 : a > b ? 1 : 0
  })
  return ids[0]
}

function _toArray(val) {
  if (!val || typeof val === "string") return []
  if (Array.isArray(val)) return val
  if (typeof val.length === "number" && val.length >= 0) {
    var out = []
    for (var i = 0; i < val.length; i++) out.push(val[i])
    return out
  }
  return []
}

// Groups finished works into deterministic collapsible topic clusters.
// Pass preserveOrder=true (e.g. Today's finished list) to keep input completion order.
function groupWorksByTopicCluster(works, knownTopics, preserveOrder) {
  works = _toArray(works)
  if (works.length === 0) return []
  var standaloneKnown = _standaloneKnownMap(knownTopics)

  var topicDisplays = Object.create(null)
  works.forEach(function(w) {
    var display = _displayTopic(w && w.topic)
    var key = topicKey(display)
    if (!topicDisplays[key]) topicDisplays[key] = Object.create(null)
    topicDisplays[key][display] = (topicDisplays[key][display] || 0) + 1
  })

  var summary = Object.create(null)
  Object.keys(topicDisplays).forEach(function(key) {
    var variants = Object.keys(topicDisplays[key]).map(function(d) {
      return { display: d, count: topicDisplays[key][d] }
    })
    variants.sort(function(a, b) {
      if (b.count !== a.count) return b.count - a.count
      return a.display < b.display ? -1 : a.display > b.display ? 1 : 0
    })
    var total = variants.reduce(function(s, v) { return s + v.count }, 0)
    summary[key] = { display: variants[0].display, weight: total }
  })

  var mapping = _buildTopicClusters(summary, standaloneKnown)
  var bucketWorks = Object.create(null)
  var bucketLabel = Object.create(null)
  works.forEach(function(w) {
    var display = _displayTopic(w && w.topic)
    var key = topicKey(display)
    var info = mapping[key]
    var id = info.rootKey
    if (!bucketWorks[id]) bucketWorks[id] = []
    bucketWorks[id].push(w)
    if (!bucketLabel[id]) bucketLabel[id] = info.label
  })

  var clusters = Object.keys(bucketWorks).map(function(id) {
    var sorted = bucketWorks[id].slice()
    if (!preserveOrder) sorted.sort(_compareWorkRecency)
    var totalSeconds = 0
    var groupTotals = Object.create(null)
    var subCounts = Object.create(null)
    var subDisplay = Object.create(null)
    var seenAgents = Object.create(null)
    var agents = []

    sorted.forEach(function(w) {
      var secs = Number(w && w.active_seconds) || 0
      totalSeconds += secs
      var g = _normGroupId(w && w.group)
      if (!groupTotals[g]) groupTotals[g] = { secs: 0, count: 0 }
      groupTotals[g].secs += secs
      groupTotals[g].count += 1
      var d = _displayTopic(w && w.topic)
      var k = topicKey(d)
      subCounts[k] = (subCounts[k] || 0) + 1
      if (!subDisplay[k]) subDisplay[k] = d
      var agent = String((w && w.agent) || "").trim()
      if (agent !== "" && !seenAgents[agent.toLowerCase()]) {
        seenAgents[agent.toLowerCase()] = true
        agents.push(agent)
      }
    })

    var subKeys = Object.keys(subCounts).sort(function(a, b) {
      if (subCounts[b] !== subCounts[a]) return subCounts[b] - subCounts[a]
      return subDisplay[a] < subDisplay[b] ? -1 : subDisplay[a] > subDisplay[b] ? 1 : 0
    })

    return {
      id: id,
      rootKey: id,
      label: bucketLabel[id],
      group: _dominantGroup(groupTotals),
      works: sorted,
      totalWorks: sorted.length,
      totalSeconds: totalSeconds,
      subTopics: subKeys.map(function(k) { return subDisplay[k] }),
      agents: agents
    }
  })

  if (!preserveOrder) {
    clusters.sort(function(a, b) { return _compareWorkRecency(a.works[0], b.works[0]) })
  }
  return clusters
}

// Groups Stats by_topic rows into deterministic collapsible topic clusters.
// Optional totals ({ active_seconds, works }) prevents truncated lists from overstating shares.
function clusterTopicStats(rows, knownTopics, totals) {
  rows = _toArray(rows)
  if (rows.length === 0) return []
  var standaloneKnown = _standaloneKnownMap(knownTopics)

  var rowSeconds = 0
  var rowWorks = 0
  var topics = Object.create(null)

  rows.forEach(function(r) {
    var display = _displayTopic(r && r.key)
    var key = topicKey((r && r.topic_key) || display)
    var secs = Number(r && r.active_seconds) || 0
    var w = Number(r && r.works) || 0
    rowSeconds += secs
    rowWorks += w
    var weight = secs > 0 ? secs : (w > 0 ? w : 1)
    var prev = topics[key]
    if (!prev || weight > prev.weight) {
      topics[key] = { display: display, weight: (prev ? prev.weight : 0) + weight }
    } else {
      topics[key] = { display: prev.display, weight: prev.weight + weight }
    }
  })

  var totSecs = totals && Number(totals.active_seconds)
  var totWorks = totals && Number(totals.works)
  var grandSeconds = (totSecs >= rowSeconds) ? totSecs : rowSeconds
  var grandWorks = (totWorks >= rowWorks) ? totWorks : rowWorks

  var mapping = _buildTopicClusters(topics, standaloneKnown)
  var bucketRows = Object.create(null)
  var bucketLabel = Object.create(null)
  rows.forEach(function(r) {
    var display = _displayTopic(r && r.key)
    var key = topicKey((r && r.topic_key) || display)
    var info = mapping[key]
    var id = info.rootKey
    if (!bucketRows[id]) bucketRows[id] = []
    bucketRows[id].push(r)
    if (!bucketLabel[id]) bucketLabel[id] = info.label
  })

  var clusters = Object.keys(bucketRows).map(function(id) {
    var subRows = bucketRows[id].slice().sort(function(a, b) {
      var sa = Number(a && a.active_seconds) || 0
      var sb = Number(b && b.active_seconds) || 0
      if (sb !== sa) return sb - sa
      var wa = Number(a && a.works) || 0
      var wb = Number(b && b.works) || 0
      if (wb !== wa) return wb - wa
      var da = _displayTopic(a && a.key)
      var db = _displayTopic(b && b.key)
      return da < db ? -1 : da > db ? 1 : 0
    })

    var secs = 0
    var w = 0
    var groupTotals = Object.create(null)
    var dominantColor = ""
    var dominantColorSecs = -1
    subRows.forEach(function(r) {
      var rSecs = Number(r && r.active_seconds) || 0
      var rWorks = Number(r && r.works) || 0
      secs += rSecs
      w += rWorks
      var g = _normGroupId(r && r.group)
      if (!groupTotals[g]) groupTotals[g] = { secs: 0, count: 0 }
      groupTotals[g].secs += rSecs
      groupTotals[g].count += rWorks
      if (r && r.color && rSecs > dominantColorSecs) {
        dominantColorSecs = rSecs
        dominantColor = r.color
      }
    })

    var share = grandSeconds > 0
      ? Math.min(1, Math.max(0, secs / grandSeconds))
      : (grandWorks > 0 ? Math.min(1, Math.max(0, w / grandWorks)) : 0)

    var enrichedRows = subRows.map(function(r) {
      var rSecs = Number(r && r.active_seconds) || 0
      var rWorks = Number(r && r.works) || 0
      var rShare = grandSeconds > 0
        ? Math.min(1, Math.max(0, rSecs / grandSeconds))
        : (grandWorks > 0 ? Math.min(1, Math.max(0, rWorks / grandWorks)) : 0)
      return Object.assign({}, r, { share: rShare })
    })

    return {
      id: id,
      rootKey: id,
      label: bucketLabel[id],
      group: _dominantGroup(groupTotals),
      color: dominantColor,
      rows: enrichedRows,
      works: w,
      active_seconds: secs,
      share: share
    }
  })

  clusters.sort(function(a, b) {
    if (b.active_seconds !== a.active_seconds) return b.active_seconds - a.active_seconds
    if (b.works !== a.works) return b.works - a.works
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0
  })
  return clusters
}

// Safe GitHub/GitLab/Codeberg https URL check (mirrors scripts/store.py).
function safeRepoUrl(url) {
  if (typeof url !== "string") return ""
  var s = url.trim()
  if (!s || s.length > 300 || s.indexOf("..") >= 0) return ""
  return /^https:\/\/(?:github\.com|gitlab\.com|codeberg\.org)\/[A-Za-z0-9._-]+\/[A-Za-z0-9._\/-]{1,220}$/.test(s) ? s : ""
}

// Short Git commit range label for Developer mode cards (e.g. "abc1234..def5678").
function shortGitRange(work) {
  if (!work) return ""
  var base = typeof work.git_base_sha === "string" ? work.git_base_sha.trim() : ""
  var head = typeof work.git_head_sha === "string" ? work.git_head_sha.trim() : ""
  if (base && head) return base.slice(0, 7) + ".." + head.slice(0, 7)
  if (head) return head.slice(0, 7)
  if (base) return base.slice(0, 7)
  return ""
}

// Plain-language handoff recap for "Copy for another AI".
function formatHandoffText(work, isDeveloper) {
  if (!work) return ""
  var lines = []
  var title = String(work.title || "").trim()
  var topic = String(work.topic || "").trim()
  var agent = String(work.agent || "").trim()
  var header = "Previous task: " + (title || "(untitled)")
  if (topic) header += " [" + topic + "]"
  if (agent) header += " — via " + agent
  lines.push(header)
  if (work.summary && String(work.summary).trim()) {
    lines.push("Summary: " + String(work.summary).trim())
  }
  var hi = Array.isArray(work.highlights) ? work.highlights : []
  if (hi.length > 0) {
    lines.push("Highlights:")
    for (var i = 0; i < Math.min(hi.length, 5); i++) {
      var item = String(hi[i] || "").trim()
      if (item) lines.push("- " + item)
    }
  }
  if (isDeveloper) {
    var repoParts = []
    if (work.repo_name) repoParts.push(String(work.repo_name).trim())
    if (work.repo_branch) repoParts.push("@" + String(work.repo_branch).trim())
    var range = shortGitRange(work)
    if (range) repoParts.push("(" + range + ")")
    if (repoParts.length > 0) lines.push("Repository: " + repoParts.join(" "))
    var url = safeRepoUrl(work.github_url)
    if (url) lines.push("Link: " + url)
  }
  lines.push("Please continue from here.")
  return lines.join("\n")
}
