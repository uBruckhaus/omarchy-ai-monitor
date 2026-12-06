// QT_QPA_PLATFORM=offscreen QML_XHR_ALLOW_FILE_READ=1 qml6 tests/test_model.qml
// Runs Model.js checks (including the full docs/topic_groups_cases.json regex_syntax
// list) directly in Qt6's QV4 JS engine without requiring node.
import QtQuick
import "../Model.js" as M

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
            check(Array.isArray(fixture.regex_syntax) && fixture.regex_syntax.length >= 40,
                  "regex_syntax fixture loaded (" + (fixture.regex_syntax ? fixture.regex_syntax.length : 0) + ")")
            for (let i = 0; i < fixture.regex_syntax.length; i++) {
                const entry = fixture.regex_syntax[i]
                const err = M.validateRegex(entry.pattern)
                check((err === "") === entry.ok,
                      "regex_syntax " + JSON.stringify(entry.pattern) + " expected ok=" + entry.ok + " got err=" + JSON.stringify(err))
            }

            // 2. Round 3 §9.1 & §9.2 checks (runaway regex, emojis, lone surrogates, control set, code points).
            const badPatterns = [
                "(a|a)*b", "(a|aa)*c", "((a|b))+", "(?:a(b|c)){2}",
                ".*.*.*.*.*x", ".*x.+", "a{2,}b*", "v\\d+\\.\\d+",
                "a{0005}", "a{1,0100}", "[🙏-😀]"
            ]
            for (let b = 0; b < badPatterns.length; b++) {
                check(M.validateRegex(badPatterns[b]) !== "", "must refuse " + badPatterns[b])
            }
            const goodPatterns = [
                "(gimp|krita) .*", "^v\\d{1,3}\\.\\d+", "a{005}", "[a|b]*",
                "(a\\|b)*", "🚀", "[😀-🙏]", "🚀".repeat(80)
            ]
            for (let g = 0; g < goodPatterns.length; g++) {
                check(M.validateRegex(goodPatterns[g]) === "", "must accept " + goodPatterns[g] + " got " + M.validateRegex(goodPatterns[g]))
            }
            check(M.validateRegex("🚀".repeat(81)) !== "", "must refuse 81 emojis")
            check(M.codePointLength("🚀") === 1, "codePointLength(rocket) === 1")
            check(M.codePointLength("🚀".repeat(80)) === 80, "codePointLength(80 rockets) === 80")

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
