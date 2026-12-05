pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "I18n.js" as I18n
import "corners.js" as Corners
import "Model.js" as Model

// AI Monitor panel. Pages: Map (connect agents by dragging them onto the hub),
// Today, History and Stats; the gear opens Settings, ⓘ opens Help.
// The only data source is scripts/monitor.py, owned by BarWidget.qml: snapshots
// arrive in `snapshot`, command results in handleResult(); commands go out through
// hostWidget.send() as JSON on the helper's stdin. Every Text is plain text.
Panel {
  id: root
  moduleName: "ubruckhaus.ai-monitor"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root
  property var snapshot: ({})          // pushed by BarWidget
  property real snapshotAt: Date.now() // when it arrived
  property var settingsInfo: ({ retention_days: 365, problem: "" })

  readonly property color fg: Commons.Color.popups.text
  readonly property color dim: Qt.darker(fg, 1.45)
  readonly property color green: hostWidget ? hostWidget.green : "#66c98b"
  readonly property string font: root.bar ? root.bar.fontFamily : Style.font.family
  readonly property string cornersSetting: hostWidget ? hostWidget.cornersSetting : "windows"
  readonly property var corners: Corners.sizes(cornersSetting, Style.cornerRadius)
  readonly property real settingsLabelWidth: Style.space(130)

  // ------------------------------------------------------------------ panel size
  // Saved in the widget's shell.json entry (BarWidget: panelWidth 380..900, default
  // 450; panelHeight 0 = auto or 360..1000). While the corner grip is dragged the
  // drag values apply; they are saved when the mouse button is let go.
  readonly property int panelWidthDefault: hostWidget ? hostWidget.panelWidthDefault : 450
  readonly property int panelWidthMin: hostWidget ? hostWidget.panelWidthMin : 380
  readonly property int panelWidthMax: hostWidget ? hostWidget.panelWidthMax : 900
  readonly property int panelHeightMin: hostWidget ? hostWidget.panelHeightMin : 360
  readonly property int panelHeightMax: hostWidget ? hostWidget.panelHeightMax : 1000
  readonly property int panelWidthSetting: hostWidget ? hostWidget.panelWidthSetting : 450
  readonly property int panelHeightSetting: hostWidget ? hostWidget.panelHeightSetting : 0
  property bool resizing: false
  property int dragWidth: 450
  property int dragHeight: 0
  readonly property int effectivePanelWidth: root.resizing ? root.dragWidth : root.panelWidthSetting
  readonly property int effectivePanelHeight: root.resizing ? root.dragHeight : root.panelHeightSetting

  // ------------------------------------------------------------------ wide layout
  // From 680 px on, pages use two columns (at most two: at 900 px each column is
  // about as wide as the default 450 px panel). Everything derives from the
  // page width (scroller.width); the height only counts when one is set, so an
  // automatic height never feeds back into the layout.
  readonly property real pageWidth: scroller ? scroller.width : 0
  readonly property bool wide: root.pageWidth >= Style.space(680)
  readonly property bool tall: root.effectivePanelHeight > 0 && scroller !== null && scroller.height >= Style.space(700)
  readonly property real colGap: Style.space(12)
  readonly property real halfWidth: Math.max(0, Math.floor((root.pageWidth - root.colGap) / 2))
  readonly property real mapLeftW: Math.max(0, Math.floor((root.pageWidth - root.colGap) * 0.56))
  readonly property real mapRightW: Math.max(0, root.pageWidth - root.colGap - root.mapLeftW)

  readonly property string lang: hostWidget ? hostWidget.lang : "en"
  readonly property string languageSetting: hostWidget ? hostWidget.languageSetting : "auto"
  readonly property string systemLang: hostWidget ? hostWidget.systemLang : "en"
  function t(key, args) { return I18n.tr(lang, key, args) }
  function tn(key, n, args) { return I18n.trn(lang, key, n, args) }
  function glyph(code) { return String.fromCodePoint(code) }

  // ------------------------------------------------------------------ data from the snapshot
  readonly property var agents: (root.snapshot.agents || []).filter(function(a) { return a && a.id })
  readonly property var liveWorks: (root.snapshot.today && root.snapshot.today.live) || []
  readonly property var doneToday: (root.snapshot.today && root.snapshot.today.done) || []
  readonly property var activeWorks: root.liveWorks.filter(function(w) { return w.status === "active" })
  readonly property var stats7: root.snapshot.stats7 || ({ totals: {}, by_agent: [], by_topic: [], daily: [] })
  readonly property int connectedCount: root.agents.filter(function(a) { return a.connected }).length
  readonly property int foundCount: root.agents.filter(function(a) { return a.installed }).length
  property real nowMs: Date.now()
  // The time on minute steps: timelines follow it, so the 1 s clock tick does not
  // rebuild their blocks every second.
  readonly property real minuteMs: Math.floor(root.nowMs / 60000) * 60000
  readonly property int todaySeconds: root.doneToday.reduce(function(sum, w) { return sum + (Number(w.active_seconds) || 0) }, 0)
  readonly property string todayDay: (root.snapshot.today && root.snapshot.today.day) || Model.localDay(new Date(root.minuteMs))

  // ------------------------------------------------------------------ pages
  property string page: "map"
  property bool settingsOpen: false
  property bool helpOpen: false
  property bool confirmClear: false
  property string selectedAgent: ""
  property bool guideOpen: false

  function open() { root.nowMs = Date.now(); root.controller.show() }
  function close() {
    root.controller.hide()
    root.settingsOpen = false
    root.helpOpen = false
    root.confirmClear = false
    root.selectedAgent = ""
    root.guideOpen = false
  }
  function toggle() { if (root.opened) root.close(); else root.open() }
  function setPage(name) {
    root.page = name
    root.confirmClear = false
    root.refreshPageData()
  }
  // Help and Settings never show at the same time.
  function openHelp() {
    root.settingsOpen = false
    root.confirmClear = false
    root.helpOpen = true
  }
  function openSettings() {
    root.helpOpen = false
    root.settingsOpen = true
  }
  // A new page or sub-page starts at its top.
  function scrollToTop() { if (scroller) scroller.contentY = 0 }
  onPageChanged: root.scrollToTop()
  onHelpOpenChanged: root.scrollToTop()
  // Esc and Backspace step back one level: help / settings, an open agent card,
  // then (Esc only) the panel itself.
  function goBack(closeAtEnd) {
    if (root.helpOpen) { root.helpOpen = false; return }
    if (root.settingsOpen) { root.settingsOpen = false; root.confirmClear = false; return }
    if (root.page === "map" && root.selectedAgent !== "") { root.selectedAgent = ""; root.guideOpen = false; return }
    if (closeAtEnd) root.close()
  }
  onOpenedChanged: if (root.opened) root.refreshPageData()

  // History and Stats are asked for when their page shows and when works start,
  // finish or vanish (not on every snapshot: each command answer brings one).
  property string lastSignature: ""
  onSnapshotChanged: {
    var sig = Model.signature(root.snapshot)
    if (sig === root.lastSignature) return
    root.lastSignature = sig
    if (root.opened) root.refreshPageData()
  }
  function refreshPageData() {
    if (root.settingsOpen) root.requestTopics()
    if (root.page === "history") root.requestHistory()
    else if (root.page === "stats" && root.statsPeriod !== "7d") root.requestStats()
  }

  // ------------------------------------------------------------------ commands and results
  property var pending: ({})
  property string busyAgent: ""
  function send(payload, meta) {
    var id = root.hostWidget ? root.hostWidget.send(payload) : ""
    if (id !== "" && meta) root.pending[id] = meta
    return id
  }
  Connections {
    target: root.hostWidget
    ignoreUnknownSignals: true
    function onHelperReset() {
      root.pending = ({})
      root.busyAgent = ""
      root.historyLoading = false
      root.statsLoading = false
    }
  }

  function agentById(id) {
    for (var i = 0; i < root.agents.length; i++) if (root.agents[i].id === id) return root.agents[i]
    return null
  }
  function labelOf(id) { var a = root.agentById(id); return a ? a.label : id }

  // Map messages: the last change and its Undo.
  property string mapMessage: ""
  property bool mapMessageUrgent: false
  property string mapWarning: ""
  property bool undoAvailable: false
  property var guides: ({})
  property string billingMessage: ""
  property bool billingUrgent: false
  Timer { id: billingTimer; interval: 2500; onTriggered: root.billingMessage = "" }

  function handleResult(res) {
    var meta = root.pending[res.id] || null
    if (meta) delete root.pending[res.id]
    var cmd = res.cmd || (meta ? meta.cmd : "")
    if (cmd === "connect" || cmd === "disconnect" || cmd === "undo") {
      root.busyAgent = ""
      root.mapWarning = res.warning || ""
      var label = res.agent && res.agent.label ? res.agent.label : (meta ? root.labelOf(meta.agent) : "")
      if (res.ok) {
        root.mapMessageUrgent = false
        if (cmd === "connect") root.mapMessage = root.t("msgConnected", [label])
        else if (cmd === "disconnect") root.mapMessage = root.t("msgDisconnected", [label])
        else root.mapMessage = root.t("msgUndone", [label])
        root.undoAvailable = cmd !== "undo"
      } else if (cmd === "undo" && /nothing to undo/i.test(res.message || "")) {
        root.mapMessageUrgent = false
        root.mapMessage = root.t("msgNothingToUndo")
        root.undoAvailable = false
      } else {
        root.mapMessageUrgent = true
        root.mapMessage = root.t("msgNotPossible", [res.message || ""])
      }
      return
    }
    if (cmd === "guide") {
      if (res.ok && meta && res.guide) {
        var next = Object.assign({}, root.guides)
        next[meta.agent] = res.guide
        root.guides = next
      }
      return
    }
    if (cmd === "history") {
      if (res.id !== root.historyReq) return
      root.historyLoading = false
      if (!res.ok) { root.historyError = res.message || ""; return }
      root.historyError = ""
      root.historyData = res.days || []
      root.historyTruncated = res.truncated === true
      root.knownTopics = Model.collect(root.historyData, "topic", root.knownTopics)
      root.knownAgents = Model.collect(root.historyData, "agent", root.knownAgents)
      return
    }
    if (cmd === "stats") {
      if (res.id !== root.statsReq) return
      root.statsLoading = false
      if (res.ok && res.stats) root.statsData = res.stats
      return
    }
    if (cmd === "export") {
      root.exportUrgent = !res.ok
      root.exportMessage = res.ok ? root.t("savedTo", [res.path || ""]) : root.t("saveFailed", [res.message || ""])
      return
    }
    if (cmd === "settings") {
      if (Array.isArray(res.topics)) root.topicsInfo = res.topics
      if (!meta || meta.read) return  // the widget's own read at start, or the Topics list
      root.settingsUrgent = !res.ok
      root.settingsMessage = !res.ok ? res.message || ""
        : (res.pruned > 0 ? root.tn("prunedN", res.pruned) : root.t("settingsSaved"))
      return
    }
    if (cmd === "billing") {
      root.billingMessage = res.ok ? root.t("billSaved") : (res.message || "")
      root.billingUrgent = !res.ok
      if (res.ok) billingTimer.restart(); else billingTimer.stop()
      return
    }
    if (cmd === "topic_mute" || cmd === "topic_delete") {
      root.topicBusyKey = ""
      if (Array.isArray(res.topics)) root.topicsInfo = res.topics
      root.settingsUrgent = !res.ok
      if (!res.ok) root.settingsMessage = res.message || ""
      else if (cmd === "topic_mute") root.settingsMessage = root.t(res.mute ? "topicOffMsg" : "topicOnMsg", [meta ? meta.topic : ""])
      else {
        root.settingsMessage = root.tn("clearedN", res.deleted || 0)
        // Forget the deleted topic in the History filter and reload what shows it.
        var gone = meta ? meta.key : ""
        root.knownTopics = root.knownTopics.filter(function(t) { return Model.topicKey(t) !== gone })
        if (Model.topicKey(root.historyTopic) === gone) root.historyTopic = ""
        root.statsData = null
        root.refreshPageData()
      }
      return
    }
    if (cmd === "clear_all") {
      root.settingsUrgent = !res.ok
      root.settingsMessage = res.ok ? root.tn("clearedN", res.deleted || 0) : (res.message || "")
      if (res.ok) {
        // Forget what was deleted: names in the filters, open cards, the filters.
        root.historyData = []
        root.statsData = null
        root.knownTopics = []
        root.knownAgents = []
        root.historyTopic = ""
        root.historyAgent = ""
        root.expanded = ({})
        root.refreshPageData()
      }
      return
    }
  }

  // ------------------------------------------------------------------ map actions
  function selectAgent(id) {
    root.selectedAgent = root.selectedAgent === id ? "" : id
    root.guideOpen = false
    var a = root.agentById(id)
    if (a && a.mode === "manual" && root.selectedAgent !== "") root.requestGuide(id)
  }
  function requestGuide(id) {
    if (root.guides[id]) return
    root.send({ cmd: "guide", agent: id }, { cmd: "guide", agent: id })
  }
  function explainAgent(id) {
    root.guideOpen = !root.guideOpen
    if (root.guideOpen) root.requestGuide(id)
  }
  function connectAgent(a) {
    if (!a || root.busyAgent !== "") return
    root.mapWarning = ""
    if (!a.installed) {
      root.selectedAgent = a.id
      root.mapMessageUrgent = true
      root.mapMessage = root.t("msgNotFound", [a.label])
      return
    }
    if (a.mode === "manual") {
      root.selectedAgent = a.id
      root.requestGuide(a.id)
      root.mapMessageUrgent = false
      root.mapMessage = root.t("msgManual", [a.label])
      return
    }
    if (a.problem) {
      root.selectedAgent = a.id
      root.mapMessageUrgent = true
      root.mapMessage = root.t("msgNotPossible", [a.problem])
      return
    }
    if (root.send({ cmd: "connect", agent: a.id }, { cmd: "connect", agent: a.id }) !== "") root.busyAgent = a.id
  }
  function disconnectAgent(a) {
    if (!a || root.busyAgent !== "") return
    root.mapWarning = ""
    if (a.mode === "manual") {
      root.selectedAgent = a.id
      root.requestGuide(a.id)
      root.mapMessageUrgent = false
      root.mapMessage = root.t("msgManualOff", [a.label])
      return
    }
    if (root.send({ cmd: "disconnect", agent: a.id }, { cmd: "disconnect", agent: a.id }) !== "") root.busyAgent = a.id
  }
  function undo() {
    if (root.busyAgent !== "") return
    if (root.send({ cmd: "undo" }, { cmd: "undo", agent: "" }) !== "") root.busyAgent = "*"
  }
  function statusText(a) {
    if (!a) return ""
    if (!a.installed) return root.t("stNotFound")
    if (a.connected) return root.t("stConnected")
    if (a.problem) return root.t("stProblem")
    if (a.mode === "manual") return root.t("stManual")
    return root.t("stNotConnected")
  }
  function agentTip(a, works) {
    var lines = [a.label + " · " + root.statusText(a)]
    works.forEach(function(w) { lines.push(root.t("tipWorkingOn", [w.title || root.t("untitled")])) })
    if (works.length === 0) lines.push(a.connected ? root.t("tipDragAway") : root.t("tipDragOn"))
    return lines.join("\n")
  }

  // ------------------------------------------------------------------ formatting
  function durationText(seconds) {
    var s = Math.max(0, Number(seconds) || 0)
    if (s > 0 && s < 60) return root.t("durUnder1")
    var p = Model.hm(s)
    return p.h > 0 ? root.t("durHM", [p.h, p.mm]) : root.t("durM", [p.m])
  }
  function timeText(iso) {
    var d = iso ? new Date(String(iso)) : null
    return d && !isNaN(d.getTime()) ? Qt.formatTime(d, "HH:mm") : ""
  }
  function spanText(work) {
    var a = root.timeText(work.started_at)
    var b = work.ended_at ? root.timeText(work.ended_at) : ""
    return b !== "" && b !== a ? a + "–" + b : a
  }
  function dayDate(day) {
    var p = String(day || "").split("-")
    return p.length === 3 ? new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2])) : null
  }
  function dayTitle(day) {
    var d = root.dayDate(day)
    if (!d) return String(day || "")
    var today = new Date(root.nowMs)
    var yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1)
    if (Model.localDay(d) === Model.localDay(today)) return root.t("today")
    if (Model.localDay(d) === Model.localDay(yesterday)) return root.t("yesterday")
    return d.toLocaleDateString(Qt.locale(root.lang), "dddd, d MMMM yyyy")
  }
  function weekday(day) {
    var d = root.dayDate(day)
    return d ? d.toLocaleDateString(Qt.locale(root.lang), "ddd") : ""
  }
  function outcomeText(outcome) {
    if (outcome === "partial") return root.t("outPartial")
    if (outcome === "cancelled") return root.t("outCancelled")
    if (outcome === "auto_closed") return root.t("outAutoClosed")
    return ""
  }
  function tokensText(work) {
    var parts = []
    if (work.input_tokens !== null && work.input_tokens !== undefined) parts.push(root.t("tokensIn", [work.input_tokens]))
    if (work.output_tokens !== null && work.output_tokens !== undefined) parts.push(root.t("tokensOut", [work.output_tokens]))
    if (work.cost_usd !== null && work.cost_usd !== undefined) parts.push(root.t("costUsd", [Number(work.cost_usd).toFixed(2)]))
    return parts.join(" · ")
  }
  // ------------------------------------------------------------------ payment type
  // How the user pays for an agent (config.json "billing", written by monitor.py);
  // each new work copies it, so the history keeps what was true at the time.
  readonly property var billingKinds: ["unset", "subscription", "per_use", "local", "free"]
  readonly property var billingPlans: ["", "Claude Pro", "Claude Max", "ChatGPT Plus", "ChatGPT Pro",
                                       "GitHub Copilot", "Google AI Pro", "Gemini", "Other"]
  function billingName(kind) {
    return { subscription: root.t("billSub"), per_use: root.t("billPerUse"), local: root.t("billLocal"),
             free: root.t("billFree") }[kind] || root.t("billUnset")
  }
  function badgeName(kind) {
    return { subscription: root.t("badgeSub"), per_use: root.t("badgePerUse"), local: root.t("badgeLocal"),
             free: root.t("badgeFree") }[kind] || ""
  }
  function planName(plan) { return plan === "Other" ? root.t("planOther") : (plan === "" ? root.t("planNone") : plan) }
  function setBilling(agentId, kind, plan) {
    root.send({ cmd: "billing", agent: agentId, type: kind === "unset" ? null : kind,
                plan: kind === "subscription" && plan ? plan : null }, { cmd: "billing", agent: agentId })
  }
  function billingLine(entry) {
    var time = root.durationText(entry.active_seconds)
    if (entry.key === "subscription")
      return entry.plan ? root.t("billLineSubPlan", [time, root.planName(entry.plan)]) : root.t("billLineSub", [time])
    if (entry.key === "per_use") return entry.cost_usd !== null && entry.cost_usd !== undefined
      ? root.t("billLinePerUseCost", [time, Number(entry.cost_usd).toFixed(2)]) : root.t("billLinePerUse", [time])
    if (entry.key === "local") return root.t("billLineLocal", [time])
    if (entry.key === "free") return root.t("billLineFree", [time])
    return root.t("billLineUnset", [time])
  }

  property var expanded: ({})
  function toggleExpanded(id) {
    var next = Object.assign({}, root.expanded)
    next[id] = !next[id]
    root.expanded = next
  }

  // Running clocks (Today, and the wide Map's overview): one tick a second, only while they show.
  Timer {
    interval: 1000
    repeat: true
    running: root.opened && !root.settingsOpen && !root.helpOpen && root.activeWorks.length > 0
      && (root.page === "today" || (root.page === "map" && root.wide && root.selectedAgent === ""))
    onTriggered: root.nowMs = Date.now()
  }

  // ------------------------------------------------------------------ history
  property int historyDays: 30
  property string historyTopic: ""
  property string historyAgent: ""
  property var historyData: []
  property bool historyLoading: false
  property bool historyTruncated: false
  property string historyError: ""
  property string historyReq: ""
  property var knownTopics: []
  property var knownAgents: []
  property string exportMessage: ""
  property bool exportUrgent: false
  property bool historyCopied: false
  Timer { id: copiedTimer; interval: 1600; onTriggered: { root.historyCopied = false; root.copiedKey = "" } }

  function requestHistory() {
    root.historyReq = root.send({ cmd: "history", days: root.historyDays,
                                  topic: root.historyTopic === "" ? null : root.historyTopic,
                                  agent: root.historyAgent === "" ? null : root.historyAgent })
    root.historyLoading = root.historyReq !== ""
  }
  function historyAsText() {
    var lines = [root.t("copyHeader", [root.historyDays])]
    if (root.historyTopic !== "") lines.push(root.t("copyTopic", [root.historyTopic]))
    if (root.historyAgent !== "") lines.push(root.t("copyAgent", [root.historyAgent]))
    root.historyData.forEach(function(d) {
      lines.push("")
      lines.push(root.dayTitle(d.day))
      ;(d.works || []).forEach(function(w) {
        lines.push("- " + root.spanText(w) + "  " + (w.title || root.t("untitled"))
          + " (" + [w.agent || root.t("unknownAgent"), w.topic || "", root.durationText(w.active_seconds)]
            .filter(function(x) { return x !== "" }).join(", ") + ")")
        if (w.summary) lines.push("  " + String(w.summary).replace(/\n+/g, " "))
        ;(w.highlights || []).forEach(function(h) { lines.push("  • " + h) })
      })
    })
    return lines.join("\n") + "\n"
  }
  function copyHistory() {
    if (root.copyText(root.historyAsText())) { root.historyCopied = true; copiedTimer.restart() }
  }
  function saveHistory() {
    root.exportMessage = root.t("saving")
    root.exportUrgent = false
    if (root.send({ cmd: "export", days: root.historyDays, fmt: "markdown" }, { cmd: "export" }) === "")
      root.exportMessage = ""
  }

  // ------------------------------------------------------------------ stats
  property string statsPeriod: "7d"
  property var statsData: null
  property bool statsLoading: false
  property string statsReq: ""
  readonly property var statsView: root.statsPeriod === "7d" ? root.stats7 : (root.statsData || ({ totals: {}, by_agent: [], by_topic: [], daily: [] }))
  function requestStats() {
    root.statsReq = root.send({ cmd: "stats", period: root.statsPeriod })
    root.statsLoading = root.statsReq !== ""
  }
  function setPeriod(p) {
    if (root.statsPeriod === p) return
    root.statsData = null
    root.statsPeriod = p
    if (p !== "7d") root.requestStats()
  }

  // ------------------------------------------------------------------ settings
  property string settingsMessage: ""
  property bool settingsUrgent: false
  readonly property string retentionValue: root.settingsInfo.retention_days === null ? "forever" : String(root.settingsInfo.retention_days)
  function setRetention(value) {
    root.settingsMessage = ""
    var days = value === "forever" ? null : Number(value)
    root.send({ cmd: "settings", retention_days: days }, { cmd: "settings" })
  }
  // Settings → Topics: [{topic, key, works, muted}] from monitor.py (works = finished
  // works kept). A topic switched off is stored in config.json muted_topics.
  property var topicsInfo: []
  property string topicBusyKey: ""
  property string topicConfirmKey: ""   // asked once: "Really delete N tasks?"
  onSettingsOpenChanged: {
    root.scrollToTop()
    root.topicConfirmKey = ""
    if (root.settingsOpen) root.requestTopics()
  }
  function requestTopics() { root.send({ cmd: "settings" }, { cmd: "settings", read: true }) }
  function setTopicRecorded(row, recorded) {
    root.topicConfirmKey = ""
    root.settingsMessage = ""
    root.topicBusyKey = row.key
    if (root.send({ cmd: "topic_mute", topic: row.topic, mute: !recorded }, { cmd: "topic_mute", topic: row.topic }) === "")
      root.topicBusyKey = ""
  }
  function deleteTopicTasks(row) {
    if (root.topicConfirmKey !== row.key) { root.topicConfirmKey = row.key; root.settingsMessage = ""; return }
    root.topicConfirmKey = ""
    root.send({ cmd: "topic_delete", topic: row.topic, confirm: true }, { cmd: "topic_delete", key: row.key })
  }
  function clearHistory() {
    if (!root.confirmClear) { root.confirmClear = true; root.settingsMessage = ""; return }
    root.confirmClear = false
    root.send({ cmd: "clear_all", confirm: true }, { cmd: "clear_all" })
  }
  readonly property string dataFolder: {
    var home = Quickshell.env("HOME") || ""
    var base = Quickshell.env("XDG_DATA_HOME") || (home + "/.local/share")
    var path = base + "/ai-monitor"
    return home !== "" && path.indexOf(home + "/") === 0 ? "~" + path.slice(home.length) : path
  }

  // ------------------------------------------------------------------ clipboard
  // All clipboard writes go to `wl-copy` through stdin, never as an argument: wl-copy
  // stays alive as the clipboard owner and its command line is readable by other local
  // accounts in /proc/<pid>/cmdline. Closing stdin (stdinEnabled = false) ends the text.
  property string copiedKey: ""
  property string clipboardQueue: ""
  property bool clipboardQueued: false
  Process {
    id: clipboardWriter
    command: ["wl-copy"]
    stdinEnabled: true
    property string text: ""
    onStarted: {
      clipboardWriter.write(clipboardWriter.text)
      clipboardWriter.text = ""
      clipboardWriter.stdinEnabled = false
    }
    onExited: {
      clipboardWriter.stdinEnabled = true
      if (root.clipboardQueued) {
        root.clipboardQueued = false
        var next = root.clipboardQueue
        root.clipboardQueue = ""
        root.copyText(next)
      }
    }
  }
  function copyText(text) {
    var value = String(text || "").slice(0, 262144)
    if (value === "") return false
    if (clipboardWriter.running) {
      root.clipboardQueue = value
      root.clipboardQueued = true
      return true
    }
    clipboardWriter.text = value
    clipboardWriter.stdinEnabled = true
    clipboardWriter.running = true
    return true
  }
  function copySnippet(key, text) {
    if (root.copyText(text)) { root.copiedKey = key; copiedTimer.restart() }
  }

  // ------------------------------------------------------------------ small parts
  component Caption: Text {
    textFormat: Text.PlainText
    color: root.dim
    font.family: root.font
    font.pixelSize: Style.font.caption
    wrapMode: Text.WordWrap
  }
  component Body: Text {
    textFormat: Text.PlainText
    color: root.fg
    font.family: root.font
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.WordWrap
  }

  component PageTab: Item {
    id: tab
    property string label: ""
    property int icon: 0
    property bool active: false
    signal activated()
    implicitWidth: tabText.implicitWidth + Style.space(10)
    implicitHeight: tabText.implicitHeight + Style.space(10)
    Text {
      id: tabText
      anchors.centerIn: parent
      textFormat: Text.PlainText
      text: (tab.icon ? root.glyph(tab.icon) + " " : "") + tab.label
      color: tab.active ? Commons.Color.accent : (tabMouse.containsMouse ? root.fg : root.dim)
      font.family: root.font
      font.pixelSize: Style.font.bodySmall
      font.bold: tab.active
    }
    Rectangle {
      anchors.bottom: parent.bottom
      anchors.horizontalCenter: parent.horizontalCenter
      width: parent.width - Style.space(6)
      height: Style.space(2)
      radius: Math.min(root.corners.small, 1)
      color: Commons.Color.accent
      visible: tab.active
    }
    MouseArea {
      id: tabMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: tab.activated()
    }
  }

  // A quiet chip right of the page tabs on a wide panel (live, today, connected).
  component SummaryChip: Rectangle {
    id: chip
    property string label: ""
    property color dotColor: "transparent"
    signal activated()
    implicitWidth: chipText.implicitWidth + Style.space(14)
    implicitHeight: chipText.implicitHeight + Style.space(6)
    width: implicitWidth
    height: implicitHeight
    radius: Math.min(root.corners.control, height / 2)
    color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, chipMouse.containsMouse ? 0.08 : 0.035)
    border.width: 1
    border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.16)
    Text {
      id: chipText
      anchors.centerIn: parent
      textFormat: Text.PlainText
      text: (chip.dotColor.a > 0 ? "● " : "") + chip.label
      color: chipMouse.containsMouse ? root.fg : root.dim
      font.family: root.font
      font.pixelSize: Style.font.caption
      // The dot in its own colour, over the first character.
      Text {
        visible: chip.dotColor.a > 0
        textFormat: Text.PlainText
        text: "●"
        color: chip.dotColor
        font.family: root.font
        font.pixelSize: Style.font.caption
      }
    }
    MouseArea {
      id: chipMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: chip.activated()
    }
  }

  // Back button + page title (settings and help).
  component SubHeader: Column {
    id: sub
    property string title: ""
    signal back()
    width: parent ? parent.width : 300
    spacing: Style.space(12)
    PanelSeparator { width: parent ? parent.width : 0; foreground: root.fg }
    Row {
      spacing: Style.space(12)
      Button {
        anchors.verticalCenter: parent.verticalCenter
        text: root.t("back") + " · ⌫"
        iconText: "\u{F004D}"
        bordered: true
        radius: root.corners.control
        foreground: root.fg
        fontFamily: root.font
        tooltipText: root.t("backTip")
        onClicked: sub.back()
      }
      Text {
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: sub.title.toUpperCase()
        color: root.fg
        font.family: root.font
        font.pixelSize: Style.font.caption
        font.bold: true
        font.letterSpacing: 1
      }
    }
    PanelSeparator { width: parent ? parent.width : 0; foreground: root.fg }
  }

  // A bar with a label left, a value right and a coloured fill (Stats page).
  component Meter: Item {
    id: meter
    property string label: ""
    property string value: ""
    property real fraction: 0
    property color fill: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.45)
    width: parent ? parent.width : 200
    height: meterLabel.height + Style.space(10)
    Text {
      id: meterLabel
      textFormat: Text.PlainText
      width: parent.width - meterValue.implicitWidth - Style.space(10)
      elide: Text.ElideRight
      text: meter.label
      color: root.dim
      font.family: root.font
      font.pixelSize: Style.font.caption
    }
    Text {
      id: meterValue
      textFormat: Text.PlainText
      anchors.right: parent.right
      text: meter.value
      color: root.fg
      font.family: root.font
      font.pixelSize: Style.font.caption
    }
    Rectangle {
      anchors.bottom: parent.bottom
      width: parent.width
      height: Style.space(5)
      radius: Math.min(root.corners.small, height / 2)
      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
      Rectangle {
        width: parent.width * Math.max(0, Math.min(1, meter.fraction))
        height: parent.height
        radius: parent.radius
        color: meter.fill
      }
    }
  }

  // A small badge with the payment type a work was done under.
  component BillingBadge: Rectangle {
    id: badge
    property string kind: ""
    property string plan: ""
    visible: root.badgeName(badge.kind) !== ""
    width: badgeText.implicitWidth + Style.space(10)
    height: badgeText.implicitHeight + Style.space(2)
    radius: Math.min(root.corners.small, height / 2)
    color: "transparent"
    border.width: 1
    border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.3)
    Text {
      id: badgeText
      anchors.centerIn: parent
      textFormat: Text.PlainText
      text: root.badgeName(badge.kind)
      color: root.dim
      font.family: root.font
      font.pixelSize: Style.font.caption * 0.9
    }
    MouseArea { id: badgeMouse; anchors.fill: parent; hoverEnabled: true }
    PanelToolTip {
      visible: badgeMouse.containsMouse
      text: root.billingName(badge.kind) + (badge.plan !== "" ? " · " + badge.plan : "") + "\n" + root.t("badgeTip")
      fontFamily: root.font
    }
  }

  // A finished work: title, time, agent and topic, summary; a click shows all of
  // the summary, the highlights and the token counts.
  component WorkCard: Rectangle {
    id: card
    property var work: ({})
    property bool compact: false
    readonly property bool open: root.expanded[card.work.id] === true
    readonly property var highlights: card.work.highlights || []
    readonly property string extra: root.tokensText(card.work)
    width: parent ? parent.width : 300
    height: cardColumn.implicitHeight + Style.space(12)
    radius: root.corners.radius
    color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, cardMouse.containsMouse ? 0.07 : 0.035)
    border.width: 1
    border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)

    MouseArea {
      id: cardMouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: root.toggleExpanded(card.work.id)
    }
    Column {
      id: cardColumn
      x: Style.space(10)
      y: Style.space(6)
      width: parent.width - Style.space(20)
      spacing: Style.space(2)
      Item {
        width: parent.width
        height: cardTitle.implicitHeight
        Text {
          id: cardTitle
          width: parent.width - cardTime.implicitWidth - Style.space(8)
          textFormat: Text.PlainText
          text: card.work.title || root.t("untitled")
          elide: Text.ElideRight
          color: root.fg
          font.family: root.font
          font.pixelSize: Style.font.bodySmall
          font.bold: true
        }
        Text {
          id: cardTime
          anchors.right: parent.right
          anchors.baseline: cardTitle.baseline
          textFormat: Text.PlainText
          text: root.spanText(card.work)
          color: root.dim
          font.family: root.font
          font.pixelSize: Style.font.caption
        }
      }
      Item {
        width: parent.width
        height: cardMeta.implicitHeight
        Text {
          id: cardMeta
          width: parent.width - (cardBadge.visible ? cardBadge.width + Style.space(6) : 0)
          textFormat: Text.PlainText
          elide: Text.ElideRight
          text: "● " + [card.work.agent || root.t("unknownAgent"), card.work.topic || "",
                            root.durationText(card.work.active_seconds), root.outcomeText(card.work.outcome)]
            .filter(function(x) { return x !== "" }).join(" · ")
          color: root.dim
          font.family: root.font
          font.pixelSize: Style.font.caption
          // The dot in the agent's colour (also used on the timeline and in Stats).
          Text {
            textFormat: Text.PlainText
            text: "●"
            color: Model.agentColor(card.work.agent)
            font.family: root.font
            font.pixelSize: Style.font.caption
          }
        }
        BillingBadge {
          id: cardBadge
          anchors.right: parent.right
          anchors.verticalCenter: cardMeta.verticalCenter
          kind: card.work.billing || ""
          plan: card.work.billing_plan || ""
        }
      }
      Text {
        visible: !!card.work.summary
        width: parent.width
        textFormat: Text.PlainText
        text: card.work.summary || ""
        wrapMode: Text.WordWrap
        maximumLineCount: card.open ? 60 : (card.compact ? 1 : 3)
        elide: Text.ElideRight
        color: root.fg
        font.family: root.font
        font.pixelSize: Style.font.caption
      }
      Repeater {
        model: card.open ? card.highlights : []
        Text {
          required property var modelData
          width: cardColumn.width
          leftPadding: Style.space(8)
          textFormat: Text.PlainText
          text: "• " + modelData
          wrapMode: Text.WordWrap
          color: root.fg
          font.family: root.font
          font.pixelSize: Style.font.caption
        }
      }
      Text {
        visible: card.open && card.extra !== ""
        width: parent.width
        textFormat: Text.PlainText
        text: card.extra
        color: root.dim
        font.family: root.font
        font.pixelSize: Style.font.caption
      }
      Text {
        visible: !card.open && (card.highlights.length > 0 || card.extra !== "" || (card.compact && !!card.work.summary))
        textFormat: Text.PlainText
        text: "▸ " + root.t("moreDetails")
        color: cardMouse.containsMouse ? Commons.Color.accent : root.dim
        font.family: root.font
        font.pixelSize: Style.font.caption
      }
    }
  }

  // Finished works in one column, or in two on a wide panel: even entries left,
  // odd ones right, each column stacked on its own, so an opened card only pushes
  // down the cards below it in its own column.
  component WorkGrid: Item {
    id: grid
    property var works: []
    property bool twoColumns: false
    property bool compact: false
    property real rowGap: Style.space(8)
    readonly property real colWidth: grid.twoColumns ? Math.max(0, Math.floor((grid.width - root.colGap) / 2)) : grid.width
    readonly property var leftItems: grid.twoColumns ? (grid.works || []).filter(function(w, i) { return i % 2 === 0 }) : (grid.works || [])
    readonly property var rightItems: grid.twoColumns ? (grid.works || []).filter(function(w, i) { return i % 2 === 1 }) : []
    implicitHeight: grid.twoColumns ? Math.max(leftCol.implicitHeight, rightCol.implicitHeight) : leftCol.implicitHeight
    height: implicitHeight
    Column {
      id: leftCol
      width: grid.colWidth
      spacing: grid.rowGap
      Repeater {
        model: grid.leftItems
        WorkCard {
          required property var modelData
          width: leftCol ? leftCol.width : 0
          compact: grid.compact
          work: modelData
        }
      }
    }
    Column {
      id: rightCol
      visible: grid.twoColumns
      x: grid.colWidth + root.colGap
      width: grid.colWidth
      spacing: grid.rowGap
      Repeater {
        model: grid.rightItems
        WorkCard {
          required property var modelData
          width: rightCol ? rightCol.width : 0
          compact: grid.compact
          work: modelData
        }
      }
    }
  }

  // The day from 0 to 24 h, one coloured block per work (colour = agent). On a
  // wide panel: a taller bar, overlapping works in two lanes, 3-hour guides, the
  // title inside blocks wide enough for it, and a click opens the work's card.
  // `nowMs` should be root.minuteMs, so the clock tick does not rebuild the blocks.
  component DayTimeline: Item {
    id: timeline
    property var works: []
    property string day: ""
    property real nowMs: 0
    property bool wideMode: false
    // Hidden pages build no blocks (a live resize would rebuild them all).
    readonly property var blocks: timeline.visible ? Model.dayBlocks(timeline.works, timeline.day, timeline.nowMs, timeline.wideMode) : []
    readonly property int lanes: timeline.blocks.length > 0 ? timeline.blocks[0].lanes : 1
    readonly property real barHeight: !timeline.wideMode ? Style.space(10) : (timeline.lanes > 1 ? Style.space(28) : Style.space(22))
    implicitHeight: track.height + tickRow.height + Style.space(2)
    height: implicitHeight
    Rectangle {
      id: track
      width: timeline.width
      height: timeline.barHeight
      radius: Math.min(root.corners.small, height / 2)
      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08)
      Repeater {
        model: timeline.wideMode ? [3, 6, 9, 12, 15, 18, 21] : []
        Rectangle {
          required property var modelData
          x: track ? Math.round(track.width * modelData / 24) : 0
          width: 1
          height: track ? track.height : 0
          color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08)
        }
      }
      Repeater {
        model: timeline.blocks
        Rectangle {
          id: block
          required property var modelData
          readonly property real laneGap: Style.space(2)
          readonly property real laneHeight: track ? (block.modelData.lanes > 1 ? (track.height - block.laneGap) / 2 : track.height) : 0
          x: track ? track.width * block.modelData.from : 0
          y: block.modelData.lane * (block.laneHeight + block.laneGap)
          width: Math.max(Style.space(2), (track ? track.width : 0) * (block.modelData.to - block.modelData.from))
          height: block.laneHeight
          radius: Math.min(root.corners.small, height / 2)
          color: block.modelData.color
          opacity: blockMouse.containsMouse ? 1 : 0.85
          clip: true
          Text {
            visible: timeline.wideMode && block.width >= Style.space(56) && block.height >= implicitHeight
            anchors.verticalCenter: parent.verticalCenter
            x: Style.space(4)
            width: block.width - Style.space(8)
            textFormat: Text.PlainText
            text: block.modelData.work.title || block.modelData.work.topic || root.t("untitled")
            elide: Text.ElideRight
            color: Qt.rgba(0, 0, 0, 0.85)
            font.family: root.font
            font.pixelSize: Style.font.caption * 0.85
          }
          MouseArea {
            id: blockMouse
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: timeline.wideMode ? Qt.PointingHandCursor : Qt.ArrowCursor
            onClicked: if (timeline.wideMode && block.modelData.work.id) root.toggleExpanded(block.modelData.work.id)
          }
          PanelToolTip {
            visible: blockMouse.containsMouse
            text: root.spanText(block.modelData.work) + "  " + (block.modelData.work.title || root.t("untitled"))
              + "\n" + (block.modelData.work.agent || root.t("unknownAgent")) + " · " + root.durationText(block.modelData.work.active_seconds)
            fontFamily: root.font
          }
        }
      }
    }
    Item {
      id: tickRow
      anchors.top: track.bottom
      anchors.topMargin: Style.space(2)
      width: timeline.width
      height: Math.round(Style.font.caption * 0.85) + Style.space(4)
      Repeater {
        model: timeline.wideMode ? [0, 3, 6, 9, 12, 15, 18, 21, 24] : [0, 6, 12, 18, 24]
        Text {
          required property var modelData
          x: tickRow ? Math.max(0, Math.min(tickRow.width - implicitWidth, tickRow.width * modelData / 24 - implicitWidth / 2)) : 0
          textFormat: Text.PlainText
          text: String(modelData)
          color: root.dim
          font.family: root.font
          font.pixelSize: Style.font.caption * 0.85
        }
      }
    }
  }

  // Copy as text and Save (History: at the bottom, or in the filter line when wide).
  component HistoryActions: Row {
    spacing: Style.space(8)
    Button {
      text: root.historyCopied ? root.t("copied") : root.t("copyText")
      iconText: root.glyph(root.historyCopied ? 0xF012C : 0xF018F)
      bordered: true
      radius: root.corners.control
      foreground: root.fg
      fontFamily: root.font
      enabled: root.historyData.length > 0
      tooltipText: root.t("copyTextTip")
      onClicked: root.copyHistory()
    }
    Button {
      text: root.t("save")
      iconText: "\u{F0193}"
      bordered: true
      radius: root.corners.control
      foreground: root.fg
      fontFamily: root.font
      tooltipText: root.tn("saveTip", root.historyDays)
      onClicked: root.saveHistory()
    }
  }

  // A small summary card (wide Stats): a caption, a value, a detail line.
  component KpiCard: Rectangle {
    id: kpi
    property string label: ""
    property string value: ""
    property string detail: ""
    property color dotColor: "transparent"
    height: kpiColumn.implicitHeight + Style.space(12)
    radius: root.corners.radius
    color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.035)
    border.width: 1
    border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
    Column {
      id: kpiColumn
      x: Style.space(10)
      y: Style.space(6)
      width: parent.width - Style.space(20)
      spacing: Style.space(2)
      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: kpi.label.toUpperCase()
        elide: Text.ElideRight
        color: root.dim
        font.family: root.font
        font.pixelSize: Style.font.caption * 0.85
        font.letterSpacing: 1
      }
      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: (kpi.dotColor.a > 0 ? "● " : "") + kpi.value
        elide: Text.ElideRight
        color: root.fg
        font.family: root.font
        font.pixelSize: Style.font.body
        font.bold: true
        Text {
          visible: kpi.dotColor.a > 0
          textFormat: Text.PlainText
          text: "●"
          color: kpi.dotColor
          font.family: root.font
          font.pixelSize: Style.font.body
          font.bold: true
        }
      }
      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: kpi.detail
        elide: Text.ElideRight
        color: root.dim
        font.family: root.font
        font.pixelSize: Style.font.caption
      }
    }
  }

  // Settings → Keep history (config.json retention_days, written by monitor.py).
  // A component because it sits in the left column when narrow (old order) and in
  // the right one when wide.
  component KeepHistorySection: Column {
    spacing: Style.space(4)
    Row {
      spacing: Style.space(10)
      Text {
        id: keepLabel
        anchors.verticalCenter: parent.verticalCenter
        width: root.settingsLabelWidth
        textFormat: Text.PlainText
        text: root.t("keepHistory")
        wrapMode: Text.WordWrap
        color: root.dim
        font.family: root.font
        font.pixelSize: Style.font.caption
      }
      CompactDropdown {
        id: keepPicker
        anchors.verticalCenter: parent.verticalCenter
        width: fitWidth
        fontSize: Style.font.caption
        rowHeight: keepLabel.implicitHeight + Style.space(6)
        popupRowHeight: keepLabel.implicitHeight + Style.space(8)
        controlRadius: root.corners.control
        popupRadius: root.corners.radius
        showLabel: false
        fontFamily: root.font
        options: [
          { value: "30", label: root.tn("keepDays", 30) },
          { value: "90", label: root.tn("keepDays", 90) },
          { value: "365", label: root.tn("keepDays", 365) },
          { value: "forever", label: root.t("keepForever") }
        ]
        value: root.retentionValue
        onChanged: function(picked) {
          root.setRetention(picked)
          keepPicker.value = Qt.binding(function() { return root.retentionValue })
        }
      }
    }
    Caption {
      x: root.settingsLabelWidth + Style.space(10)
      width: parent.width - x
      text: root.t("keepHint")
    }
    Caption {
      visible: !!root.settingsInfo.problem
      x: root.settingsLabelWidth + Style.space(10)
      width: parent.width - x
      text: root.settingsInfo.problem || ""
      color: Commons.Color.urgent
    }
  }

  // A running or paused work with its live clock (Today, and the Map overview).
  component LiveCard: Rectangle {
    id: liveCard
    property var work: ({})
    readonly property bool active: liveCard.work.status === "active"
    height: liveColumn.implicitHeight + Style.space(12)
    radius: root.corners.radius
    color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)
    border.width: 1
    border.color: liveCard.active ? root.green : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.14)
    Column {
      id: liveColumn
      x: Style.space(10)
      y: Style.space(6)
      width: parent.width - Style.space(20)
      spacing: Style.space(2)
      Item {
        width: parent.width
        height: liveTitle.implicitHeight
        Text {
          id: liveTitle
          width: parent.width - liveClock.implicitWidth - Style.space(8)
          textFormat: Text.PlainText
          text: (liveCard.active ? "● " : "\u{F03E4} ") + (liveCard.work.title || root.t("untitled"))
          elide: Text.ElideRight
          color: root.fg
          font.family: root.font
          font.pixelSize: Style.font.bodySmall
          font.bold: true
        }
        Text {
          id: liveClock
          anchors.right: parent.right
          anchors.baseline: liveTitle.baseline
          textFormat: Text.PlainText
          text: Model.clock(Model.liveSeconds(liveCard.work, root.snapshotAt, root.nowMs))
          color: liveCard.active ? root.green : root.dim
          font.family: "monospace"
          font.pixelSize: Style.font.bodySmall
        }
      }
      Caption {
        width: parent.width
        elide: Text.ElideRight
        wrapMode: Text.NoWrap
        text: [liveCard.work.agent || root.t("unknownAgent"), liveCard.work.topic || "",
               root.t("startedAt", [root.timeText(liveCard.work.started_at)]),
               liveCard.active ? "" : root.t("paused")]
          .filter(function(x) { return x !== "" }).join(" · ")
      }
      BillingBadge {
        kind: liveCard.work.billing || ""
        plan: liveCard.work.billing_plan || ""
      }
      Caption {
        visible: (liveCard.work.highlights || []).length > 0
        width: parent.width
        text: (liveCard.work.highlights || []).map(function(h) { return "• " + h }).join("\n")
      }
    }
  }

  // A box with copyable text (guide snippets), shown exactly as it will be pasted.
  component CodeBox: Column {
    id: box
    property string title: ""
    property string code: ""
    property string copyKey: ""
    width: parent ? parent.width : 300
    spacing: Style.space(4)
    visible: box.code !== ""
    Item {
      width: parent.width
      height: Math.max(boxTitle.implicitHeight, copyButton.height)
      Text {
        id: boxTitle
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: box.title
        color: root.dim
        font.family: root.font
        font.pixelSize: Style.font.caption
        font.bold: true
      }
      Button {
        id: copyButton
        anchors.right: parent.right
        text: root.copiedKey === box.copyKey ? root.t("copied") : root.t("copy")
        iconText: root.glyph(root.copiedKey === box.copyKey ? 0xF012C : 0xF018F)
        bordered: true
        radius: root.corners.control
        fontSize: Style.font.caption
        iconSize: Style.font.caption
        foreground: root.fg
        fontFamily: root.font
        tooltipText: root.t("copyTip")
        onClicked: root.copySnippet(box.copyKey, box.code)
      }
    }
    Rectangle {
      width: parent.width
      height: codeText.implicitHeight + Style.space(12)
      radius: root.corners.small
      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.06)
      border.width: 1
      border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
      Text {
        id: codeText
        x: Style.space(8)
        y: Style.space(6)
        width: parent.width - Style.space(16)
        textFormat: Text.PlainText
        text: box.code
        wrapMode: Text.WrapAnywhere
        color: root.fg
        font.family: "monospace"
        font.pixelSize: Style.font.caption
      }
    }
  }

  // One section of the Help page: a heading and plain paragraphs.
  component HelpSection: Column {
    id: help
    property string title: ""
    property var lines: []
    property bool numbered: false
    width: parent ? parent.width : 300
    spacing: Style.space(4)
    Text {
      width: parent.width
      textFormat: Text.PlainText
      text: help.title
      wrapMode: Text.WordWrap
      color: Commons.Color.accent
      font.family: root.font
      font.pixelSize: Style.font.bodySmall
      font.bold: true
    }
    Repeater {
      model: help.lines
      Text {
        required property var modelData
        required property int index
        width: help.width
        textFormat: Text.PlainText
        text: (help.numbered ? (index + 1) + ". " : "") + modelData
        wrapMode: Text.WordWrap
        leftPadding: help.numbered ? Style.space(4) : 0
        color: root.fg
        font.family: root.font
        font.pixelSize: Style.font.caption
        lineHeight: 1.15
      }
    }
  }

  // See-through with the window style (Theme Manager → Settings).
  PopupGlass { inside: keyCatcher; active: panel.open }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(root.effectivePanelWidth))
    // A set height is the whole card (the page scrolls inside); auto fits the page.
    contentHeight: root.effectivePanelHeight > 0
      ? panel.cappedContentHeight(Style.space(root.effectivePanelHeight))
      : panel.fittedContentHeight(column.implicitHeight)

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onCloseRequested: root.goBack(true)
      onTextKey: function(text) {
        if (text === "\b") { root.goBack(false); return }
        // 1-4 switch pages, ? opens the help (when no settings or help page covers them).
        var pages = ({ "1": "map", "2": "today", "3": "history", "4": "stats" })
        if (pages[text] !== undefined && !root.settingsOpen && !root.helpOpen) { root.setPage(pages[text]); return }
        if (text === "?") { if (root.helpOpen) root.helpOpen = false; else root.openHelp() }
      }
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Flickable {
        id: scroller
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        // A dragged agent must not scroll the page.
        interactive: contentHeight > height && !mapArea.dragging

        Column {
          id: column
          width: scroller.width
          spacing: Style.space(10)

          PanelHero {
            foreground: root.fg
            fontFamily: root.font
            title: "AI Monitor"
            meta: root.activeWorks.length > 0
              ? root.t("heroWorking", [root.activeWorks[0].title || root.t("untitled"), root.activeWorks[0].agent || root.t("unknownAgent")])
              : root.tn("heroToday", root.doneToday.length)
            detail: root.activeWorks.length > 0 ? root.tn("heroActiveN", root.activeWorks.length)
              : (root.connectedCount > 0 ? root.tn("heroConnectedN", root.connectedCount) : root.t("heroNoneConnected"))
            trailingControl: Component {
              // As tall as the hero text, with the buttons centred on the title row.
              Item {
                visible: !root.settingsOpen && !root.helpOpen
                implicitWidth: gearButton.x + gearButton.width
                implicitHeight: heroTitle.implicitHeight + Style.space(2) + heroMeta.implicitHeight
                Text { id: heroTitle; visible: false; textFormat: Text.PlainText; text: "W"; font.family: root.font; font.pixelSize: Style.font.title; font.bold: true }
                Text { id: heroBody; visible: false; textFormat: Text.PlainText; text: "W"; font.family: root.font; font.pixelSize: Style.font.body; font.bold: true }
                Text { id: heroMeta; visible: false; textFormat: Text.PlainText; text: "W"; font.family: root.font; font.pixelSize: Style.font.caption; font.bold: true }
                Button {
                  id: helpButton
                  x: 0
                  y: gearButton.y
                  height: gearButton.height
                  width: height
                  iconText: "\u{F02FC}"
                  bordered: true
                  radius: root.corners.control
                  iconSize: Style.font.body
                  horizontalPadding: Style.space(4)
                  verticalPadding: Style.space(1)
                  foreground: root.fg
                  fontFamily: root.font
                  tooltipText: root.t("help")
                  onClicked: root.openHelp()
                }
                Button {
                  id: gearButton
                  x: helpButton.x + helpButton.width + Style.space(6)
                  y: Math.round((heroTitle.implicitHeight - height) / 2)
                  height: heroBody.implicitHeight + Style.space(4)
                  width: height
                  iconText: "\u{F0493}"
                  bordered: true
                  radius: root.corners.control
                  iconSize: Style.font.body
                  horizontalPadding: Style.space(4)
                  verticalPadding: Style.space(1)
                  foreground: root.fg
                  fontFamily: root.font
                  tooltipText: root.t("settings")
                  onClicked: root.openSettings()
                }
              }
            }
            iconComponent: Component {
              Text {
                textFormat: Text.PlainText
                text: "\u{F18F9}"
                color: root.activeWorks.length > 0 ? root.green : root.dim
                font.family: root.font
                font.pixelSize: Style.font.display
              }
            }
          }

          // ================================================================ help
          Column {
            visible: root.helpOpen
            width: parent.width
            spacing: Style.space(14)

            SubHeader { title: root.t("help"); onBack: root.helpOpen = false }

            // Wide: two columns of sections (the narrow order read left, then right).
            Grid {
              columns: root.wide ? 2 : 1
              columnSpacing: root.colGap * 2
              rowSpacing: Style.space(14)
              Column {
                width: root.wide ? Math.max(0, Math.floor((root.pageWidth - root.colGap * 2) / 2)) : root.pageWidth
                spacing: Style.space(14)
                HelpSection { title: root.t("helpWhatTitle"); lines: [root.t("helpWhat1"), root.t("helpWhat2")] }
                HelpSection {
                  title: root.t("helpStartTitle")
                  numbered: true
                  lines: [root.t("helpStart1"), root.t("helpStart2"), root.t("helpStart3")]
                }
                HelpSection {
                  title: root.t("helpRecordTitle")
                  lines: [root.t("helpRecordYes"), root.t("helpRecordNo"), root.t("helpRecordSecrets"),
                          root.t("helpRecordWhere", [root.dataFolder]), root.t("helpRecordKeep"),
                          root.t("helpTopics")]
                }
                HelpSection {
                  title: root.t("helpNumbersTitle")
                  lines: [root.t("helpNumbers1"), root.t("helpNumbers2"), root.t("helpNumbers3"), root.t("helpNumbers4")]
                }
              }
              Column {
                width: root.wide ? Math.max(0, Math.floor((root.pageWidth - root.colGap * 2) / 2)) : root.pageWidth
                spacing: Style.space(14)
                HelpSection {
                  title: root.t("helpReadTitle")
                  lines: [root.t("helpReadMap"), root.t("helpReadToday"), root.t("helpReadHistory"), root.t("helpReadStats"), root.t("helpKeys"),
                          root.t("helpResize")]
                }
                HelpSection {
                  title: root.t("helpOffTitle")
                  lines: [root.t("helpOff1"), root.t("helpOff2"), root.t("helpOff3")]
                }
                HelpSection {
                  title: root.t("helpTroubleTitle")
                  lines: [root.t("helpTrouble1"), root.t("helpTrouble2"), root.t("helpTrouble3"),
                          root.t("helpTrouble4"), root.t("helpTrouble5")]
                }
                HelpSection {
                  title: root.t("helpManualTitle")
                  lines: [root.t("helpManual1"), root.t("helpManual2")]
                }
              }
            }

            MorePlugins {
              width: parent.width
              ownId: "ubruckhaus.ai-monitor"
              lang: root.lang
              fg: root.fg
              dim: root.dim
              fontFamily: root.font
              cardRadius: root.corners.radius
              tileRadius: root.corners.control
              onOpened: root.close()
            }
          }

          // ================================================================ settings
          Column {
            id: settingsPage
            visible: root.settingsOpen
            width: parent.width
            spacing: Style.space(12)

            SubHeader { title: root.t("settings"); onBack: { root.settingsOpen = false; root.confirmClear = false } }

            // Wide: appearance left (language, corners, size), history and data right
            // (keep history, topics, clear all). Narrow keeps the old order, so Keep
            // history shows in the left column there.
            Grid {
              columns: root.wide ? 2 : 1
              columnSpacing: root.colGap * 2
              rowSpacing: Style.space(12)
              Column {
                width: root.wide ? Math.max(0, Math.floor((root.pageWidth - root.colGap * 2) / 2)) : root.pageWidth
                spacing: Style.space(12)
                Row {
                  spacing: Style.space(10)
                  Text {
                    id: languageLabel
                    anchors.verticalCenter: parent.verticalCenter
                    width: root.settingsLabelWidth
                    textFormat: Text.PlainText
                    text: root.t("language")
                    wrapMode: Text.WordWrap
                    color: root.dim
                    font.family: root.font
                    font.pixelSize: Style.font.caption
                  }
                  CompactDropdown {
                    id: languagePicker
                    anchors.verticalCenter: parent.verticalCenter
                    width: fitWidth
                    fontSize: Style.font.caption
                    rowHeight: languageLabel.implicitHeight + Style.space(6)
                    popupRowHeight: languageLabel.implicitHeight + Style.space(8)
                    controlRadius: root.corners.control
                    popupRadius: root.corners.radius
                    showLabel: false
                    fontFamily: root.font
                    options: [{ value: "auto", label: root.t("systemLanguage", [I18n.languageName(root.systemLang)]) }]
                      .concat(I18n.LANGUAGES.map(function(l) { return { value: l.code, label: l.name } }))
                    value: root.languageSetting
                    // Picking cuts the value binding inside the dropdown; restore it.
                    onChanged: function(picked) {
                      if (root.hostWidget) root.hostWidget.setLanguage(picked)
                      languagePicker.value = Qt.binding(function() { return root.languageSetting })
                    }
                  }
                }

                KeepHistorySection { visible: !root.wide; width: parent.width }

                // Corners of the cards and controls; "Like windows" is Hyprland's rounding.
                Column {
                  width: parent.width
                  spacing: Style.space(4)
                  Row {
                    spacing: Style.space(10)
                    Text {
                      id: cornersLabel
                      anchors.verticalCenter: parent.verticalCenter
                      width: root.settingsLabelWidth
                      textFormat: Text.PlainText
                      text: root.t("corners")
                      wrapMode: Text.WordWrap
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                    CompactDropdown {
                      id: cornersPicker
                      anchors.verticalCenter: parent.verticalCenter
                      width: fitWidth
                      fontSize: Style.font.caption
                      rowHeight: cornersLabel.implicitHeight + Style.space(6)
                      popupRowHeight: cornersLabel.implicitHeight + Style.space(8)
                      controlRadius: root.corners.control
                      popupRadius: root.corners.radius
                      showLabel: false
                      fontFamily: root.font
                      options: Corners.options(root.t, Style.cornerRadius)
                      value: root.cornersSetting
                      onChanged: function(picked) {
                        if (root.hostWidget) root.hostWidget.setCorners(picked)
                        cornersPicker.value = Qt.binding(function() { return root.cornersSetting })
                      }
                    }
                  }
                  Caption {
                    x: root.settingsLabelWidth + Style.space(10)
                    width: parent.width - x
                    text: root.t("cornersHint")
                  }
                }

                // Panel size (also set by dragging the panel's corner grip), in the
                // widget's shell.json entry; Reset size goes back to 450 px and auto height.
                Column {
                  width: parent.width
                  spacing: Style.space(4)
                  Row {
                    id: sizeRow
                    width: parent.width
                    spacing: Style.space(10)
                    Text {
                      anchors.verticalCenter: parent.verticalCenter
                      width: root.settingsLabelWidth
                      textFormat: Text.PlainText
                      text: root.t("panelSize")
                      wrapMode: Text.WordWrap
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                    Flow {
                      anchors.verticalCenter: parent.verticalCenter
                      width: sizeRow.width - root.settingsLabelWidth - sizeRow.spacing
                      spacing: Style.space(10)
                      Row {
                        spacing: Style.space(4)
                        Text {
                          anchors.verticalCenter: parent.verticalCenter
                          textFormat: Text.PlainText
                          text: root.t("panelWidth")
                          color: root.dim
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        Button {
                          anchors.verticalCenter: parent.verticalCenter
                          text: "\u2212"
                          bordered: true
                          radius: root.corners.control
                          foreground: root.fg
                          fontFamily: root.font
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(6)
                          verticalPadding: Style.space(2)
                          enabled: root.panelWidthSetting > root.panelWidthMin
                          onClicked: if (root.hostWidget) root.hostWidget.setPanelWidth(root.panelWidthSetting - 30)
                        }
                        Text {
                          anchors.verticalCenter: parent.verticalCenter
                          textFormat: Text.PlainText
                          text: root.panelWidthSetting + " px"
                          color: root.fg
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        Button {
                          anchors.verticalCenter: parent.verticalCenter
                          text: "+"
                          bordered: true
                          radius: root.corners.control
                          foreground: root.fg
                          fontFamily: root.font
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(6)
                          verticalPadding: Style.space(2)
                          enabled: root.panelWidthSetting < root.panelWidthMax
                          onClicked: if (root.hostWidget) root.hostWidget.setPanelWidth(root.panelWidthSetting + 30)
                        }
                      }
                      Row {
                        spacing: Style.space(4)
                        Text {
                          anchors.verticalCenter: parent.verticalCenter
                          textFormat: Text.PlainText
                          text: root.t("panelHeight")
                          color: root.dim
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        // − steps down to the minimum, then to Auto; + from Auto starts at 600 px.
                        Button {
                          anchors.verticalCenter: parent.verticalCenter
                          text: "\u2212"
                          bordered: true
                          radius: root.corners.control
                          foreground: root.fg
                          fontFamily: root.font
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(6)
                          verticalPadding: Style.space(2)
                          enabled: root.panelHeightSetting > 0
                          onClicked: {
                            if (!root.hostWidget) return
                            var h = root.panelHeightSetting
                            root.hostWidget.setPanelHeight(h <= root.panelHeightMin ? 0 : Math.max(root.panelHeightMin, h - 40))
                          }
                        }
                        Text {
                          anchors.verticalCenter: parent.verticalCenter
                          textFormat: Text.PlainText
                          text: root.panelHeightSetting > 0 ? root.panelHeightSetting + " px" : root.t("panelHeightAuto")
                          color: root.fg
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        Button {
                          anchors.verticalCenter: parent.verticalCenter
                          text: "+"
                          bordered: true
                          radius: root.corners.control
                          foreground: root.fg
                          fontFamily: root.font
                          fontSize: Style.font.caption
                          horizontalPadding: Style.space(6)
                          verticalPadding: Style.space(2)
                          enabled: root.panelHeightSetting < root.panelHeightMax
                          onClicked: {
                            if (!root.hostWidget) return
                            var h = root.panelHeightSetting
                            root.hostWidget.setPanelHeight(h === 0 ? 600 : h + 40)
                          }
                        }
                      }
                      Button {
                        text: root.t("resetSize")
                        iconText: "\u{F0450}"
                        bordered: true
                        radius: root.corners.control
                        foreground: root.fg
                        fontFamily: root.font
                        fontSize: Style.font.caption
                        iconSize: Style.font.caption
                        enabled: root.panelWidthSetting !== root.panelWidthDefault || root.panelHeightSetting !== 0
                        onClicked: if (root.hostWidget) root.hostWidget.resetPanelGeometry()
                      }
                    }
                  }
                  Caption {
                    x: root.settingsLabelWidth + Style.space(10)
                    width: parent.width - x
                    text: root.t("panelSizeHint")
                  }
                }
              }
              Column {
                width: root.wide ? Math.max(0, Math.floor((root.pageWidth - root.colGap * 2) / 2)) : root.pageWidth
                spacing: Style.space(12)

                KeepHistorySection { visible: root.wide; width: parent.width }

                // Topics: switch a topic off and AI Monitor stores nothing for it (config.json
                // muted_topics, written by monitor.py). Rows = the topics of the works kept plus
                // the muted ones; no free text field. A muted topic with kept tasks offers to
                // delete them, asking twice like Clear all history.
                Column {
                  id: topicsSection
                  width: parent.width
                  spacing: Style.space(6)
                  Row {
                    spacing: Style.space(10)
                    Text {
                      width: root.settingsLabelWidth
                      textFormat: Text.PlainText
                      text: root.t("topicsTitle")
                      wrapMode: Text.WordWrap
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                    Caption {
                      width: topicsSection.width - root.settingsLabelWidth - Style.space(10)
                      text: root.t("topicsHint")
                    }
                  }
                  Caption {
                    visible: root.topicsInfo.length === 0
                    x: root.settingsLabelWidth + Style.space(10)
                    width: topicsSection.width - x
                    text: root.t("topicsEmpty")
                  }
                  Repeater {
                    model: root.topicsInfo
                    Column {
                      id: topicRow
                      required property var modelData
                      readonly property bool confirming: root.topicConfirmKey === topicRow.modelData.key
                      x: root.settingsLabelWidth + Style.space(10)
                      width: topicsSection.width - root.settingsLabelWidth - Style.space(10)
                      spacing: Style.space(4)
                      Item {
                        width: topicRow.width
                        height: Math.max(topicSwitch.implicitHeight, topicName.implicitHeight)
                        Text {
                          id: topicName
                          anchors.left: parent.left
                          anchors.right: topicState.left
                          anchors.rightMargin: Style.space(8)
                          anchors.verticalCenter: parent.verticalCenter
                          textFormat: Text.PlainText
                          elide: Text.ElideRight
                          text: topicRow.modelData.works > 0
                            ? topicRow.modelData.topic + " · " + root.tn("worksN", topicRow.modelData.works)
                            : topicRow.modelData.topic
                          color: topicRow.modelData.muted ? root.dim : root.fg
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        Text {
                          id: topicState
                          anchors.right: topicSwitch.left
                          anchors.rightMargin: Style.space(6)
                          anchors.verticalCenter: parent.verticalCenter
                          textFormat: Text.PlainText
                          text: topicRow.modelData.muted ? root.t("topicNotRecorded") : root.t("topicRecorded")
                          color: root.dim
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        ToggleSwitch {
                          id: topicSwitch
                          anchors.right: parent.right
                          anchors.verticalCenter: parent.verticalCenter
                          cursorRing: false
                          rounded: root.corners.pill > 0
                          foreground: root.fg
                          checked: !topicRow.modelData.muted
                          busy: root.topicBusyKey !== ""
                          onToggled: root.setTopicRecorded(topicRow.modelData, topicRow.modelData.muted)
                        }
                      }
                      Button {
                        visible: topicRow.modelData.muted && topicRow.modelData.works > 0
                        text: topicRow.confirming ? root.tn("topicDeleteReally", topicRow.modelData.works)
                          : root.tn("topicDeleteN", topicRow.modelData.works)
                        iconText: "\u{F0A7A}"
                        bordered: true
                        radius: root.corners.control
                        foreground: topicRow.confirming ? Commons.Color.urgent : root.fg
                        fontFamily: root.font
                        fontSize: Style.font.caption
                        iconSize: Style.font.caption
                        onClicked: root.deleteTopicTasks(topicRow.modelData)
                      }
                      Caption {
                        visible: topicRow.confirming
                        width: topicRow.width
                        text: root.t("topicDeleteHint")
                        color: Commons.Color.urgent
                      }
                    }
                  }
                }

                PanelSeparator { width: parent.width; foreground: root.fg }

                // Clear all history: asks twice in place (the label turns red).
                Column {
                  width: parent.width
                  spacing: Style.space(6)
                  Row {
                    spacing: Style.space(10)
                    Text {
                      anchors.verticalCenter: parent.verticalCenter
                      width: root.settingsLabelWidth
                      textFormat: Text.PlainText
                      text: root.t("history")
                      wrapMode: Text.WordWrap
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                    Button {
                      anchors.verticalCenter: parent.verticalCenter
                      text: root.confirmClear ? root.t("clearReally") : root.t("clearAll")
                      iconText: "\u{F0A7A}"
                      bordered: true
                      radius: root.corners.control
                      foreground: root.confirmClear ? Commons.Color.urgent : root.fg
                      fontFamily: root.font
                      tooltipText: root.t("clearTip")
                      onClicked: root.clearHistory()
                    }
                  }
                  Caption {
                    x: root.settingsLabelWidth + Style.space(10)
                    width: parent.width - x
                    text: root.confirmClear ? root.t("clearConfirmHint") : root.t("clearHint")
                    color: root.confirmClear ? Commons.Color.urgent : root.dim
                  }
                }
                Caption {
                  visible: root.settingsMessage !== ""
                  width: parent.width
                  text: root.settingsMessage
                  color: root.settingsUrgent ? Commons.Color.urgent : root.fg
                }
              }
            }
          }

          // ================================================================ main view
          Column {
            id: mainView
            visible: !root.settingsOpen && !root.helpOpen
            width: parent.width
            spacing: Style.space(10)

            PanelSeparator { width: parent.width; foreground: root.fg }
            Item {
              id: tabsBar
              width: parent.width
              height: tabsRow.implicitHeight
              Row {
                id: tabsRow
                spacing: Style.space(6)
                PageTab { label: root.t("tabMap"); icon: 0xF1049; active: root.page === "map"; onActivated: root.setPage("map") }
                PageTab { label: root.t("tabToday"); icon: 0xF00ED; active: root.page === "today"; onActivated: root.setPage("today") }
                PageTab { label: root.t("tabHistory"); icon: 0xF02DA; active: root.page === "history"; onActivated: root.setPage("history") }
                PageTab { label: root.t("tabStats"); icon: 0xF0128; active: root.page === "stats"; onActivated: root.setPage("stats") }
              }
              // Wide panel: a short summary right of the tabs. Hidden through opacity
              // (not visible), so its width can be measured to see whether it fits next
              // to long tab names (German, Polish).
              Row {
                id: summaryChips
                readonly property bool fits: root.wide
                  && tabsBar.width - tabsRow.implicitWidth - Style.space(16) >= summaryChips.implicitWidth
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(6)
                opacity: summaryChips.fits ? 1 : 0
                enabled: summaryChips.fits
                SummaryChip {
                  visible: root.activeWorks.length > 0
                  dotColor: root.green
                  label: root.tn("heroActiveN", root.activeWorks.length)
                  onActivated: root.setPage("today")
                }
                SummaryChip {
                  label: root.tn("heroToday", root.doneToday.length)
                    + (root.todaySeconds > 0 ? " · " + root.durationText(root.todaySeconds) : "")
                  onActivated: root.setPage("today")
                }
                SummaryChip {
                  label: root.connectedCount > 0 ? root.tn("heroConnectedN", root.connectedCount) : root.t("heroNoneConnected")
                  onActivated: root.setPage("map")
                }
              }
            }

            Caption {
              visible: !!root.snapshot.error
              width: parent.width
              text: root.t("storeError", [root.snapshot.error || ""])
              color: Commons.Color.urgent
            }

            // ------------------------------------------------------------ map
            // Narrow: map, hint, message and the agent card in one column. Wide: the
            // map left; right the agent card, or (no agent picked) what runs now and
            // what finished today. With a set height the right side scrolls on its
            // own, so the map stays in view.
            Grid {
              id: mapPage
              visible: root.page === "map"
              columns: root.wide ? 2 : 1
              columnSpacing: root.colGap
              rowSpacing: Style.space(10)
              // Room below the tabs when a height is set; with an automatic height the
              // page height is never read (it follows the content: no binding loop).
              readonly property real freeHeight: root.effectivePanelHeight > 0
                ? scroller.height - mainView.y - mapPage.y - Style.space(4) : 0

              Column {
                id: mapLeft
                width: root.wide ? root.mapLeftW : root.pageWidth
                spacing: Style.space(10)

                // The map grows with the panel: with the width when the height is
                // automatic, and into the free height when a height is set (never
                // below the old 300 px, never much taller than wide). In the wide
                // left pane it stays about square.
                Item {
                  id: mapArea
                  readonly property real minHeight: Style.space(300)
                  readonly property real freeHeight: mapPage.freeHeight - mapHint.height - mapLeft.spacing
                  width: parent.width
                  height: root.wide
                    ? (root.effectivePanelHeight > 0
                       ? Math.max(minHeight, Math.min(width, freeHeight))
                       : Math.max(Style.space(320), Math.min(width * 0.92, Style.space(480))))
                    : (root.effectivePanelHeight > 0
                       ? Math.max(minHeight, Math.min(width * 0.9, freeHeight))
                       : Math.max(minHeight, Math.min(width * 0.68, Style.space(620))))
                  readonly property var geometry: Model.mapGeometry(width, height, Style.effectiveSpacingScale)
                  readonly property real cx: geometry.cx
                  readonly property real cy: geometry.cy
                  readonly property real hubR: geometry.hubR
                  readonly property real nodeD: geometry.nodeD
                  readonly property real ringR: geometry.ringR
                  readonly property real reach: geometry.reach
                  readonly property real labelWidth: Math.max(Style.space(96), nodeD * 2.4)
                  readonly property var points: Model.ring(root.agents.length, cx, cy, ringR)
                  property bool dragging: false
                  property bool overHub: false
                  property bool overDisconnect: false

                  // Agents around the hub; each draws its own line to the centre.
                  Repeater {
                    model: root.agents
                    Item {
                      id: slot
                      required property var modelData
                      required property int index
                      anchors.fill: parent
                      z: dragArea.drag.active ? 5 : 1
                      readonly property var home: mapArea.points[index] || ({ x: mapArea.cx, y: mapArea.cy })
                      readonly property var works: Model.worksOf(root.liveWorks, modelData.id)
                      readonly property bool busy: works.some(function(w) { return w.status === "active" })
                      readonly property bool selected: root.selectedAgent === modelData.id
                      readonly property color tint: Model.agentColor(modelData.id)
                      readonly property real nx: knob.x + knob.width / 2
                      readonly property real ny: knob.y + knob.height / 2

                      // The line to the hub: solid when connected, green while it works,
                      // a faint guide while the agent is dragged.
                      Rectangle {
                        readonly property real dx: mapArea.cx - slot.nx
                        readonly property real dy: mapArea.cy - slot.ny
                        visible: slot.modelData.connected || dragArea.drag.active
                        x: slot.nx
                        y: slot.ny - height / 2
                        width: Math.sqrt(dx * dx + dy * dy)
                        height: slot.modelData.connected ? Style.space(2) : 1
                        transformOrigin: Item.Left
                        rotation: Math.atan2(dy, dx) * 180 / Math.PI
                        antialiasing: true
                        color: slot.busy ? root.green
                          : slot.modelData.connected ? Qt.rgba(slot.tint.r, slot.tint.g, slot.tint.b, 0.85)
                          : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.3)
                      }

                      // ✕ in the middle of the line: disconnect.
                      Rectangle {
                        id: unlink
                        visible: slot.modelData.connected && slot.modelData.mode === "auto" && !dragArea.drag.active
                        width: Style.space(18)
                        height: width
                        radius: width / 2
                        x: (slot.nx + mapArea.cx) / 2 - width / 2
                        y: (slot.ny + mapArea.cy) / 2 - height / 2
                        color: Commons.Color.popups.background
                        border.width: 1
                        border.color: unlinkMouse.containsMouse ? Commons.Color.urgent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.35)
                        Text {
                          anchors.centerIn: parent
                          textFormat: Text.PlainText
                          text: "\u{F0156}"
                          color: unlinkMouse.containsMouse ? Commons.Color.urgent : root.dim
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        MouseArea {
                          id: unlinkMouse
                          anchors.fill: parent
                          hoverEnabled: true
                          cursorShape: Qt.PointingHandCursor
                          onClicked: root.disconnectAgent(slot.modelData)
                        }
                        PanelToolTip {
                          visible: unlinkMouse.containsMouse
                          text: root.t("disconnectTip", [slot.modelData.label])
                          fontFamily: root.font
                        }
                      }

                      // A gentle pulse around an agent that is working right now; it only
                      // runs while the map shows and never when nothing is active.
                      Rectangle {
                        id: pulse
                        property real phase: 0
                        width: knob.width
                        height: knob.height
                        x: knob.x
                        y: knob.y
                        radius: width / 2
                        color: "transparent"
                        border.width: Style.space(2)
                        border.color: root.green
                        visible: pulseAnim.running
                        scale: 1 + 0.45 * phase
                        opacity: 0.7 * (1 - phase)
                        NumberAnimation on phase {
                          id: pulseAnim
                          from: 0
                          to: 1
                          duration: Style.duration(1800)
                          loops: Animation.Infinite
                          easing.type: Easing.OutCubic
                          running: slot.busy && root.opened && root.page === "map" && !root.settingsOpen
                            && !root.helpOpen && Style.duration(1800) > 0
                          onRunningChanged: if (!running) pulse.phase = 0
                        }
                      }

                      Rectangle {
                        id: knob
                        width: mapArea.nodeD
                        height: width
                        radius: width / 2
                        x: slot.home.x - width / 2
                        y: slot.home.y - height / 2
                        opacity: slot.modelData.installed ? (root.busyAgent === slot.modelData.id ? 0.5 : 1) : 0.45
                        color: Qt.rgba(slot.tint.r, slot.tint.g, slot.tint.b, slot.modelData.connected ? 0.3 : 0.12)
                        // Red while a connected agent is pulled far enough out to disconnect.
                        readonly property bool willDisconnect: dragArea.drag.active && mapArea.overDisconnect
                        border.width: slot.selected || dragArea.containsMouse || knob.willDisconnect ? Style.space(2) : 1
                        border.color: knob.willDisconnect ? Commons.Color.urgent
                          : slot.busy ? root.green
                          : slot.modelData.connected ? slot.tint
                          : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, slot.selected ? 0.8 : 0.35)

                        Text {
                          anchors.centerIn: parent
                          textFormat: Text.PlainText
                          text: Model.initials(slot.modelData.id, slot.modelData.label)
                          color: root.fg
                          font.family: root.font
                          font.pixelSize: Style.font.bodySmall
                          font.bold: true
                        }
                        // "!" when Connect is not possible.
                        Rectangle {
                          visible: !!slot.modelData.problem && slot.modelData.installed
                          width: Style.space(14)
                          height: width
                          radius: width / 2
                          x: parent.width - width * 0.8
                          y: -height * 0.2
                          color: Commons.Color.urgent
                          Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: "!"
                            color: Commons.Color.popups.background
                            font.family: root.font
                            font.pixelSize: Style.font.caption
                            font.bold: true
                          }
                        }

                        MouseArea {
                          id: dragArea
                          anchors.fill: parent
                          hoverEnabled: true
                          cursorShape: drag.active ? Qt.ClosedHandCursor : Qt.PointingHandCursor
                          drag.target: knob
                          // The page's Flickable must not take the drag over.
                          preventStealing: true
                          drag.minimumX: 0
                          drag.minimumY: 0
                          drag.maximumX: mapArea.width - knob.width
                          drag.maximumY: mapArea.height - knob.height
                          property bool moved: false
                          onPressed: dragArea.moved = false
                          onPositionChanged: {
                            if (!dragArea.drag.active) return
                            dragArea.moved = true
                            mapArea.dragging = true
                            var action = Model.dropAction(slot.nx, slot.ny, mapArea.cx, mapArea.cy, mapArea.hubR,
                                                          mapArea.ringR, slot.modelData.connected, mapArea.reach)
                            mapArea.overHub = action === "connect"
                            mapArea.overDisconnect = action === "disconnect"
                          }
                          onReleased: {
                            var wasDragged = dragArea.moved
                            var dropX = slot.nx
                            var dropY = slot.ny
                            mapArea.dragging = false
                            mapArea.overHub = false
                            mapArea.overDisconnect = false
                            // Back to its place on the ring; the line shows the new state.
                            knob.x = Qt.binding(function() { return slot.home.x - knob.width / 2 })
                            knob.y = Qt.binding(function() { return slot.home.y - knob.height / 2 })
                            if (!wasDragged) return
                            var action = Model.dropAction(dropX, dropY, mapArea.cx, mapArea.cy,
                                                          mapArea.hubR, mapArea.ringR, slot.modelData.connected, mapArea.reach)
                            if (action === "connect") root.connectAgent(slot.modelData)
                            else if (action === "disconnect") root.disconnectAgent(slot.modelData)
                          }
                          onClicked: if (!dragArea.moved) root.selectAgent(slot.modelData.id)
                          // The drag was taken away (panel closed or resized mid-drag): nothing
                          // happens, the agent goes back to its place.
                          onCanceled: {
                            dragArea.moved = false
                            mapArea.dragging = false
                            mapArea.overHub = false
                            mapArea.overDisconnect = false
                            knob.x = Qt.binding(function() { return slot.home.x - knob.width / 2 })
                            knob.y = Qt.binding(function() { return slot.home.y - knob.height / 2 })
                          }
                        }
                        PanelToolTip {
                          visible: dragArea.containsMouse && !dragArea.drag.active
                          text: root.agentTip(slot.modelData, slot.works)
                          fontFamily: root.font
                        }
                      }

                      // The name under the agent, kept inside the map at its edges.
                      Text {
                        width: mapArea.labelWidth
                        x: Math.max(0, Math.min(mapArea.width - width, slot.nx - width / 2))
                        y: knob.y + knob.height + Style.space(2)
                        horizontalAlignment: Text.AlignHCenter
                        textFormat: Text.PlainText
                        text: slot.modelData.label
                        elide: Text.ElideRight
                        color: slot.modelData.installed ? root.fg : root.dim
                        font.family: root.font
                        font.pixelSize: Style.font.caption
                        font.bold: slot.selected
                      }
                    }
                  }

                  // The hub: AI Monitor itself. Drop an agent here to connect it.
                  Rectangle {
                    z: 3
                    width: mapArea.hubR * 2
                    height: width
                    radius: width / 2
                    x: mapArea.cx - width / 2
                    y: mapArea.cy - height / 2
                    scale: mapArea.overHub ? 1.08 : 1
                    color: mapArea.overHub ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.28)
                      : Commons.Color.popups.background
                    border.width: Style.space(2)
                    border.color: root.activeWorks.length > 0 ? root.green : Commons.Color.accent
                    Behavior on scale { NumberAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic } }
                    Column {
                      anchors.centerIn: parent
                      Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: "\u{F18F9}"
                        color: root.activeWorks.length > 0 ? root.green : Commons.Color.accent
                        font.family: root.font
                        font.pixelSize: Style.font.title
                      }
                      Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: "AI Monitor"
                        color: root.fg
                        font.family: root.font
                        font.pixelSize: Style.font.caption
                        font.bold: true
                      }
                    }
                  }

                  Caption {
                    visible: root.agents.length === 0
                    anchors.centerIn: parent
                    anchors.verticalCenterOffset: mapArea.hubR + Style.space(24)
                    width: parent.width - Style.space(40)
                    horizontalAlignment: Text.AlignHCenter
                    text: root.t("mapLoading")
                  }
                }

                Caption {
                  id: mapHint
                  width: parent.width
                  horizontalAlignment: Text.AlignHCenter
                  text: root.foundCount === 0 && root.agents.length > 0 ? root.t("mapNoAgents") : root.t("mapHint")
                }

                // The last change, its Undo, and any warning.
                Rectangle {
                  visible: root.mapMessage !== ""
                  width: parent.width
                  height: messageColumn.implicitHeight + Style.space(12)
                  radius: root.corners.radius
                  color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)
                  border.width: 1
                  border.color: root.mapMessageUrgent ? Commons.Color.urgent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
                  Column {
                    id: messageColumn
                    x: Style.space(10)
                    y: Style.space(6)
                    width: parent.width - Style.space(20)
                    spacing: Style.space(6)
                    Body {
                      width: parent.width
                      text: root.mapMessage
                      color: root.mapMessageUrgent ? Commons.Color.urgent : root.fg
                    }
                    Caption {
                      visible: root.mapWarning !== ""
                      width: parent.width
                      text: root.mapWarning
                      color: Commons.Color.urgent
                    }
                    Row {
                      spacing: Style.space(8)
                      Button {
                        visible: root.undoAvailable
                        text: root.t("undo")
                        iconText: "\u{F054C}"
                        bordered: true
                        radius: root.corners.control
                        foreground: root.fg
                        fontFamily: root.font
                        enabled: root.busyAgent === ""
                        tooltipText: root.t("undoTip")
                        onClicked: root.undo()
                      }
                      Button {
                        text: root.t("dismiss")
                        bordered: true
                        radius: root.corners.control
                        foreground: root.fg
                        fontFamily: root.font
                        onClicked: { root.mapMessage = ""; root.mapWarning = ""; root.undoAvailable = false }
                      }
                    }
                  }
                }
              }

              Item {
                id: mapRight
                visible: root.wide || agentCard.agent !== null
                width: root.wide ? root.mapRightW : root.pageWidth
                height: mapRightScroller.height
                Flickable {
                  id: mapRightScroller
                  readonly property bool capped: root.wide && root.effectivePanelHeight > 0
                  width: parent.width
                  height: mapRightScroller.capped
                    ? Math.min(mapRightScroller.contentHeight, Math.max(Style.space(160), mapPage.freeHeight))
                    : mapRightScroller.contentHeight
                  contentWidth: width
                  contentHeight: mapRightColumn.implicitHeight
                  clip: mapRightScroller.capped
                  boundsBehavior: Flickable.StopAtBounds
                  interactive: mapRightScroller.contentHeight > mapRightScroller.height + 1

                  Column {
                    id: mapRightColumn
                    width: mapRightScroller.width
                    spacing: Style.space(10)

                    // The agent card of the clicked agent.
                    Rectangle {
                      id: agentCard
                      readonly property var agent: root.agentById(root.selectedAgent)
                      readonly property var works: agentCard.agent ? Model.worksOf(root.liveWorks, agentCard.agent.id) : []
                      readonly property var guide: agentCard.agent ? (root.guides[agentCard.agent.id] || null) : null
                      readonly property bool manual: !!agentCard.agent && agentCard.agent.mode === "manual"
                      readonly property bool showGuide: agentCard.manual || root.guideOpen
                      visible: agentCard.agent !== null
                      width: parent.width
                      height: cardBody.implicitHeight + Style.space(16)
                      radius: root.corners.radius
                      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.04)
                      border.width: 1
                      border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.14)

                      Column {
                        id: cardBody
                        x: Style.space(12)
                        y: Style.space(8)
                        width: parent.width - Style.space(24)
                        spacing: Style.space(8)

                        Item {
                          width: parent.width
                          height: Math.max(cardName.implicitHeight, closeCard.height)
                          Text {
                            id: cardName
                            anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: agentCard.agent ? agentCard.agent.label + "  ·  " + root.statusText(agentCard.agent) : ""
                            color: root.fg
                            font.family: root.font
                            font.pixelSize: Style.font.body
                            font.bold: true
                          }
                          Button {
                            id: closeCard
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            iconText: "\u{F0156}"
                            bordered: true
                            radius: root.corners.control
                            iconSize: Style.font.caption
                            horizontalPadding: Style.space(4)
                            verticalPadding: Style.space(1)
                            foreground: root.fg
                            fontFamily: root.font
                            tooltipText: root.t("closeCard")
                            onClicked: { root.selectedAgent = ""; root.guideOpen = false }
                          }
                        }

                        Body {
                          width: parent.width
                          text: {
                            var a = agentCard.agent
                            if (!a) return ""
                            if (!a.installed) return root.t("cardNotFound", [a.label])
                            if (a.connected && agentCard.manual) return root.t("cardManualOn", [a.label])
                            if (a.connected) return root.t("cardConnected", [a.label])
                            if (agentCard.manual) return root.t("cardManual", [a.label])
                            if (a.problem) return root.t("cardProblemIntro")
                            return root.t("cardNotConnected", [a.label])
                          }
                        }
                        Body {
                          visible: !!agentCard.agent && !!agentCard.agent.problem
                          width: parent.width
                          text: agentCard.agent && agentCard.agent.problem ? root.t("msgNotPossible", [agentCard.agent.problem]) : ""
                          color: Commons.Color.urgent
                        }
                        Repeater {
                          model: agentCard.works
                          Body {
                            required property var modelData
                            width: cardBody.width
                            text: root.t("tipWorkingOn", [modelData.title || root.t("untitled")])
                            color: modelData.status === "active" ? root.green : root.dim
                          }
                        }

                        Row {
                          spacing: Style.space(8)
                          visible: !!agentCard.agent && !agentCard.manual
                          Button {
                            visible: !!agentCard.agent && !agentCard.agent.connected
                            text: root.t("connect")
                            iconText: "\u{F0337}"
                            bordered: true
                            radius: root.corners.control
                            foreground: root.fg
                            fontFamily: root.font
                            enabled: root.busyAgent === "" && !!agentCard.agent && agentCard.agent.installed && !agentCard.agent.problem
                            tooltipText: root.t("connectTip")
                            onClicked: root.connectAgent(agentCard.agent)
                          }
                          Button {
                            visible: !!agentCard.agent && agentCard.agent.connected
                            text: root.t("disconnect")
                            iconText: "\u{F0338}"
                            bordered: true
                            radius: root.corners.control
                            foreground: root.fg
                            fontFamily: root.font
                            enabled: root.busyAgent === ""
                            tooltipText: root.t("disconnectTip", [agentCard.agent ? agentCard.agent.label : ""])
                            onClicked: root.disconnectAgent(agentCard.agent)
                          }
                          Button {
                            text: (root.guideOpen ? "▾ " : "▸ ") + root.t("whatChanges")
                            bordered: true
                            radius: root.corners.control
                            foreground: root.fg
                            fontFamily: root.font
                            onClicked: root.explainAgent(agentCard.agent.id)
                          }
                        }

                        // How the user pays for this agent (stored per agent, copied into each new work).
                        Column {
                          visible: !!agentCard.agent && agentCard.agent.installed
                          width: parent.width
                          spacing: Style.space(4)
                          readonly property var billing: agentCard.agent && agentCard.agent.billing ? agentCard.agent.billing : null
                          readonly property string kind: billing ? billing.type : "unset"
                          readonly property string plan: billing && billing.plan ? billing.plan : ""
                          id: billingBox
                          Text {
                            width: parent.width
                            textFormat: Text.PlainText
                            text: root.t("billQuestion")
                            wrapMode: Text.WordWrap
                            color: root.fg
                            font.family: root.font
                            font.pixelSize: Style.font.caption
                            font.bold: true
                          }
                          Flow {
                            width: parent.width
                            spacing: Style.space(8)
                            CompactDropdown {
                              id: billingPicker
                              width: fitWidth
                              fontSize: Style.font.caption
                              rowHeight: Style.font.caption + Style.space(12)
                              popupRowHeight: Style.font.caption + Style.space(14)
                              controlRadius: root.corners.control
                              popupRadius: root.corners.radius
                              showLabel: false
                              fontFamily: root.font
                              options: root.billingKinds.map(function(k) { return { value: k, label: root.billingName(k) } })
                              value: billingBox.kind
                              onChanged: function(picked) {
                                if (agentCard.agent) root.setBilling(agentCard.agent.id, picked, picked === "subscription" ? billingBox.plan : "")
                                billingPicker.value = Qt.binding(function() { return billingBox.kind })
                              }
                            }
                            CompactDropdown {
                              id: planPicker
                              visible: billingBox.kind === "subscription"
                              width: fitWidth
                              fontSize: Style.font.caption
                              rowHeight: Style.font.caption + Style.space(12)
                              popupRowHeight: Style.font.caption + Style.space(14)
                              controlRadius: root.corners.control
                              popupRadius: root.corners.radius
                              showLabel: false
                              fontFamily: root.font
                              // A plan saved earlier that is not in the list stays choosable.
                              options: root.billingPlans.concat(billingBox.plan !== "" && root.billingPlans.indexOf(billingBox.plan) < 0 ? [billingBox.plan] : [])
                                .map(function(p) { return { value: p === "" ? "-" : p, label: root.planName(p) } })
                              value: billingBox.plan === "" ? "-" : billingBox.plan
                              onChanged: function(picked) {
                                if (agentCard.agent) root.setBilling(agentCard.agent.id, "subscription", picked === "-" ? "" : picked)
                                planPicker.value = Qt.binding(function() { return billingBox.plan === "" ? "-" : billingBox.plan })
                              }
                            }
                          }
                          Caption {
                            width: parent.width
                            text: root.billingMessage !== "" ? root.billingMessage : root.t("billHint")
                            color: root.billingUrgent ? Commons.Color.urgent : root.dim
                          }
                        }

                        // The guide: what Connect changes (auto agents), or the copy guide (manual ones).
                        Column {
                          visible: agentCard.showGuide
                          width: parent.width
                          spacing: Style.space(8)
                          Caption {
                            visible: agentCard.guide === null
                            width: parent.width
                            text: root.t("loading")
                          }
                          Body {
                            visible: agentCard.guide !== null && agentCard.manual
                            width: parent.width
                            text: root.t("guideIntro")
                          }
                          Text {
                            visible: agentCard.guide !== null
                            width: parent.width
                            textFormat: Text.PlainText
                            text: agentCard.guide ? agentCard.guide.title : ""
                            wrapMode: Text.WordWrap
                            color: root.fg
                            font.family: root.font
                            font.pixelSize: Style.font.bodySmall
                            font.bold: true
                          }
                          Repeater {
                            model: agentCard.guide ? agentCard.guide.steps : []
                            Text {
                              required property var modelData
                              required property int index
                              width: cardBody.width
                              textFormat: Text.PlainText
                              text: (agentCard.guide.steps.length > 1 ? (index + 1) + ". " : "") + modelData
                              wrapMode: Text.WordWrap
                              color: root.fg
                              font.family: root.font
                              font.pixelSize: Style.font.caption
                            }
                          }
                          CodeBox {
                            width: parent.width
                            title: agentCard.manual ? root.t("guideSettings") : root.t("guideEntry")
                            code: agentCard.guide ? agentCard.guide.config_snippet : ""
                            copyKey: "snippet"
                          }
                          CodeBox {
                            width: parent.width
                            title: root.t("guideRule")
                            code: agentCard.guide ? agentCard.guide.rule_text : ""
                            copyKey: "rule"
                          }
                          Caption {
                            visible: agentCard.guide !== null && root.lang !== "en"
                            width: parent.width
                            text: root.t("guideEnglish")
                          }
                        }
                      }
                    }

                    // Wide, no agent picked: what runs now and what finished today.
                    Column {
                      id: mapOverview
                      readonly property int shownDone: root.tall ? 5 : 3
                      visible: root.wide && agentCard.agent === null
                      width: parent.width
                      spacing: Style.space(8)

                      PanelSectionHeader { text: root.t("runningNow").toUpperCase(); foreground: root.fg; fontFamily: root.font }
                      Caption {
                        visible: root.liveWorks.length === 0
                        width: parent.width
                        text: root.connectedCount > 0 ? root.t("nothingRunning") : root.t("nothingConnected")
                      }
                      Repeater {
                        model: mapOverview.visible ? root.liveWorks : []
                        LiveCard {
                          required property var modelData
                          width: mapOverview ? mapOverview.width : 0
                          work: modelData
                        }
                      }

                      PanelSectionHeader { text: root.t("finishedToday").toUpperCase(); foreground: root.fg; fontFamily: root.font }
                      Caption {
                        width: parent.width
                        text: root.doneToday.length === 0 ? root.t("nothingFinished")
                          : root.tn("worksN", root.doneToday.length) + " · " + root.durationText(root.todaySeconds)
                      }
                      Repeater {
                        model: mapOverview.visible ? root.doneToday.slice(0, mapOverview.shownDone) : []
                        WorkCard {
                          required property var modelData
                          width: mapOverview ? mapOverview.width : 0
                          compact: true
                          work: modelData
                        }
                      }
                      Button {
                        visible: root.doneToday.length > mapOverview.shownDone
                        text: root.t("tabToday")
                        iconText: "\u{F0054}"
                        bordered: true
                        radius: root.corners.control
                        foreground: root.fg
                        fontFamily: root.font
                        fontSize: Style.font.caption
                        iconSize: Style.font.caption
                        onClicked: root.setPage("today")
                      }
                    }
                  }
                }
              }
            }

            // ------------------------------------------------------------ today
            Column {
              id: todayPage
              visible: root.page === "today"
              width: parent.width
              spacing: Style.space(8)

              // Wide panel: today's timeline on top (running works reach up to now).
              DayTimeline {
                visible: root.wide && root.liveWorks.length + root.doneToday.length > 0
                width: todayPage.width
                works: root.liveWorks.concat(root.doneToday)
                day: root.todayDay
                nowMs: root.minuteMs
                wideMode: true
              }

              PanelSectionHeader { text: root.t("runningNow").toUpperCase(); foreground: root.fg; fontFamily: root.font }
              Caption {
                visible: root.liveWorks.length === 0
                width: parent.width
                text: root.connectedCount > 0 ? root.t("nothingRunning") : root.t("nothingConnected")
              }
              // One running work spans the page; two or more sit side by side when wide.
              Grid {
                id: liveGrid
                visible: root.liveWorks.length > 0
                columns: root.wide && root.liveWorks.length >= 2 ? 2 : 1
                columnSpacing: root.colGap
                rowSpacing: Style.space(8)
                Repeater {
                  model: root.liveWorks
                  LiveCard {
                    required property var modelData
                    width: liveGrid && liveGrid.columns === 2 ? root.halfWidth : (todayPage ? todayPage.width : 0)
                    work: modelData
                  }
                }
              }

              PanelSectionHeader { text: root.t("finishedToday").toUpperCase(); foreground: root.fg; fontFamily: root.font }
              Caption {
                visible: root.doneToday.length === 0
                width: parent.width
                text: root.t("nothingFinished")
              }
              WorkGrid {
                visible: root.doneToday.length > 0
                width: todayPage.width
                twoColumns: root.wide
                works: root.doneToday
              }
            }

            // ------------------------------------------------------------ history
            Column {
              id: historyPage
              visible: root.page === "history"
              width: parent.width
              spacing: Style.space(8)

              // Filters; on a wide panel Copy and Save sit on the same line, right.
              Item {
                id: historyBar
                width: parent.width
                height: Math.max(historyFilters.implicitHeight, historyTopActions.visible ? historyTopActions.implicitHeight : 0)
                Flow {
                  id: historyFilters
                  width: historyTopActions.visible ? Math.max(0, historyBar.width - historyTopActions.implicitWidth - root.colGap) : historyBar.width
                  spacing: Style.space(8)
                  CompactDropdown {
                    id: daysPicker
                    width: fitWidth
                    fontSize: Style.font.caption
                    rowHeight: Style.font.caption + Style.space(12)
                    popupRowHeight: Style.font.caption + Style.space(14)
                    controlRadius: root.corners.control
                    popupRadius: root.corners.radius
                    showLabel: false
                    fontFamily: root.font
                    options: [7, 30, 90, 365].map(function(n) { return { value: String(n), label: root.tn("lastDays", n) } })
                    value: String(root.historyDays)
                    onChanged: function(picked) {
                      root.historyDays = Number(picked)
                      daysPicker.value = Qt.binding(function() { return String(root.historyDays) })
                      root.exportMessage = ""
                      root.requestHistory()
                    }
                  }
                  CompactDropdown {
                    id: topicPicker
                    width: Math.min(fitWidth, Math.max(Style.space(150), historyPage.width * 0.3))
                    fontSize: Style.font.caption
                    rowHeight: Style.font.caption + Style.space(12)
                    popupRowHeight: Style.font.caption + Style.space(14)
                    controlRadius: root.corners.control
                    popupRadius: root.corners.radius
                    showLabel: false
                    fontFamily: root.font
                    options: [{ value: "*", label: root.t("allTopics") }]
                      .concat(root.knownTopics.map(function(x) { return { value: x, label: x } }))
                    value: root.historyTopic === "" ? "*" : root.historyTopic
                    onChanged: function(picked) {
                      root.historyTopic = picked === "*" ? "" : picked
                      topicPicker.value = Qt.binding(function() { return root.historyTopic === "" ? "*" : root.historyTopic })
                      root.requestHistory()
                    }
                  }
                  CompactDropdown {
                    id: agentPicker
                    width: Math.min(fitWidth, Math.max(Style.space(150), historyPage.width * 0.3))
                    fontSize: Style.font.caption
                    rowHeight: Style.font.caption + Style.space(12)
                    popupRowHeight: Style.font.caption + Style.space(14)
                    controlRadius: root.corners.control
                    popupRadius: root.corners.radius
                    showLabel: false
                    fontFamily: root.font
                    options: [{ value: "*", label: root.t("allAgents") }]
                      .concat(root.knownAgents.map(function(x) { return { value: x, label: x } }))
                    value: root.historyAgent === "" ? "*" : root.historyAgent
                    onChanged: function(picked) {
                      root.historyAgent = picked === "*" ? "" : picked
                      agentPicker.value = Qt.binding(function() { return root.historyAgent === "" ? "*" : root.historyAgent })
                      root.requestHistory()
                    }
                  }
                }
                HistoryActions {
                  id: historyTopActions
                  visible: root.wide
                  anchors.right: parent.right
                }
              }
              Caption {
                visible: root.wide && root.exportMessage !== ""
                width: parent.width
                wrapMode: Text.WrapAnywhere
                text: root.exportMessage
                color: root.exportUrgent ? Commons.Color.urgent : root.fg
              }

              Caption {
                visible: root.historyLoading && root.historyData.length === 0
                width: parent.width
                text: root.t("loading")
              }
              Caption {
                visible: root.historyError !== ""
                width: parent.width
                text: root.historyError
                color: Commons.Color.urgent
              }
              Caption {
                visible: !root.historyLoading && root.historyError === "" && root.historyData.length === 0
                width: parent.width
                text: root.t("historyEmpty")
              }

              Repeater {
                model: root.historyData
                Column {
                  id: dayBlock
                  required property var modelData
                  readonly property var works: modelData.works || []
                  readonly property int seconds: dayBlock.works.reduce(function(sum, w) { return sum + (Number(w.active_seconds) || 0) }, 0)
                  width: historyPage.width
                  spacing: Style.space(5)

                  Item {
                    width: parent.width
                    height: dayName.implicitHeight + Style.space(4)
                    Text {
                      id: dayName
                      anchors.bottom: parent.bottom
                      textFormat: Text.PlainText
                      text: root.dayTitle(dayBlock.modelData.day)
                      color: root.fg
                      font.family: root.font
                      font.pixelSize: Style.font.bodySmall
                      font.bold: true
                    }
                    Text {
                      anchors.right: parent.right
                      anchors.baseline: dayName.baseline
                      textFormat: Text.PlainText
                      text: root.tn("worksN", dayBlock.works.length) + " · " + root.durationText(dayBlock.seconds)
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                  }

                  DayTimeline {
                    width: dayBlock.width
                    works: dayBlock.works
                    day: dayBlock.modelData.day
                    nowMs: root.minuteMs
                    wideMode: root.wide
                  }

                  WorkGrid {
                    visible: dayBlock.works.length > 0
                    width: dayBlock.width
                    twoColumns: root.wide
                    compact: !root.wide
                    rowGap: dayBlock.spacing
                    works: dayBlock.works
                  }
                }
              }

              Caption {
                visible: root.historyTruncated
                width: parent.width
                text: root.t("historyTruncated")
              }

              PanelSeparator { visible: !root.wide; width: parent.width; foreground: root.fg }
              HistoryActions { visible: !root.wide }
              Caption {
                visible: !root.wide && root.exportMessage !== ""
                width: parent.width
                wrapMode: Text.WrapAnywhere
                text: root.exportMessage
                color: root.exportUrgent ? Commons.Color.urgent : root.fg
              }
            }

            // ------------------------------------------------------------ stats
            Column {
              visible: root.page === "stats"
              width: parent.width
              spacing: Style.space(8)

              readonly property var totals: root.statsView.totals || ({})
              readonly property bool hasTokens: (totals.input_tokens !== null && totals.input_tokens !== undefined)
                || (totals.output_tokens !== null && totals.output_tokens !== undefined)
                || (totals.cost_usd !== null && totals.cost_usd !== undefined)
              id: statsPage

              Row {
                spacing: Style.space(6)
                PageTab { label: root.t("period7"); active: root.statsPeriod === "7d"; onActivated: root.setPeriod("7d") }
                PageTab { label: root.t("period30"); active: root.statsPeriod === "30d"; onActivated: root.setPeriod("30d") }
                PageTab { label: root.t("periodAll"); active: root.statsPeriod === "all"; onActivated: root.setPeriod("all") }
              }

              Caption {
                visible: root.statsLoading && root.statsPeriod !== "7d" && root.statsData === null
                width: parent.width
                text: root.t("loading")
              }

              // Wide panel: the period at a glance (tasks and time, top agent, top topic,
              // most used payment type), from the lists below.
              Row {
                id: kpiRow
                readonly property var topAgent: (root.statsView.by_agent || [])[0] || null
                readonly property var topTopic: (root.statsView.by_topic || [])[0] || null
                readonly property var topBilling: (root.statsView.by_billing || []).reduce(function(best, e) {
                  return !best || (Number(e.active_seconds) || 0) > (Number(best.active_seconds) || 0) ? e : best
                }, null)
                readonly property int count: 1 + (kpiRow.topAgent ? 1 : 0) + (kpiRow.topTopic ? 1 : 0) + (kpiRow.topBilling ? 1 : 0)
                readonly property real cardWidth: Math.max(0, (statsPage.width - kpiRow.spacing * (kpiRow.count - 1)) / kpiRow.count)
                visible: root.wide && (statsPage.totals.works || 0) > 0
                spacing: Style.space(8)
                KpiCard {
                  width: kpiRow.cardWidth
                  label: root.statsPeriod === "7d" ? root.t("period7") : (root.statsPeriod === "30d" ? root.t("period30") : root.t("periodAll"))
                  value: root.tn("worksN", statsPage.totals.works || 0)
                  detail: root.durationText(statsPage.totals.active_seconds || 0)
                }
                KpiCard {
                  visible: kpiRow.topAgent !== null
                  width: kpiRow.cardWidth
                  label: root.t("byAgent")
                  dotColor: kpiRow.topAgent ? Model.agentColor(kpiRow.topAgent.key) : "transparent"
                  value: kpiRow.topAgent ? String(kpiRow.topAgent.key || root.t("unknownAgent")) : ""
                  detail: kpiRow.topAgent ? root.durationText(kpiRow.topAgent.active_seconds) + " · " + Math.round((kpiRow.topAgent.share || 0) * 100) + "%" : ""
                }
                KpiCard {
                  visible: kpiRow.topTopic !== null
                  width: kpiRow.cardWidth
                  label: root.t("byTopic")
                  value: kpiRow.topTopic ? String(kpiRow.topTopic.key || "") : ""
                  detail: kpiRow.topTopic ? root.durationText(kpiRow.topTopic.active_seconds) + " · " + Math.round((kpiRow.topTopic.share || 0) * 100) + "%" : ""
                }
                KpiCard {
                  visible: kpiRow.topBilling !== null
                  width: kpiRow.cardWidth
                  label: root.t("byBilling")
                  value: kpiRow.topBilling ? root.billingName(kpiRow.topBilling.key)
                    + (kpiRow.topBilling.plan ? " · " + root.planName(kpiRow.topBilling.plan) : "") : ""
                  detail: kpiRow.topBilling ? root.durationText(kpiRow.topBilling.active_seconds) : ""
                }
              }

              Text {
                visible: !kpiRow.visible
                width: parent.width
                textFormat: Text.PlainText
                text: root.tn("worksN", statsPage.totals.works || 0) + "  ·  " + root.durationText(statsPage.totals.active_seconds || 0)
                color: root.fg
                font.family: root.font
                font.pixelSize: Style.font.body
                font.bold: true
              }
              Caption {
                visible: statsPage.hasTokens
                width: parent.width
                text: root.tokensText(statsPage.totals)
              }
              Caption {
                visible: (statsPage.totals.works || 0) === 0
                width: parent.width
                text: root.t("statsEmpty")
              }

              // By agent and by topic: one below the other, side by side when wide.
              Grid {
                id: shareGrid
                readonly property bool hasAgents: (root.statsView.by_agent || []).length > 0
                readonly property bool hasTopics: (root.statsView.by_topic || []).length > 0
                readonly property real cellWidth: shareGrid.columns === 2 ? root.halfWidth : statsPage.width
                visible: shareGrid.hasAgents || shareGrid.hasTopics
                columns: root.wide && shareGrid.hasAgents && shareGrid.hasTopics ? 2 : 1
                columnSpacing: root.colGap
                rowSpacing: Style.space(8)
                Column {
                  id: agentShares
                  visible: shareGrid.hasAgents
                  width: shareGrid.cellWidth
                  spacing: Style.space(8)
                  PanelSectionHeader { text: root.t("byAgent").toUpperCase(); foreground: root.fg; fontFamily: root.font }
                  Repeater {
                    model: root.statsView.by_agent || []
                    Meter {
                      required property var modelData
                      width: agentShares ? agentShares.width : 0
                      label: modelData.key
                      value: root.durationText(modelData.active_seconds) + " · " + Math.round((modelData.share || 0) * 100) + "%"
                      fraction: modelData.share || 0
                      fill: Model.agentColor(modelData.key)
                    }
                  }
                }
                Column {
                  id: topicShares
                  visible: shareGrid.hasTopics
                  width: shareGrid.cellWidth
                  spacing: Style.space(8)
                  PanelSectionHeader { text: root.t("byTopic").toUpperCase(); foreground: root.fg; fontFamily: root.font }
                  Repeater {
                    model: root.statsView.by_topic || []
                    Meter {
                      required property var modelData
                      width: topicShares ? topicShares.width : 0
                      label: modelData.key
                      value: root.durationText(modelData.active_seconds) + " · " + root.tn("worksN", modelData.works || 0)
                      fraction: modelData.share || 0
                    }
                  }
                }
              }

              // Time (and reported costs) per payment type, as set per agent on the Map.
              PanelSectionHeader {
                visible: (root.statsView.by_billing || []).length > 0
                text: root.t("byBilling").toUpperCase(); foreground: root.fg; fontFamily: root.font
              }
              Grid {
                id: billGrid
                visible: (root.statsView.by_billing || []).length > 0
                columns: root.wide ? 2 : 1
                columnSpacing: root.colGap
                rowSpacing: Style.space(8)
                Repeater {
                  model: root.statsView.by_billing || []
                  Body {
                    required property var modelData
                    width: billGrid && billGrid.columns === 2 ? root.halfWidth : (statsPage ? statsPage.width : 0)
                    text: root.billingLine(modelData)
                    color: modelData.key === "unset" ? root.dim : root.fg
                    font.pixelSize: Style.font.caption
                  }
                }
              }
              Caption {
                visible: (root.statsView.by_billing || []).length > 0
                width: parent.width
                text: root.t("billStatsHint")
              }

              // Stacked bars per day (colour = agent): the last seven days; on a wide
              // panel with 30 days or All picked, the last 30 days, with guide lines.
              PanelSectionHeader {
                text: (chart.days === 30 ? root.t("period30") : root.t("last7")).toUpperCase()
                foreground: root.fg
                fontFamily: root.font
              }
              Item {
                id: chart
                readonly property int days: root.wide && root.statsPeriod !== "7d" && (root.statsView.daily || []).length > 7 ? 30 : 7
                readonly property var series: Model.dailyBars(chart.days === 30 ? root.statsView.daily : root.stats7.daily, chart.days)
                readonly property int count: Math.max(1, chart.series.bars.length)
                // Guide lines with their durations in a left gutter (wide only).
                readonly property bool guides: root.wide && chart.series.max > 0
                readonly property real gutter: root.wide ? Style.space(64) : 0
                // The time of each day above its bar (wide, seven days).
                readonly property bool valueLabels: root.wide && chart.days === 7
                readonly property real labelRoom: chart.valueLabels ? Math.round(Style.font.caption * 0.85) + Style.space(6) : 0
                // Taller on a wider panel, so the bars keep their shape.
                readonly property real barArea: root.wide ? (root.tall ? Style.space(170) : Style.space(135))
                  : Math.max(Style.space(60), Math.min(Style.space(140), width * 0.15))
                width: parent.width
                height: barsRow.height

                Repeater {
                  model: chart.guides ? [1, 0.5] : []
                  Item {
                    id: guide
                    required property var modelData
                    y: chart ? chart.labelRoom + chart.barArea * (1 - guide.modelData) : 0
                    width: chart ? chart.width : 0
                    Rectangle {
                      x: chart ? chart.gutter : 0
                      width: chart ? chart.width - chart.gutter : 0
                      height: 1
                      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.1)
                    }
                    Text {
                      anchors.verticalCenter: parent.top
                      width: chart ? chart.gutter - Style.space(6) : 0
                      horizontalAlignment: Text.AlignRight
                      textFormat: Text.PlainText
                      text: chart ? root.durationText(chart.series.max * guide.modelData) : ""
                      elide: Text.ElideRight
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption * 0.85
                    }
                  }
                }

                Row {
                  id: barsRow
                  x: chart.gutter
                  width: chart.width - chart.gutter
                  spacing: chart.days === 30 ? Style.space(3) : Style.space(6)
                  Repeater {
                    model: chart.series.bars
                    Column {
                      id: dayBar
                      required property var modelData
                      required property int index
                      readonly property real stackHeight: chart && chart.series.max > 0 ? chart.barArea * dayBar.modelData.total / chart.series.max : 0
                      width: barsRow && chart ? (barsRow.width - barsRow.spacing * (chart.count - 1)) / chart.count : 0
                      spacing: Style.space(2)
                      Item {
                        id: barBox
                        width: dayBar ? dayBar.width : 0
                        height: chart ? chart.labelRoom + chart.barArea : 0
                        Text {
                          visible: chart !== null && chart.valueLabels && dayBar.modelData.total > 0
                          y: barBox ? barBox.height - dayBar.stackHeight - implicitHeight - Style.space(2) : 0
                          width: barBox ? barBox.width : 0
                          horizontalAlignment: Text.AlignHCenter
                          textFormat: Text.PlainText
                          text: root.durationText(dayBar.modelData.total)
                          elide: Text.ElideRight
                          color: root.dim
                          font.family: root.font
                          font.pixelSize: Style.font.caption * 0.85
                        }
                        Column {
                          anchors.bottom: parent.bottom
                          anchors.horizontalCenter: parent.horizontalCenter
                          width: dayBar ? dayBar.width * 0.6 : 0
                          Repeater {
                            model: dayBar.modelData.parts.length > 0 ? dayBar.modelData.parts.slice().reverse()
                              : (dayBar.modelData.total > 0 ? [{ seconds: dayBar.modelData.total, color: root.dim }] : [])
                            Rectangle {
                              required property var modelData
                              width: dayBar ? dayBar.width * 0.6 : 0
                              height: chart && chart.series.max > 0 ? Math.max(1, chart.barArea * modelData.seconds / chart.series.max) : 0
                              color: modelData.color
                            }
                          }
                        }
                        Rectangle {
                          anchors.bottom: parent.bottom
                          width: barBox ? barBox.width : 0
                          height: 1
                          color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.2)
                        }
                        MouseArea { id: barMouse; anchors.fill: parent; hoverEnabled: true }
                        PanelToolTip {
                          visible: barMouse.containsMouse
                          text: root.dayTitle(dayBar.modelData.day) + "\n" + root.durationText(dayBar.modelData.total)
                          fontFamily: root.font
                        }
                      }
                      // Weekdays for seven days; every fifth day's date (ending today) for 30.
                      Text {
                        width: dayBar ? dayBar.width : 0
                        horizontalAlignment: Text.AlignHCenter
                        textFormat: Text.PlainText
                        text: chart && chart.days === 30
                          ? ((chart.count - 1 - dayBar.index) % 5 === 0 ? String(Number(String(dayBar.modelData.day).slice(8)) || "") : "")
                          : root.weekday(dayBar.modelData.day)
                        elide: Text.ElideRight
                        color: root.dim
                        font.family: root.font
                        font.pixelSize: Style.font.caption
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }

    // The resize grip in the panel's free corner: the bottom corner away from the
    // screen edge the panel leans on (the top corner when the bar is at the bottom).
    // Dragging changes width and height live; letting go saves both in shell.json.
    // A drag that hardly moved up or down keeps the automatic height.
    Item {
      id: resizeGrip
      readonly property bool liveLeft: panel.screenW > 0 && panel.cardOrigin.x + panel.contentWidth / 2 > panel.screenW / 2
      property bool pressLeft: false
      readonly property bool onLeft: root.resizing ? resizeGrip.pressLeft : resizeGrip.liveLeft
      readonly property bool onTop: panel.barPos === "bottom"
      // Half into the card's padding, so it covers as little of the page as possible.
      readonly property real inset: Math.round(panel.padding / 2)
      property point startPt: Qt.point(0, 0)
      property int startW: 450
      property int startH: 0
      property bool heightMoved: false
      visible: root.opened
      z: 50
      width: Style.space(18)
      height: Style.space(18)
      x: resizeGrip.onLeft ? -resizeGrip.inset : keyCatcher.width - width + resizeGrip.inset
      y: resizeGrip.onTop ? -resizeGrip.inset : keyCatcher.height - height + resizeGrip.inset

      Text {
        anchors.fill: parent
        horizontalAlignment: resizeGrip.onLeft ? Text.AlignLeft : Text.AlignRight
        verticalAlignment: resizeGrip.onTop ? Text.AlignTop : Text.AlignBottom
        textFormat: Text.PlainText
        text: resizeGrip.onTop ? (resizeGrip.onLeft ? "\u231C" : "\u231D") : (resizeGrip.onLeft ? "\u231E" : "\u231F")
        color: gripMouse.containsMouse || root.resizing ? Commons.Color.accent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.4)
        font.family: root.font
        font.pixelSize: Style.font.bodySmall
      }

      MouseArea {
        id: gripMouse
        anchors.fill: parent
        hoverEnabled: true
        preventStealing: true
        cursorShape: resizeGrip.onLeft !== resizeGrip.onTop ? Qt.SizeBDiagCursor : Qt.SizeFDiagCursor
        onPressed: function(mouse) {
          var scale = Math.max(0.5, Style.effectiveSpacingScale)
          resizeGrip.pressLeft = resizeGrip.liveLeft
          resizeGrip.startPt = resizeGrip.mapToItem(null, mouse.x, mouse.y)
          resizeGrip.startW = Math.max(root.panelWidthMin, Math.min(root.panelWidthMax, Math.round(panel.contentWidth / scale)))
          resizeGrip.startH = Math.max(root.panelHeightMin, Math.min(root.panelHeightMax, Math.round(panel.contentHeight / scale)))
          resizeGrip.heightMoved = root.panelHeightSetting > 0
          root.dragWidth = resizeGrip.startW
          root.dragHeight = root.panelHeightSetting > 0 ? resizeGrip.startH : 0
          root.resizing = true
        }
        onPositionChanged: function(mouse) {
          if (!root.resizing) return
          var scale = Math.max(0.5, Style.effectiveSpacingScale)
          // Window coordinates: the card moves while it grows, the window does not.
          var cur = resizeGrip.mapToItem(null, mouse.x, mouse.y)
          var dx = (cur.x - resizeGrip.startPt.x) / scale
          var dy = (cur.y - resizeGrip.startPt.y) / scale
          if (resizeGrip.onLeft) dx = -dx
          if (resizeGrip.onTop) dy = -dy
          if (Math.abs(dy) >= 6) resizeGrip.heightMoved = true
          root.dragWidth = Math.max(root.panelWidthMin, Math.min(root.panelWidthMax, Math.round(resizeGrip.startW + dx)))
          root.dragHeight = resizeGrip.heightMoved
            ? Math.max(root.panelHeightMin, Math.min(root.panelHeightMax, Math.round(resizeGrip.startH + dy))) : 0
        }
        onReleased: {
          if (!root.resizing) return
          var w = root.dragWidth
          var h = root.dragHeight
          root.resizing = false
          if (root.hostWidget) root.hostWidget.setPanelGeometry(w, h)
        }
        onCanceled: root.resizing = false
      }
      PanelToolTip {
        visible: gripMouse.containsMouse && !root.resizing
        text: root.t("resizeTip")
        fontFamily: root.font
      }
    }
  }
}
