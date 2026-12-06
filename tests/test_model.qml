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
