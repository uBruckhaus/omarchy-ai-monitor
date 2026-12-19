pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui as Ui
import "I18n.js" as I18n
import "corners.js" as Corners
import "WindowHub.js" as WindowHub

// Bar icon of AI Monitor: a clipboard with a clock, in the theme's green while an
// AI agent is working on a task (the house "running" colour). Its tooltip names
// the work and the agent. A click opens the panel (map, today, history, stats);
// the panel's "Open in window" button opens the same pages as a normal window.
//
// This widget owns the one helper process (scripts/monitor.py) and shares it with
// the panel and the window: snapshots and command results come in here as JSON
// lines and are pushed into both; they send their commands through send().
// Commands are JSON objects on the helper's stdin; nothing the user or an agent
// wrote is ever put on a command line.
Ui.BarWidget {
  id: root
  moduleName: "ubruckhaus.ai-monitor"

  property var snapshot: ({})
  // Date.now() when the snapshot arrived: running clocks count on from here.
  property real snapshotAt: Date.now()
  // The settings as monitor.py read them ({retention_days, problem}).
  property var settingsInfo: ({ retention_days: 365, agents_read_history: false, problem: "" })
  onSnapshotChanged: if (panelLoader.item && "snapshot" in panelLoader.item) {
    panelLoader.item.snapshotAt = root.snapshotAt
    panelLoader.item.snapshot = root.snapshot
  }
  onSettingsInfoChanged: if (panelLoader.item && "settingsInfo" in panelLoader.item) panelLoader.item.settingsInfo = root.settingsInfo

  readonly property string scriptDir: decodeURIComponent(Qt.resolvedUrl("scripts").toString().replace(/^file:\/\//, ""))
  readonly property var liveWorks: (root.snapshot.today && root.snapshot.today.live) || []
  readonly property var activeWorks: root.liveWorks.filter(function(w) { return w.status === "active" })
  readonly property bool working: root.activeWorks.length > 0
  readonly property int receivingCount: Math.max(0, Number(root.snapshot.receiving || 0))
  readonly property bool receiving: root.receivingCount > 0

  // Interface language: the system's unless one is picked in the panel's
  // settings (stored in this widget's own shell.json entry).
  readonly property string systemLang: I18n.systemLanguage(Quickshell.env("LC_ALL"), Quickshell.env("LC_MESSAGES"), Quickshell.env("LANG"))
  readonly property string languageSetting: String(root.setting("language", "auto"))
  readonly property string lang: I18n.resolve(languageSetting, systemLang)
  function t(key, args) { return I18n.tr(lang, key, args) }
  function tn(key, n, args) { return I18n.trn(lang, key, n, args) }
  function setLanguage(code) {
    if (!root.bar || !root.bar.shell || typeof root.bar.shell.updateEntryInline !== "function") return
    var next = Object.assign({}, root.settings || {})
    if (code === "auto") delete next.language
    else next.language = code
    root.bar.shell.updateEntryInline(root.moduleName, next)
  }

  // Corners of the panel's cards and controls (settings page), in this widget's
  // shell.json entry like the language; the default as no key.
  readonly property string cornersSetting: Corners.choice(String(root.setting("corners", "windows")))
  readonly property var corners: Corners.sizes(cornersSetting, Style.cornerRadius)
  function saveSetting(key, value, fallback) {
    if (!root.bar || !root.bar.shell || typeof root.bar.shell.updateEntryInline !== "function") return
    var next = Object.assign({}, root.settings || {})
    if (value === fallback) delete next[key]
    else next[key] = value
    root.bar.shell.updateEntryInline(root.moduleName, next)
  }
  function setCorners(code) { saveSetting("corners", Corners.choice(code), "windows") }

  // F12 saves a screenshot (disabled by default; stored as true only when enabled).
  readonly property bool screenshotKey: root.setting("screenshotKey", false) === true
  function setScreenshotKey(on) { saveSetting("screenshotKey", on === true, false) }

  // Stats daily stacked chart colouring ("agent" or "group"), remembered in shell.json.
  readonly property string statsChartBySetting: String(root.setting("statsChartBy", "agent")) === "group" ? "group" : "agent"
  function setStatsChartBy(mode) { saveSetting("statsChartBy", mode === "group" ? "group" : "agent", "agent") }

  // Stats daily chart metric ("time", "tokens", "cost") and last opened tab.
  readonly property string statsMetricSetting: {
    var m = String(root.setting("statsMetric", "time"))
    return (m === "tokens" || m === "cost") ? m : "time"
  }
  function setStatsMetric(metric) {
    var clean = (metric === "tokens" || metric === "cost") ? metric : "time"
    saveSetting("statsMetric", clean, "time")
  }
  readonly property string lastPageSetting: {
    var p = String(root.setting("lastPage", "map"))
    return (p === "today" || p === "history" || p === "stats" || p === "analyze") ? p : "map"
  }
  function setLastPage(page) {
    var clean = (page === "today" || page === "history" || page === "stats" || page === "analyze") ? page : "map"
    saveSetting("lastPage", clean, "map")
  }

  // Saved panel size, in this widget's shell.json entry like the language (the
  // default as no key): panelWidth 380..900 (default 450), panelHeight 0 = auto
  // (fits the page) or 360..1000. The panel's corner grip and Settings → Panel
  // size write them; values from the file are clamped the same way.
  readonly property int panelWidthDefault: 450
  readonly property int panelWidthMin: 380
  readonly property int panelWidthMax: 900
  readonly property int panelHeightMin: 360
  readonly property int panelHeightMax: 1000
  function clampPanelWidth(value) {
    var n = value === null || value === undefined || value === "" ? NaN : Math.round(Number(value))
    return isFinite(n) ? Math.max(root.panelWidthMin, Math.min(root.panelWidthMax, n)) : root.panelWidthDefault
  }
  function clampPanelHeight(value) {
    var n = Math.round(Number(value))
    if (!isFinite(n) || n <= 0) return 0
    return Math.max(root.panelHeightMin, Math.min(root.panelHeightMax, n))
  }
  readonly property int panelWidthSetting: root.clampPanelWidth(root.setting("panelWidth", root.panelWidthDefault))
  readonly property int panelHeightSetting: root.clampPanelHeight(root.setting("panelHeight", 0))
  function setPanelGeometry(width, height) {
    if (!root.bar || !root.bar.shell || typeof root.bar.shell.updateEntryInline !== "function") return
    var next = Object.assign({}, root.settings || {})
    var w = root.clampPanelWidth(width)
    var h = root.clampPanelHeight(height)
    if (w === root.panelWidthDefault) delete next.panelWidth; else next.panelWidth = w
    if (h === 0) delete next.panelHeight; else next.panelHeight = h
    root.bar.shell.updateEntryInline(root.moduleName, next)
  }
  function setPanelWidth(w) { root.setPanelGeometry(w, root.panelHeightSetting) }
  function setPanelHeight(h) { root.setPanelGeometry(root.panelWidthSetting, h) }
  function resetPanelGeometry() { root.setPanelGeometry(root.panelWidthDefault, 0) }

  // Saved panel position, the same way: panelOffsetX / panelOffsetY, screen
  // pixels away from where the shell puts the panel (under the bar icon); 0/0 is
  // stored as no key. Dragging the panel's header writes them (Panel.qml), which
  // also keeps the panel fully on its screen whatever these numbers say.
  readonly property int panelOffsetLimit: 10000
  function clampPanelOffset(value) {
    var n = value === null || value === undefined || value === "" ? NaN : Math.round(Number(value))
    return isFinite(n) ? Math.max(-root.panelOffsetLimit, Math.min(root.panelOffsetLimit, n)) : 0
  }
  readonly property int panelOffsetXSetting: root.clampPanelOffset(root.setting("panelOffsetX", 0))
  readonly property int panelOffsetYSetting: root.clampPanelOffset(root.setting("panelOffsetY", 0))
  function setPanelOffset(x, y) {
    if (!root.bar || !root.bar.shell || typeof root.bar.shell.updateEntryInline !== "function") return
    var ox = root.clampPanelOffset(x)
    var oy = root.clampPanelOffset(y)
    var next = Object.assign({}, root.settings || {})
    if (ox === 0) delete next.panelOffsetX; else next.panelOffsetX = ox
    if (oy === 0) delete next.panelOffsetY; else next.panelOffsetY = oy
    root.bar.shell.updateEntryInline(root.moduleName, next)
  }
  function resetPanelPosition() { root.setPanelOffset(0, 0) }

  // ------------------------------------------------------------------ window
  // AI Monitor can also open as a normal window (MonitorWindow.qml, the panel's
  // "Open in window" button). Its size is saved in this widget's shell.json entry
  // like the panel's (the default as no key): windowWidth / windowHeight, logical
  // pixels, 420..4000, default 960 × 760. One window per shell (WindowHub.js):
  // opening it again brings the open one to the front.
  readonly property int windowWidthDefault: 960
  readonly property int windowHeightDefault: 760
  readonly property int windowSizeMin: 420
  readonly property int windowSizeMax: 4000
  function clampWindowSize(value, fallback) {
    var n = value === null || value === undefined || value === "" ? NaN : Math.round(Number(value))
    return isFinite(n) ? Math.max(root.windowSizeMin, Math.min(root.windowSizeMax, n)) : fallback
  }
  readonly property int windowWidthSetting: root.clampWindowSize(root.setting("windowWidth", root.windowWidthDefault), root.windowWidthDefault)
  readonly property int windowHeightSetting: root.clampWindowSize(root.setting("windowHeight", root.windowHeightDefault), root.windowHeightDefault)
  function setWindowSize(width, height) {
    if (!root.bar || !root.bar.shell || typeof root.bar.shell.updateEntryInline !== "function") return
    var w = root.clampWindowSize(width, root.windowWidthDefault)
    var h = root.clampWindowSize(height, root.windowHeightDefault)
    if (w === root.windowWidthSetting && h === root.windowHeightSetting) return
    var next = Object.assign({}, root.settings || {})
    if (w === root.windowWidthDefault) delete next.windowWidth; else next.windowWidth = w
    if (h === root.windowHeightDefault) delete next.windowHeight; else next.windowHeight = h
    root.bar.shell.updateEntryInline(root.moduleName, next)
  }

  readonly property bool windowShown: windowLoader.item ? windowLoader.item.shown === true : false
  function openWindow() {
    var other = WindowHub.current()
    if (other && other !== root) {
      try { other.raiseWindow() } catch (e) { /* that widget is going away */ }
      return
    }
    if (windowLoader.item && root.windowShown) { root.raiseWindow(); return }
    WindowHub.claim(root)
    // A per-load query, like the panel: a plugin reload uses the changed file.
    windowLoader.setSource(Qt.resolvedUrl("MonitorWindow.qml") + "?load=" + Date.now(), {
      hostWidget: root,
      initialWidth: root.windowWidthSetting,
      initialHeight: root.windowHeightSetting
    })
  }
  function raiseWindow() { if (windowLoader.item) windowLoader.item.raise() }
  // Called by the window when it was closed (it saved its size first). Dropped a
  // moment later, outside the window's own signal handler.
  function windowClosed() {
    WindowHub.release(root)
    Qt.callLater(function() { if (!root.windowShown) windowLoader.source = "" })
  }

  // The theme's green for the "an agent is working" icon (colors.toml), as in the
  // other plugins of this author.
  property color green: "#66c98b"
  FileView {
    path: (Quickshell.env("XDG_STATE_HOME") || Quickshell.env("HOME") + "/.local/state") + "/omarchy/current/theme/colors.toml"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      var m = text().match(/^\s*green\s*=\s*["']?(#[0-9a-fA-F]{6})["']?/m)
      if (m) root.green = m[1]
    }
  }

  readonly property string summary: {
    if (!root.working) {
      var done = ((root.snapshot.today && root.snapshot.today.done) || []).length
      if (root.receiving)
        return root.t("tipReceiving", [root.receivingCount]) + "\n" + root.tn("tipToday", done)
      return root.t("tipIdle") + "\n" + root.tn("tipToday", done)
    }
    var lines = root.activeWorks.slice(0, 3).map(function(w) {
      return root.t("tipWork", [w.title || root.t("untitled"), w.agent || root.t("unknownAgent")])
    })
    if (root.activeWorks.length > 3) lines.push(root.tn("tipMore", root.activeWorks.length - 3))
    if (root.receiving) lines.unshift(root.t("tipReceiving", [root.receivingCount]))
    return "AI Journal\n" + lines.join("\n")
  }

  // ------------------------------------------------------------------ helper process
  // One monitor.py per widget: list argv, commands on stdin, one JSON line per
  // snapshot or result on stdout. Restarted 5 s after it ends.
  property int nextId: 1
  // Set while the widget is torn down, so the helper is not started again.
  property bool destroying: false
  signal helperReset()
  Process {
    id: helper
    command: ["python3", root.scriptDir + "/monitor.py"]
    running: true
    stdinEnabled: true
    property bool ready: false
    onStarted: {
      ready = true
      root.send({ cmd: "settings" })
      if (root.viewsOpen) root.send({ cmd: "panel", open: true })
    }
    stdout: SplitParser {
      splitMarker: "\n"
      onRead: function(line) { root.readLine(line) }
    }
    onExited: { ready = false; root.helperReset(); if (!root.destroying) restart.start() }
  }
  Timer { id: restart; interval: 5000; onTriggered: helper.running = true }
  Component.onDestruction: {
    root.destroying = true
    WindowHub.release(root)
    restart.stop()
    helper.running = false
  }

  function readLine(line) {
    var data
    try { data = JSON.parse(line) } catch (e) { return }  // partial line during shutdown
    if (!data || data.v !== 1) return
    if (data.type === "snapshot") {
      root.snapshotAt = Date.now()
      root.snapshot = data
      return
    }
    if (data.type !== "result") return
    if (data.cmd === "settings" && data.settings)
      root.settingsInfo = { retention_days: data.settings.retention_days,
                            agents_read_history: data.settings.agents_read_history === true,
                            problem: data.problem || "" }
    // To both views: each shows the messages of its own requests (MonitorView).
    if (panelLoader.item && typeof panelLoader.item.handleResult === "function") panelLoader.item.handleResult(data)
    if (windowLoader.item && typeof windowLoader.item.handleResult === "function") windowLoader.item.handleResult(data)
  }

  // Sends one command; returns its request id ("" when the helper is not running).
  function send(payload) {
    if (!helper.running || !helper.ready) return ""
    var id = "q" + (root.nextId++)
    var message = Object.assign({}, payload, { id: id })
    helper.write(JSON.stringify(message) + "\n")
    return id
  }

  function injectPanel() {
    var target = panelLoader.item
    if (!target) return
    if ("bar" in target) target.bar = root.bar
    if ("anchorItem" in target) target.anchorItem = button
    if ("hostWidget" in target) target.hostWidget = root
    if ("snapshotAt" in target) target.snapshotAt = root.snapshotAt
    if ("snapshot" in target) target.snapshot = root.snapshot
    if ("settingsInfo" in target) target.settingsInfo = root.settingsInfo
  }

  // Shape contract for shell summon/hide/toggle routing (see omarchy.weather).
  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false
  readonly property bool popoutSwitchClosing: panelLoader.item ? panelLoader.item.popoutSwitchClosing === true : false
  function open() { if (panelLoader.item) panelLoader.item.open() }
  function close() { if (panelLoader.item) panelLoader.item.close() }
  function toggle() { if (panelLoader.item) panelLoader.item.toggle() }
  function closeForPopoutSwitch() { if (panelLoader.item) panelLoader.item.closeForPopoutSwitch() }

  // The helper reads the agents' settings files only while the panel or the
  // window is open (opening looks for agents again; one may have been installed
  // meanwhile). The bar itself needs only the work log. "Open in window" opens
  // the window before the panel closes, so this stays true across the hand-over.
  readonly property bool viewsOpen: root.opened || root.windowShown
  onViewsOpenChanged: root.send({ cmd: "panel", open: root.viewsOpen })

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight
  onBarChanged: injectPanel()

  Loader {
    id: panelLoader
    active: true
    // A per-load query defeats the QML component cache, so a plugin hot reload
    // also picks up a changed Panel.qml instead of an old compiled copy.
    source: Qt.resolvedUrl("Panel.qml") + "?load=" + Date.now()
    visible: false
    onLoaded: { root.injectPanel(); Qt.callLater(root.injectPanel) }
  }

  // The window (MonitorWindow.qml), loaded by openWindow() and dropped when it
  // closes. Its root is a plain Item that holds the FloatingWindow.
  Loader {
    id: windowLoader
    visible: false
  }

  Ui.WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F18F9}"
    readonly property color base: root.bar ? root.bar.barForeground : Commons.Color.foreground
    foreground: (root.working || root.receiving) ? root.green : base
    tooltipText: root.opened ? "" : root.summary
    onPressed: function(code) {
      if (code === Qt.LeftButton) root.toggle()
    }

    Rectangle {
      visible: root.receiving
      width: Math.max(5, Style.space(5))
      height: width
      radius: width / 2
      color: root.green
      anchors.right: parent.right
      anchors.top: parent.top
      anchors.rightMargin: Math.max(2, Style.space(2))
      anchors.topMargin: Math.max(3, Style.space(3))
      border.width: 1
      border.color: root.bar ? root.bar.barBackground : Commons.Color.background
    }
  }
}
