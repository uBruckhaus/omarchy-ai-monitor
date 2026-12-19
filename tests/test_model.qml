// QT_QPA_PLATFORM=offscreen QML_XHR_ALLOW_FILE_READ=1 qml6 tests/test_model.qml
// Runs Model.js checks (including the full docs/topic_groups_cases.json regex_syntax
// list) directly in Qt6's QV4 JS engine without requiring node.
import QtQuick
import "../Model.js" as M
import "../I18n.js" as I18n

Item {
    id: harness

    // Mirrors MonitorView.qml's non-sticky topicGroupsCustom binding (§9.5).
    property var snap: ({})
    property bool fallbackCustom: true
    readonly property bool topicGroupsCustom: typeof snap.topic_groups_custom === "boolean"
        ? snap.topic_groups_custom
        : fallbackCustom

    Component.onCompleted: {
        let failures = 0
        function check(cond, msg) {
            if (!cond) {
                console.error("FAIL:", msg)
                failures++
            }
        }

        try {
            // 1. Load shared regex_syntax fixture and verify every entry in Qt6 QV4.
            const xhr = new XMLHttpRequest()
            xhr.open("GET", Qt.resolvedUrl("../docs/topic_groups_cases.json"), false)
            xhr.send()
            const fixture = JSON.parse(xhr.responseText)
            check(Array.isArray(fixture.regex_syntax) && fixture.regex_syntax.length >= 55,
                  "regex_syntax fixture loaded (" + (fixture.regex_syntax ? fixture.regex_syntax.length : 0) + ")")
            for (let i = 0; i < fixture.regex_syntax.length; i++) {
                const entry = fixture.regex_syntax[i]
                const err = M.validateRegex(entry.pattern)
                check((err === "") === entry.ok,
                      "regex_syntax " + JSON.stringify(entry.pattern) + " expected ok=" + entry.ok + " got err=" + JSON.stringify(err))
            }

            // 2. Round 3/4 (§9.2 & §11): final regex safety rule, error text, timing, emojis, lone surrogates, control set.
            const expectedTooComplex = "Too complex: use at most one ?, *, + or {n,m}, and only after a single character or class."
            check(M.REGEX_TOO_COMPLEX === expectedTooComplex, "REGEX_TOO_COMPLEX exact §11.4 text")
            const brokenPatterns = ["(a){", "(a){3,2}", "(a)++", "((a)+", "a+b+(", "(a)*)", "(a){0101}"]
            for (let b = 0; b < brokenPatterns.length; b++) {
                const berr = M.validateRegex(brokenPatterns[b])
                check(berr !== "" && berr !== M.REGEX_TOO_COMPLEX, "broken pattern says invalid: " + brokenPatterns[b] + " got " + berr)
            }

            const tooComplexPatterns = [
                "(?:ab)+", "((a|aa))+b", "(?:(?:a|aa))+b", "((a|a)){1,30}b",
                "(ab){2}", "(ab){1,1}", "(a)?", "(a|a)*b", "(a|aa)*c", "(a\\|b)*",
                ".?".repeat(26) + "!", "a?".repeat(24) + "b",
                ".*.{0,100}.{0,100}!", "a{0,100}".repeat(4) + "b",
                "\\D{0,100}".repeat(4) + "#", "a?b?", "^v\\d{1,3}\\.\\d+",
                "v\\d+\\.\\d+", ".*.*.*.*.*x", ".*x.+", "a{2,}b*", "a+|b+",
                "(a|b)(c|d)", "(?:a|b)x(?:c|d)", "((a|b)|c)", "(a|a)".repeat(15) + ".*!",
                ".*.{100}.{100}!", "\\d{60}\\d{60}", "(?:a|b|c).*.{99}!",
                "(?:" + Array(32).fill("a").join("|") + ").*.{50}!",
                "a|b|c|(?:d|e).{40}"
            ]
            for (let b = 0; b < tooComplexPatterns.length; b++) {
                const err = M.validateRegex(tooComplexPatterns[b])
                check(err === expectedTooComplex, "must refuse with §11.4 text: " + tooComplexPatterns[b] + " got " + JSON.stringify(err))
            }
            for (const otherBad of ["a{0005}", "a{1,0100}", "[🙏-😀]"]) {
                check(M.validateRegex(otherBad) !== "", "must refuse " + otherBad)
            }
            const goodPatterns = [
                "(gimp|krita) .*", "^v\\d+", "photo|image", "photo|image|picture",
                "(a|b)x|c|d", "x{3}y{2}z*", "a{3,3}b{2,2}c+", "a{3}?b{2}c?",
                "[a-c]x{2,3}?", "a+?", "a??", "fix(ed|es) bug", "a\\d{4}-\\d{2}",
                "x{100}", "\\d{50}\\d{50}", "[^!]*[a-z]{100}!", "(?:a|a).*.{99}!",
                "a{005}", "[a|b]*", "🚀", "[😀-🙏]", "🚀".repeat(80)
            ]
            for (let g = 0; g < goodPatterns.length; g++) {
                check(M.validateRegex(goodPatterns[g]) === "", "must accept " + goodPatterns[g] + " got " + M.validateRegex(goodPatterns[g]))
            }
            check(M.validateRegex("🚀".repeat(81)) !== "", "must refuse 81 emojis")
            check(M.codePointLength("🚀") === 1, "codePointLength(rocket) === 1")
            check(M.codePointLength("🚀".repeat(80)) === 80, "codePointLength(80 rockets) === 80")

            // Timing test in Qt6 QV4: worst accepted patterns on a 200-char subject stay fast.
            const subj = "a".repeat(200)
            const worst = [
                "(?:a|a).*.{99}!",
                "(a|aa).*.{99}!",
                "[^!]*[a-z]{100}!",
                ".*" + "a".repeat(77) + "!",
                "a{0,50}a{50}b",
                "(a|aa|aaa|aaaa).*a{49}!",
                "(" + Array(20).fill("a").join("|") + ").*a{9}!"
            ]
            for (let w = 0; w < worst.length; w++) {
                check(M.validateRegex(worst[w]) === "", "worst pattern accepted: " + worst[w])
                const rx = new RegExp(worst[w], "iu")
                const t0 = Date.now()
                check(!rx.test(subj), "worst pattern does not match subject")
                const dt = Date.now() - t0
                check(dt < 200, "worst pattern " + worst[w] + " took " + dt + " ms (< 200 ms)")
            }

            // Round 4 (§10 & §11.4): both new strings exist in all 8 languages in I18n.js.
            const round4Keys = [
                expectedTooComplex,
                "This period vs last (last 30 days)"
            ]
            const langs = ["en", "de", "fr", "es", "it", "pt", "nl", "pl"]
            for (let k = 0; k < round4Keys.length; k++) {
                const key = round4Keys[k]
                check(I18n.tr("en", key) === key, "I18n en exact match for " + key)
                for (let l = 1; l < langs.length; l++) {
                    const trText = I18n.tr(langs[l], key)
                    check(typeof trText === "string" && trText.length > 0 && trText !== key,
                          "I18n " + langs[l] + " translated " + key + " -> " + JSON.stringify(trText))
                }
            }

            // Help section for topic groups & custom reporting exists in all 8 languages.
            const helpGroupKeys = [
                "helpGroupsTitle", "helpGroupsWhat", "helpGroupsManage",
                "helpGroupsSort", "helpGroupsStats", "helpGroupsExport"
            ]
            for (let k = 0; k < helpGroupKeys.length; k++) {
                const key = helpGroupKeys[k]
                const enText = I18n.tr("en", key)
                check(typeof enText === "string" && enText.length > 0 && enText !== key,
                      "I18n en has " + key)
                for (let l = 1; l < langs.length; l++) {
                    const trText = I18n.tr(langs[l], key)
                    check(typeof trText === "string" && trText.length > 0 && trText !== key && trText !== enText,
                          "I18n " + langs[l] + " translated " + key)
                }
            }

            const ctrls = [
                "\x00", "\x1f", "\x7f", "\x9f",
                "\u200b", "\u200e", "\u200f",
                "\u2028", "\u2029", "\u202a", "\u202e",
                "\u2060", "\u2066", "\u2069",
                "\ufeff", "\ufff9", "\ufffb",
                "\ud800", "\ud83d", "\udfff"
            ]
            for (let c = 0; c < ctrls.length; c++) {
                const ch = ctrls[c]
                check(M.validateRegex("a" + ch + "b") !== "", "ctrl refused in regex U+" + ch.charCodeAt(0).toString(16))
                check(M.cleanRuleText("smart" + ch + "home") === "smart home",
                      "ctrl folded to space U+" + ch.charCodeAt(0).toString(16))
            }
            check(M.cleanRuleText("\u200b\u202e\ufeff") === "", "ctrl-only rule text cleans to empty")
            check(M.cleanRuleText("  🚀\u200b🚀  ") === "🚀 🚀", "emoji preserved while format char folds to space")

            // 3. topicGroupsSignature detects outside changes (§9.4).
            const s1 = { topic_groups_custom: true, topic_groups: [{ id: "coding", rules: [{ field: "topic", match: "contains", text: "a" }] }] }
            const s2 = { topic_groups_custom: true, topic_groups: [{ id: "coding", rules: [{ field: "topic", match: "contains", text: "b" }] }] }
            const s3 = { topic_groups_custom: false, topic_groups: [{ id: "coding", rules: [{ field: "topic", match: "contains", text: "a" }] }] }
            check(M.topicGroupsSignature(s1) !== "", "non-empty signature")
            check(M.topicGroupsSignature(s1) !== M.topicGroupsSignature(s2), "rule edit changes topicGroupsSignature")
            check(M.topicGroupsSignature(s1) !== M.topicGroupsSignature(s3), "custom flag change updates topicGroupsSignature")
            check(M.topicGroupsSignature({}) === "", "missing topic_groups gives empty signature")

            // 4. Non-sticky topicGroupsCustom binding (§9.5).
            check(harness.topicGroupsCustom === true, "uses fallback when snapshot lacks topic_groups_custom")
            harness.snap = { topic_groups_custom: false }
            check(harness.topicGroupsCustom === false, "snapshot false overrides sticky fallback true")
            harness.fallbackCustom = false
            harness.snap = { topic_groups_custom: true }
            check(harness.topicGroupsCustom === true, "snapshot true overrides fallback false")

            // 5. mapGeometry: fit mode, wide pane cap, 4K cap, backward-compatible defaults.
            const gFit = M.mapGeometry(400, 0, 1, 19, true)
            check(gFit.nodeD === 54, "fit nodeD === 54 (got " + gFit.nodeD + ")")
            check(gFit.hubR === 48, "fit hubR === 48 (got " + gFit.hubR + ")")
            check(Math.abs(gFit.ringR - 119) < 1e-6, "fit ringR ~119 (got " + gFit.ringR + ")")
            check(Math.abs(gFit.height - 343.4) < 1e-6, "fit height ~343.4 (got " + gFit.height + ")")
            check(Math.abs(gFit.cy - 162.2) < 1e-6, "fit cy ~162.2 (got " + gFit.cy + ")")
            check(Math.abs((gFit.cy - gFit.ringR - gFit.nodeD / 2) - gFit.pad) < 1e-6, "fit top node top === pad")
            check(Math.abs((gFit.cy + gFit.ringR + gFit.nodeD / 2 + 19) - (gFit.height - gFit.pad)) < 1e-6, "fit bottom label inside pad")

            const gWide = M.mapGeometry(700, 800, 1, 19, false)
            check(gWide.ringR === 180, "wide 700x800 ringR === 180 (got " + gWide.ringR + ")")
            check(gWide.cy === 390.5, "wide 700x800 cy === 390.5 (got " + gWide.cy + ")")
            check(gWide.height === 800, "wide 700x800 height === 800")

            const g4k = M.mapGeometry(2000, 1800, 1, 19, false)
            check(g4k.ringR === 180, "4K 2000x1800 ringR === 180 (got " + g4k.ringR + ")")
            check(g4k.cy === 890.5, "4K 2000x1800 cy === 890.5 (got " + g4k.cy + ")")
            check(g4k.height === 1800, "4K 2000x1800 height === 1800")

            const gCompat = M.mapGeometry(410, 300, 1)
            check(gCompat.hubR === 36 && Math.abs(gCompat.cx - 205) < 1e-9 && Math.abs(gCompat.cy - 150) < 1e-9 && gCompat.height === 300,
                  "mapGeometry 3-arg backward compatibility")

            // 6. Topic clustering for Today/History and Stats by_topic.
            const wc = M.groupWorksByTopicCluster([
                { id: "w1", topic: "Maprisma Settings", group: "system", agent: "Antigravity", active_seconds: 180, started_at: "2026-12-11T15:00:00Z" },
                { id: "w2", topic: "Maprisma Screenshot", group: "coding", agent: "Claude Code", active_seconds: 1200, started_at: "2026-12-11T13:00:00Z" },
                { id: "w3", topic: "Gaming", group: "uncategorised", agent: "Antigravity", active_seconds: 60, started_at: "2026-12-11T16:00:00Z" },
                { id: "w4", topic: "Linux Gaming", group: "uncategorised", agent: "Antigravity", active_seconds: 480, started_at: "2026-12-11T14:30:00Z" },
                { id: "w5", topic: "Home Assistant", group: "home", agent: "Antigravity", active_seconds: 100, started_at: "2026-12-11T10:00:00Z" },
                { id: "w6", topic: "Home Renovation", group: "personal", agent: "Antigravity", active_seconds: 100, started_at: "2026-12-11T09:00:00Z" }
            ])
            check(wc.map(function(x) { return x.label }).join(",") === "Gaming,Maprisma,Home Assistant,Home Renovation",
                  "groupWorksByTopicCluster labels")
            check(wc[0].totalWorks === 2 && wc[0].totalSeconds === 540, "Gaming cluster aggregates Linux Gaming")
            check(wc[1].totalWorks === 2 && wc[1].group === "coding", "Maprisma cluster dominant group")

            const sc = M.clusterTopicStats([
                { key: "Maprisma", works: 79, active_seconds: 77760, group: "coding", color: "#4dd6c8" },
                { key: "Maprisma Kit", works: 31, active_seconds: 23940, group: "coding", color: "#4dd6c8" },
                { key: "AI Monitor", works: 32, active_seconds: 18480, group: "coding", color: "#4dd6c8" }
            ])
            check(sc.length === 2 && sc[0].label === "Maprisma" && sc[0].works === 110, "clusterTopicStats merges Maprisma family")

            const zc = M.clusterTopicStats([
                { key: "Maprisma Settings", works: 3, active_seconds: 0 },
                { key: "Maprisma Mail", works: 1, active_seconds: 0 },
                { key: "Research", works: 4, active_seconds: 0 }
            ])
            check(zc.length === 2 && Math.abs(zc[0].share - 0.5) < 1e-6, "clusterTopicStats zero-duration fallback")

            // Prototype-key safety (constructor / toString must never collide with Object.prototype).
            const pc = M.groupWorksByTopicCluster([
                { id: "p1", topic: "Setup Constructor", active_seconds: 60, started_at: "2026-12-11T10:00:00Z" },
                { id: "p2", topic: "Constructor", active_seconds: 60, started_at: "2026-12-11T11:00:00Z" }
            ])
            check(pc.length === 1 && pc[0].totalWorks === 2, "prototype-safe work clustering")
            const ps = M.clusterTopicStats([
                { key: "Constructor", works: 2, active_seconds: 120 },
                { key: "toString", works: 1, active_seconds: 60 }
            ])
            check(ps.length === 2, "prototype-safe stats clustering")

            // 7. Phase B helpers: paused cutoff, true-timestamp lanes, overflowed, DST ticks, daily metrics, impact, I18n.
            const dayStr = "2026-12-19"
            const mk = function(h, m, s) { return new Date(2026, 11, 19, h, m, s || 0).toISOString() }
            const bSeq = M.dayBlocks([
                { id: "a", status: "done", started_at: mk(10, 0), ended_at: mk(10, 1), agent: "claude" },
                { id: "b", status: "done", started_at: mk(10, 1), ended_at: mk(10, 2), agent: "codex" }
            ], dayStr, new Date(2026, 11, 19, 12, 0).getTime(), true)
            check(bSeq.length === 2 && bSeq[0].lanes === 1 && bSeq[0].overflowed === false, "sequential short blocks do not falsely overlap")

            const bPaused = M.dayBlocks([
                { id: "p", status: "paused", started_at: mk(9, 0), paused_at: mk(9, 30), agent: "claude" }
            ], dayStr, new Date(2026, 11, 19, 18, 0).getTime(), true)
            check(bPaused.length === 1 && bPaused[0].rawTo < 0.41, "paused block stops at paused_at")

            const bOv = M.dayBlocks([
                { id: "1", status: "done", started_at: mk(10, 0), ended_at: mk(11, 0), agent: "claude" },
                { id: "2", status: "done", started_at: mk(10, 10), ended_at: mk(11, 0), agent: "codex" },
                { id: "3", status: "done", started_at: mk(10, 20), ended_at: mk(11, 0), agent: "gemini" }
            ], dayStr, new Date(2026, 11, 19, 12, 0).getTime(), true)
            check(bOv.length === 3 && bOv[2].overflowed === true, "3rd concurrent block marked overflowed")

            const ticks = M.dayTickFractions(dayStr)
            check(ticks.length === 5 && ticks[0].fraction === 0 && ticks[4].fraction === 1, "dayTickFractions returns 5 ticks spanning 0..1")

            const dbTok = M.dailyBars([{
                day: dayStr, active_seconds: 600, by_agent: { claude: 600 },
                tokens: 1500, tokens_by_agent: { claude: 1500 },
                cost_usd: 0.25, cost_by_agent: { claude: 0.25 }
            }], 7, "agent", null, "tokens")
            check(dbTok.max === 1500 && dbTok.bars[0].parts[0].value === 1500, "dailyBars tokens metric")

            const dbCost = M.dailyBars([{
                day: dayStr, active_seconds: 600, by_agent: { claude: 600 },
                tokens: 1500, tokens_by_agent: { claude: 1500 },
                cost_usd: 0.25, cost_by_agent: { claude: 0.25 }
            }], 7, "agent", null, "cost")
            check(Math.abs(dbCost.max - 0.25) < 1e-6, "dailyBars cost metric")

            const imp = M.estimateImpact({
                works: 4, works_with_tokens: 2,
                input_tokens: 1000, output_tokens: 500,
                cache_read_tokens: 10000, cache_write_tokens: 500,
                reasoning_tokens: 5000
            }, {
                version: "2026.12-default", updated_at: "2026-12-19", cache_read_weight: 0.1,
                energy_wh_per_1k_tokens: { low: 0.3, mid: 1.0, high: 2.5 },
                direct_water_ml_per_1k_tokens: { low: 0.05, mid: 0.6, high: 3.5 },
                indirect_water_ml_per_1k_tokens: { low: 0.5, mid: 2.8, high: 9.0 }
            })
            check(imp !== null && imp.activeTokens === 3000 && Math.abs(imp.energyWh.mid - 3.0) < 1e-6 && Math.abs(imp.totalWaterMl.mid - 10.2) < 1e-6 && imp.cacheOverlapUncertain === true,
                  "estimateImpact weights cache_read and does not double-count reasoning")
            const impCw = M.estimateImpact({
                works: 1, works_with_tokens: 1,
                input_tokens: 1000, output_tokens: 0,
                cache_read_tokens: 0, cache_write_tokens: 500, reasoning_tokens: 0
            }, {
                version: "2026.12-default", updated_at: "2026-12-19", cache_read_weight: 0.1,
                energy_wh_per_1k_tokens: { low: 0.3, mid: 1.0, high: 2.5 },
                direct_water_ml_per_1k_tokens: { low: 0.05, mid: 0.6, high: 3.5 },
                indirect_water_ml_per_1k_tokens: { low: 0.5, mid: 2.8, high: 9.0 }
            })
            check(impCw !== null && impCw.cacheOverlapUncertain === true, "estimateImpact flags cache_write overlap uncertainty")
            check(M.estimateImpact({ works: 1, works_with_tokens: 0 }, {}) === null, "estimateImpact returns null without token coverage")

            // I18n check across all 8 languages for new Phase B keys.
            const phaseBLangs = ["en", "de", "fr", "es", "it", "pt", "nl", "pl"]
            const phaseBKeys = ["tipReceiving", "receivingData", "tokenColLabel", "impactCardTitle", "helpTokensImpactTitle", "loadMore"]
            for (let li = 0; li < phaseBLangs.length; li++) {
                for (let ki = 0; ki < phaseBKeys.length; ki++) {
                    const val = I18n.tr(phaseBLangs[li], phaseBKeys[ki], [1])
                    check(typeof val === "string" && val.length > 0 && val !== phaseBKeys[ki],
                          "I18n missing " + phaseBLangs[li] + "." + phaseBKeys[ki])
                }
            }

            // _toArray handles array-like QML lists and rejects strings.
            const arrLike = { 0: { id: "al1", topic: "Docs", active_seconds: 60, started_at: "2026-12-19T10:00:00Z" }, length: 1 }
            check(M.groupWorksByTopicCluster(arrLike, [], false).length === 1, "groupWorksByTopicCluster handles array-like QML list")
            check(M.groupWorksByTopicCluster("not-an-array", [], false).length === 0, "groupWorksByTopicCluster ignores string")

            if (failures === 0) {
                console.log("Model.js (QML): all checks passed (" + fixture.regex_syntax.length + " regex_syntax cases)")
            }
        } catch (e) {
            console.error("EXCEPTION:", e)
            failures++
        } finally {
            Qt.exit(failures === 0 ? 0 : 1)
        }
    }
}
