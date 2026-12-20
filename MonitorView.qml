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

// What AI Monitor shows, shared by the bar panel (Panel.qml, inside its
// KeyboardPanel) and the window (MonitorWindow.qml). Pages: Map (connect agents by
// dragging them onto the hub), Today, History and Stats; the gear opens Settings,
// ⓘ opens Help. Both hosts load this file through a Loader with a per-load query,
// so a plugin reload picks up a changed copy.
// The only data source is scripts/monitor.py, owned by BarWidget.qml: snapshots
// arrive in `snapshot`, command results in handleResult(); commands go out through
// hostWidget.send() as JSON on the helper's stdin. Every Text is plain text.
// The root is the key catcher: 1-4, ?, Backspace and Esc work in both hosts.
PanelKeyCatcher {
  id: root

  property var hostWidget: null
  property QtObject bar: null
  property var snapshot: ({})          // pushed by the host
  property real snapshotAt: Date.now() // when it arrived
  property var settingsInfo: ({ retention_days: 365, agents_read_history: false, ui_mode: "everyday", problem: "" })
  readonly property string uiMode: (root.snapshot && typeof root.snapshot.ui_mode === "string")
    ? (root.snapshot.ui_mode === "developer" ? "developer" : "everyday")
    : ((root.settingsInfo && root.settingsInfo.ui_mode === "developer") ? "developer" : "everyday")
  readonly property bool isDeveloper: root.uiMode === "developer"

  // Set by the host. active: the panel is open or the window shows (clocks,
  // pulses and page data run only then). fixedHeight: the view has a set height
  // and the page scrolls inside it (a panel with a set height, the window);
  // otherwise the host grows with the page (pageHeight). popOutAvailable: show
  // the "Open in window" button (the panel only). movable: the header moves the
  // host (the panel only; the window is moved by the window manager), moving:
  // the host says a move is under way.
  property bool active: false
  property bool fixedHeight: false
  property bool popOutAvailable: false
  property bool movable: false
  property bool moving: false
  property bool shotOverlayOpen: false
  readonly property bool screenshotKey: hostWidget ? hostWidget.screenshotKey : false
  blocked: root.shotOverlayOpen
  readonly property real pageHeight: column.implicitHeight
  // Esc on the main page (the panel closes), a "More plugins" card opened, and
  // the "Open in window" button: the host decides what they do.
  signal dismissRequested()
  signal popOutRequested()
  // A drag on the header (empty parts and the ⠿ grip), in window coordinates:
  // the host moves itself and saves the place when the button is let go.
  signal moveStarted(real x, real y)
  signal moveUpdated(real x, real y)
  signal moveFinished()
  signal moveCanceled()

  readonly property color fg: Commons.Color.popups.text
  readonly property color dim: Qt.darker(fg, 1.45)
  readonly property color green: hostWidget ? hostWidget.green : "#66c98b"
  readonly property string font: root.bar ? root.bar.fontFamily : Style.font.family
  readonly property string cornersSetting: hostWidget ? hostWidget.cornersSetting : "windows"
  readonly property var corners: Corners.sizes(cornersSetting, Style.cornerRadius)
  readonly property real settingsLabelWidth: Style.space(130)

  // ------------------------------------------------------------------ panel size
  // Saved in the widget's shell.json entry (BarWidget: panelWidth 380..900, default
  // 450; panelHeight 0 = auto or 360..1000); shown in Settings → Panel size. The
  // corner grip that drags them lives in Panel.qml.
  readonly property int panelWidthDefault: hostWidget ? hostWidget.panelWidthDefault : 450
  readonly property int panelWidthMin: hostWidget ? hostWidget.panelWidthMin : 380
  readonly property int panelWidthMax: hostWidget ? hostWidget.panelWidthMax : 900
  readonly property int panelHeightMin: hostWidget ? hostWidget.panelHeightMin : 360
  readonly property int panelHeightMax: hostWidget ? hostWidget.panelHeightMax : 1000
  readonly property int panelWidthSetting: hostWidget ? hostWidget.panelWidthSetting : 450
  readonly property int panelHeightSetting: hostWidget ? hostWidget.panelHeightSetting : 0
  readonly property bool panelMoved: hostWidget ? (hostWidget.panelOffsetXSetting !== 0 || hostWidget.panelOffsetYSetting !== 0) : false

  // ------------------------------------------------------------------ wide layout
  // From 680 px on, pages use two columns (at most two: at 900 px each column is
  // about as wide as the default 450 px panel). Everything derives from the
  // page width (scroller.width); the height only counts when one is set, so an
  // automatic height never feeds back into the layout.
  readonly property real pageWidth: scroller ? scroller.width : 0
  readonly property bool wide: root.pageWidth >= Style.space(680)
  readonly property bool tall: root.fixedHeight && scroller !== null && scroller.height >= Style.space(700)
  readonly property real colGap: Style.space(12)
  readonly property real halfWidth: Math.max(0, Math.floor((root.pageWidth - root.colGap) / 2))
  readonly property real mapRowW: Math.min(pageWidth, Style.space(1280))
  readonly property real mapRightW: Math.round(Math.max(Style.space(320), Math.min(Style.space(520), mapRowW * 0.42)))
  readonly property real mapLeftW: Math.max(0, mapRowW - colGap - mapRightW)

  readonly property string lang: hostWidget ? hostWidget.lang : "en"
  readonly property string languageSetting: hostWidget ? hostWidget.languageSetting : "auto"
  readonly property string systemLang: hostWidget ? hostWidget.systemLang : "en"
  function t(key, args) { return I18n.tr(lang, key, args) }
  function tn(key, n, args) { return I18n.trn(lang, key, n, args) }
  // English UI string lookup through I18n.tr: translates once in catalog, else formats English.
  function tx(text, args) {
    var out = I18n.tr(lang, text, args)
    return args && out === text ? I18n.format(out, args) : out
  }
  function glyph(code) { return String.fromCodePoint(code) }

  // ------------------------------------------------------------------ topic groups data
  readonly property var topicGroups: Array.isArray(root.snapshot.topic_groups) ? root.snapshot.topic_groups : root.topicGroupsFallback
  readonly property bool topicGroupsCustom: typeof root.snapshot.topic_groups_custom === "boolean"
    ? root.snapshot.topic_groups_custom
    : root.topicGroupsCustomFallback
  property var topicGroupsFallback: []
  property bool topicGroupsCustomFallback: false
  property var topicGroupMap: ({})
  property var uncategorisedTopics: []

  function groupById(id) {
    var gid = String(id || "")
    for (var i = 0; i < root.topicGroups.length; i++) {
      if (root.topicGroups[i].id === gid) return root.topicGroups[i]
    }
    return null
  }
  function groupDisplayName(g) {
    if (!g || g.id === "uncategorised") return root.tx("Uncategorised")
    if (g.raw_name && g.raw_name !== "") return g.raw_name
    return root.tx(g.name || g.id)
  }
  function groupNameById(id) {
    if (!id || id === "uncategorised") return root.tx("Uncategorised")
    var g = root.groupById(id)
    return g ? root.groupDisplayName(g) : root.tx(String(id))
  }
  function groupColor(id) {
    if (!id || id === "uncategorised") return Model.UNCATEGORISED_COLOR
    var g = root.groupById(id)
    return g && g.color ? g.color : Model.UNCATEGORISED_COLOR
  }
  function groupIcon(id) {
    if (!id || id === "uncategorised") return Model.groupIconGlyph("help")
    var g = root.groupById(id)
    return Model.groupIconGlyph(g ? g.icon : "folder")
  }
  function groupFilterOptions() {
    var opts = [{ value: "*", label: root.tx("All groups") }]
    for (var i = 0; i < root.topicGroups.length; i++) {
      var g = root.topicGroups[i]
      opts.push({ value: g.id, label: root.groupDisplayName(g) })
    }
    opts.push({ value: "uncategorised", label: root.tx("Uncategorised") })
    return opts
  }
  function topicAssignOptions() {
    var opts = []
    for (var i = 0; i < root.topicGroups.length; i++) {
      var g = root.topicGroups[i]
      opts.push({ value: g.id, label: root.groupDisplayName(g) })
    }
    opts.push({ value: "uncategorised", label: root.tx("Uncategorised") })
    return opts
  }

  // ------------------------------------------------------------------ data from the snapshot
  readonly property var agents: (root.snapshot.agents || []).filter(function(a) { return a && a.id })
  readonly property var liveWorks: (root.snapshot.today && root.snapshot.today.live) || []
  readonly property var doneToday: (root.snapshot.today && root.snapshot.today.done) || []
  readonly property var activeWorks: root.liveWorks.filter(function(w) { return w.status === "active" })
  readonly property var stats7: root.snapshot.stats7 || ({ totals: {}, by_agent: [], by_topic: [], daily: [] })
  readonly property int connectedCount: root.agents.filter(function(a) { return a.connected }).length
  readonly property int foundCount: root.agents.filter(function(a) { return a.installed }).length
  readonly property var agentActivity: (root.snapshot && root.snapshot.agent_activity && typeof root.snapshot.agent_activity === "object") ? root.snapshot.agent_activity : ({})
  readonly property var tokenCollection: (root.snapshot && root.snapshot.token_collection && typeof root.snapshot.token_collection === "object") ? root.snapshot.token_collection : ({})
  readonly property bool impactEnabled: root.snapshot && root.snapshot.impact_estimates_enabled === true
  readonly property var impactFactors: (root.snapshot && root.snapshot.impact_factors && typeof root.snapshot.impact_factors === "object") ? root.snapshot.impact_factors : null
  readonly property bool impactCustom: root.snapshot && root.snapshot.impact_factors_custom === true
  readonly property bool impactCanRollback: root.snapshot && root.snapshot.impact_factors_can_rollback === true
  readonly property string impactProblem: (root.snapshot && typeof root.snapshot.impact_factors_problem === "string") ? root.snapshot.impact_factors_problem : ""
  function tokenCollectionEnabled(agentId) {
    if (!agentId) return true
    var v = root.tokenCollection[agentId]
    return v === undefined ? true : v === true
  }
  function agentReceiving(agentId) {
    var info = agentId ? root.agentActivity[agentId] : null
    return !!(info && info.receiving === true)
  }
  property real nowMs: Date.now()
  // The time on minute steps: timelines follow it, so the 1 s clock tick does not
  // rebuild their blocks every second.
  readonly property real minuteMs: Math.floor(root.nowMs / 60000) * 60000
  readonly property int todaySeconds: root.doneToday.reduce(function(sum, w) { return sum + (Number(w.active_seconds) || 0) }, 0)
  readonly property string todayDay: (root.snapshot.today && root.snapshot.today.day) || Model.localDay(new Date(root.minuteMs))

  // ------------------------------------------------------------------ pages
  property string page: (root.hostWidget && root.hostWidget.lastPageSetting) ? root.hostWidget.lastPageSetting : "today"
  property bool settingsOpen: false
  property bool helpOpen: false
  property bool confirmClear: false
  property bool confirmReadHistory: false   // asked once: "Really allow?"
  property string selectedAgent: ""
  property bool guideOpen: false
  // Quick note (manual log for browser AIs / everyday notes)
  property bool quickLogOpen: false
  property string quickLogTitle: ""
  property string quickLogSummary: ""
  property string quickLogTopic: ""
  property string quickLogAgent: ""
  property string quickLogMinutes: "5"
  property string quickLogEndedAt: ""
  property string quickLogRepo: ""
  property string quickLogGithubUrl: ""
  property string quickLogMessage: ""
  property bool quickLogUrgent: false
  property bool quickLogBusy: false
  property string handoffCopiedId: ""
  property string handoffCopyFailedId: ""
  // Finished work Edit / Delete inline state
  property string editingWorkId: ""
  property string editingWorkReq: ""
  property bool editingWorkLoading: false
  property string editingWorkUpdatedAt: ""
  property int editingWorkRevision: -1
  property string editingWorkOrigTitle: ""
  property string editingWorkOrigSummary: ""
  property string editingWorkTitle: ""
  property string editingWorkSummary: ""
  property string deletingWorkId: ""
  property string deletingWorkUpdatedAt: ""
  property int deletingWorkRevision: -1
  property string workActionMessage: ""
  property bool workActionUrgent: false
  // Topics search filter in Settings
  property string topicSearch: ""
  // Opt-in Energy & Water Sources/Update dialog state (Developer mode)
  property bool impactDialogOpen: false
  property var impactStatusData: null
  property string impactPasteJson: ""
  property var impactPreviewDiffs: []
  property string impactDialogMsg: ""
  property bool impactDialogUrgent: false
  property bool impactBusy: false
  property string impactReq: ""
  property string impactSubmittedJson: ""
  property string impactPromptCopied: ""
  Timer {
    id: impactTimeoutTimer
    interval: 6000
    onTriggered: {
      if (!root.impactBusy) return
      root.impactReq = ""
      root.impactSubmittedJson = ""
      root.impactBusy = false
      root.impactDialogUrgent = true
      root.impactDialogMsg = root.t("impactTimeout")
    }
  }
  property var bulkConnectResults: []
  property bool bulkConnectUrgent: false

  // Track when an inline TextInput has focus so 1-4 / ? / Backspace stay in the input.
  property bool textInputActive: false

  function closeTopicGroupEditors() {
    root.addingGroup = false
    root.editingGroupId = ""
    root.confirmDeleteGroupId = ""
    root.confirmResetGroups = false
    root.addingRuleForGroup = ""
    root.editingRuleIndex = -1
    root.editingRuleOld = null
  }
  // Back to the main page's state when the host closes (the panel).
  function resetState() {
    root.settingsOpen = false
    root.helpOpen = false
    root.confirmClear = false
    root.confirmReadHistory = false
    root.selectedAgent = ""
    root.guideOpen = false
    root.sortNowOpen = false
    root.cardGroupPickerId = ""
    root.quickLogOpen = false
    root.editingWorkId = ""
    root.deletingWorkId = ""
    root.impactDialogOpen = false
    root.closeTopicGroupEditors()
  }
  function setPage(name) {
    root.page = name
    if (root.hostWidget && typeof root.hostWidget.setLastPage === "function") root.hostWidget.setLastPage(name)
    root.confirmClear = false
    root.cardGroupPickerId = ""
    root.sortNowOpen = false
    root.editingWorkId = ""
    root.editingWorkReq = ""
    root.editingWorkLoading = false
    root.deletingWorkId = ""
    root.workActionMessage = ""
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
  // Esc and Backspace step back one level: inline editors / popups, help / settings,
  // an open agent card, then (Esc only) dismissRequested: the panel closes, the window stays.
  function goBack(closeAtEnd) {
    if (root.textInputActive) { root.forceActiveFocus(); return }
    if (root.impactDialogOpen) { root.impactDialogOpen = false; return }
    if (root.editingWorkId !== "") { root.editingWorkId = ""; return }
    if (root.deletingWorkId !== "") { root.deletingWorkId = ""; return }
    if (root.helpOpen) { root.helpOpen = false; return }
    if (root.settingsOpen) {
      if (root.confirmResetGroups) { root.confirmResetGroups = false; return }
      if (root.confirmDeleteGroupId !== "") { root.confirmDeleteGroupId = ""; return }
      if (root.confirmClear) { root.confirmClear = false; return }
      if (root.confirmReadHistory) { root.confirmReadHistory = false; return }
      if (root.topicConfirmKey !== "") { root.topicConfirmKey = ""; return }
      if (root.addingGroup) { root.addingGroup = false; return }
      if (root.editingRuleIndex >= 0 || root.addingRuleForGroup !== "") {
        root.editingRuleIndex = -1
        root.addingRuleForGroup = ""
        root.editingRuleOld = null
        return
      }
      if (root.editingGroupId !== "") { root.editingGroupId = ""; return }
      root.settingsOpen = false
      return
    }
    if (root.page === "history" && root.cardGroupPickerId !== "") { root.cardGroupPickerId = ""; return }
    if (root.page === "history" && root.sortNowOpen) { root.sortNowOpen = false; return }
    if (root.page === "map" && root.selectedAgent !== "") { root.selectedAgent = ""; root.guideOpen = false; return }
    if (closeAtEnd) root.dismissRequested()
  }
  onActiveChanged: if (root.active) { root.nowMs = Date.now(); root.refreshPageData() }

  // Keys (the root is the PanelKeyCatcher). Tab is left to the host: the panel
  // hands over to the next bar panel.
  onCloseRequested: root.goBack(true)
  onTextKey: function(text) {
    if (root.textInputActive) return
    if (text === "\b") { root.goBack(false); return }
    // 1-5 switch pages, ? opens the help (when no settings or help page covers them).
    var pages = ({ "1": "map", "2": "today", "3": "history", "4": "stats", "5": "analyze" })
    if (pages[text] !== undefined && !root.settingsOpen && !root.helpOpen) { root.setPage(pages[text]); return }
    if (text === "?") { if (root.helpOpen) root.helpOpen = false; else root.openHelp() }
  }

  // History and Stats are asked for when their page shows and when works start,
  // finish or vanish (not on every snapshot: each command answer brings one).
  property string lastSignature: ""
  property string lastTopicGroupsSig: ""
  onSnapshotChanged: {
    var tgSig = Model.topicGroupsSignature(root.snapshot)
    if (tgSig !== "") {
      if (root.lastTopicGroupsSig !== "" && tgSig !== root.lastTopicGroupsSig) {
        root.closeTopicGroupEditors()
      }
      root.lastTopicGroupsSig = tgSig
    }
    var sig = Model.signature(root.snapshot)
    if (sig === root.lastSignature) return
    root.lastSignature = sig
    if (!root.active) root.statsData = null
    if (root.active) root.refreshPageData()
  }
  function refreshPageData() {
    if (root.settingsOpen) root.requestTopics()
    if (root.page === "history") root.requestHistory()
    else if (root.page === "stats" && (root.statsPeriod !== "7d" || root.statsGroup !== "")) root.requestStats()
    else if (root.page === "analyze") root.requestAnalyze()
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
      root.quickLogBusy = false
      root.historyLoading = false
      root.statsLoading = false
      root.editingWorkId = ""
      root.editingWorkReq = ""
      root.editingWorkLoading = false
      root.impactBusy = false
      root.impactReq = ""
      root.impactSubmittedJson = ""
      impactTimeoutTimer.stop()
      root.topicBusyKey = ""
      root.topicConfirmKey = ""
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

  // Every result reaches every open view (panel and window). A view shows the
  // messages of its own commands only: those it sent with a meta in `pending`
  // (History and Stats match their own request id). Data that changed for all
  // (the topics, a cleared history) is taken over by every view.
  function handleResult(res) {
    var meta = root.pending[res.id] || null
    if (meta) delete root.pending[res.id]
    if (!res.ok && !res.id && root.impactBusy) {
      root.impactBusy = false
      impactTimeoutTimer.stop()
      root.impactDialogUrgent = true
      root.impactDialogMsg = res.message || root.t("impactTimeout")
      return
    }
    var cmd = res.cmd || (meta ? meta.cmd : "")
    if (cmd === "connect" || cmd === "disconnect" || cmd === "undo") {
      if (!meta) return
      root.busyAgent = ""
      root.mapWarning = res.warning || ""
      var label = res.agent && res.agent.label ? res.agent.label : (meta ? root.labelOf(meta.agent) : "")
      if (meta.bulk) {
        var line = res.ok
          ? root.t("msgConnected", [label])
          : (label + ": " + root.t("msgNotPossible", [res.message || ""]))
        var nextBulk = root.bulkConnectResults.concat([line])
        root.bulkConnectResults = nextBulk
        if (!res.ok) root.bulkConnectUrgent = true
      }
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
      root.historyStale = false
      var incomingDays = res.days || []
      if (meta && meta.append) {
        var merged = root.historyData.slice()
        var byDayIdx = {}
        for (var mi = 0; mi < merged.length; mi++) byDayIdx[merged[mi].day] = mi
        for (var di = 0; di < incomingDays.length; di++) {
          var dEntry = incomingDays[di]
          if (byDayIdx[dEntry.day] !== undefined) {
            var target = Object.assign({}, merged[byDayIdx[dEntry.day]])
            var seenW = {}
            var combined = (target.works || []).slice()
            for (var wi = 0; wi < combined.length; wi++) if (combined[wi].id) seenW[combined[wi].id] = true
            var addW = dEntry.works || []
            for (var ai = 0; ai < addW.length; ai++) {
              if (!addW[ai].id || !seenW[addW[ai].id]) {
                if (addW[ai].id) seenW[addW[ai].id] = true
                combined.push(addW[ai])
              }
            }
            target.works = combined
            var seenT = {}
            var combinedT = (target.timeline_works || target.works || []).slice()
            for (var ti = 0; ti < combinedT.length; ti++) if (combinedT[ti].id) seenT[combinedT[ti].id] = true
            var addT = dEntry.timeline_works || dEntry.works || []
            for (var ati = 0; ati < addT.length; ati++) {
              if (!addT[ati].id || !seenT[addT[ati].id]) {
                if (addT[ati].id) seenT[addT[ati].id] = true
                combinedT.push(addT[ati])
              }
            }
            target.timeline_works = combinedT
            merged[byDayIdx[dEntry.day]] = target
          } else {
            byDayIdx[dEntry.day] = merged.length
            merged.push(dEntry)
          }
        }
        root.historyData = merged
      } else {
        root.historyData = incomingDays
      }
      root.historyTotalCount = Number(res.total_count || 0)
      var totalShown = 0
      for (var si = 0; si < root.historyData.length; si++) totalShown += ((root.historyData[si].works || []).length)
      root.historyShownCount = totalShown
      root.historyHasMore = (res.has_more === true) && totalShown < 2000
      root.historyNextCursor = (root.historyHasMore && res.next_cursor) ? res.next_cursor : null
      root.historyTruncated = res.truncated === true
      if (Array.isArray(res.uncategorised_topics)) root.uncategorisedTopics = res.uncategorised_topics
      root.knownTopics = Model.collect(root.historyData, "topic", root.knownTopics)
      root.knownAgents = Model.collect(root.historyData, "agent", root.knownAgents)
      return
    }
    if (cmd === "work_get_edit") {
      if (!meta || res.id !== root.editingWorkReq) return
      root.editingWorkReq = ""
      root.editingWorkLoading = false
      if (!res.ok || !res.work) {
        root.editingWorkId = ""
        root.workActionUrgent = true
        root.workActionMessage = res.message || root.t("editLoadFailed")
        return
      }
      if (root.editingWorkId !== res.work.id) return
      root.editingWorkUpdatedAt = res.work.updated_at || root.editingWorkUpdatedAt
      root.editingWorkRevision = (res.work.revision !== undefined && res.work.revision !== null) ? Number(res.work.revision) : root.editingWorkRevision
      root.editingWorkOrigTitle = res.work.title || ""
      root.editingWorkOrigSummary = res.work.summary || ""
      root.editingWorkTitle = root.editingWorkOrigTitle
      root.editingWorkSummary = root.editingWorkOrigSummary
      return
    }
    if (cmd === "work_edit" || cmd === "work_delete") {
      if (!meta) return
      root.workActionUrgent = !res.ok
      root.workActionMessage = res.message || ""
      if (res.ok) {
        root.editingWorkId = ""
        root.deletingWorkId = ""
        root.statsData = null
        if (root.page === "history") root.requestHistory()
      }
      return
    }
    if (cmd === "token_collection") {
      if (!meta) return
      root.billingUrgent = !res.ok
      root.billingMessage = res.ok ? root.t("tokenColSaved") : (res.message || "")
      billingTimer.restart()
      return
    }
    if (cmd === "impact_status") {
      if (res.ok && res.impact) root.impactStatusData = res.impact
      return
    }
    if (cmd === "impact_toggle") {
      if (!meta) return
      root.settingsUrgent = !res.ok
      root.settingsMessage = res.message || ""
      return
    }
    if (cmd === "impact_preview") {
      if (!meta || res.id !== root.impactReq) return
      var previewSubmitted = root.impactSubmittedJson
      root.impactReq = ""
      root.impactSubmittedJson = ""
      root.impactBusy = false
      impactTimeoutTimer.stop()
      if (root.impactPasteJson !== previewSubmitted) {
        root.impactPreviewDiffs = []
        if (res.ok) return
      }
      root.impactDialogUrgent = !res.ok
      root.impactDialogMsg = res.message || ""
      root.impactPreviewDiffs = (res.ok && Array.isArray(res.diffs)) ? res.diffs : []
      return
    }
    if (cmd === "impact_apply" || cmd === "impact_rollback" || cmd === "impact_reset") {
      if (!meta) return
      if (res.id !== root.impactReq) {
        if (res.ok && res.impact) root.impactStatusData = res.impact
        return
      }
      var submitted = root.impactSubmittedJson
      root.impactReq = ""
      root.impactSubmittedJson = ""
      root.impactBusy = false
      impactTimeoutTimer.stop()
      root.impactDialogUrgent = !res.ok
      root.impactDialogMsg = res.message || ""
      if (res.ok && res.impact) {
        root.impactStatusData = res.impact
        root.impactPreviewDiffs = []
        if (cmd === "impact_apply" && root.impactPasteJson === submitted) root.impactPasteJson = ""
      }
      return
    }
    if (cmd === "analyze") {
      if (res.id !== root.analysisReq) return
      root.analysisLoading = false
      if (!res.ok) { root.analysisError = res.message || ""; return }
      root.analysisError = ""
      root.analysisData = res.analysis || null
      return
    }
    if (cmd === "stats") {
      if (res.id !== root.statsReq) return
      root.statsLoading = false
      if (res.ok && res.stats) root.statsData = res.stats
      return
    }
    if (cmd === "export") {
      if (!meta) return
      root.exportUrgent = !res.ok
      root.exportMessage = res.ok ? root.t("savedTo", [res.path || ""]) : root.t("saveFailed", [res.message || ""])
      return
    }
    if (cmd === "quick_log") {
      if (!meta) return
      root.quickLogBusy = false
      root.quickLogUrgent = !res.ok
      root.quickLogMessage = res.ok ? root.t("quickLogSaved") : (res.message || "")
      if (meta.bulk) {
        var line = res.ok
          ? root.t("msgConnected", [label])
          : (label + ": " + root.t("msgNotPossible", [res.message || ""]))
        var nextBulk = root.bulkConnectResults.concat([line])
        root.bulkConnectResults = nextBulk
        if (!res.ok) root.bulkConnectUrgent = true
      }
      if (res.ok) {
        root.quickLogTitle = ""
        root.quickLogSummary = ""
        root.quickLogTopic = ""
        root.quickLogMinutes = "5"
        root.quickLogEndedAt = ""
        root.quickLogRepo = ""
        root.quickLogGithubUrl = ""
        root.quickLogOpen = false
      }
      return
    }
    if (cmd === "settings") {
      if (res.settings && typeof res.settings === "object") {
        root.settingsInfo = Object.assign({}, root.settingsInfo, res.settings)
      }
      if (Array.isArray(res.topics)) root.topicsInfo = res.topics
      if (res.topic_group_map && typeof res.topic_group_map === "object") root.topicGroupMap = res.topic_group_map
      if (Array.isArray(res.topic_groups)) root.topicGroupsFallback = res.topic_groups
      if (typeof res.topic_groups_custom === "boolean") root.topicGroupsCustomFallback = res.topic_groups_custom
      const settingsTgSig = Model.topicGroupsSignature(res)
      if (settingsTgSig !== "") {
        if (root.lastTopicGroupsSig !== "" && settingsTgSig !== root.lastTopicGroupsSig) {
          root.closeTopicGroupEditors()
        }
        root.lastTopicGroupsSig = settingsTgSig
      }
      if (!meta || meta.read) return  // the widget's own read at start, or the Topics list
      root.settingsUrgent = !res.ok
      root.settingsMessage = !res.ok ? res.message || ""
        : (res.pruned > 0 ? root.tn("prunedN", res.pruned) : root.t("settingsSaved"))
      return
    }
    if (cmd === "topic_groups" || cmd.indexOf("topic_group") === 0) {
      if (Array.isArray(res.topics)) root.topicsInfo = res.topics
      if (res.topic_group_map && typeof res.topic_group_map === "object") root.topicGroupMap = res.topic_group_map
      if (Array.isArray(res.topic_groups)) root.topicGroupsFallback = res.topic_groups
      if (typeof res.topic_groups_custom === "boolean") root.topicGroupsCustomFallback = res.topic_groups_custom
      if (Array.isArray(res.uncategorised_topics)) root.uncategorisedTopics = res.uncategorised_topics
      const resTgSig = Model.topicGroupsSignature(res)
      if (resTgSig !== "") {
        if (root.lastTopicGroupsSig !== "" && resTgSig !== root.lastTopicGroupsSig) {
          if (!meta || !res.ok || cmd === "topic_groups") root.closeTopicGroupEditors()
        }
        root.lastTopicGroupsSig = resTgSig
      }
      if (res.ok && cmd !== "topic_groups") {
        root.statsData = null
        if (root.page === "history") root.requestHistory()
        if (root.page === "stats" && (root.statsPeriod !== "7d" || root.statsGroup !== "")) root.requestStats()
      }
      if (!meta) return
      if (root.settingsOpen) {
        root.settingsUrgent = !res.ok
        if (!res.ok) root.settingsMessage = res.message || ""
        else if (cmd === "topic_groups_reset") root.settingsMessage = root.tx("Topic groups reset to default")
        else if (cmd !== "topic_groups") root.settingsMessage = root.tx("Topic groups saved")
      }
      if (res.ok && cmd === "topic_group_add" && res.group_id) {
        root.addingGroup = false
        root.editingGroupId = res.group_id
      }
      if (res.ok && cmd === "topic_group_delete") {
        if (root.editingGroupId === meta.groupId) root.editingGroupId = ""
        root.confirmDeleteGroupId = ""
        if (root.historyGroup === meta.groupId) root.historyGroup = ""
        if (root.statsGroup === meta.groupId) root.statsGroup = ""
      }
      if (res.ok && (cmd === "topic_group_rule_add" || cmd === "topic_group_rule_update" || cmd === "topic_group_rule_delete")) {
        root.addingRuleForGroup = ""
        root.editingRuleIndex = -1
        root.editingRuleOld = null
      }
      return
    }
    if (cmd === "billing") {
      if (!meta) return
      root.billingMessage = res.ok ? root.t("billSaved") : (res.message || "")
      root.billingUrgent = !res.ok
      if (res.ok) billingTimer.restart(); else billingTimer.stop()
      return
    }
    if (cmd === "topic_mute" || cmd === "topic_delete") {
      if (Array.isArray(res.topics)) root.topicsInfo = res.topics
      if (res.topic_group_map && typeof res.topic_group_map === "object") root.topicGroupMap = res.topic_group_map
      if (!meta) {
        // The other view deleted tasks: numbers shown here are out of date.
        if (cmd === "topic_delete" && res.ok) {
          var other = typeof res.key === "string" ? res.key : ""
          if (other !== "" && !root.topicStillKept(res.topics, other)) {
            root.knownTopics = root.knownTopics.filter(function(t) { return Model.topicKey(t) !== Model.topicKey(other) })
            if (Model.topicKey(root.historyTopic) === Model.topicKey(other)) root.historyTopic = ""
          }
          root.statsData = null
          if (root.active) root.refreshPageData()
        }
        return
      }
      root.topicBusyKey = ""
      root.settingsUrgent = !res.ok
      if (!res.ok) root.settingsMessage = res.message || ""
      else if (cmd === "topic_mute") root.settingsMessage = root.t(res.mute ? "topicOffMsg" : "topicOnMsg", [meta ? meta.topic : ""])
      else {
        root.settingsMessage = root.tn("clearedN", res.deleted || 0)
        // Forget the deleted topic in the History filter and reload what shows it.
        var gone = typeof res.key === "string" && res.key !== "" ? res.key : (meta ? meta.key : "")
        // e.g. "QA" stays in the filter when "Q&A" went.
        if (gone !== "" && !root.topicStillKept(res.topics, gone)) {
          root.knownTopics = root.knownTopics.filter(function(t) { return Model.topicKey(t) !== Model.topicKey(gone) })
          if (Model.topicKey(root.historyTopic) === Model.topicKey(gone)) root.historyTopic = ""
        }
        root.statsData = null
        root.refreshPageData()
      }
      return
    }
    if (cmd === "clear_all") {
      if (meta) {
        root.settingsUrgent = !res.ok
        root.settingsMessage = res.ok ? root.tn("clearedN", res.deleted || 0) : (res.message || "")
      }
      if (meta.bulk) {
        var line = res.ok
          ? root.t("msgConnected", [label])
          : (label + ": " + root.t("msgNotPossible", [res.message || ""]))
        var nextBulk = root.bulkConnectResults.concat([line])
        root.bulkConnectResults = nextBulk
        if (!res.ok) root.bulkConnectUrgent = true
      }
      if (res.ok) {
        // Forget what was deleted: names in the filters, open cards, the filters.
        root.historyData = []
        root.statsData = null
        root.knownTopics = []
        root.knownAgents = []
        root.historyTopic = ""
        root.historyAgent = ""
        root.expanded = ({})
        if (root.active) root.refreshPageData()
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
    if (!root.isDeveloper || !work) return ""
    var parts = []
    if (work.input_tokens !== null && work.input_tokens !== undefined) parts.push(root.t("tokensIn", [work.input_tokens]))
    if (work.output_tokens !== null && work.output_tokens !== undefined) parts.push(root.t("tokensOut", [work.output_tokens]))
    if (work.cache_read_tokens !== null && work.cache_read_tokens !== undefined && work.cache_read_tokens > 0)
      parts.push(root.t("tokensCacheRead", [work.cache_read_tokens]))
    if (work.cache_write_tokens !== null && work.cache_write_tokens !== undefined && work.cache_write_tokens > 0)
      parts.push(root.t("tokensCacheWrite", [work.cache_write_tokens]))
    if (work.reasoning_tokens !== null && work.reasoning_tokens !== undefined && work.reasoning_tokens > 0)
      parts.push(root.t("tokensReasoning", [work.reasoning_tokens]))
    if (work.cost_usd !== null && work.cost_usd !== undefined) parts.push(root.t("costUsd", [Number(work.cost_usd).toFixed(2)]))
    if (work.works_with_tokens !== undefined && work.works !== undefined && work.works > 0)
      parts.push(root.t("tokenCoverage", [work.works_with_tokens, work.works]))
    return parts.join(" · ")
  }
  function fmtWh(wh) {
    var v = Number(wh) || 0
    return v >= 1000 ? (v / 1000).toFixed(2) + " kWh" : (v >= 10 ? v.toFixed(1) : v.toFixed(2)) + " Wh"
  }
  function fmtMl(ml) {
    var v = Number(ml) || 0
    return v >= 1000 ? (v / 1000).toFixed(2) + " L" : (v >= 10 ? v.toFixed(1) : v.toFixed(2)) + " mL"
  }
  function fmtMetricValue(val, metric) {
    if (metric === "tokens") {
      var n = Math.round(Number(val) || 0)
      return n >= 1000000 ? (n / 1000000).toFixed(2) + "M" : (n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n))
    }
    if (metric === "cost") return "$" + (Number(val) || 0).toFixed(2)
    return root.durationText(val)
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
  function expandWorkInScope(scope, works, workId) {
    var next = Object.assign({}, root.expanded)
    if (scope) {
      var clusters = Model.groupWorksByTopicCluster(works || [], [], scope === "today")
      for (var i = 0; i < clusters.length; i++) {
        var c = clusters[i]
        if (c.totalWorks > 1 && c.works.some(function(w) { return w && w.id === workId })) {
          next["cluster:" + scope + "::" + c.id] = true
          break
        }
      }
    }
    next[workId] = !next[workId]
    root.expanded = next
  }

  // Running clocks (Today, and the wide Map's overview): one tick a second, only while they show.
  Timer {
    interval: 1000
    repeat: true
    running: root.active && !root.settingsOpen && !root.helpOpen && root.activeWorks.length > 0
      && (root.page === "today" || (root.page === "map" && root.wide && root.selectedAgent === ""))
    onTriggered: root.nowMs = Date.now()
  }

  // ------------------------------------------------------------------ history
  property int historyDays: 30
  property string historyDay: ""
  property string historyTopic: ""
  property string historyAgent: ""
  property string historyGroup: ""
  property var historyData: []
  property int historyTotalCount: 0
  property int historyShownCount: 0
  property bool historyHasMore: false
  property var historyNextCursor: null
  property bool historyLoading: false
  property bool historyTruncated: false
  property string historyError: ""
  property string historyReq: ""
  property var knownTopics: []
  property var knownAgents: []
  property string historyQuery: ""
  property bool historyStale: false
  property string exportMessage: ""
  property bool exportUrgent: false
  property bool historyCopied: false
  property bool historyCopyFailed: false
  property bool sortNowOpen: false
  property string cardGroupPickerId: ""
  Timer { id: copiedTimer; interval: 1600; onTriggered: { root.historyCopied = false; root.historyCopyFailed = false; root.copiedKey = ""; root.handoffCopiedId = ""; root.handoffCopyFailedId = ""; root.impactPromptCopied = "" } }
  Timer { id: searchDebounce; interval: 260; onTriggered: root.requestHistory() }

  function requestHistory(append) {
    var useAppend = append === true && root.historyHasMore && root.historyNextCursor !== null
    if (!useAppend) {
      root.historyStale = true
      root.historyNextCursor = null
    }
    var payload = {
      cmd: "history",
      days: root.historyDays,
      day: root.historyDay === "" ? null : root.historyDay,
      topic: root.historyTopic === "" ? null : root.historyTopic,
      agent: root.historyAgent === "" ? null : root.historyAgent,
      group: root.historyGroup === "" ? null : root.historyGroup,
      query: root.historyQuery.trim() === "" ? null : root.historyQuery.trim()
    }
    if (useAppend) {
      payload.before_started_at = root.historyNextCursor.before_started_at
      payload.before_id = root.historyNextCursor.before_id
    }
    root.historyReq = root.send(payload, { cmd: "history", append: useAppend })
    root.historyLoading = root.historyReq !== ""
  }
  function drillIntoDay(dayIso) {
    if (!dayIso) return
    root.historyDay = String(dayIso)
    root.historyQuery = ""
    root.historyTopic = ""
    root.historyAgent = ""
    root.historyGroup = root.statsGroup
    root.setPage("history")
  }
  function utf8ByteLength(str) {
    var s = String(str || "")
    var bytes = 0
    for (var i = 0; i < s.length; i++) {
      var c = s.charCodeAt(i)
      if (c < 0x80) bytes += 1
      else if (c < 0x800) bytes += 2
      else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length) { bytes += 4; i++ }
      else bytes += 3
    }
    return bytes
  }
  function sendImpactAction(cmd, extra) {
    if (root.impactBusy) return
    var payload = Object.assign({ cmd: cmd }, extra || {})
    var encoded = JSON.stringify(payload)
    if (root.utf8ByteLength(encoded) > 60000) {
      root.impactDialogUrgent = true
      root.impactDialogMsg = root.t("impactTimeout")
      return
    }
    var reqId = root.send(payload, { cmd: cmd })
    if (reqId === "") {
      root.impactDialogUrgent = true
      root.impactDialogMsg = root.t("impactTimeout")
      return
    }
    root.impactReq = reqId
    root.impactSubmittedJson = ((cmd === "impact_apply" || cmd === "impact_preview") && payload.json !== undefined) ? String(payload.json) : ""
    root.impactBusy = true
    impactTimeoutTimer.restart()
  }
  function startEditWork(w) {
    if (!w || w.status !== "done") return
    root.deletingWorkId = ""
    root.editingWorkId = w.id || ""
    root.editingWorkUpdatedAt = w.updated_at || ""
    root.editingWorkRevision = (w.revision !== undefined && w.revision !== null) ? Number(w.revision) : -1
    root.editingWorkOrigTitle = w.title || ""
    root.editingWorkOrigSummary = w.summary || ""
    root.editingWorkTitle = w.title || ""
    root.editingWorkSummary = w.summary || ""
    root.editingWorkLoading = true
    root.workActionMessage = ""
    var reqId = root.send({ cmd: "work_get_edit", work_id: root.editingWorkId }, { cmd: "work_get_edit", workId: root.editingWorkId })
    if (reqId === "") {
      root.editingWorkId = ""
      root.editingWorkReq = ""
      root.editingWorkLoading = false
      root.workActionUrgent = true
      root.workActionMessage = root.t("editLoadFailed")
      return
    }
    root.editingWorkReq = reqId
  }
  function submitEditWork() {
    if (!root.editingWorkId || root.editingWorkLoading) return
    var t = root.editingWorkTitle.trim()
    var s = root.editingWorkSummary.trim()
    if (!t || !s) { root.workActionUrgent = true; root.workActionMessage = root.t("editRequired"); return }
    var changedTitle = t !== root.editingWorkOrigTitle.trim()
    var changedSummary = s !== root.editingWorkOrigSummary.trim()
    if (!changedTitle && !changedSummary) {
      root.editingWorkId = ""
      return
    }
    var payload = {
      cmd: "work_edit",
      work_id: root.editingWorkId,
      expected_updated_at: root.editingWorkUpdatedAt || null
    }
    if (changedTitle) payload.title = t
    if (changedSummary) payload.summary = s
    if (root.editingWorkRevision >= 0) payload.expected_revision = root.editingWorkRevision
    root.send(payload, { cmd: "work_edit" })
  }
  function confirmDeleteWork(w) {
    if (!w || w.status !== "done") return
    root.editingWorkId = ""
    root.deletingWorkId = w.id || ""
    root.deletingWorkUpdatedAt = w.updated_at || ""
    root.deletingWorkRevision = (w.revision !== undefined && w.revision !== null) ? Number(w.revision) : -1
    root.workActionMessage = ""
  }
  function submitDeleteWork() {
    if (!root.deletingWorkId) return
    var payload = {
      cmd: "work_delete",
      work_id: root.deletingWorkId,
      confirm: true,
      expected_updated_at: root.deletingWorkUpdatedAt || null
    }
    if (root.deletingWorkRevision >= 0) payload.expected_revision = root.deletingWorkRevision
    root.send(payload, { cmd: "work_delete" })
  }
  function openImpactDialog() {
    root.impactDialogOpen = true
    root.impactDialogMsg = ""
    root.impactPreviewDiffs = []
    root.send({ cmd: "impact_status" }, { cmd: "impact_status" })
  }
  function copyForAi(work) {
    var txt = Model.formatHandoffText(work, root.isDeveloper)
    if (!txt) return
    root.handoffCopiedId = ""
    root.handoffCopyFailedId = ""
    root.copyText(txt, true, { kind: "handoff", id: work.id || "copied" })
  }
  function parseLocalEndedAt(raw) {
    var txt = String(raw || "").trim()
    if (txt === "") return { ok: true, iso: null }
    var m = txt.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})$/)
    if (!m) return { ok: false, iso: null }
    var y = Number(m[1]), mo = Number(m[2]), d = Number(m[3]), hh = Number(m[4]), mm = Number(m[5])
    var dt = new Date(y, mo - 1, d, hh, mm, 0)
    if (isNaN(dt.getTime())
        || dt.getFullYear() !== y
        || dt.getMonth() !== mo - 1
        || dt.getDate() !== d
        || dt.getHours() !== hh
        || dt.getMinutes() !== mm) {
      return { ok: false, iso: null }
    }
    return { ok: true, iso: dt.toISOString() }
  }
  function submitQuickLog() {
    if (root.quickLogBusy) return
    var title = root.quickLogTitle.trim()
    if (!title) return
    var minStr = root.quickLogMinutes.trim()
    if (!/^\d+$/.test(minStr)) {
      root.quickLogUrgent = true
      root.quickLogMessage = root.t("quickLogInvalidMins")
      return
    }
    var mins = parseInt(minStr, 10)
    if (isNaN(mins) || mins < 0 || mins > 1440) {
      root.quickLogUrgent = true
      root.quickLogMessage = root.t("quickLogInvalidMins")
      return
    }
    var endParsed = root.parseLocalEndedAt(root.quickLogEndedAt)
    if (!endParsed.ok) {
      root.quickLogUrgent = true
      root.quickLogMessage = root.t("quickLogInvalidEnd")
      return
    }
    var payload = {
      cmd: "quick_log",
      title: title,
      summary: root.quickLogSummary.trim(),
      topic: root.quickLogTopic.trim() || null,
      agent: root.quickLogAgent.trim() || "ChatGPT Web",
      duration_minutes: mins
    }
    if (endParsed.iso !== null) payload.ended_at = endParsed.iso
    if (root.isDeveloper) {
      if (root.quickLogRepo.trim() !== "") payload.repo_name = root.quickLogRepo.trim()
      if (root.quickLogGithubUrl.trim() !== "") payload.github_url = root.quickLogGithubUrl.trim()
    }
    root.quickLogMessage = ""
    if (root.send(payload, { cmd: "quick_log" }) !== "") {
      root.quickLogBusy = true
    }
  }
  function connectDetectedAgents() {
    var list = root.agents.filter(function(a) { return a.installed && !a.connected && a.mode === "auto" && !a.problem })
    root.bulkConnectResults = []
    root.bulkConnectUrgent = false
    for (var i = 0; i < list.length; i++) {
      root.send({ cmd: "connect", agent: list[i].id }, { cmd: "connect", agent: list[i].id, bulk: true })
    }
  }
  function historyAsText() {
    var lines = [root.t("copyHeader", [root.historyDays])]
    if (root.historyGroup !== "") lines.push(root.tx("Group") + ": " + root.groupNameById(root.historyGroup))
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
    root.historyCopied = false
    root.historyCopyFailed = false
    root.copyText(root.historyAsText(), true, { kind: "history" })
  }
  function saveHistory(fmt) {
    var chosen = fmt === "csv" ? "csv" : "markdown"
    var gnames = ({ uncategorised: root.tx("Uncategorised") })
    for (var i = 0; i < root.topicGroups.length; i++) {
      var g = root.topicGroups[i]
      if (g && g.id) gnames[g.id] = root.groupDisplayName(g)
    }
    root.exportMessage = root.t("saving")
    root.exportUrgent = false
    if (root.send({ cmd: "export", days: root.historyDays,
                    day: root.historyDay === "" ? null : root.historyDay,
                    fmt: chosen,
                    topic: root.historyTopic === "" ? null : root.historyTopic,
                    agent: root.historyAgent === "" ? null : root.historyAgent,
                    group: root.historyGroup === "" ? null : root.historyGroup,
                    query: root.historyQuery.trim() === "" ? null : root.historyQuery.trim(),
                    group_names: gnames },
                  { cmd: "export", fmt: chosen }) === "")
      root.exportMessage = ""
  }

  // ------------------------------------------------------------------ analyze
  property var analysisData: null
  property bool analysisLoading: false
  property string analysisError: ""
  property string analysisReq: ""
  property var expandedAnalysis: ({})
  function requestAnalyze() {
    root.analysisReq = root.send({ cmd: "analyze" })
    root.analysisLoading = root.analysisReq !== ""
  }
  function toggleAnalysisItem(key) {
    var next = Object.assign({}, root.expandedAnalysis)
    next[key] = !next[key]
    root.expandedAnalysis = next
  }
  function analysisLevelLabel(level) {
    if (level === "heavy") return root.t("analyzeLevelHeavy")
    if (level === "moderate") return root.t("analyzeLevelModerate")
    return root.t("analyzeLevelLight")
  }
  function analysisLevelColor(level) {
    if (level === "heavy") return Commons.Color.urgent
    if (level === "moderate") return "#eed49f"
    return root.green
  }
  function analysisTipText(tip) {
    if (!tip) return ""
    var n = Number(tip.count || 0)
    var code = tip.code || ""
    var head = ""
    if (code === "missing_mcp") head = root.tn("analyzeTipMissingMcp", n)
    else if (code === "large_rules") head = root.tn("analyzeTipLargeRules", n)
    else if (code === "long_skill_desc") head = root.tn("analyzeTipLongSkill", n)
    else if (code === "duplicate_skills") head = root.tn("analyzeTipDupSkills", n)
    else if (code === "heavy_startup") head = root.tn("analyzeTipHeavy", n)
    var items = Array.isArray(tip.items) ? tip.items.filter(function(x) { return !!x }) : []
    return items.length > 0 ? (head + ": " + items.join(", ")) : head
  }

  // ------------------------------------------------------------------ stats
  property string statsPeriod: "7d"
  property string statsGroup: ""
  property var statsData: null
  property bool statsLoading: false
  property string statsReq: ""
  property var expandedStatsGroup: ({})
  readonly property string statsChartBy: root.hostWidget ? root.hostWidget.statsChartBySetting : "agent"
  function setStatsChartBy(mode) { if (root.hostWidget && typeof root.hostWidget.setStatsChartBy === "function") root.hostWidget.setStatsChartBy(mode) }
  readonly property string statsMetric: root.isDeveloper
    ? (root.hostWidget ? root.hostWidget.statsMetricSetting : "time")
    : "time"
  function setStatsMetric(metric) { if (root.hostWidget && typeof root.hostWidget.setStatsMetric === "function") root.hostWidget.setStatsMetric(metric) }
  readonly property var statsView: (root.statsPeriod === "7d" && root.statsGroup === "")
    ? root.stats7
    : (root.statsData || ({ totals: {}, by_agent: [], by_topic: [], by_group: [], by_billing: [], daily: [], group_weekly: [], group_agent: [], group_trend: [] }))
  function requestStats() {
    root.statsReq = root.send({ cmd: "stats", period: root.statsPeriod,
                                group: root.statsGroup === "" ? null : root.statsGroup })
    root.statsLoading = root.statsReq !== ""
  }
  function setPeriod(p) {
    if (root.statsPeriod === p) return
    root.statsData = null
    root.statsPeriod = p
    if (p !== "7d" || root.statsGroup !== "") root.requestStats()
  }
  function setStatsGroup(g) {
    var next = g === "*" ? "" : String(g || "")
    if (root.statsGroup === next) return
    root.statsData = null
    root.statsGroup = next
    if (root.statsPeriod !== "7d" || root.statsGroup !== "") root.requestStats()
  }
  function toggleStatsGroupExpanded(id) {
    var next = Object.assign({}, root.expandedStatsGroup)
    next[id] = !next[id]
    root.expandedStatsGroup = next
  }
  function signedDurationText(deltaSeconds) {
    var d = Math.round(Number(deltaSeconds) || 0)
    if (d === 0) return root.tx("No change")
    return (d > 0 ? "+" : "\u2212") + root.durationText(Math.abs(d))
  }

  // ------------------------------------------------------------------ topic group actions
  property bool addingGroup: false
  property string newGroupName: ""
  property string newGroupColor: Model.GROUP_PALETTE[0]
  property string newGroupIcon: "folder"
  property string editingGroupId: ""
  property string editGroupName: ""
  property string confirmDeleteGroupId: ""
  property bool confirmResetGroups: false
  property string addingRuleForGroup: ""
  property int editingRuleIndex: -1
  property var editingRuleOld: null
  property string ruleDraftField: "topic"
  property string ruleDraftMatch: "contains"
  property string ruleDraftText: ""
  readonly property string ruleDraftError: {
    if (root.ruleDraftText.length === 0) return ""
    if (root.ruleDraftMatch === "regex") {
      var err = Model.validateRegex(root.ruleDraftText)
      if (err === "") return ""
      if (err === Model.REGEX_TOO_COMPLEX || err === "Pattern must be at most 80 characters.") {
        return root.tx(err)
      }
      return root.tx("Invalid regular expression") + ": " + root.tx(err)
    }
    var cleaned = Model.cleanRuleText(root.ruleDraftText)
    if (Model.codePointLength(cleaned) > 80) return root.tx("Pattern must be at most 80 characters.")
    return ""
  }
  function openAddGroup() {
    root.addingGroup = true
    root.editingGroupId = ""
    root.confirmDeleteGroupId = ""
    root.newGroupName = ""
    root.newGroupColor = Model.GROUP_PALETTE[root.topicGroups.length % Model.GROUP_PALETTE.length]
    root.newGroupIcon = "folder"
  }
  function submitAddGroup() {
    var name = root.newGroupName.trim()
    if (name === "") return
    root.settingsMessage = ""
    root.send({ cmd: "topic_group_add", name: name, color: root.newGroupColor, icon: root.newGroupIcon },
              { cmd: "topic_group_add" })
  }
  function toggleEditGroup(g) {
    root.addingGroup = false
    root.confirmDeleteGroupId = ""
    root.addingRuleForGroup = ""
    root.editingRuleIndex = -1
    root.editingRuleOld = null
    if (root.editingGroupId === g.id) { root.editingGroupId = ""; return }
    root.editingGroupId = g.id
    root.editGroupName = g.raw_name !== "" ? g.raw_name : root.groupDisplayName(g)
  }
  function saveGroupRename(gid) {
    root.settingsMessage = ""
    root.send({ cmd: "topic_group_update", group_id: gid, name: root.editGroupName },
              { cmd: "topic_group_update", groupId: gid })
  }
  function setGroupColor(gid, color) {
    root.settingsMessage = ""
    root.send({ cmd: "topic_group_update", group_id: gid, color: color },
              { cmd: "topic_group_update", groupId: gid })
  }
  function setGroupIcon(gid, icon) {
    root.settingsMessage = ""
    root.send({ cmd: "topic_group_update", group_id: gid, icon: icon },
              { cmd: "topic_group_update", groupId: gid })
  }
  function moveGroup(gid, dir) {
    root.settingsMessage = ""
    root.send({ cmd: "topic_group_move", group_id: gid, direction: dir },
              { cmd: "topic_group_move", groupId: gid })
  }
  function deleteGroup(gid) {
    if (root.confirmDeleteGroupId !== gid) { root.confirmDeleteGroupId = gid; root.settingsMessage = ""; return }
    root.confirmDeleteGroupId = ""
    root.send({ cmd: "topic_group_delete", group_id: gid, confirm: true },
              { cmd: "topic_group_delete", groupId: gid })
  }
  function resetTopicGroups() {
    if (!root.confirmResetGroups) { root.confirmResetGroups = true; root.settingsMessage = ""; return }
    root.confirmResetGroups = false
    root.editingGroupId = ""
    root.addingGroup = false
    root.send({ cmd: "topic_groups_reset" }, { cmd: "topic_groups_reset" })
  }
  function pinTopic(topicOrId, isHexId, groupId) {
    var payload = { cmd: "topic_group_pin", group_id: (groupId === "" || groupId === "uncategorised") ? null : groupId }
    if (isHexId) payload.topic_id = topicOrId
    else payload.topic = topicOrId
    root.send(payload, { cmd: "topic_group_pin" })
  }
  function startAddRule(gid) {
    root.addingRuleForGroup = gid
    root.editingRuleIndex = -1
    root.editingRuleOld = null
    root.ruleDraftField = "topic"
    root.ruleDraftMatch = "contains"
    root.ruleDraftText = ""
  }
  function startEditRule(gid, idx, rule) {
    root.addingRuleForGroup = gid
    root.editingRuleIndex = idx
    root.ruleDraftField = rule.field || "topic"
    root.ruleDraftMatch = rule.match || "contains"
    root.ruleDraftText = rule.text || ""
    root.editingRuleOld = {
      field: root.ruleDraftField,
      match: root.ruleDraftMatch,
      text: root.ruleDraftText
    }
  }
  function saveRule(gid) {
    var empty = root.ruleDraftMatch === "regex"
      ? root.ruleDraftText.length === 0
      : Model.cleanRuleText(root.ruleDraftText) === ""
    if (empty || root.ruleDraftError !== "") return
    root.settingsMessage = ""
    if (root.editingRuleIndex >= 0) {
      root.send({ cmd: "topic_group_rule_update", group_id: gid, index: root.editingRuleIndex,
                  field: root.ruleDraftField, match: root.ruleDraftMatch, text: root.ruleDraftText,
                  old_rule: root.editingRuleOld },
                { cmd: "topic_group_rule_update", groupId: gid })
    } else {
      root.send({ cmd: "topic_group_rule_add", group_id: gid,
                  field: root.ruleDraftField, match: root.ruleDraftMatch, text: root.ruleDraftText },
                { cmd: "topic_group_rule_add", groupId: gid })
    }
  }
  function deleteRule(gid, idx) {
    if (root.addingRuleForGroup === gid && root.editingRuleIndex >= 0) {
      root.addingRuleForGroup = ""
      root.editingRuleIndex = -1
      root.editingRuleOld = null
    }
    root.settingsMessage = ""
    root.send({ cmd: "topic_group_rule_delete", group_id: gid, index: idx },
              { cmd: "topic_group_rule_delete", groupId: gid })
  }
  function ruleFieldLabel(field) {
    if (field === "title") return root.tx("Title")
    if (field === "agent") return root.tx("Agent")
    return root.tx("Topic")
  }
  function ruleMatchLabel(match) {
    if (match === "is") return root.tx("Equals")
    if (match === "regex") return root.tx("Regex")
    return root.tx("Contains")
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
  function setUiMode(mode) {
    var chosen = mode === "developer" ? "developer" : "everyday"
    root.settingsMessage = ""
    root.settingsInfo = Object.assign({}, root.settingsInfo, { ui_mode: chosen })
    root.send({ cmd: "settings", ui_mode: chosen }, { cmd: "settings" })
  }
  // Settings → Topics: [{topic, key, works, muted}] from monitor.py (works = finished
  // works kept). A topic switched off is stored in config.json muted_topics.
  property var topicsInfo: []
  // Another topic that looks the same in the panel ("Q&A" and "QA") still has tasks.
  function topicStillKept(topics, key) {
    if (!Array.isArray(topics) || key === "") return false
    return topics.some(function(t) {
      return t && t.works > 0 && typeof t.key === "string" && t.key !== "" && Model.topicKey(t.key) === Model.topicKey(key)
    })
  }
  property string topicBusyKey: ""
  property string topicConfirmKey: ""   // asked once: "Really delete N tasks?"
  onSettingsOpenChanged: {
    root.scrollToTop()
    root.topicConfirmKey = ""
    root.confirmReadHistory = false
    if (root.settingsOpen) root.requestTopics()
  }
  function requestTopics() { root.send({ cmd: "settings" }, { cmd: "settings", read: true }) }
  function setTopicRecorded(row, recorded) {
    root.topicConfirmKey = ""
    root.settingsMessage = ""
    root.topicBusyKey = row.id
    if (root.send({ cmd: "topic_mute", topic_id: row.id, mute: !recorded }, { cmd: "topic_mute", topic: row.topic }) === "")
      root.topicBusyKey = ""
  }
  function deleteTopicTasks(row) {
    if (root.topicConfirmKey !== row.id) { root.topicConfirmKey = row.id; root.settingsMessage = ""; return }
    root.topicConfirmKey = ""
    root.send({ cmd: "topic_delete", topic_id: row.id, confirm: true }, { cmd: "topic_delete", key: row.key })
  }
  // Settings → Assistants may read the history (config.json agents_read_history, off by
  // default). Without it the MCP server offers agents only the write tools. Switching it
  // on asks once more in place; switching it off saves at once.
  function setReadHistory(on) {
    root.settingsMessage = ""
    if (on && !root.confirmReadHistory) { root.confirmReadHistory = true; return }
    root.confirmReadHistory = false
    root.send({ cmd: "settings", agents_read_history: on }, { cmd: "settings" })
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

  // Bounded explicit clipboard reader for opt-in paste fields (Ctrl+V / Shift+Insert).
  // Never watches the clipboard ambiently; reads at most 64 KiB via `head -c` on user action.
  property var pasteTargetField: null
  property int pasteMaxBytes: 65536
  property string pasteBuffer: ""
  readonly property string clipPasteScript: (root.hostWidget && root.hostWidget.scriptDir
    ? root.hostWidget.scriptDir
    : decodeURIComponent(Qt.resolvedUrl("scripts").toString().replace(/^file:\/\//, ""))) + "/clip_paste.py"
  Process {
    id: clipboardReader
    command: ["python3", root.clipPasteScript, String(root.pasteMaxBytes)]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        var target = root.pasteTargetField
        root.pasteTargetField = null
        var raw = String(this.text || "").slice(0, root.pasteMaxBytes)
        if (target && raw !== "" && typeof target.insert === "function") {
          target.insert(raw)
        }
      }
    }
    onExited: { root.pasteTargetField = null }
  }
  function pasteBoundedInto(field, maxBytes) {
    if (!field || clipboardReader.running) return
    root.pasteTargetField = field
    root.pasteMaxBytes = Math.max(1, Math.min(65536, Number(maxBytes) || 65536))
    clipboardReader.running = true
  }

  // ------------------------------------------------------------------ clipboard
  // All clipboard writes go to `wl-copy` through stdin, never as an argument: wl-copy
  // stays alive as the clipboard owner and its command line is readable by other local
  // accounts in /proc/<pid>/cmdline. Closing stdin (stdinEnabled = false) ends the text.
  // Private journal copies (handoff recaps, history digests) pass `--sensitive` so
  // compatible clipboard history managers skip recording them; requires wl-clipboard
  // with `--sensitive` support.
  property string copiedKey: ""
  property string clipboardQueue: ""
  property bool clipboardQueued: false
  property bool clipboardQueuedSensitive: false
  property var clipboardQueuedTag: null
  Process {
    id: clipboardWriter
    command: ["wl-copy"]
    stdinEnabled: true
    property string text: ""
    property var activeTag: null
    onStarted: {
      clipboardWriter.write(clipboardWriter.text)
      clipboardWriter.text = ""
      clipboardWriter.stdinEnabled = false
    }
    onExited: function(exitCode, exitStatus) {
      clipboardWriter.stdinEnabled = true
      var tag = clipboardWriter.activeTag
      clipboardWriter.activeTag = null
      var ok = exitCode === 0
      if (tag) {
        if (ok) {
          if (tag.kind === "handoff") {
            root.handoffCopyFailedId = ""
            root.handoffCopiedId = tag.id
            copiedTimer.restart()
          } else if (tag.kind === "history") {
            root.historyCopyFailed = false
            root.historyCopied = true
            copiedTimer.restart()
          } else if (tag.kind === "snippet") {
            root.copiedKey = tag.key
            copiedTimer.restart()
          } else if (tag.kind === "impact") {
            root.impactPromptCopied = "1"
            copiedTimer.restart()
          }
        } else {
          if (tag.kind === "handoff") {
            root.handoffCopiedId = ""
            root.handoffCopyFailedId = tag.id
            copiedTimer.restart()
          } else if (tag.kind === "history") {
            root.historyCopied = false
            root.historyCopyFailed = true
            copiedTimer.restart()
          }
        }
      }
      if (root.clipboardQueued) {
        root.clipboardQueued = false
        var next = root.clipboardQueue
        var nextSensitive = root.clipboardQueuedSensitive
        var nextTag = root.clipboardQueuedTag
        root.clipboardQueue = ""
        root.clipboardQueuedSensitive = false
        root.clipboardQueuedTag = null
        root.copyText(next, nextSensitive, nextTag)
      }
    }
  }
  function copyText(text, sensitive, tag) {
    var value = String(text || "").slice(0, 262144)
    if (value === "") return false
    var isSensitive = sensitive === true
    if (clipboardWriter.running) {
      root.clipboardQueue = value
      root.clipboardQueued = true
      root.clipboardQueuedSensitive = isSensitive
      root.clipboardQueuedTag = tag || null
      return true
    }
    clipboardWriter.command = isSensitive ? ["wl-copy", "--sensitive"] : ["wl-copy"]
    clipboardWriter.activeTag = tag || null
    clipboardWriter.text = value
    clipboardWriter.stdinEnabled = true
    clipboardWriter.running = true
    return true
  }
  function copySnippet(key, text) {
    root.copyText(text, false, { kind: "snippet", key: key })
  }

  // ------------------------------------------------------------------ small parts
  // Moves the host while dragged (only where the host is movable, the panel).
  // Positions are in window coordinates: the panel's card moves under the
  // mouse, its full-screen window does not.
  component MoveArea: MouseArea {
    id: moveArea
    enabled: root.movable
    acceptedButtons: Qt.LeftButton
    hoverEnabled: root.movable
    preventStealing: true
    cursorShape: root.movable ? Qt.SizeAllCursor : Qt.ArrowCursor
    onPressed: function(mouse) {
      var p = moveArea.mapToItem(null, mouse.x, mouse.y)
      root.moveStarted(p.x, p.y)
    }
    onPositionChanged: function(mouse) {
      if (!moveArea.pressed) return
      var p = moveArea.mapToItem(null, mouse.x, mouse.y)
      root.moveUpdated(p.x, p.y)
    }
    onReleased: root.moveFinished()
    onCanceled: root.moveCanceled()
  }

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

  // Single-line themed text field that cooperates with PanelKeyCatcher.
  // Uses KeyTextField (key-event-only, never a raw Qt Quick TextInput) so it never
  // subscribes to unbounded Wayland clipboard updates in the shared shell.
  component PlainTextField: Item {
    id: tf
    property string text: ""
    property string placeholder: ""
    property int maximumLength: 80
    property var pasteHandler: null
    opacity: enabled ? 1.0 : 0.6
    signal edited(string value)
    signal accepted()
    implicitHeight: Style.font.caption + Style.space(12)
    height: implicitHeight
    KeyTextField {
      id: input
      anchors.fill: parent
      text: tf.text
      placeholderText: tf.placeholder
      maximumLength: tf.maximumLength
      pasteHandler: tf.pasteHandler
      foreground: root.fg
      accent: Commons.Color.accent
      radius: root.corners.control
      horizontalPadding: Style.space(8)
      verticalPadding: Style.space(4)
      font: Qt.font({ family: root.font, pixelSize: Style.font.caption })
      onTextChanged: if (activeFocus && text !== tf.text) tf.edited(text)
      onAccepted: tf.accepted()
      onActiveFocusChanged: root.textInputActive = activeFocus
      Keys.onEscapePressed: {
        input.focus = false
        root.forceActiveFocus()
      }
      Component.onDestruction: if (input.activeFocus) root.textInputActive = false
    }
  }

  // A finished work: title, time, agent and topic chip, summary; a click shows all of
  // the summary, the highlights and the token counts. Clicking the topic chip offers
  // "Put into group…" (pins the topic to the chosen group).
  component WorkCard: Rectangle {
    id: card
    property var work: ({})
    property bool compact: false
    readonly property bool open: root.expanded[card.work.id] === true
    readonly property bool pickerOpen: root.cardGroupPickerId === card.work.id
    readonly property var highlights: card.work.highlights || []
    readonly property string extra: root.tokensText(card.work)
    readonly property string workGroup: card.work.group || "uncategorised"
    readonly property color workGroupColor: root.groupColor(card.workGroup)
    width: parent ? parent.width : 300
    implicitHeight: cardColumn.implicitHeight + Style.space(12)
    height: implicitHeight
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
      spacing: Style.space(3)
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
      Flow {
        id: cardMetaRow
        width: parent.width
        spacing: Style.space(6)
        Text {
          id: cardMeta
          textFormat: Text.PlainText
          text: "● " + [card.work.agent || root.t("unknownAgent"),
                        root.durationText(card.work.active_seconds),
                        root.outcomeText(card.work.outcome)]
            .filter(function(x) { return x !== "" }).join(" · ")
          color: root.dim
          font.family: root.font
          font.pixelSize: Style.font.caption
          Text {
            textFormat: Text.PlainText
            text: "●"
            color: Model.agentColor(card.work.agent)
            font.family: root.font
            font.pixelSize: Style.font.caption
          }
        }
        // Topic chip showing the group colour; clicking opens "Put into group…".
        Rectangle {
          id: topicChip
          visible: !!(card.work.topic && card.work.topic !== "")
          height: topicChipText.implicitHeight + Style.space(2)
          width: Math.min(cardColumn.width, topicChipText.implicitWidth + Style.space(12))
          radius: Math.min(root.corners.small, height / 2)
          color: Qt.rgba(card.workGroupColor.r, card.workGroupColor.g, card.workGroupColor.b,
                         chipArea.containsMouse || card.pickerOpen ? 0.24 : 0.14)
          border.width: 1
          border.color: Qt.rgba(card.workGroupColor.r, card.workGroupColor.g, card.workGroupColor.b, 0.55)
          Text {
            id: topicChipText
            anchors.centerIn: parent
            width: Math.min(implicitWidth, topicChip.width - Style.space(10))
            textFormat: Text.PlainText
            elide: Text.ElideRight
            text: "● " + (card.work.topic || "")
            color: root.fg
            font.family: root.font
            font.pixelSize: Style.font.caption * 0.92
            Text {
              textFormat: Text.PlainText
              text: "●"
              color: card.workGroupColor
              font.family: root.font
              font.pixelSize: Style.font.caption * 0.92
            }
          }
          MouseArea {
            id: chipArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: function(mouse) {
              mouse.accepted = true
              root.cardGroupPickerId = card.pickerOpen ? "" : card.work.id
            }
          }
          PanelToolTip {
            visible: chipArea.containsMouse && !card.pickerOpen
            text: root.groupNameById(card.workGroup) + "\n" + root.tx("Put into group…")
            fontFamily: root.font
          }
        }
        BillingBadge {
          id: cardBadge
          kind: card.work.billing || ""
          plan: card.work.billing_plan || ""
        }
      }
      // Inline "Put into group…" picker (always pins the topic to the chosen group).
      Rectangle {
        visible: card.pickerOpen
        width: parent.width
        height: pickerCol.implicitHeight + Style.space(10)
        radius: root.corners.small
        color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.06)
        border.width: 1
        border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.18)
        MouseArea { anchors.fill: parent; onClicked: function(m) { m.accepted = true } }
        Column {
          id: pickerCol
          x: Style.space(8)
          y: Style.space(5)
          width: parent.width - Style.space(16)
          spacing: Style.space(4)
          Caption {
            width: parent.width
            text: root.tx("Always assign this topic to:")
            color: root.fg
            font.bold: true
          }
          Flow {
            width: parent.width
            spacing: Style.space(4)
            Repeater {
              model: root.topicGroups
              Button {
                required property var modelData
                readonly property bool selected: card.workGroup === modelData.id
                text: root.groupDisplayName(modelData)
                iconText: Model.groupIconGlyph(modelData.icon)
                bordered: true
                radius: root.corners.control
                fontSize: Style.font.caption
                iconSize: Style.font.caption
                foreground: selected ? Commons.Color.accent : modelData.color
                fontFamily: root.font
                onClicked: {
                  root.pinTopic(card.work.topic || "General", false, modelData.id)
                  root.cardGroupPickerId = ""
                }
              }
            }
            Button {
              text: root.tx("Unpin (use rules)")
              bordered: true
              radius: root.corners.control
              fontSize: Style.font.caption
              foreground: root.dim
              fontFamily: root.font
              onClicked: {
                root.pinTopic(card.work.topic || "General", false, null)
                root.cardGroupPickerId = ""
              }
            }
            Button {
              text: root.tx("Cancel")
              bordered: true
              radius: root.corners.control
              fontSize: Style.font.caption
              foreground: root.dim
              fontFamily: root.font
              onClicked: root.cardGroupPickerId = ""
            }
          }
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
        wrapMode: Text.WordWrap
        color: root.dim
        font.family: root.font
        font.pixelSize: Style.font.caption
      }
      // Developer mode: optional Git repository / branch / commit range & GitHub link
      Flow {
        visible: root.isDeveloper && (!!card.work.repo_name || Model.shortGitRange(card.work) !== "" || Model.safeRepoUrl(card.work.github_url) !== "")
        width: parent.width
        spacing: Style.space(6)
        Text {
          visible: !!card.work.repo_name || Model.shortGitRange(card.work) !== ""
          textFormat: Text.PlainText
          text: [
            card.work.repo_name ? (card.work.repo_name + (card.work.repo_branch ? "@" + card.work.repo_branch : "")) : "",
            Model.shortGitRange(card.work)
          ].filter(function(x) { return x !== "" }).join(" · ")
          color: root.dim
          font.family: root.font
          font.pixelSize: Style.font.caption * 0.92
        }
        Button {
          readonly property string safeUrl: Model.safeRepoUrl(card.work.github_url)
          visible: safeUrl !== ""
          text: root.t("gitOpenGithub")
          iconText: "\u{F02A4}"
          bordered: true
          radius: root.corners.control
          fontSize: Style.font.caption * 0.9
          iconSize: Style.font.caption * 0.9
          foreground: Commons.Color.accent
          fontFamily: root.font
          onClicked: Qt.openUrlExternally(safeUrl)
        }
      }
      // Expanded card actions: "Copy for another AI" handoff recap + finished Edit/Delete
      Column {
        visible: card.open
        width: parent.width
        spacing: Style.space(6)
        Row {
          spacing: Style.space(6)
          Button {
            text: root.handoffCopyFailedId === card.work.id
              ? root.t("copyFailed")
              : (root.handoffCopiedId === card.work.id ? root.t("copiedForAi") : root.t("copyForAi"))
            iconText: root.glyph(root.handoffCopiedId === card.work.id ? 0xF012C : 0xF018F)
            bordered: true
            radius: root.corners.control
            fontSize: Style.font.caption * 0.92
            iconSize: Style.font.caption * 0.92
            foreground: root.handoffCopyFailedId === card.work.id ? Commons.Color.urgent : root.fg
            fontFamily: root.font
            tooltipText: root.t("copyForAiTip")
            onClicked: root.copyForAi(card.work)
          }
          Button {
            visible: card.work.status === "done"
            text: root.t("editEntry")
            bordered: true
            radius: root.corners.control
            fontSize: Style.font.caption * 0.92
            foreground: root.fg
            fontFamily: root.font
            onClicked: root.startEditWork(card.work)
          }
          Button {
            visible: card.work.status === "done"
            text: root.t("deleteEntry")
            bordered: true
            radius: root.corners.control
            fontSize: Style.font.caption * 0.92
            foreground: Commons.Color.urgent
            fontFamily: root.font
            onClicked: root.confirmDeleteWork(card.work)
          }
        }
        Text {
          width: parent.width
          text: root.t("copyForAiClipboardNote")
          textFormat: Text.PlainText
          wrapMode: Text.WordWrap
          color: root.dim
          font.family: root.font
          font.pixelSize: Style.font.caption * 0.86
        }
        // Inline edit form for finished work
        Rectangle {
          visible: root.editingWorkId === card.work.id
          width: parent.width
          height: editWorkCol.implicitHeight + Style.space(12)
          radius: root.corners.small
          color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.06)
          border.width: 1
          border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.2)
          MouseArea { anchors.fill: parent; onClicked: function(m) { m.accepted = true } }
          Column {
            id: editWorkCol
            x: Style.space(8)
            y: Style.space(6)
            width: parent.width - Style.space(16)
            spacing: Style.space(5)
            Caption {
              visible: root.editingWorkLoading
              width: parent.width
              text: root.t("loading")
            }
            PlainTextField {
              width: parent.width
              enabled: !root.editingWorkLoading
              text: root.editingWorkTitle
              placeholder: root.t("quickLogTitlePh")
              maximumLength: 160
              onEdited: function(v) { root.editingWorkTitle = v }
            }
            PlainTextField {
              width: parent.width
              enabled: !root.editingWorkLoading
              text: root.editingWorkSummary
              placeholder: root.t("quickLogSummaryPh")
              maximumLength: 2000
              onEdited: function(v) { root.editingWorkSummary = v }
            }
            Row {
              spacing: Style.space(6)
              Button {
                text: root.t("saveChanges")
                enabled: !root.editingWorkLoading
                bordered: true
                radius: root.corners.control
                fontSize: Style.font.caption
                foreground: Commons.Color.accent
                fontFamily: root.font
                onClicked: root.submitEditWork()
              }
              Button {
                text: root.tx("Cancel")
                bordered: true
                radius: root.corners.control
                fontSize: Style.font.caption
                foreground: root.dim
                fontFamily: root.font
                onClicked: root.editingWorkId = ""
              }
            }
          }
        }
        // Inline delete confirm for finished work
        Row {
          visible: root.deletingWorkId === card.work.id
          spacing: Style.space(6)
          Caption {
            anchors.verticalCenter: parent.verticalCenter
            text: root.t("deleteEntryConfirm")
            color: Commons.Color.urgent
          }
          Button {
            text: root.t("deleteEntryYes")
            bordered: true
            radius: root.corners.control
            fontSize: Style.font.caption
            foreground: Commons.Color.urgent
            fontFamily: root.font
            onClicked: root.submitDeleteWork()
          }
          Button {
            text: root.tx("Cancel")
            bordered: true
            radius: root.corners.control
            fontSize: Style.font.caption
            foreground: root.dim
            fontFamily: root.font
            onClicked: root.deletingWorkId = ""
          }
        }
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

  // Collapsible card summarizing a cluster of tasks sharing a topic family
  // (e.g. "Maprisma" grouping "Maprisma Settings", "Maprisma Screenshot", ...).
  component TopicGroupCard: Rectangle {
    id: groupCard
    property var cluster: ({})
    property string expandKey: ""
    property bool twoColumns: false
    property bool compact: false
    property real rowGap: Style.space(8)
    readonly property bool isOpen: root.expanded[groupCard.expandKey] === true
    readonly property color gColor: root.groupColor(groupCard.cluster.group)
    readonly property var subTopics: groupCard.cluster.subTopics || []
    readonly property var previewSubs: groupCard.subTopics.length > 1 ? groupCard.subTopics.slice(0, 3) : []
    readonly property int extraSubs: groupCard.subTopics.length > 3 ? groupCard.subTopics.length - 3 : 0
    readonly property var agentsList: groupCard.cluster.agents || []

    function shortSub(sub) {
      var label = String(groupCard.cluster.label || "")
      var prefix = label + " "
      if (sub.length > prefix.length && sub.toLowerCase().indexOf(prefix.toLowerCase()) === 0)
        return sub.slice(prefix.length).trim()
      return sub
    }

    implicitHeight: groupCol.implicitHeight
    height: implicitHeight
    radius: root.corners.radius
    color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, headerMouse.containsMouse ? 0.08 : 0.05)
    border.width: 1
    border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)

    Column {
      id: groupCol
      width: parent.width

      Item {
        id: headerBox
        width: parent.width
        implicitHeight: headerInner.implicitHeight + Style.space(18)
        height: implicitHeight

        Column {
          id: headerInner
          x: Style.space(12)
          y: Style.space(9)
          width: parent.width - Style.space(24)
          spacing: Style.space(5)

          Item {
            width: parent.width
            height: Math.max(clusterTitle.implicitHeight, rightMeta.implicitHeight)

            Row {
              anchors.left: parent.left
              anchors.right: rightMeta.left
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(7)

              Rectangle {
                width: Style.space(8)
                height: Style.space(8)
                radius: width / 2
                anchors.verticalCenter: parent.verticalCenter
                color: groupCard.gColor
              }
              Text {
                id: clusterTitle
                width: Math.max(0, parent.width - Style.space(15))
                textFormat: Text.PlainText
                text: String(groupCard.cluster.label || "")
                elide: Text.ElideRight
                color: root.fg
                font.family: root.font
                font.pixelSize: Style.font.bodySmall
                font.bold: true
              }
            }

            Row {
              id: rightMeta
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(8)

              Rectangle {
                radius: height / 2
                color: Qt.rgba(groupCard.gColor.r, groupCard.gColor.g, groupCard.gColor.b, 0.2)
                implicitWidth: countTxt.implicitWidth + Style.space(12)
                implicitHeight: countTxt.implicitHeight + Style.space(4)
                anchors.verticalCenter: parent.verticalCenter
                Text {
                  id: countTxt
                  anchors.centerIn: parent
                  textFormat: Text.PlainText
                  text: root.tn("worksN", groupCard.cluster.totalWorks || 0)
                  color: root.fg
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                  font.bold: true
                }
              }

              Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: root.durationText(groupCard.cluster.totalSeconds || 0)
                color: root.dim
                font.family: root.font
                font.pixelSize: Style.font.caption
              }

              Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: groupCard.isOpen ? "▾" : "▸"
                color: root.dim
                font.family: root.font
                font.pixelSize: Style.font.bodySmall
              }
            }
          }

          Flow {
            visible: groupCard.previewSubs.length > 0 || groupCard.agentsList.length > 0
            width: parent.width
            spacing: Style.space(6)
            Repeater {
              model: groupCard.previewSubs
              Rectangle {
                required property var modelData
                radius: Style.space(5)
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08)
                implicitWidth: subTxt.implicitWidth + Style.space(10)
                implicitHeight: subTxt.implicitHeight + Style.space(3)
                Text {
                  id: subTxt
                  anchors.centerIn: parent
                  textFormat: Text.PlainText
                  text: groupCard.shortSub(String(modelData || ""))
                  color: root.dim
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                }
              }
            }
            Text {
              visible: groupCard.extraSubs > 0
              textFormat: Text.PlainText
              text: "+" + groupCard.extraSubs
              color: root.dim
              font.family: root.font
              font.pixelSize: Style.font.caption
            }
            Row {
              visible: groupCard.agentsList.length > 0
              spacing: Style.space(4)
              height: Style.font.caption + Style.space(3)
              Repeater {
                model: groupCard.agentsList
                Rectangle {
                  required property var modelData
                  width: Style.space(7)
                  height: Style.space(7)
                  radius: width / 2
                  anchors.verticalCenter: parent.verticalCenter
                  color: Model.agentColor(modelData)
                }
              }
            }
          }
        }

        MouseArea {
          id: headerMouse
          anchors.fill: parent
          hoverEnabled: true
          cursorShape: Qt.PointingHandCursor
          onClicked: root.toggleExpanded(groupCard.expandKey)
        }
      }

      Rectangle {
        visible: groupCard.isOpen
        width: parent.width
        height: 1
        color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.1)
      }

      Item {
        visible: groupCard.isOpen
        width: parent.width
        implicitHeight: visible ? nestedGrid.implicitHeight + Style.space(18) : 0
        height: implicitHeight
        WorkGrid {
          id: nestedGrid
          x: Style.space(10)
          y: Style.space(9)
          width: parent.width - Style.space(20)
          twoColumns: groupCard.twoColumns
          compact: groupCard.compact
          rowGap: groupCard.rowGap
          works: groupCard.isOpen ? (groupCard.cluster.works || []) : []
        }
      }
    }
  }

  // Groups works into full-width collapsed TopicGroupCards (for >= 2 tasks)
  // and 1/2-column WorkGrids for consecutive singletons.
  component GroupedWorkList: Column {
    id: groupedList
    property var works: []
    property string scopeKey: ""
    property bool preserveOrder: false
    property bool twoColumns: false
    property bool compact: false
    property real rowGap: Style.space(8)
    readonly property var segments: {
      var clusters = Model.groupWorksByTopicCluster(groupedList.works || [], [], groupedList.preserveOrder)
      var out = []
      var singletons = []
      function flush() {
        if (singletons.length === 0) return
        out.push({ kind: "singletons", works: singletons.slice() })
        singletons = []
      }
      for (var i = 0; i < clusters.length; i++) {
        var c = clusters[i]
        if (c.totalWorks === 1) {
          singletons.push(c.works[0])
        } else {
          flush()
          out.push({ kind: "cluster", cluster: c })
        }
      }
      flush()
      return out
    }
    spacing: groupedList.rowGap
    Repeater {
      model: groupedList.segments
      Item {
        id: segWrap
        required property var modelData
        width: groupedList ? groupedList.width : 0
        implicitHeight: segWrap.modelData.kind === "cluster" ? groupItem.implicitHeight : singleGrid.implicitHeight
        height: implicitHeight
        TopicGroupCard {
          id: groupItem
          visible: segWrap.modelData.kind === "cluster"
          width: parent.width
          cluster: segWrap.modelData.kind === "cluster" ? segWrap.modelData.cluster : ({})
          expandKey: segWrap.modelData.kind === "cluster"
            ? ("cluster:" + groupedList.scopeKey + "::" + segWrap.modelData.cluster.id) : ""
          twoColumns: groupedList.twoColumns
          compact: groupedList.compact
          rowGap: groupedList.rowGap
        }
        WorkGrid {
          id: singleGrid
          visible: segWrap.modelData.kind === "singletons"
          width: parent.width
          twoColumns: groupedList.twoColumns
          compact: groupedList.compact
          rowGap: groupedList.rowGap
          works: segWrap.modelData.kind === "singletons" ? segWrap.modelData.works : []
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
    property var clusterWorks: timeline.works
    property string day: ""
    property real nowMs: 0
    property bool wideMode: false
    property string expandScope: ""
    // Hidden pages build no blocks (a live resize would rebuild them all).
    readonly property var blocks: timeline.visible ? Model.dayBlocks(timeline.works, timeline.day, timeline.nowMs, timeline.wideMode) : []
    readonly property var ticks: timeline.visible ? Model.dayTickFractions(timeline.day) : []
    property var overlapList: []
    readonly property int lanes: timeline.blocks.length > 0 ? timeline.blocks[0].lanes : 1
    readonly property real barHeight: !timeline.wideMode ? Style.space(10) : (timeline.lanes > 1 ? Style.space(28) : Style.space(22))
    implicitHeight: track.height + tickRow.height + (overlapChooser.visible ? overlapChooser.height + Style.space(4) : 0) + Style.space(2)
    height: implicitHeight
    Rectangle {
      id: track
      width: timeline.width
      height: timeline.barHeight
      radius: Math.min(root.corners.small, height / 2)
      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.08)
      Repeater {
        model: timeline.wideMode ? timeline.ticks.slice(1, -1) : []
        Rectangle {
          required property var modelData
          x: track ? Math.round(track.width * modelData.fraction) : 0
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
          border.width: block.modelData.overflowed ? 1 : 0
          border.color: root.fg
          opacity: blockMouse.containsMouse ? 1 : 0.85
          clip: true
          Text {
            visible: timeline.wideMode && block.width >= Style.space(56) && block.height >= implicitHeight
            anchors.verticalCenter: parent.verticalCenter
            x: Style.space(4)
            width: block.width - Style.space(8)
            textFormat: Text.PlainText
            text: (block.modelData.overflowed ? "+ " : "") + (block.modelData.work.title || block.modelData.work.topic || root.t("untitled"))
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
            onClicked: {
              if (!timeline.wideMode) return
              var hits = timeline.blocks.filter(function(other) {
                return other.rawFrom < block.modelData.rawTo && other.rawTo > block.modelData.rawFrom
              })
              if (hits.length > 1) {
                timeline.overlapList = hits.map(function(h) { return h.work })
              } else if (block.modelData.work.id) {
                timeline.overlapList = []
                root.expandWorkInScope(timeline.expandScope, timeline.clusterWorks, block.modelData.work.id)
              }
            }
          }
          PanelToolTip {
            visible: blockMouse.containsMouse
            text: root.spanText(block.modelData.work) + "  " + (block.modelData.work.title || root.t("untitled"))
              + "\n" + (block.modelData.work.agent || root.t("unknownAgent")) + " · " + root.durationText(block.modelData.work.active_seconds)
              + (block.modelData.work.started_at && Model.localDay(new Date(block.modelData.work.started_at)) !== timeline.day ? ("\n" + root.t("continuedFromPrevDay")) : "")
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
        model: timeline.ticks
        Text {
          required property var modelData
          x: tickRow ? Math.max(0, Math.min(tickRow.width - implicitWidth, tickRow.width * modelData.fraction - implicitWidth / 2)) : 0
          textFormat: Text.PlainText
          text: String(modelData.hour)
          color: root.dim
          font.family: root.font
          font.pixelSize: Style.font.caption * 0.85
        }
      }
    }
    Flow {
      id: overlapChooser
      visible: timeline.overlapList.length > 1
      anchors.top: tickRow.bottom
      anchors.topMargin: Style.space(2)
      width: timeline.width
      spacing: Style.space(4)
      Repeater {
        model: timeline.overlapList
        Button {
          required property var modelData
          text: (modelData.title || root.t("untitled")) + " (" + root.spanText(modelData) + ")"
          bordered: true
          radius: root.corners.control
          fontSize: Style.font.caption * 0.85
          foreground: root.fg
          fontFamily: root.font
          onClicked: {
            var targetId = modelData.id
            timeline.overlapList = []
            var startDay = modelData.started_at ? Model.localDay(new Date(modelData.started_at)) : ""
            if (startDay && startDay !== timeline.day) root.drillIntoDay(startDay)
            else if (targetId) root.expandWorkInScope(timeline.expandScope, timeline.clusterWorks, targetId)
          }
        }
      }
      Button {
        text: "✕"
        bordered: true
        radius: root.corners.control
        fontSize: Style.font.caption * 0.85
        foreground: root.dim
        fontFamily: root.font
        onClicked: timeline.overlapList = []
      }
    }
  }

  // Copy as text, Save Markdown and Export CSV (History: at the bottom, or in the filter line when wide).
  component HistoryActions: Row {
    spacing: Style.space(8)
    Button {
      text: root.historyCopyFailed ? root.t("copyFailed") : (root.historyCopied ? root.t("copied") : root.t("copyText"))
      iconText: root.glyph(root.historyCopied ? 0xF012C : 0xF018F)
      bordered: true
      radius: root.corners.control
      foreground: root.historyCopyFailed ? Commons.Color.urgent : root.fg
      fontFamily: root.font
      enabled: root.historyData.length > 0 && !root.historyStale && !root.historyLoading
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
      onClicked: root.saveHistory("markdown")
    }
    Button {
      visible: root.isDeveloper
      text: root.tx("Export CSV")
      iconText: "\u{F0219}"
      bordered: true
      radius: root.corners.control
      foreground: root.fg
      fontFamily: root.font
      tooltipText: root.tx("Save the current view as a CSV spreadsheet")
      onClicked: root.saveHistory("csv")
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
        title: "AI Journal"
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
            // The move grip (the panel only): drag it, or the header's empty
            // parts, to move the panel; the place is saved when it is let go.
            Item {
              id: moveGrip
              visible: root.movable
              x: 0
              y: gearButton.y
              height: gearButton.height
              width: Math.round(gearButton.height * 0.75)
              Text {
                anchors.centerIn: parent
                textFormat: Text.PlainText
                text: "\u283F"
                color: gripMove.containsMouse || root.moving ? Commons.Color.accent : root.dim
                font.family: root.font
                font.pixelSize: Style.font.body
              }
              MoveArea { id: gripMove; anchors.fill: parent }
              PanelToolTip {
                visible: gripMove.containsMouse && !root.moving
                text: root.t("moveTip")
                fontFamily: root.font
              }
            }
            // Open in window (the panel only): the panel closes, the window opens.
            Button {
              id: popOutButton
              visible: root.popOutAvailable
              x: moveGrip.visible ? moveGrip.width + Style.space(6) : 0
              y: gearButton.y
              height: gearButton.height
              width: height
              iconText: "\u{F03CC}"
              bordered: true
              radius: root.corners.control
              iconSize: Style.font.body
              horizontalPadding: Style.space(4)
              verticalPadding: Style.space(1)
              foreground: root.fg
              fontFamily: root.font
              tooltipText: root.t("openWindow")
              onClicked: root.popOutRequested()
            }
            Button {
              id: helpButton
              x: popOutButton.visible ? popOutButton.x + popOutButton.width + Style.space(6)
                : (moveGrip.visible ? moveGrip.width + Style.space(6) : 0)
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
        // The header's empty parts move the panel (below the hero's buttons,
        // which take their own clicks).
        MoveArea { anchors.fill: parent; z: -1 }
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
                      root.t("helpTopics"), root.t("helpReadBack")]
            }
            HelpSection {
              title: root.t("helpNumbersTitle")
              lines: [root.t("helpNumbers1"), root.t("helpNumbers2"), root.t("helpNumbers3"), root.t("helpNumbers4")]
            }
            HelpSection {
              title: root.tx("Analyze: covered agents & what is scanned")
              lines: [
                root.tx("Analyze inspects your assistant setup read-only (never runs skill scripts or starts MCP servers; env values, HTTP headers, and URL credentials are excluded from the summary). Symlinks to user-owned files on data drives are followed when all parent folders are trusted; system paths and files writable by other accounts are skipped."),
                root.tx("• Claude Code — Rules (~/.claude/CLAUDE.md), Skills (~/.agents/skills, ~/.claude/skills), MCPs (~/.claude.json, JSON)."),
                root.tx("• Antigravity — Rules (~/.gemini/GEMINI.md), Skills (~/.agents/skills, ~/.gemini/config/skills, ~/.gemini/antigravity-cli/skills), MCPs (~/.gemini/config/mcp_config.json, JSON)."),
                root.tx("• Gemini CLI — Rules (~/.gemini/GEMINI.md), Skills (~/.agents/skills, ~/.gemini/skills), MCPs (~/.gemini/settings.json, JSON)."),
                root.tx("• Pi — Rules (~/.pi/agent/AGENTS.md), Skills (~/.agents/skills, ~/.pi/agent/skills), MCPs (~/.pi/agent/mcp.json, JSON)."),
                root.tx("• Codex — Rules (~/.codex/AGENTS.md), Skills (~/.agents/skills, ~/.codex/skills), MCPs (~/.codex/config.toml, TOML)."),
                root.tx("• OpenCode — Rules (~/.config/opencode/AGENTS.md), Skills (~/.agents/skills, ~/.config/opencode/skills), MCPs (~/.config/opencode/opencode.json, JSON)."),
                root.tx("• Copilot CLI — Rules (~/.copilot/copilot-instructions.md), Skills (~/.agents/skills, ~/.copilot/skills), MCPs (~/.copilot/mcp-config.json, JSON)."),
                root.tx("• LM Studio — Skills (~/.agents/skills), MCPs (~/.lmstudio/mcp.json, JSON). No global rule file."),
                root.tx("• Cursor & Windsurf — Skills (~/.cursor/skills, ~/.codeium/windsurf/skills), MCPs (~/.cursor/mcp.json, ~/.codeium/windsurf/mcp_config.json, JSON). No global rule file."),
                root.tx("• Goose — Rules (~/.config/goose/.goosehints), Skills (~/.agents/skills, ~/.config/goose/skills). MCPs in config.yaml are not scanned because this plugin uses Python's standard library only (no external YAML parser) for strict security."),
                root.tx("• Maprisma add-on agents (agent-*/agent.toml) — Rules (<data>/AGENTS.md), Skills (<data>/skills), and JSON or TOML MCP configs (YAML add-on configs are skipped for the same stdlib-only reason)."),
                root.tx("Not scanned and why: YAML MCP files (stdlib-only safety), symlinks into system directories or writable shared folders (security), disabled MCP entries, and files exceeding size caps (256 KiB rules/skills, 1 MiB configs, 8 MiB ~/.claude.json).")
              ]
            }
          }
          Column {
            width: root.wide ? Math.max(0, Math.floor((root.pageWidth - root.colGap * 2) / 2)) : root.pageWidth
            spacing: Style.space(14)
            HelpSection {
              title: root.t("helpReadTitle")
              lines: [root.t("helpReadMap"), root.t("helpReadToday"),
                      root.tx("History: earlier days. Pick a time span, a group, a topic or an agent. The bar under each day shows when the work happened, one colour per agent. Copy as text copies the list shown here. Save (Markdown) and Export CSV both write the filtered view (range, group, topic and agent) to a file in ~/Documents/AI Monitor."),
                      root.t("helpReadStats"),
                      root.tx("Analyze: read-only overview of your Rules, Skills, and MCP tools, estimated startup context per installed assistant, and health tips. Click any card to inspect its headings or details."),
                      root.t("helpKeys"),
                      root.t("helpResize"), root.t("helpMove"), root.t("helpWindow")]
            }
            HelpSection {
              title: root.t("helpGroupsTitle")
              lines: [root.t("helpGroupsWhat"), root.t("helpGroupsManage"),
                      root.t("helpGroupsSort"), root.t("helpGroupsStats"),
                      root.t("helpGroupsExport")]
            }
            HelpSection {
              title: root.t("helpOffTitle")
              lines: [root.t("helpOff1"), root.t("helpOff2"), root.t("helpOff3")]
            }
            HelpSection {
              title: root.t("helpTroubleTitle")
              lines: [root.t("helpTrouble1"), root.t("helpTrouble2"), root.t("helpTrouble6"),
                      root.t("helpTrouble3"), root.t("helpTrouble4"), root.t("helpTrouble5")]
            }
            HelpSection {
              title: root.t("helpManualTitle")
              lines: [root.t("helpManual1"), root.t("helpManual2")]
            }
            HelpSection {
              title: root.t("helpTokensImpactTitle")
              lines: [
                root.t("helpTokens1"),
                root.t("helpTokens2"),
                root.t("helpImpact1"),
                root.t("helpImpact2")
              ]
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
          onOpened: root.dismissRequested()
        }
      }

      // ================================================================ settings
      Column {
        id: settingsPage
        visible: root.settingsOpen
        width: parent.width
        spacing: Style.space(12)

        SubHeader { title: root.t("settings"); onBack: { root.settingsOpen = false; root.confirmClear = false; root.confirmReadHistory = false } }

        // Wide: appearance left (language, corners, size), history and data right
        // (keep history, topics, assistants may read, clear all). Narrow keeps the old order, so Keep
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
                id: modeLabel
                anchors.verticalCenter: parent.verticalCenter
                width: root.settingsLabelWidth
                textFormat: Text.PlainText
                text: root.t("setMode")
                wrapMode: Text.WordWrap
                color: root.dim
                font.family: root.font
                font.pixelSize: Style.font.caption
              }
              Row {
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(6)
                Button {
                  text: root.t("modeEveryday")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption
                  foreground: !root.isDeveloper ? Commons.Color.accent : root.dim
                  fontFamily: root.font
                  onClicked: root.setUiMode("everyday")
                }
                Button {
                  text: root.t("modeDeveloper")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption
                  foreground: root.isDeveloper ? Commons.Color.accent : root.dim
                  fontFamily: root.font
                  onClicked: root.setUiMode("developer")
                }
              }
            }
            Caption {
              width: parent.width
              text: root.isDeveloper ? root.t("modeDeveloperHint") : root.t("modeEverydayHint")
            }

            // Developer-only opt-in Energy & Water scenario estimates toggle
            Row {
              visible: root.isDeveloper
              width: parent.width
              spacing: Style.space(10)
              Text {
                anchors.verticalCenter: parent.verticalCenter
                width: root.settingsLabelWidth
                textFormat: Text.PlainText
                text: root.t("impactToggleLabel")
                wrapMode: Text.WordWrap
                color: root.dim
                font.family: root.font
                font.pixelSize: Style.font.caption
              }
              ToggleSwitch {
                anchors.verticalCenter: parent.verticalCenter
                cursorRing: false
                rounded: root.corners.pill > 0
                foreground: root.fg
                checked: root.impactEnabled
                onToggled: root.send({ cmd: "impact_toggle", enabled: !root.impactEnabled }, { cmd: "impact_toggle" })
              }
            }
            Caption {
              visible: root.isDeveloper
              width: parent.width
              text: root.t("impactToggleHint")
            }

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

            // F12 screenshot shortcut (disabled by default, stored in shell.json).
            Column {
              width: parent.width
              spacing: Style.space(4)
              Row {
                width: parent.width
                spacing: Style.space(10)
                Text {
                  anchors.verticalCenter: parent.verticalCenter
                  width: root.settingsLabelWidth
                  textFormat: Text.PlainText
                  text: root.t("shotKey")
                  wrapMode: Text.WordWrap
                  color: root.dim
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                }
                ToggleSwitch {
                  anchors.verticalCenter: parent.verticalCenter
                  checked: root.screenshotKey
                  rounded: root.corners.pill > 0
                  cursorRing: false
                  foreground: root.fg
                  accent: Commons.Color.accent
                  onToggled: if (root.hostWidget && typeof root.hostWidget.setScreenshotKey === "function")
                    root.hostWidget.setScreenshotKey(!root.screenshotKey)
                }
              }
              Caption {
                x: root.settingsLabelWidth + Style.space(10)
                width: parent.width - x
                text: root.t("shotKeyHint", ["AI Journal"])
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
                  // Back under the bar icon (the panel's header drag moves it).
                  Button {
                    text: root.t("resetPosition")
                    iconText: "\u{F0450}"
                    bordered: true
                    radius: root.corners.control
                    foreground: root.fg
                    fontFamily: root.font
                    fontSize: Style.font.caption
                    iconSize: Style.font.caption
                    enabled: root.panelMoved
                    onClicked: if (root.hostWidget && typeof root.hostWidget.resetPanelPosition === "function") root.hostWidget.resetPanelPosition()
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
              PlainTextField {
                visible: root.topicsInfo.length > 0
                x: root.settingsLabelWidth + Style.space(10)
                width: topicsSection.width - x
                text: root.topicSearch
                placeholder: root.t("topicsSearchPh")
                maximumLength: 80
                onEdited: function(v) { root.topicSearch = v }
              }
              Repeater {
                model: root.topicsInfo.filter(function(item) {
                  var q = root.topicSearch.trim().toLowerCase()
                  if (q === "") return true
                  return String(item.topic || "").toLowerCase().indexOf(q) >= 0
                })
                Column {
                  id: topicRow
                  required property var modelData
                  readonly property bool confirming: root.topicConfirmKey === topicRow.modelData.id
                  readonly property var gInfo: root.topicGroupMap[topicRow.modelData.id] || ({ group: "uncategorised", color: Model.UNCATEGORISED_COLOR, pinned: false })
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
                      text: "● " + (topicRow.modelData.works > 0
                        ? topicRow.modelData.topic + " · " + root.tn("worksN", topicRow.modelData.works)
                        : topicRow.modelData.topic)
                      color: topicRow.modelData.muted ? root.dim : root.fg
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      Text {
                        textFormat: Text.PlainText
                        text: "●"
                        color: topicRow.gInfo.color || Model.UNCATEGORISED_COLOR
                        font.family: root.font
                        font.pixelSize: Style.font.caption
                      }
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
                  Row {
                    spacing: Style.space(6)
                    Text {
                      anchors.verticalCenter: parent.verticalCenter
                      textFormat: Text.PlainText
                      text: root.tx("Group") + ":"
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption * 0.92
                    }
                    CompactDropdown {
                      id: topicGroupPicker
                      anchors.verticalCenter: parent.verticalCenter
                      width: Math.min(fitWidth, Math.max(Style.space(120), topicRow.width - Style.space(60)))
                      fontSize: Style.font.caption * 0.92
                      rowHeight: Style.font.caption + Style.space(8)
                      popupRowHeight: Style.font.caption + Style.space(10)
                      controlRadius: root.corners.control
                      popupRadius: root.corners.radius
                      showLabel: false
                      fontFamily: root.font
                      options: root.topicAssignOptions()
                      value: topicRow.gInfo.group || "uncategorised"
                      onChanged: function(picked) {
                        root.pinTopic(topicRow.modelData.id, true, picked)
                        topicGroupPicker.value = Qt.binding(function() { return topicRow.gInfo.group || "uncategorised" })
                      }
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

            // Topic groups (shared config.json "topic_groups"): order = display and rule priority.
            Column {
              id: topicGroupsSection
              width: parent.width
              spacing: Style.space(8)
              Row {
                spacing: Style.space(10)
                Text {
                  width: root.settingsLabelWidth
                  textFormat: Text.PlainText
                  text: root.tx("Topic groups")
                  wrapMode: Text.WordWrap
                  color: root.dim
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                }
                Caption {
                  width: topicGroupsSection.width - root.settingsLabelWidth - Style.space(10)
                  text: root.tx("Group topics by pinning them or matching rules. Order sets priority.")
                }
              }

              Flow {
                x: root.settingsLabelWidth + Style.space(10)
                width: topicGroupsSection.width - x
                spacing: Style.space(6)
                Button {
                  text: root.tx("Add group")
                  iconText: "\u{F0415}"
                  bordered: true
                  radius: root.corners.control
                  foreground: root.fg
                  fontFamily: root.font
                  fontSize: Style.font.caption
                  iconSize: Style.font.caption
                  enabled: root.topicGroups.length < 32
                  onClicked: root.openAddGroup()
                }
                Button {
                  text: root.confirmResetGroups ? root.tx("Really reset?") : root.tx("Reset to default grouping")
                  iconText: "\u{F0450}"
                  bordered: true
                  radius: root.corners.control
                  foreground: root.confirmResetGroups ? Commons.Color.urgent : root.fg
                  fontFamily: root.font
                  fontSize: Style.font.caption
                  iconSize: Style.font.caption
                  enabled: root.topicGroupsCustom
                  onClicked: root.resetTopicGroups()
                }
              }
              Caption {
                visible: root.confirmResetGroups
                x: root.settingsLabelWidth + Style.space(10)
                width: topicGroupsSection.width - x
                text: root.tx("Own groups, colours, pinned topics and rules will be removed; the default groups and rules come back.")
                color: Commons.Color.urgent
              }

              // Inline "Add group" form
              Rectangle {
                visible: root.addingGroup
                x: root.settingsLabelWidth + Style.space(10)
                width: topicGroupsSection.width - x
                height: addGroupCol.implicitHeight + Style.space(14)
                radius: root.corners.radius
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)
                border.width: 1
                border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.18)
                Column {
                  id: addGroupCol
                  x: Style.space(10)
                  y: Style.space(7)
                  width: parent.width - Style.space(20)
                  spacing: Style.space(6)
                  PlainTextField {
                    width: parent.width
                    text: root.newGroupName
                    placeholder: root.tx("Group name")
                    maximumLength: 40
                    onEdited: function(v) { root.newGroupName = v }
                    onAccepted: root.submitAddGroup()
                  }
                  Caption { width: parent.width; text: root.tx("Colour") }
                  Flow {
                    width: parent.width
                    spacing: Style.space(6)
                    Repeater {
                      model: Model.GROUP_PALETTE
                      Rectangle {
                        required property var modelData
                        width: Style.space(18)
                        height: width
                        radius: width / 2
                        color: modelData
                        border.width: root.newGroupColor === modelData ? Style.space(2) : 1
                        border.color: root.newGroupColor === modelData ? root.fg : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.3)
                        MouseArea {
                          anchors.fill: parent
                          cursorShape: Qt.PointingHandCursor
                          onClicked: root.newGroupColor = modelData
                        }
                      }
                    }
                  }
                  Caption { width: parent.width; text: root.tx("Symbol") }
                  Flow {
                    width: parent.width
                    spacing: Style.space(4)
                    Repeater {
                      model: Model.GROUP_ICONS
                      Rectangle {
                        required property var modelData
                        width: Style.space(24)
                        height: Style.space(22)
                        radius: root.corners.control
                        color: root.newGroupIcon === modelData ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.22) : "transparent"
                        border.width: 1
                        border.color: root.newGroupIcon === modelData ? Commons.Color.accent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.16)
                        Text {
                          anchors.centerIn: parent
                          textFormat: Text.PlainText
                          text: Model.groupIconGlyph(modelData)
                          color: root.newGroupIcon === modelData ? Commons.Color.accent : root.fg
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        MouseArea {
                          anchors.fill: parent
                          cursorShape: Qt.PointingHandCursor
                          onClicked: root.newGroupIcon = modelData
                        }
                      }
                    }
                  }
                  Row {
                    spacing: Style.space(6)
                    Button {
                      text: root.tx("Save")
                      bordered: true
                      radius: root.corners.control
                      foreground: root.fg
                      fontFamily: root.font
                      fontSize: Style.font.caption
                      enabled: root.newGroupName.trim() !== ""
                      onClicked: root.submitAddGroup()
                    }
                    Button {
                      text: root.tx("Cancel")
                      bordered: true
                      radius: root.corners.control
                      foreground: root.dim
                      fontFamily: root.font
                      fontSize: Style.font.caption
                      onClicked: root.addingGroup = false
                    }
                  }
                }
              }

              Caption {
                visible: root.topicGroups.length === 0
                x: root.settingsLabelWidth + Style.space(10)
                width: topicGroupsSection.width - x
                text: root.tx("No topic groups configured.")
              }

              // List of groups with move, edit, delete, pinned topics, and rules
              Repeater {
                model: root.topicGroups
                Rectangle {
                  id: groupCard
                  required property var modelData
                  required property int index
                  readonly property bool isEditing: root.editingGroupId === groupCard.modelData.id
                  readonly property bool confirmingDelete: root.confirmDeleteGroupId === groupCard.modelData.id
                  readonly property var pinnedList: groupCard.modelData.topics || []
                  readonly property var ruleList: groupCard.modelData.rules || []
                  x: root.settingsLabelWidth + Style.space(10)
                  width: topicGroupsSection.width - x
                  height: groupCardCol.implicitHeight + Style.space(12)
                  radius: root.corners.radius
                  color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, groupCard.isEditing ? 0.06 : 0.03)
                  border.width: 1
                  border.color: groupCard.isEditing ? Commons.Color.accent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.14)

                  Column {
                    id: groupCardCol
                    x: Style.space(8)
                    y: Style.space(6)
                    width: parent.width - Style.space(16)
                    spacing: Style.space(6)

                    // Group header row
                    Item {
                      width: parent.width
                      height: Math.max(groupHeaderInfo.implicitHeight, groupHeaderBtns.implicitHeight)
                      Column {
                        id: groupHeaderInfo
                        anchors.left: parent.left
                        anchors.right: groupHeaderBtns.left
                        anchors.rightMargin: Style.space(6)
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: Style.space(1)
                        Text {
                          width: parent.width
                          textFormat: Text.PlainText
                          elide: Text.ElideRight
                          text: "● " + Model.groupIconGlyph(groupCard.modelData.icon) + " " + root.groupDisplayName(groupCard.modelData)
                          color: root.fg
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                          font.bold: true
                          Text {
                            textFormat: Text.PlainText
                            text: "●"
                            color: groupCard.modelData.color || Model.UNCATEGORISED_COLOR
                            font.family: root.font
                            font.pixelSize: Style.font.caption
                            font.bold: true
                          }
                        }
                        Caption {
                          width: parent.width
                          elide: Text.ElideRight
                          wrapMode: Text.NoWrap
                          text: root.tx("{0} pinned · {1} rules", [groupCard.pinnedList.length, groupCard.ruleList.length])
                        }
                      }
                      Row {
                        id: groupHeaderBtns
                        anchors.right: parent.right
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: Style.space(3)
                        Button {
                          text: "↑"
                          bordered: true
                          radius: root.corners.control
                          fontSize: Style.font.caption * 0.9
                          horizontalPadding: Style.space(5)
                          verticalPadding: Style.space(1)
                          foreground: root.fg
                          fontFamily: root.font
                          enabled: groupCard.index > 0
                          tooltipText: root.tx("Move up")
                          onClicked: root.moveGroup(groupCard.modelData.id, "up")
                        }
                        Button {
                          text: "↓"
                          bordered: true
                          radius: root.corners.control
                          fontSize: Style.font.caption * 0.9
                          horizontalPadding: Style.space(5)
                          verticalPadding: Style.space(1)
                          foreground: root.fg
                          fontFamily: root.font
                          enabled: groupCard.index < root.topicGroups.length - 1
                          tooltipText: root.tx("Move down")
                          onClicked: root.moveGroup(groupCard.modelData.id, "down")
                        }
                        Button {
                          text: groupCard.isEditing ? "▾" : "▸"
                          bordered: true
                          radius: root.corners.control
                          fontSize: Style.font.caption * 0.9
                          horizontalPadding: Style.space(6)
                          verticalPadding: Style.space(1)
                          foreground: groupCard.isEditing ? Commons.Color.accent : root.fg
                          fontFamily: root.font
                          tooltipText: root.tx("Edit")
                          onClicked: root.toggleEditGroup(groupCard.modelData)
                        }
                        Button {
                          iconText: "\u{F0A7A}"
                          bordered: true
                          radius: root.corners.control
                          iconSize: Style.font.caption * 0.95
                          horizontalPadding: Style.space(5)
                          verticalPadding: Style.space(1)
                          foreground: groupCard.confirmingDelete ? Commons.Color.urgent : root.fg
                          fontFamily: root.font
                          tooltipText: groupCard.confirmingDelete ? root.tx("Really delete?") : root.tx("Delete")
                          onClicked: root.deleteGroup(groupCard.modelData.id)
                        }
                      }
                    }

                    // Confirm delete banner
                    Row {
                      visible: groupCard.confirmingDelete
                      spacing: Style.space(6)
                      Button {
                        text: root.tx("Really delete?")
                        bordered: true
                        radius: root.corners.control
                        fontSize: Style.font.caption
                        foreground: Commons.Color.urgent
                        fontFamily: root.font
                        onClicked: root.deleteGroup(groupCard.modelData.id)
                      }
                      Button {
                        text: root.tx("Cancel")
                        bordered: true
                        radius: root.corners.control
                        fontSize: Style.font.caption
                        foreground: root.dim
                        fontFamily: root.font
                        onClicked: root.confirmDeleteGroupId = ""
                      }
                    }
                    Caption {
                      visible: groupCard.confirmingDelete
                      width: parent.width
                      text: root.tx("Its topics become Uncategorised.")
                      color: Commons.Color.urgent
                    }

                    // Expanded group editor (rename, colour, symbol, pinned topics, rules)
                    Column {
                      visible: groupCard.isEditing
                      width: parent.width
                      spacing: Style.space(8)

                      PanelSeparator { width: parent.width; foreground: root.fg }

                      // Rename
                      Row {
                        width: parent.width
                        spacing: Style.space(6)
                        PlainTextField {
                          width: Math.max(Style.space(80), parent.width - renameSaveBtn.width - Style.space(6))
                          text: root.editGroupName
                          placeholder: root.tx("Group name")
                          maximumLength: 40
                          onEdited: function(v) { root.editGroupName = v }
                          onAccepted: root.saveGroupRename(groupCard.modelData.id)
                        }
                        Button {
                          id: renameSaveBtn
                          text: root.tx("Save")
                          bordered: true
                          radius: root.corners.control
                          fontSize: Style.font.caption
                          foreground: root.fg
                          fontFamily: root.font
                          onClicked: root.saveGroupRename(groupCard.modelData.id)
                        }
                      }

                      // Colour picker
                      Caption { width: parent.width; text: root.tx("Colour") }
                      Flow {
                        width: parent.width
                        spacing: Style.space(6)
                        Repeater {
                          model: Model.GROUP_PALETTE
                          Rectangle {
                            required property var modelData
                            width: Style.space(18)
                            height: width
                            radius: width / 2
                            color: modelData
                            border.width: groupCard.modelData.color === modelData ? Style.space(2) : 1
                            border.color: groupCard.modelData.color === modelData ? root.fg : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.3)
                            MouseArea {
                              anchors.fill: parent
                              cursorShape: Qt.PointingHandCursor
                              onClicked: root.setGroupColor(groupCard.modelData.id, modelData)
                            }
                          }
                        }
                      }

                      // Symbol picker
                      Caption { width: parent.width; text: root.tx("Symbol") }
                      Flow {
                        width: parent.width
                        spacing: Style.space(4)
                        Repeater {
                          model: Model.GROUP_ICONS
                          Rectangle {
                            required property var modelData
                            width: Style.space(24)
                            height: Style.space(22)
                            radius: root.corners.control
                            color: groupCard.modelData.icon === modelData ? Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.22) : "transparent"
                            border.width: 1
                            border.color: groupCard.modelData.icon === modelData ? Commons.Color.accent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.16)
                            Text {
                              anchors.centerIn: parent
                              textFormat: Text.PlainText
                              text: Model.groupIconGlyph(modelData)
                              color: groupCard.modelData.icon === modelData ? Commons.Color.accent : root.fg
                              font.family: root.font
                              font.pixelSize: Style.font.caption
                            }
                            MouseArea {
                              anchors.fill: parent
                              cursorShape: Qt.PointingHandCursor
                              onClicked: root.setGroupIcon(groupCard.modelData.id, modelData)
                            }
                          }
                        }
                      }

                      // Pinned topics
                      Caption { width: parent.width; text: root.tx("Pinned topics"); font.bold: true }
                      Caption {
                        visible: groupCard.pinnedList.length === 0
                        width: parent.width
                        text: root.tx("No pinned topics")
                      }
                      Flow {
                        visible: groupCard.pinnedList.length > 0
                        width: parent.width
                        spacing: Style.space(4)
                        Repeater {
                          model: groupCard.pinnedList
                          Button {
                            required property var modelData
                            text: modelData.key + " ×"
                            bordered: true
                            radius: root.corners.control
                            fontSize: Style.font.caption * 0.9
                            foreground: root.fg
                            fontFamily: root.font
                            tooltipText: root.tx("Remove")
                            onClicked: root.pinTopic(modelData.id, true, null)
                          }
                        }
                      }

                      // Rules
                      Item {
                        width: parent.width
                        height: Math.max(rulesHdr.implicitHeight, addRuleBtn.implicitHeight)
                        Caption {
                          id: rulesHdr
                          anchors.verticalCenter: parent.verticalCenter
                          text: root.tx("Rules")
                          font.bold: true
                        }
                        Button {
                          id: addRuleBtn
                          anchors.right: parent.right
                          text: root.tx("Add rule")
                          iconText: "\u{F0415}"
                          bordered: true
                          radius: root.corners.control
                          fontSize: Style.font.caption * 0.9
                          iconSize: Style.font.caption * 0.9
                          foreground: root.fg
                          fontFamily: root.font
                          enabled: groupCard.ruleList.length < 20
                          onClicked: root.startAddRule(groupCard.modelData.id)
                        }
                      }
                      Caption {
                        visible: groupCard.ruleList.length === 0 && root.addingRuleForGroup !== groupCard.modelData.id
                        width: parent.width
                        text: root.tx("No rules")
                      }
                      Repeater {
                        model: groupCard.ruleList
                        Item {
                          id: ruleItem
                          required property var modelData
                          required property int index
                          width: groupCardCol.width
                          height: Math.max(ruleDesc.implicitHeight, ruleBtns.implicitHeight)
                          Text {
                            id: ruleDesc
                            anchors.left: parent.left
                            anchors.right: ruleBtns.left
                            anchors.rightMargin: Style.space(6)
                            anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            text: root.ruleFieldLabel(ruleItem.modelData.field) + " · "
                              + root.ruleMatchLabel(ruleItem.modelData.match) + " · " + ruleItem.modelData.text
                            color: root.fg
                            font.family: root.font
                            font.pixelSize: Style.font.caption * 0.92
                          }
                          Row {
                            id: ruleBtns
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: Style.space(3)
                            Button {
                              text: root.tx("Edit")
                              bordered: true
                              radius: root.corners.control
                              fontSize: Style.font.caption * 0.85
                              horizontalPadding: Style.space(5)
                              verticalPadding: Style.space(1)
                              foreground: root.fg
                              fontFamily: root.font
                              onClicked: root.startEditRule(groupCard.modelData.id, ruleItem.index, ruleItem.modelData)
                            }
                            Button {
                              text: "×"
                              bordered: true
                              radius: root.corners.control
                              fontSize: Style.font.caption * 0.85
                              horizontalPadding: Style.space(5)
                              verticalPadding: Style.space(1)
                              foreground: root.dim
                              fontFamily: root.font
                              tooltipText: root.tx("Remove")
                              onClicked: root.deleteRule(groupCard.modelData.id, ruleItem.index)
                            }
                          }
                        }
                      }

                      // Inline add/edit rule form (with live regex validation)
                      Rectangle {
                        visible: root.addingRuleForGroup === groupCard.modelData.id
                        width: parent.width
                        height: ruleFormCol.implicitHeight + Style.space(10)
                        radius: root.corners.small
                        color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.05)
                        border.width: 1
                        border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.16)
                        Column {
                          id: ruleFormCol
                          x: Style.space(8)
                          y: Style.space(5)
                          width: parent.width - Style.space(16)
                          spacing: Style.space(5)
                          Flow {
                            width: parent.width
                            spacing: Style.space(6)
                            CompactDropdown {
                              id: ruleFieldPicker
                              width: fitWidth
                              fontSize: Style.font.caption * 0.92
                              rowHeight: Style.font.caption + Style.space(8)
                              popupRowHeight: Style.font.caption + Style.space(10)
                              controlRadius: root.corners.control
                              popupRadius: root.corners.radius
                              showLabel: false
                              fontFamily: root.font
                              options: [
                                { value: "topic", label: root.tx("Topic") },
                                { value: "title", label: root.tx("Title") },
                                { value: "agent", label: root.tx("Agent") }
                              ]
                              value: root.ruleDraftField
                              onChanged: function(v) {
                                root.ruleDraftField = v
                                ruleFieldPicker.value = Qt.binding(function() { return root.ruleDraftField })
                              }
                            }
                            CompactDropdown {
                              id: ruleMatchPicker
                              width: fitWidth
                              fontSize: Style.font.caption * 0.92
                              rowHeight: Style.font.caption + Style.space(8)
                              popupRowHeight: Style.font.caption + Style.space(10)
                              controlRadius: root.corners.control
                              popupRadius: root.corners.radius
                              showLabel: false
                              fontFamily: root.font
                              options: (root.isDeveloper || root.ruleDraftMatch === "regex")
                                ? [
                                    { value: "contains", label: root.tx("Contains") },
                                    { value: "is", label: root.tx("Equals") },
                                    { value: "regex", label: root.tx("Regex") }
                                  ]
                                : [
                                    { value: "contains", label: root.tx("Contains") },
                                    { value: "is", label: root.tx("Equals") }
                                  ]
                              value: root.ruleDraftMatch
                              onChanged: function(v) {
                                root.ruleDraftMatch = v
                                ruleMatchPicker.value = Qt.binding(function() { return root.ruleDraftMatch })
                              }
                            }
                          }
                          PlainTextField {
                            width: parent.width
                            text: root.ruleDraftText
                            placeholder: root.tx("Match text")
                            maximumLength: 160
                            onEdited: function(v) { root.ruleDraftText = v }
                            onAccepted: root.saveRule(groupCard.modelData.id)
                          }
                          Caption {
                            visible: root.ruleDraftError !== ""
                            width: parent.width
                            text: root.ruleDraftError
                            color: Commons.Color.urgent
                          }
                          Row {
                            spacing: Style.space(6)
                            Button {
                              text: root.tx("Save")
                              bordered: true
                              radius: root.corners.control
                              fontSize: Style.font.caption
                              foreground: root.fg
                              fontFamily: root.font
                              enabled: (root.ruleDraftMatch === "regex" ? root.ruleDraftText.length > 0 : Model.cleanRuleText(root.ruleDraftText) !== "") && root.ruleDraftError === ""
                              onClicked: root.saveRule(groupCard.modelData.id)
                            }
                            Button {
                              text: root.tx("Cancel")
                              bordered: true
                              radius: root.corners.control
                              fontSize: Style.font.caption
                              foreground: root.dim
                              fontFamily: root.font
                              onClicked: { root.addingRuleForGroup = ""; root.editingRuleIndex = -1; root.editingRuleOld = null }
                            }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }

            PanelSeparator { width: parent.width; foreground: root.fg }

            // Assistants may read the history: off = connected agents can only write
            // their own notes (the MCP server lists no read tools). On asks once more.
            Column {
              id: readHistorySection
              width: parent.width
              spacing: Style.space(6)
              Row {
                spacing: Style.space(10)
                Text {
                  anchors.verticalCenter: parent.verticalCenter
                  width: root.settingsLabelWidth
                  textFormat: Text.PlainText
                  text: root.t("readHistoryTitle")
                  wrapMode: Text.WordWrap
                  color: root.dim
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                }
                Text {
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  text: root.settingsInfo.agents_read_history === true ? root.t("readHistoryOn") : root.t("readHistoryOff")
                  color: root.dim
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                }
                ToggleSwitch {
                  anchors.verticalCenter: parent.verticalCenter
                  cursorRing: false
                  rounded: root.corners.pill > 0
                  foreground: root.fg
                  checked: root.settingsInfo.agents_read_history === true
                  onToggled: root.setReadHistory(root.settingsInfo.agents_read_history !== true)
                }
              }
              Caption {
                x: root.settingsLabelWidth + Style.space(10)
                width: readHistorySection.width - x
                text: root.t("readHistoryHint")
              }
              Button {
                visible: root.confirmReadHistory
                x: root.settingsLabelWidth + Style.space(10)
                text: root.t("readHistoryReally")
                iconText: "\u{F0208}"
                bordered: true
                radius: root.corners.control
                foreground: Commons.Color.urgent
                fontFamily: root.font
                fontSize: Style.font.caption
                iconSize: Style.font.caption
                onClicked: root.setReadHistory(true)
              }
              Caption {
                visible: root.confirmReadHistory
                x: root.settingsLabelWidth + Style.space(10)
                width: readHistorySection.width - x
                text: root.t("readHistoryConfirmHint")
                color: Commons.Color.urgent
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
            PageTab { label: root.t("tabAnalyze"); icon: 0xF0349; active: root.page === "analyze"; onActivated: root.setPage("analyze") }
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
            // Only what the header above does not already say: while something
            // runs the header shows the running work, so today's total and the
            // connected agents move here; otherwise the header shows both.
            // (The running count is always in the header.)
            SummaryChip {
              visible: root.activeWorks.length > 0
              label: root.tn("heroToday", root.doneToday.length)
                + (root.todaySeconds > 0 ? " · " + root.durationText(root.todaySeconds) : "")
              onActivated: root.setPage("today")
            }
            SummaryChip {
              visible: root.activeWorks.length > 0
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
          width: root.wide ? root.mapRowW : root.pageWidth
          anchors.horizontalCenter: parent.horizontalCenter
          columns: root.wide ? 2 : 1
          columnSpacing: root.colGap
          rowSpacing: Style.space(10)
          // Room below the tabs when a height is set; with an automatic height the
          // page height is never read (it follows the content: no binding loop).
          readonly property real freeHeight: root.fixedHeight
            ? scroller.height - mainView.y - mapPage.y - Style.space(4) : 0

          Column {
            id: mapLeft
            width: root.wide ? root.mapLeftW : root.pageWidth
            spacing: Style.space(10)

            // The map sizes tightly around the ring when height is automatic,
            // fills the free height (centering the ring vertically as well as
            // horizontally) in wide fixed-height windows, and shrinks smoothly
            // in small fixed-height narrow windows without forcing overflow.
            Item {
              id: mapArea
              FontMetrics {
                id: mapLabelFm
                font.family: root.font
                font.pixelSize: Style.font.caption
              }
              readonly property real labelH: Style.space(2) + Math.ceil(mapLabelFm.height)
              readonly property real minHeight: Style.space(300)
              readonly property real bannerReserve: mapBanner.visible ? mapBanner.height + mapLeft.spacing : 0
              readonly property real freeHeight: Math.max(0, mapPage.freeHeight - mapHint.height - mapLeft.spacing - bannerReserve)
              width: parent.width
              readonly property var fitGeometry: Model.mapGeometry(width, 0, Style.effectiveSpacingScale, mapArea.labelH, true)
              height: root.fixedHeight
                ? (root.wide
                   ? Math.max(minHeight, freeHeight)
                   : Math.max(Math.min(minHeight, Math.max(Style.space(220), freeHeight)), Math.min(fitGeometry.height, freeHeight)))
                : fitGeometry.height
              readonly property var geometry: (height < fitGeometry.height - 0.5 || (root.wide && root.fixedHeight))
                ? Model.mapGeometry(width, height, Style.effectiveSpacingScale, mapArea.labelH, false)
                : fitGeometry
              readonly property real cx: geometry.cx
              readonly property real cy: geometry.cy
              readonly property real hubR: geometry.hubR
              readonly property real nodeD: geometry.nodeD
              readonly property real ringR: geometry.ringR
              readonly property real reach: geometry.reach
              readonly property real labelWidth: geometry.labelW
              readonly property var points: Model.ring(root.agents.length, cx, cy, ringR)
              property bool dragging: false
              property bool overHub: false
              property bool overDisconnect: false

              // Subtle orbital ring guide behind the lines, nodes and hub.
              Rectangle {
                z: 0
                x: mapArea.cx - mapArea.ringR
                y: mapArea.cy - mapArea.ringR
                width: mapArea.ringR * 2
                height: width
                radius: mapArea.ringR
                color: "transparent"
                border.width: 1
                border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, mapArea.dragging ? 0.28 : 0.14)
              }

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
                  readonly property bool receiving: root.agentReceiving(modelData.id)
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
                      running: (slot.busy || slot.receiving) && root.active && root.page === "map" && !root.settingsOpen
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
                    // Small green dot while AI Journal is actively receiving data from this agent
                    Rectangle {
                      visible: slot.receiving
                      width: Style.space(9)
                      height: width
                      radius: width / 2
                      x: parent.width - width * 0.75
                      y: parent.height - height * 0.75
                      color: root.green
                      border.width: 1
                      border.color: Commons.Color.popups.background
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
                    text: "AI Journal"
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
              id: mapBanner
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
              readonly property bool capped: root.wide && root.fixedHeight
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
                        text: agentCard.agent ? agentCard.agent.label + "  ·  " + root.statusText(agentCard.agent)
                          + (root.agentReceiving(agentCard.agent.id) ? (" · " + root.t("receivingData")) : "") : ""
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
                      // Developer mode: per-agent token collection toggle
                      Row {
                        visible: root.isDeveloper && !!agentCard.agent
                        width: parent.width
                        spacing: Style.space(8)
                        Text {
                          anchors.verticalCenter: parent.verticalCenter
                          textFormat: Text.PlainText
                          text: root.t("tokenColLabel")
                          color: root.fg
                          font.family: root.font
                          font.pixelSize: Style.font.caption
                        }
                        ToggleSwitch {
                          anchors.verticalCenter: parent.verticalCenter
                          cursorRing: false
                          rounded: root.corners.pill > 0
                          foreground: root.fg
                          checked: agentCard.agent ? root.tokenCollectionEnabled(agentCard.agent.id) : true
                          onToggled: if (agentCard.agent) {
                            root.send({
                              cmd: "token_collection",
                              agent: agentCard.agent.id,
                              enabled: !root.tokenCollectionEnabled(agentCard.agent.id)
                            }, { cmd: "token_collection" })
                          }
                        }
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
            visible: root.workActionMessage !== ""
            width: parent.width
            text: root.workActionMessage
            color: root.workActionUrgent ? Commons.Color.urgent : root.green
          }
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
            clusterWorks: root.doneToday
            day: root.todayDay
            nowMs: root.minuteMs
            wideMode: true
            expandScope: "today"
          }

          // Friendly beginner welcome card when no assistant is connected yet
          Rectangle {
            visible: root.connectedCount === 0 && root.liveWorks.length === 0 && root.doneToday.length === 0
            width: parent.width
            height: welcomeCol.implicitHeight + Style.space(16)
            radius: root.corners.radius
            color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.09)
            border.width: 1
            border.color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.35)
            Column {
              id: welcomeCol
              x: Style.space(12)
              y: Style.space(8)
              width: parent.width - Style.space(24)
              spacing: Style.space(6)
              Text {
                width: parent.width
                textFormat: Text.PlainText
                text: root.t("welcomeTitle")
                wrapMode: Text.WordWrap
                color: root.fg
                font.family: root.font
                font.pixelSize: Style.font.bodySmall
                font.bold: true
              }
              Caption {
                width: parent.width
                text: root.t("welcomeBody")
                color: root.fg
              }
              Flow {
                width: parent.width
                spacing: Style.space(8)
                Button {
                  visible: root.agents.some(function(a) { return a.installed && !a.connected && a.mode === "auto" && !a.problem })
                  text: root.t("welcomeConnectAll")
                  iconText: "\u{F0337}"
                  bordered: true
                  radius: root.corners.control
                  foreground: Commons.Color.accent
                  fontFamily: root.font
                  onClicked: root.connectDetectedAgents()
                }
                Button {
                  text: root.t("welcomeOpenMap")
                  iconText: "\u{F1049}"
                  bordered: true
                  radius: root.corners.control
                  foreground: root.fg
                  fontFamily: root.font
                  onClicked: root.setPage("map")
                }
                Button {
                  text: root.t("quickLogBtn")
                  iconText: "\u{F0415}"
                  bordered: true
                  radius: root.corners.control
                  foreground: root.fg
                  fontFamily: root.font
                  onClicked: root.quickLogOpen = true
                }
              }
            }
          }

          // Bulk connect summary banner on Today (shows every assistant's result including partial failures)
          Rectangle {
            visible: root.bulkConnectResults.length > 0
            width: parent.width
            height: bulkCol.implicitHeight + Style.space(12)
            radius: root.corners.radius
            color: root.bulkConnectUrgent
              ? Qt.rgba(Commons.Color.urgent.r, Commons.Color.urgent.g, Commons.Color.urgent.b, 0.12)
              : Qt.rgba(root.green.r, root.green.g, root.green.b, 0.12)
            border.width: 1
            border.color: root.bulkConnectUrgent ? Commons.Color.urgent : root.green
            Column {
              id: bulkCol
              x: Style.space(10)
              y: Style.space(6)
              width: parent.width - Style.space(20)
              spacing: Style.space(4)
              Repeater {
                model: root.bulkConnectResults
                Caption {
                  required property string modelData
                  width: bulkCol.width
                  text: modelData
                  color: root.fg
                }
              }
              Button {
                text: root.t("dismiss")
                bordered: true
                radius: root.corners.control
                fontSize: Style.font.caption
                foreground: root.dim
                fontFamily: root.font
                onClicked: { root.bulkConnectResults = []; root.bulkConnectUrgent = false }
              }
            }
          }

          // Quick note bar + inline collapsible form (great for ChatGPT/Claude/Gemini web sessions)
          Row {
            width: parent.width
            spacing: Style.space(8)
            Button {
              text: root.quickLogOpen ? root.t("quickLogCancel") : root.t("quickLogBtn")
              iconText: root.glyph(root.quickLogOpen ? 0xF0156 : 0xF0415)
              bordered: true
              radius: root.corners.control
              fontSize: Style.font.caption
              iconSize: Style.font.caption
              foreground: root.fg
              fontFamily: root.font
              onClicked: { root.quickLogOpen = !root.quickLogOpen; root.quickLogMessage = "" }
            }
            Caption {
              anchors.verticalCenter: parent.verticalCenter
              visible: root.quickLogMessage !== ""
              text: root.quickLogMessage
              color: root.quickLogUrgent ? Commons.Color.urgent : root.green
            }
          }
          Rectangle {
            visible: root.quickLogOpen
            width: parent.width
            height: quickLogCol.implicitHeight + Style.space(16)
            radius: root.corners.radius
            color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.045)
            border.width: 1
            border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.18)
            Column {
              id: quickLogCol
              x: Style.space(10)
              y: Style.space(8)
              width: parent.width - Style.space(20)
              spacing: Style.space(6)
              Caption { width: parent.width; text: root.t("quickLogHint") }
              PlainTextField {
                width: parent.width
                text: root.quickLogTitle
                placeholder: root.t("quickLogTitlePh")
                maximumLength: 160
                onEdited: function(v) { root.quickLogTitle = v }
                onAccepted: root.submitQuickLog()
              }
              PlainTextField {
                width: parent.width
                text: root.quickLogSummary
                placeholder: root.t("quickLogSummaryPh")
                maximumLength: 500
                onEdited: function(v) { root.quickLogSummary = v }
              }
              Flow {
                width: parent.width
                spacing: Style.space(6)
                PlainTextField {
                  width: Math.max(Style.space(120), Math.floor((quickLogCol.width - Style.space(12)) * 0.4))
                  text: root.quickLogTopic
                  placeholder: root.t("quickLogTopicPh")
                  maximumLength: 60
                  onEdited: function(v) { root.quickLogTopic = v }
                }
                PlainTextField {
                  width: Math.max(Style.space(120), Math.floor((quickLogCol.width - Style.space(12)) * 0.4))
                  text: root.quickLogAgent
                  placeholder: root.t("quickLogAgentPh")
                  maximumLength: 80
                  onEdited: function(v) { root.quickLogAgent = v }
                }
                PlainTextField {
                  width: Style.space(70)
                  text: root.quickLogMinutes
                  placeholder: root.t("quickLogMins")
                  maximumLength: 4
                  onEdited: function(v) { root.quickLogMinutes = v }
                }
                PlainTextField {
                  width: Style.space(145)
                  text: root.quickLogEndedAt
                  placeholder: root.t("quickLogEndPh")
                  maximumLength: 16
                  onEdited: function(v) { root.quickLogEndedAt = v }
                }
              }
              Flow {
                visible: root.knownTopics.length > 0
                width: parent.width
                spacing: Style.space(4)
                Repeater {
                  model: root.knownTopics.slice(0, 8)
                  Button {
                    required property var modelData
                    text: modelData
                    bordered: true
                    radius: root.corners.pill > 0 ? root.corners.pill : root.corners.control
                    fontSize: Style.font.caption * 0.85
                    horizontalPadding: Style.space(6)
                    verticalPadding: Style.space(1)
                    foreground: root.quickLogTopic === modelData ? Commons.Color.accent : root.dim
                    fontFamily: root.font
                    onClicked: root.quickLogTopic = modelData
                  }
                }
              }
              Flow {
                visible: root.isDeveloper
                width: parent.width
                spacing: Style.space(6)
                PlainTextField {
                  width: Math.max(Style.space(130), Math.floor((quickLogCol.width - Style.space(6)) * 0.42))
                  text: root.quickLogRepo
                  placeholder: root.t("gitRepo")
                  maximumLength: 120
                  onEdited: function(v) { root.quickLogRepo = v }
                }
                PlainTextField {
                  width: Math.max(Style.space(150), Math.floor((quickLogCol.width - Style.space(6)) * 0.56))
                  text: root.quickLogGithubUrl
                  placeholder: "https://github.com/owner/repo"
                  maximumLength: 300
                  onEdited: function(v) { root.quickLogGithubUrl = v }
                }
              }
              Row {
                spacing: Style.space(8)
                Button {
                  text: root.t("quickLogSave")
                  iconText: "\u{F012C}"
                  bordered: true
                  radius: root.corners.control
                  foreground: Commons.Color.accent
                  fontFamily: root.font
                  enabled: !root.quickLogBusy && root.quickLogTitle.trim() !== ""
                  onClicked: root.submitQuickLog()
                }
                Button {
                  text: root.t("quickLogCancel")
                  bordered: true
                  radius: root.corners.control
                  foreground: root.dim
                  fontFamily: root.font
                  onClicked: root.quickLogOpen = false
                }
              }
            }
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
            visible: root.workActionMessage !== ""
            width: parent.width
            text: root.workActionMessage
            color: root.workActionUrgent ? Commons.Color.urgent : root.green
          }
          Caption {
            visible: root.doneToday.length === 0
            width: parent.width
            text: root.t("nothingFinished")
          }
          GroupedWorkList {
            visible: root.doneToday.length > 0
            width: todayPage.width
            scopeKey: "today"
            preserveOrder: true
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

          // Plain-text search across notes, topics, assistants (and repo names in Developer mode)
          Row {
            width: parent.width
            spacing: Style.space(6)
            PlainTextField {
              width: parent.width - (clearSearchBtn.visible ? clearSearchBtn.implicitWidth + Style.space(6) : 0)
              text: root.historyQuery
              placeholder: root.t("searchPlaceholder")
              maximumLength: 120
              onEdited: function(v) {
                root.historyQuery = v
                root.historyStale = true
                searchDebounce.restart()
              }
              onAccepted: {
                searchDebounce.stop()
                root.requestHistory()
              }
            }
            Button {
              id: clearSearchBtn
              visible: root.historyQuery !== ""
              text: "✕"
              bordered: true
              radius: root.corners.control
              fontSize: Style.font.caption
              foreground: root.dim
              fontFamily: root.font
              tooltipText: root.t("searchClear")
              onClicked: {
                root.historyQuery = ""
                searchDebounce.stop()
                root.requestHistory()
              }
            }
          }

          // Exact day filter pill (set when drilling down from a Stats day bar)
          Row {
            visible: root.historyDay !== ""
            spacing: Style.space(6)
            Caption {
              anchors.verticalCenter: parent.verticalCenter
              text: root.t("historyDayFilter", [root.historyDay])
              color: Commons.Color.accent
            }
            Button {
              text: "✕"
              bordered: true
              radius: root.corners.control
              fontSize: Style.font.caption * 0.85
              horizontalPadding: Style.space(6)
              verticalPadding: Style.space(1)
              foreground: root.dim
              fontFamily: root.font
              onClicked: {
                root.historyDay = ""
                root.requestHistory()
              }
            }
          }
          Caption {
            visible: root.workActionMessage !== ""
            width: parent.width
            text: root.workActionMessage
            color: root.workActionUrgent ? Commons.Color.urgent : root.green
          }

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
                id: groupPicker
                width: Math.min(fitWidth, Math.max(Style.space(150), historyPage.width * 0.3))
                fontSize: Style.font.caption
                rowHeight: Style.font.caption + Style.space(12)
                popupRowHeight: Style.font.caption + Style.space(14)
                controlRadius: root.corners.control
                popupRadius: root.corners.radius
                showLabel: false
                fontFamily: root.font
                options: root.groupFilterOptions()
                value: root.historyGroup === "" ? "*" : root.historyGroup
                onChanged: function(picked) {
                  root.historyGroup = picked === "*" ? "" : picked
                  groupPicker.value = Qt.binding(function() { return root.historyGroup === "" ? "*" : root.historyGroup })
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

          // Uncategorised banner + "Sort now" list
          Rectangle {
            visible: root.uncategorisedTopics.length > 0
            width: parent.width
            height: uncatCol.implicitHeight + Style.space(12)
            radius: root.corners.radius
            color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.045)
            border.width: 1
            border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.16)
            Column {
              id: uncatCol
              x: Style.space(10)
              y: Style.space(6)
              width: parent.width - Style.space(20)
              spacing: Style.space(6)
              Item {
                width: parent.width
                height: Math.max(uncatLabel.implicitHeight, sortNowBtn.implicitHeight)
                Text {
                  id: uncatLabel
                  anchors.left: parent.left
                  anchors.right: sortNowBtn.left
                  anchors.rightMargin: Style.space(8)
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  elide: Text.ElideRight
                  text: "● " + (root.uncategorisedTopics.length === 1
                    ? root.tx("1 topic uncategorised")
                    : root.tx("{0} topics uncategorised", [root.uncategorisedTopics.length]))
                  color: root.fg
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                  font.bold: true
                  Text {
                    textFormat: Text.PlainText
                    text: "●"
                    color: Model.UNCATEGORISED_COLOR
                    font.family: root.font
                    font.pixelSize: Style.font.caption
                    font.bold: true
                  }
                }
                Button {
                  id: sortNowBtn
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  text: root.sortNowOpen ? root.tx("Close") : root.tx("Sort now")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption
                  foreground: root.sortNowOpen ? root.dim : Commons.Color.accent
                  fontFamily: root.font
                  onClicked: root.sortNowOpen = !root.sortNowOpen
                }
              }
              Column {
                visible: root.sortNowOpen
                width: parent.width
                spacing: Style.space(6)
                PanelSeparator { width: parent.width; foreground: root.fg }
                Caption {
                  width: parent.width
                  text: root.tx("Sort uncategorised topics")
                  font.bold: true
                }
                Repeater {
                  model: root.sortNowOpen ? root.uncategorisedTopics : []
                  Item {
                    id: uncatRow
                    required property var modelData
                    width: uncatCol.width
                    height: Math.max(uncatTopicText.implicitHeight, uncatPicker.implicitHeight)
                    Column {
                      id: uncatTopicText
                      anchors.left: parent.left
                      anchors.right: uncatPicker.left
                      anchors.rightMargin: Style.space(8)
                      anchors.verticalCenter: parent.verticalCenter
                      spacing: Style.space(1)
                      Text {
                        width: parent.width
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        text: uncatRow.modelData.topic
                        color: root.fg
                        font.family: root.font
                        font.pixelSize: Style.font.caption
                        font.bold: true
                      }
                      Caption {
                        width: parent.width
                        elide: Text.ElideRight
                        wrapMode: Text.NoWrap
                        text: root.tn("worksN", uncatRow.modelData.works) + " · " + root.durationText(uncatRow.modelData.active_seconds)
                      }
                    }
                    CompactDropdown {
                      id: uncatPicker
                      anchors.right: parent.right
                      anchors.verticalCenter: parent.verticalCenter
                      width: Math.min(fitWidth, Math.max(Style.space(130), uncatCol.width * 0.48))
                      fontSize: Style.font.caption * 0.92
                      rowHeight: Style.font.caption + Style.space(8)
                      popupRowHeight: Style.font.caption + Style.space(10)
                      controlRadius: root.corners.control
                      popupRadius: root.corners.radius
                      showLabel: false
                      fontFamily: root.font
                      options: [{ value: "", label: root.tx("Choose group…") }].concat(
                        root.topicGroups.map(function(g) { return { value: g.id, label: root.groupDisplayName(g) } })
                      )
                      value: ""
                      onChanged: function(picked) {
                        if (picked !== "") root.pinTopic(uncatRow.modelData.id, true, picked)
                        uncatPicker.value = ""
                      }
                    }
                  }
                }
              }
            }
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
                works: dayBlock.modelData.timeline_works || dayBlock.works
                clusterWorks: dayBlock.works
                day: dayBlock.modelData.day
                nowMs: root.minuteMs
                wideMode: root.wide
                expandScope: dayBlock.modelData.day
              }

              GroupedWorkList {
                visible: dayBlock.works.length > 0
                width: dayBlock.width
                scopeKey: dayBlock.modelData.day
                twoColumns: root.wide
                compact: !root.wide
                rowGap: dayBlock.spacing
                works: dayBlock.works
              }
            }
          }

          Row {
            visible: root.historyHasMore || (root.historyTotalCount > root.historyShownCount && root.historyShownCount > 0)
            spacing: Style.space(8)
            Button {
              visible: root.historyHasMore
              text: root.t("loadMore")
              bordered: true
              radius: root.corners.control
              fontSize: Style.font.caption
              foreground: Commons.Color.accent
              fontFamily: root.font
              enabled: !root.historyLoading
              onClicked: root.requestHistory(true)
            }
            Caption {
              anchors.verticalCenter: parent.verticalCenter
              text: root.t("historyShowingCount", [root.historyShownCount, root.historyTotalCount])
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

          Flow {
            width: parent.width
            spacing: Style.space(8)
            Row {
              spacing: Style.space(6)
              PageTab { label: root.t("period7"); active: root.statsPeriod === "7d"; onActivated: root.setPeriod("7d") }
              PageTab { label: root.t("period30"); active: root.statsPeriod === "30d"; onActivated: root.setPeriod("30d") }
              PageTab { label: root.t("periodAll"); active: root.statsPeriod === "all"; onActivated: root.setPeriod("all") }
            }
            CompactDropdown {
              id: statsGroupPicker
              width: Math.min(fitWidth, Math.max(Style.space(150), statsPage.width * 0.4))
              fontSize: Style.font.caption
              rowHeight: Style.font.caption + Style.space(12)
              popupRowHeight: Style.font.caption + Style.space(14)
              controlRadius: root.corners.control
              popupRadius: root.corners.radius
              showLabel: false
              fontFamily: root.font
              options: root.groupFilterOptions()
              value: root.statsGroup === "" ? "*" : root.statsGroup
              onChanged: function(picked) {
                root.setStatsGroup(picked)
                statsGroupPicker.value = Qt.binding(function() { return root.statsGroup === "" ? "*" : root.statsGroup })
              }
            }
          }

          Caption {
            visible: root.statsLoading && (root.statsPeriod !== "7d" || root.statsGroup !== "") && root.statsData === null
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

          // Developer-only opt-in Energy & Water scenario estimates card
          Rectangle {
            id: impactCard
            visible: root.isDeveloper && root.impactEnabled && (statsPage.totals.works || 0) > 0
            readonly property var est: (impactCard.visible && root.impactFactors) ? Model.estimateImpact(statsPage.totals, root.impactFactors) : null
            width: parent.width
            height: impactCardCol.implicitHeight + Style.space(14)
            radius: root.corners.radius
            color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.04)
            border.width: 1
            border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.14)
            Column {
              id: impactCardCol
              x: Style.space(10)
              y: Style.space(7)
              width: parent.width - Style.space(20)
              spacing: Style.space(4)
              Item {
                width: parent.width
                height: Math.max(impTitle.implicitHeight, impSourcesBtn.implicitHeight)
                Text {
                  id: impTitle
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  text: root.t("impactCardTitle")
                  color: root.fg
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                  font.bold: true
                }
                Button {
                  id: impSourcesBtn
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  text: root.t("impactSourcesBtn")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption * 0.88
                  horizontalPadding: Style.space(6)
                  verticalPadding: Style.space(1)
                  foreground: Commons.Color.accent
                  fontFamily: root.font
                  onClicked: root.openImpactDialog()
                }
              }
              Caption {
                visible: impactCard.est === null
                width: parent.width
                text: root.t("impactNoTokens")
              }
              Caption {
                visible: impactCard.est !== null
                width: parent.width
                text: impactCard.est
                  ? root.t("impactEnergyLine", [root.fmtWh(impactCard.est.energyWh.low), root.fmtWh(impactCard.est.energyWh.mid), root.fmtWh(impactCard.est.energyWh.high)])
                  : ""
              }
              Caption {
                visible: impactCard.est !== null
                width: parent.width
                text: impactCard.est
                  ? root.t("impactWaterLine", [root.fmtMl(impactCard.est.directWaterMl.mid), root.fmtMl(impactCard.est.indirectWaterMl.mid), root.fmtMl(impactCard.est.totalWaterMl.low), root.fmtMl(impactCard.est.totalWaterMl.high)])
                  : ""
              }
              Caption {
                width: parent.width
                text: impactCard.est
                  ? root.t("impactCaveat", [impactCard.est.coveredWorks, impactCard.est.totalWorks, impactCard.est.factorVersion])
                  : ""
              }
              Caption {
                visible: !!(impactCard.est && impactCard.est.cacheOverlapUncertain)
                width: parent.width
                text: root.t("impactCacheCaveat")
              }
              Caption {
                visible: root.impactProblem !== ""
                width: parent.width
                text: root.impactProblem
                color: Commons.Color.urgent
              }
            }
          }

          // Sources & Update dialog (Developer mode, pasted JSON only, zero network)
          Rectangle {
            visible: root.isDeveloper && root.impactDialogOpen
            width: parent.width
            height: impDlgCol.implicitHeight + Style.space(16)
            radius: root.corners.radius
            color: Commons.Color.popups.background
            border.width: 1
            border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.25)
            Column {
              id: impDlgCol
              x: Style.space(10)
              y: Style.space(8)
              width: parent.width - Style.space(20)
              spacing: Style.space(6)
              Item {
                width: parent.width
                height: impDlgTitle.implicitHeight
                Text {
                  id: impDlgTitle
                  textFormat: Text.PlainText
                  text: root.t("impactDialogTitle")
                  color: root.fg
                  font.family: root.font
                  font.pixelSize: Style.font.bodySmall
                  font.bold: true
                }
                Button {
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  text: "✕"
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption * 0.85
                  foreground: root.dim
                  fontFamily: root.font
                  onClicked: root.impactDialogOpen = false
                }
              }
              Caption {
                visible: root.impactStatusData && root.impactStatusData.table
                width: parent.width
                text: root.impactStatusData && root.impactStatusData.table
                  ? (root.impactStatusData.table.version + " · " + root.impactStatusData.table.updated_at + "\n" + (root.impactStatusData.table.workload_basis || ""))
                  : ""
              }
              Repeater {
                model: (root.impactStatusData && root.impactStatusData.table && root.impactStatusData.table.sources) ? root.impactStatusData.table.sources : []
                Caption {
                  required property var modelData
                  width: impDlgCol.width
                  text: "• " + modelData.name + " (" + modelData.published_date + "): " + modelData.url + "\n  " + modelData.scope_note
                }
              }
              Flow {
                width: parent.width
                spacing: Style.space(6)
                Button {
                  text: root.impactPromptCopied !== "" ? root.t("copied") : root.t("impactCopyPrompt")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption
                  foreground: root.fg
                  fontFamily: root.font
                  enabled: !!(root.impactStatusData && root.impactStatusData.research_prompt)
                  onClicked: {
                    root.copyText(root.impactStatusData.research_prompt, false, { kind: "impact" })
                  }
                }
                Button {
                  visible: root.impactCanRollback || (root.impactStatusData && root.impactStatusData.can_rollback)
                  text: root.t("impactRollback")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption
                  foreground: root.fg
                  fontFamily: root.font
                  enabled: !root.impactBusy
                  onClicked: root.sendImpactAction("impact_rollback")
                }
                Button {
                  visible: root.impactCustom || (root.impactStatusData && root.impactStatusData.is_custom)
                  text: root.t("impactReset")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption
                  foreground: root.dim
                  fontFamily: root.font
                  enabled: !root.impactBusy
                  onClicked: root.sendImpactAction("impact_reset")
                }
              }
              PlainTextField {
                id: impactJsonField
                width: parent.width
                text: root.impactPasteJson
                placeholder: root.t("impactPastePh")
                maximumLength: 24576
                pasteHandler: function(field) { root.pasteBoundedInto(field, 24576) }
                onEdited: function(v) { root.impactPasteJson = v; root.impactPreviewDiffs = [] }
              }
              Row {
                spacing: Style.space(6)
                Button {
                  text: root.t("impactPreview")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption
                  foreground: root.fg
                  fontFamily: root.font
                  enabled: !root.impactBusy && root.impactPasteJson.trim() !== ""
                  onClicked: root.sendImpactAction("impact_preview", { json: root.impactPasteJson })
                }
                Button {
                  text: root.t("impactApply")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption
                  foreground: Commons.Color.accent
                  fontFamily: root.font
                  enabled: !root.impactBusy && root.impactPasteJson.trim() !== ""
                  onClicked: root.sendImpactAction("impact_apply", { json: root.impactPasteJson })
                }
              }
              Caption {
                visible: root.impactDialogMsg !== ""
                width: parent.width
                text: root.impactDialogMsg
                color: root.impactDialogUrgent ? Commons.Color.urgent : root.green
              }
              Repeater {
                model: root.impactPreviewDiffs
                Caption {
                  required property var modelData
                  width: impDlgCol.width
                  text: "• " + modelData
                }
              }
            }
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
                model: Model.clusterTopicStats(root.statsView.by_topic || [], [], root.statsView.totals)
                Column {
                  id: topicClusterRow
                  required property var modelData
                  readonly property var subRows: topicClusterRow.modelData.rows || []
                  readonly property bool expandable: topicClusterRow.subRows.length > 1
                  readonly property string expandKey: "stats-topic:" + topicClusterRow.modelData.id
                  readonly property bool isExpanded: root.expanded[topicClusterRow.expandKey] === true
                  readonly property color barFill: topicClusterRow.modelData.color || root.groupColor(topicClusterRow.modelData.group)
                  width: topicShares ? topicShares.width : 0
                  spacing: Style.space(4)

                  Item {
                    width: parent.width
                    height: topicClusterMeter.height
                    Meter {
                      id: topicClusterMeter
                      width: parent.width
                      label: (topicClusterRow.expandable ? (topicClusterRow.isExpanded ? "▾ " : "▸ ") : "")
                        + topicClusterRow.modelData.label
                        + (topicClusterRow.expandable ? (" (" + topicClusterRow.subRows.length + ")") : "")
                      value: root.durationText(topicClusterRow.modelData.active_seconds) + " · " + root.tn("worksN", topicClusterRow.modelData.works || 0)
                      fraction: topicClusterRow.modelData.share || 0
                      fill: topicClusterRow.barFill
                    }
                    MouseArea {
                      anchors.fill: parent
                      visible: topicClusterRow.expandable
                      cursorShape: Qt.PointingHandCursor
                      onClicked: root.toggleExpanded(topicClusterRow.expandKey)
                    }
                  }

                  Column {
                    visible: topicClusterRow.expandable && topicClusterRow.isExpanded
                    x: Style.space(14)
                    width: Math.max(0, parent.width - Style.space(14))
                    spacing: Style.space(5)
                    Repeater {
                      model: (topicClusterRow.expandable && topicClusterRow.isExpanded) ? topicClusterRow.subRows : []
                      Meter {
                        required property var modelData
                        width: parent ? parent.width : 0
                        label: modelData.key
                        value: root.durationText(modelData.active_seconds) + " · " + root.tn("worksN", modelData.works || 0)
                          + (root.isDeveloper && ((modelData.input_tokens || 0) + (modelData.output_tokens || 0) > 0)
                             ? (" · " + root.fmtMetricValue((modelData.input_tokens || 0) + (modelData.output_tokens || 0), "tokens") + " tok")
                             : "")
                        fraction: modelData.share || 0
                        fill: modelData.color || root.groupColor(modelData.group)
                      }
                    }
                  }
                }
              }
            }
          }

          // By group (bar + share, expandable to top topics).
          Column {
            id: byGroupSection
            visible: (root.statsView.by_group || []).length > 0
            width: parent.width
            spacing: Style.space(6)
            PanelSectionHeader { text: root.tx("By group").toUpperCase(); foreground: root.fg; fontFamily: root.font }
            Repeater {
              model: root.statsView.by_group || []
              Column {
                id: groupStatRow
                required property var modelData
                readonly property var topicsList: groupStatRow.modelData.topics || []
                readonly property bool isExpanded: root.expandedStatsGroup[groupStatRow.modelData.id] === true
                readonly property string dispName: root.groupNameById(groupStatRow.modelData.id)
                width: byGroupSection.width
                spacing: Style.space(4)
                Item {
                  width: parent.width
                  height: groupMeter.height
                  Meter {
                    id: groupMeter
                    width: parent.width
                    label: (groupStatRow.topicsList.length > 0 ? (groupStatRow.isExpanded ? "▾ " : "▸ ") : "")
                      + Model.groupIconGlyph(groupStatRow.modelData.icon) + " " + groupStatRow.dispName
                    value: root.durationText(groupStatRow.modelData.seconds !== undefined ? groupStatRow.modelData.seconds : groupStatRow.modelData.active_seconds)
                      + " · " + Math.round((groupStatRow.modelData.share || 0) * 100) + "%"
                    fraction: groupStatRow.modelData.share || 0
                    fill: groupStatRow.modelData.color || root.groupColor(groupStatRow.modelData.id)
                  }
                  MouseArea {
                    anchors.fill: parent
                    enabled: groupStatRow.topicsList.length > 0
                    cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                    onClicked: root.toggleStatsGroupExpanded(groupStatRow.modelData.id)
                  }
                }
                Column {
                  visible: groupStatRow.isExpanded && groupStatRow.topicsList.length > 0
                  x: Style.space(14)
                  width: parent.width - Style.space(14)
                  spacing: Style.space(3)
                  Repeater {
                    model: groupStatRow.isExpanded ? groupStatRow.topicsList : []
                    Item {
                      required property var modelData
                      width: parent ? parent.width : 0
                      height: subTopicLbl.implicitHeight
                      Text {
                        id: subTopicLbl
                        width: parent.width - subTopicVal.implicitWidth - Style.space(8)
                        textFormat: Text.PlainText
                        elide: Text.ElideRight
                        text: modelData.topic
                        color: root.dim
                        font.family: root.font
                        font.pixelSize: Style.font.caption * 0.92
                      }
                      Text {
                        id: subTopicVal
                        anchors.right: parent.right
                        textFormat: Text.PlainText
                        text: root.durationText(modelData.seconds || 0) + " · " + root.tn("worksN", modelData.works || 0)
                          + (modelData.cost_usd !== null && modelData.cost_usd !== undefined ? " · $" + Number(modelData.cost_usd).toFixed(2) : "")
                        color: root.fg
                        font.family: root.font
                        font.pixelSize: Style.font.caption * 0.92
                      }
                    }
                  }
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

          // Stacked bars per day (colour = agent or group, toggle remembered):
          // the last seven days; on a wide panel with 30 days or All picked, 30 days.
          Item {
            width: parent.width
            height: Math.max(dailyHeader.implicitHeight, chartModeRow.implicitHeight)
            PanelSectionHeader {
              id: dailyHeader
              anchors.left: parent.left
              anchors.verticalCenter: parent.verticalCenter
              text: (chart.days === 30 ? root.t("period30") : root.t("last7")).toUpperCase()
              foreground: root.fg
              fontFamily: root.font
            }
            Row {
              id: chartModeRow
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.space(4)
              Row {
                visible: root.isDeveloper
                anchors.verticalCenter: parent.verticalCenter
                spacing: Style.space(4)
                Button {
                  text: root.t("metricTime")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption * 0.88
                  horizontalPadding: Style.space(6)
                  verticalPadding: Style.space(1)
                  foreground: root.statsMetric === "time" ? Commons.Color.accent : root.dim
                  fontFamily: root.font
                  onClicked: root.setStatsMetric("time")
                }
                Button {
                  text: root.t("metricTokens")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption * 0.88
                  horizontalPadding: Style.space(6)
                  verticalPadding: Style.space(1)
                  foreground: root.statsMetric === "tokens" ? Commons.Color.accent : root.dim
                  fontFamily: root.font
                  onClicked: root.setStatsMetric("tokens")
                }
                Button {
                  text: root.t("metricCost")
                  bordered: true
                  radius: root.corners.control
                  fontSize: Style.font.caption * 0.88
                  horizontalPadding: Style.space(6)
                  verticalPadding: Style.space(1)
                  foreground: root.statsMetric === "cost" ? Commons.Color.accent : root.dim
                  fontFamily: root.font
                  onClicked: root.setStatsMetric("cost")
                }
              }
              Caption {
                anchors.verticalCenter: parent.verticalCenter
                text: root.tx("Colour by:")
              }
              Button {
                text: root.t("byAgent")
                bordered: true
                radius: root.corners.control
                fontSize: Style.font.caption * 0.88
                horizontalPadding: Style.space(6)
                verticalPadding: Style.space(1)
                foreground: root.statsChartBy === "agent" ? Commons.Color.accent : root.dim
                fontFamily: root.font
                onClicked: root.setStatsChartBy("agent")
              }
              Button {
                text: root.tx("By group")
                bordered: true
                radius: root.corners.control
                fontSize: Style.font.caption * 0.88
                horizontalPadding: Style.space(6)
                verticalPadding: Style.space(1)
                foreground: root.statsChartBy === "group" ? Commons.Color.accent : root.dim
                fontFamily: root.font
                onClicked: root.setStatsChartBy("group")
              }
            }
          }
          Item {
            id: chart
            readonly property int days: root.wide && root.statsPeriod !== "7d" && (root.statsView.daily || []).length > 7 ? 30 : 7
            readonly property var dailySource: (root.statsPeriod === "7d" && root.statsGroup === "") ? root.stats7.daily : root.statsView.daily
            readonly property var series: Model.dailyBars(chart.dailySource, chart.days, root.statsChartBy, root.groupColor, root.statsMetric)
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
                  text: chart ? root.fmtMetricValue(chart.series.max * guide.modelData, root.statsMetric) : ""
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
                      text: root.fmtMetricValue(dayBar.modelData.total, root.statsMetric)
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
                    MouseArea {
                      id: barMouse
                      anchors.fill: parent
                      hoverEnabled: true
                      cursorShape: dayBar.modelData.day ? Qt.PointingHandCursor : Qt.ArrowCursor
                      onClicked: if (dayBar.modelData.day) root.drillIntoDay(dayBar.modelData.day)
                    }
                    PanelToolTip {
                      visible: barMouse.containsMouse
                      text: root.dayTitle(dayBar.modelData.day) + "\n" + root.fmtMetricValue(dayBar.modelData.total, root.statsMetric)
                        + "\n" + root.t("clickToViewDay")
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

          // Groups by week (stacked bars per ISO week).
          Column {
            id: weeklySection
            readonly property var series: Model.weeklyBars(root.statsView.group_weekly || [], root.groupColor)
            readonly property int count: Math.max(1, weeklySection.series.bars.length)
            readonly property real barArea: root.wide ? Style.space(110) : Style.space(70)
            visible: weeklySection.series.bars.length > 0
            width: parent.width
            spacing: Style.space(6)
            PanelSectionHeader { text: root.tx("Groups by week").toUpperCase(); foreground: root.fg; fontFamily: root.font }
            Row {
              id: weekBarsRow
              width: parent.width
              spacing: Style.space(6)
              Repeater {
                model: weeklySection.series.bars
                Column {
                  id: weekBar
                  required property var modelData
                  width: weekBarsRow ? (weekBarsRow.width - weekBarsRow.spacing * (weeklySection.count - 1)) / weeklySection.count : 0
                  spacing: Style.space(2)
                  Item {
                    width: weekBar ? weekBar.width : 0
                    height: weeklySection.barArea
                    Column {
                      anchors.bottom: parent.bottom
                      anchors.horizontalCenter: parent.horizontalCenter
                      width: Math.min(Style.space(36), weekBar ? weekBar.width * 0.65 : 0)
                      Repeater {
                        model: weekBar.modelData.parts.slice().reverse()
                        Rectangle {
                          required property var modelData
                          width: parent ? parent.width : 0
                          height: weeklySection.series.max > 0 ? Math.max(1, weeklySection.barArea * modelData.seconds / weeklySection.series.max) : 0
                          color: modelData.color
                        }
                      }
                    }
                    Rectangle {
                      anchors.bottom: parent.bottom
                      width: parent.width
                      height: 1
                      color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.2)
                    }
                    MouseArea { id: weekMouse; anchors.fill: parent; hoverEnabled: true }
                    PanelToolTip {
                      visible: weekMouse.containsMouse
                      text: weekBar.modelData.week + "\n" + root.durationText(weekBar.modelData.total)
                      fontFamily: root.font
                    }
                  }
                  Text {
                    width: weekBar ? weekBar.width : 0
                    horizontalAlignment: Text.AlignHCenter
                    textFormat: Text.PlainText
                    text: String(weekBar.modelData.week || "").replace(/^\d{4}-/, "")
                    elide: Text.ElideRight
                    color: root.dim
                    font.family: root.font
                    font.pixelSize: Style.font.caption * 0.9
                  }
                }
              }
            }
          }

          // This period vs last (delta per group) and Group × agent table:
          // stacked when narrow, side by side when wide.
          Grid {
            id: groupExtraGrid
            readonly property bool hasTrend: (root.statsView.group_trend || []).length > 0
            readonly property bool hasMatrix: (root.statsView.group_agent || []).length > 0
            readonly property real cellWidth: groupExtraGrid.columns === 2 ? root.halfWidth : statsPage.width
            visible: groupExtraGrid.hasTrend || groupExtraGrid.hasMatrix
            columns: root.wide && groupExtraGrid.hasTrend && groupExtraGrid.hasMatrix ? 2 : 1
            columnSpacing: root.colGap
            rowSpacing: Style.space(10)

            Column {
              id: trendCol
              visible: groupExtraGrid.hasTrend
              width: groupExtraGrid.cellWidth
              spacing: Style.space(5)
              PanelSectionHeader {
                text: (root.statsPeriod === "all"
                  ? root.tx("This period vs last (last 30 days)")
                  : root.tx("This period vs last")).toUpperCase()
                foreground: root.fg
                fontFamily: root.font
              }
              Repeater {
                model: root.statsView.group_trend || []
                Item {
                  id: trendRow
                  required property var modelData
                  readonly property int delta: Math.round(Number(trendRow.modelData.delta_seconds) || 0)
                  width: trendCol.width
                  height: Math.max(trendName.implicitHeight, trendVals.implicitHeight)
                  Text {
                    id: trendName
                    anchors.left: parent.left
                    anchors.right: trendVals.left
                    anchors.rightMargin: Style.space(8)
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    text: "● " + root.groupNameById(trendRow.modelData.id)
                    color: root.fg
                    font.family: root.font
                    font.pixelSize: Style.font.caption
                    Text {
                      textFormat: Text.PlainText
                      text: "●"
                      color: trendRow.modelData.color || root.groupColor(trendRow.modelData.id)
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                  }
                  Row {
                    id: trendVals
                    anchors.right: parent.right
                    spacing: Style.space(6)
                    Text {
                      textFormat: Text.PlainText
                      text: root.durationText(trendRow.modelData.current_seconds || 0)
                        + " (" + root.tx("prev {0}", [root.durationText(trendRow.modelData.previous_seconds || 0)]) + ")"
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                    Text {
                      textFormat: Text.PlainText
                      text: root.signedDurationText(trendRow.delta)
                      color: trendRow.delta > 0 ? root.green : (trendRow.delta < 0 ? Commons.Color.urgent : root.dim)
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      font.bold: trendRow.delta !== 0
                    }
                  }
                }
              }
            }

            Column {
              id: matrixCol
              visible: root.isDeveloper && groupExtraGrid.hasMatrix
              width: groupExtraGrid.cellWidth
              spacing: Style.space(5)
              PanelSectionHeader { text: root.tx("Group × agent").toUpperCase(); foreground: root.fg; fontFamily: root.font }
              Repeater {
                model: root.statsView.group_agent || []
                Item {
                  id: gaRow
                  required property var modelData
                  width: matrixCol.width
                  height: Math.max(gaLeft.implicitHeight, gaRight.implicitHeight)
                  Row {
                    id: gaLeft
                    anchors.left: parent.left
                    anchors.right: gaRight.left
                    anchors.rightMargin: Style.space(8)
                    spacing: Style.space(6)
                    Text {
                      textFormat: Text.PlainText
                      text: "● " + root.groupNameById(gaRow.modelData.group)
                      color: root.fg
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      Text {
                        textFormat: Text.PlainText
                        text: "●"
                        color: gaRow.modelData.color || root.groupColor(gaRow.modelData.group)
                        font.family: root.font
                        font.pixelSize: Style.font.caption
                      }
                    }
                    Text {
                      textFormat: Text.PlainText
                      text: "× ● " + (gaRow.modelData.agent || root.t("unknownAgent"))
                      color: root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      Text {
                        x: gaCrossMetrics.advanceWidth
                        textFormat: Text.PlainText
                        text: "●"
                        color: Model.agentColor(gaRow.modelData.agent)
                        font.family: root.font
                        font.pixelSize: Style.font.caption
                      }
                    }
                    TextMetrics {
                      id: gaCrossMetrics
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      text: "× "
                    }
                  }
                  Text {
                    id: gaRight
                    anchors.right: parent.right
                    textFormat: Text.PlainText
                    text: root.durationText(gaRow.modelData.seconds || 0)
                      + (gaRow.modelData.cost_usd !== null && gaRow.modelData.cost_usd !== undefined
                        ? " · $" + Number(gaRow.modelData.cost_usd).toFixed(2) : "")
                    color: root.fg
                    font.family: root.font
                    font.pixelSize: Style.font.caption
                  }
                }
              }
            }
          }
        }

        // ------------------------------------------------------------ analyze
        Column {
          id: analyzePage
          visible: root.page === "analyze"
          width: parent.width
          spacing: Style.space(10)

          Row {
            width: parent.width
            spacing: Style.space(8)
            Caption {
              width: parent.width - refreshAnalyzeBtn.implicitWidth - Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              text: root.t("analyzeIntro")
              color: root.fg
            }
            Button {
              id: refreshAnalyzeBtn
              text: root.t("analyzeRefresh")
              iconText: "\u{F0450}"
              bordered: true
              radius: root.corners.control
              fontSize: Style.font.caption
              iconSize: Style.font.caption
              foreground: root.fg
              fontFamily: root.font
              enabled: !root.analysisLoading
              onClicked: root.requestAnalyze()
            }
          }

          // Plain-language 3-card mental model
          Grid {
            width: parent.width
            columns: root.wide ? 3 : 1
            columnSpacing: Style.space(8)
            rowSpacing: Style.space(6)
            Repeater {
              model: [
                { title: root.t("analyzeRulesTitle"), desc: root.t("analyzeRulesWhat"), count: root.analysisData && root.analysisData.totals ? root.analysisData.totals.rules : 0 },
                { title: root.t("analyzeSkillsTitle"), desc: root.t("analyzeSkillsWhat"), count: root.analysisData && root.analysisData.totals ? root.analysisData.totals.skills : 0 },
                { title: root.t("analyzeMcpsTitle"), desc: root.t("analyzeMcpsWhat"), count: root.analysisData && root.analysisData.totals ? root.analysisData.totals.mcps : 0 }
              ]
              Rectangle {
                required property var modelData
                width: root.wide ? Math.max(0, Math.floor((analyzePage.width - Style.space(16)) / 3)) : analyzePage.width
                height: legendCol.implicitHeight + Style.space(12)
                radius: root.corners.radius
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.04)
                border.width: 1
                border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.14)
                Column {
                  id: legendCol
                  x: Style.space(10)
                  y: Style.space(6)
                  width: parent.width - Style.space(20)
                  spacing: Style.space(2)
                  Text {
                    width: parent.width
                    textFormat: Text.PlainText
                    text: modelData.title + " (" + modelData.count + ")"
                    color: root.fg
                    font.family: root.font
                    font.pixelSize: Style.font.caption
                    font.bold: true
                  }
                  Caption { width: parent.width; text: modelData.desc }
                }
              }
            }
          }

          Caption { visible: root.analysisLoading; width: parent.width; text: root.t("analyzeLoading") }
          Caption { visible: root.analysisError !== ""; width: parent.width; text: root.analysisError; color: Commons.Color.urgent }
          Caption {
            visible: !!(root.analysisData && root.analysisData.truncated === true)
            width: parent.width
            text: root.tx("Showing partial results (scan or panel output limit reached).")
            color: Commons.Color.accent
          }

          // Health tips
          Rectangle {
            visible: !!(root.analysisData && Array.isArray(root.analysisData.tips) && root.analysisData.tips.length > 0)
            width: parent.width
            height: tipsCol.implicitHeight + Style.space(14)
            radius: root.corners.radius
            color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.08)
            border.width: 1
            border.color: Qt.rgba(Commons.Color.accent.r, Commons.Color.accent.g, Commons.Color.accent.b, 0.3)
            Column {
              id: tipsCol
              x: Style.space(10)
              y: Style.space(7)
              width: parent.width - Style.space(20)
              spacing: Style.space(4)
              PanelSectionHeader { text: root.t("analyzeTipsTitle").toUpperCase(); foreground: root.fg; fontFamily: root.font }
              Repeater {
                model: (root.analysisData && root.analysisData.tips) || []
                Text {
                  required property var modelData
                  width: tipsCol.width
                  textFormat: Text.PlainText
                  wrapMode: Text.WordWrap
                  text: (modelData.kind === "warn" ? "⚠ " : "• ") + root.analysisTipText(modelData)
                  color: modelData.kind === "warn" ? Commons.Color.urgent : root.fg
                  font.family: root.font
                  font.pixelSize: Style.font.caption
                }
              }
            }
          }

          // Startup context weight per assistant
          Column {
            visible: !!(root.analysisData && Array.isArray(root.analysisData.assistants) && root.analysisData.assistants.length > 0)
            width: parent.width
            spacing: Style.space(6)
            PanelSectionHeader { text: root.t("analyzeWeightTitle").toUpperCase(); foreground: root.fg; fontFamily: root.font }
            Caption { width: parent.width; text: root.t("analyzeWeightNote") }
            Repeater {
              model: (root.analysisData && root.analysisData.assistants) || []
              Rectangle {
                id: asstRow
                required property var modelData
                width: analyzePage.width
                height: asstCol.implicitHeight + Style.space(12)
                radius: root.corners.radius
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.035)
                border.width: 1
                border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
                Column {
                  id: asstCol
                  x: Style.space(10)
                  y: Style.space(6)
                  width: parent.width - Style.space(20)
                  spacing: Style.space(3)
                  Item {
                    width: parent.width
                    height: Math.max(asstName.implicitHeight, asstBadge.implicitHeight)
                    Text {
                      id: asstName
                      anchors.left: parent.left
                      anchors.verticalCenter: parent.verticalCenter
                      textFormat: Text.PlainText
                      text: "● " + (asstRow.modelData.name || "")
                      color: root.fg
                      font.family: root.font
                      font.pixelSize: Style.font.bodySmall
                      font.bold: true
                      Text {
                        textFormat: Text.PlainText
                        text: "●"
                        color: Model.agentColor(asstRow.modelData.name)
                        font.family: root.font
                        font.pixelSize: Style.font.bodySmall
                      }
                    }
                    Text {
                      id: asstBadge
                      anchors.right: parent.right
                      anchors.verticalCenter: parent.verticalCenter
                      textFormat: Text.PlainText
                      text: root.analysisLevelLabel(asstRow.modelData.level)
                        + (root.isDeveloper ? (" · " + root.t("analyzeAlwaysTokens", [asstRow.modelData.total_always_tokens || 0])) : "")
                      color: root.analysisLevelColor(asstRow.modelData.level)
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      font.bold: true
                    }
                  }
                  Caption {
                    width: parent.width
                    text: [
                      root.t("analyzeRulesTitle") + ": " + root.t("analyzeAlwaysTokens", [asstRow.modelData.rules_tokens || 0]),
                      root.t("analyzeSkillsTitle") + ": " + (asstRow.modelData.skills_count || 0),
                      root.t("analyzeMcpsTitle") + ": " + (asstRow.modelData.mcp_count || 0)
                    ].join(" · ")
                  }
                }
              }
            }
          }

          // Rules list
          Column {
            visible: !!(root.analysisData && Array.isArray(root.analysisData.rules) && root.analysisData.rules.length > 0)
            width: parent.width
            spacing: Style.space(6)
            PanelSectionHeader { text: root.t("analyzeRulesTitle").toUpperCase(); foreground: root.fg; fontFamily: root.font }
            Repeater {
              model: (root.analysisData && root.analysisData.rules) || []
              Rectangle {
                id: ruleCard
                required property var modelData
                readonly property string itemKey: "rule:" + (ruleCard.modelData.id || ruleCard.modelData.label)
                readonly property bool open: root.expandedAnalysis[itemKey] === true
                width: analyzePage.width
                height: ruleCol.implicitHeight + Style.space(12)
                radius: root.corners.radius
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.035)
                border.width: 1
                border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.toggleAnalysisItem(ruleCard.itemKey) }
                Column {
                  id: ruleCol
                  x: Style.space(10)
                  y: Style.space(6)
                  width: parent.width - Style.space(20)
                  spacing: Style.space(3)
                  Item {
                    width: parent.width
                    height: Math.max(ruleLbl.implicitHeight, ruleRight.implicitHeight)
                    Text {
                      id: ruleLbl
                      anchors.left: parent.left
                      width: parent.width - ruleRight.implicitWidth - Style.space(8)
                      elide: Text.ElideRight
                      textFormat: Text.PlainText
                      text: (ruleCard.modelData.label || "") + " · " + (ruleCard.modelData.name || "")
                      color: root.fg
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      font.bold: true
                    }
                    Text {
                      id: ruleRight
                      anchors.right: parent.right
                      textFormat: Text.PlainText
                      text: root.tn("analyzeLinesN", ruleCard.modelData.lines || 0)
                        + " · " + root.t("analyzeAlwaysTokens", [ruleCard.modelData.always_tokens || 0])
                      color: root.analysisLevelColor(ruleCard.modelData.level)
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                  }
                  Caption { visible: ruleCard.open && root.isDeveloper && !!ruleCard.modelData.path; width: parent.width; text: ruleCard.modelData.path || "" }
                  Caption {
                    visible: ruleCard.open && Array.isArray(ruleCard.modelData.headings) && ruleCard.modelData.headings.length > 0
                    width: parent.width
                    text: root.t("analyzeInside") + " " + (ruleCard.modelData.headings || []).join(" · ")
                    color: root.fg
                  }
                }
              }
            }
          }

          // Skills list
          Column {
            visible: !!(root.analysisData && Array.isArray(root.analysisData.skills) && root.analysisData.skills.length > 0)
            width: parent.width
            spacing: Style.space(6)
            PanelSectionHeader { text: root.t("analyzeSkillsTitle").toUpperCase(); foreground: root.fg; fontFamily: root.font }
            Repeater {
              model: (root.analysisData && root.analysisData.skills) || []
              Rectangle {
                id: skCard
                required property var modelData
                readonly property string itemKey: "skill:" + (skCard.modelData.id || skCard.modelData.name)
                readonly property bool open: root.expandedAnalysis[itemKey] === true
                width: analyzePage.width
                height: skCol.implicitHeight + Style.space(12)
                radius: root.corners.radius
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.035)
                border.width: 1
                border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.toggleAnalysisItem(skCard.itemKey) }
                Column {
                  id: skCol
                  x: Style.space(10)
                  y: Style.space(6)
                  width: parent.width - Style.space(20)
                  spacing: Style.space(3)
                  Item {
                    width: parent.width
                    height: Math.max(skName.implicitHeight, skTok.implicitHeight)
                    Text {
                      id: skName
                      anchors.left: parent.left
                      width: parent.width - skTok.implicitWidth - Style.space(8)
                      elide: Text.ElideRight
                      textFormat: Text.PlainText
                      text: (skCard.modelData.name || "") + (skCard.modelData.shadowed ? " ⚠" : "")
                      color: root.fg
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      font.bold: true
                    }
                    Text {
                      id: skTok
                      anchors.right: parent.right
                      textFormat: Text.PlainText
                      text: root.isDeveloper
                        ? (root.t("analyzeAlwaysTokens", [skCard.modelData.always_tokens || 0]) + " / " + root.t("analyzeOnDemandTokens", [skCard.modelData.ondemand_tokens || 0]))
                        : root.analysisLevelLabel(skCard.modelData.level)
                      color: root.analysisLevelColor(skCard.modelData.level)
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                    }
                  }
                  Text {
                    visible: !!skCard.modelData.description
                    width: parent.width
                    textFormat: Text.PlainText
                    text: skCard.modelData.description || ""
                    wrapMode: Text.WordWrap
                    maximumLineCount: skCard.open ? 20 : 2
                    elide: Text.ElideRight
                    color: root.dim
                    font.family: root.font
                    font.pixelSize: Style.font.caption
                  }
                  Caption {
                    visible: skCard.open
                    width: parent.width
                    text: ((skCard.modelData.agents || []).join(", "))
                      + ((skCard.modelData.extras || []).length > 0 ? (" · " + (skCard.modelData.extras || []).join(", ")) : "")
                      + (root.isDeveloper && skCard.modelData.path ? (" · " + skCard.modelData.path) : "")
                  }
                  Caption {
                    visible: skCard.open && Array.isArray(skCard.modelData.headings) && skCard.modelData.headings.length > 0
                    width: parent.width
                    text: root.t("analyzeInside") + " " + (skCard.modelData.headings || []).join(" · ")
                    color: root.fg
                  }
                }
              }
            }
          }

          // MCP servers list
          Column {
            visible: !!(root.analysisData && Array.isArray(root.analysisData.mcps) && root.analysisData.mcps.length > 0)
            width: parent.width
            spacing: Style.space(6)
            PanelSectionHeader { text: root.t("analyzeMcpsTitle").toUpperCase(); foreground: root.fg; fontFamily: root.font }
            Repeater {
              model: (root.analysisData && root.analysisData.mcps) || []
              Rectangle {
                id: mcpCard
                required property var modelData
                readonly property string itemKey: "mcp:" + (mcpCard.modelData.name || "") + "|" + (mcpCard.modelData.transport || "") + "|" + (mcpCard.modelData.command || mcpCard.modelData.remote_host || "")
                readonly property bool open: root.expandedAnalysis[itemKey] === true
                width: analyzePage.width
                height: mcpCol.implicitHeight + Style.space(12)
                radius: root.corners.radius
                color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.035)
                border.width: 1
                border.color: mcpCard.modelData.command_found === false ? Commons.Color.urgent : Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)
                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.toggleAnalysisItem(mcpCard.itemKey) }
                Column {
                  id: mcpCol
                  x: Style.space(10)
                  y: Style.space(6)
                  width: parent.width - Style.space(20)
                  spacing: Style.space(3)
                  Item {
                    width: parent.width
                    height: Math.max(mcpName.implicitHeight, mcpBadge.implicitHeight)
                    Text {
                      id: mcpName
                      anchors.left: parent.left
                      width: parent.width - mcpBadge.implicitWidth - Style.space(8)
                      elide: Text.ElideRight
                      textFormat: Text.PlainText
                      text: mcpCard.modelData.name || ""
                      color: root.fg
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      font.bold: true
                    }
                    Text {
                      id: mcpBadge
                      anchors.right: parent.right
                      textFormat: Text.PlainText
                      text: mcpCard.modelData.command_found === false
                        ? root.t("analyzeMcpMissing")
                        : (mcpCard.modelData.transport === "remote" ? root.t("analyzeMcpRemote") : root.t("analyzeMcpLocal"))
                      color: mcpCard.modelData.command_found === false ? Commons.Color.urgent : root.dim
                      font.family: root.font
                      font.pixelSize: Style.font.caption
                      font.bold: mcpCard.modelData.command_found === false
                    }
                  }
                  Caption {
                    width: parent.width
                    text: ((mcpCard.modelData.agents || []).join(", "))
                      + (mcpCard.modelData.remote_host ? (" · " + mcpCard.modelData.remote_host) : "")
                      + (root.isDeveloper && mcpCard.modelData.command ? (" · " + mcpCard.modelData.command) : "")
                  }
                  Caption {
                    visible: mcpCard.open && Array.isArray(mcpCard.modelData.env_keys) && mcpCard.modelData.env_keys.length > 0
                    width: parent.width
                    text: root.t("analyzeMcpEnvKeys", [(mcpCard.modelData.env_keys || []).join(", ")])
                  }
                }
              }
            }
          }

          Caption {
            visible: !root.analysisLoading && root.analysisError === "" && root.analysisData
              && root.analysisData.totals && (root.analysisData.totals.rules + root.analysisData.totals.skills + root.analysisData.totals.mcps) === 0
            width: parent.width
            text: root.t("analyzeEmpty")
          }

          // Optional gentle hint to AI Agents Map (zero dependency)
          Caption {
            width: parent.width
            text: root.t("analyzeMapHint")
          }
        }
      }
    }
  }
}
