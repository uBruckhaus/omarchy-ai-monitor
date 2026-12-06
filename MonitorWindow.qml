pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons

// AI Monitor as a normal window (an xdg toplevel that Hyprland manages: move,
// tile, maximize, fullscreen, another workspace), next to the bar panel. It shows
// the same pages (MonitorView.qml) at a set height: the page scrolls inside.
// BarWidget.qml creates it (Loader.setSource with hostWidget and the saved size),
// pushes command results through handleResult() and drops it when it closes.
// The size is saved in the widget's shell.json entry (windowWidth/windowHeight)
// a second after a resize and when the window closes; not while it is maximized
// or fullscreen, so the size it opens at stays a floating size.
Item {
  id: root

  property var hostWidget: null
  property int initialWidth: 960
  property int initialHeight: 760
  readonly property var view: viewLoader.item
  readonly property bool shown: window.visible

  function handleResult(res) { if (root.view) root.view.handleResult(res) }

  // Brings the open window to the front (its workspace, the keyboard). There is
  // no raise() on a FloatingWindow; the compositor's window list knows it: the
  // shell's windows carry the app id org.quickshell and this one its title.
  function raise() {
    var list = ToplevelManager.toplevels ? ToplevelManager.toplevels.values : []
    for (var i = 0; i < list.length; i++) {
      var top = list[i]
      if (top && top.title === window.title && String(top.appId).toLowerCase() === "org.quickshell") {
        top.activate()
        return true
      }
    }
    return false
  }

  // ------------------------------------------------------------------ size
  property bool finished: false
  function saveSize() {
    if (!root.hostWidget || typeof root.hostWidget.setWindowSize !== "function") return
    if (window.maximized || window.fullscreen || window.width <= 0 || window.height <= 0) return
    root.hostWidget.setWindowSize(window.width, window.height)
  }
  // Closed by the user (close button, Super+W) or the compositor: save the size
  // once and tell the widget, which then drops this window.
  function finish() {
    if (root.finished) return
    root.finished = true
    saveTimer.stop()
    root.saveSize()
    if (root.hostWidget && typeof root.hostWidget.windowClosed === "function") root.hostWidget.windowClosed()
  }
  Timer {
    id: saveTimer
    interval: 1000
    onTriggered: root.saveSize()
  }

  FloatingWindow {
    id: window
    title: "AI Monitor"
    color: Commons.Color.popups.background
    implicitWidth: root.initialWidth
    implicitHeight: root.initialHeight
    minimumSize: Qt.size(420, 420)
    visible: true

    onWidthChanged: if (!root.finished) saveTimer.restart()
    onHeightChanged: if (!root.finished) saveTimer.restart()
    onClosed: root.finish()
    onVisibleChanged: if (!window.visible) root.finish()

    // Loaded with a per-load query like the panel, so a plugin reload picks up a
    // changed MonitorView.qml. No corner grip here: the window manager resizes.
    // Map drag and drop works as in the panel (local coordinates of the map).
    PanelShot {
      id: shot
      anchors.fill: parent
      anchors.margins: Style.spacing.popupPadding
      pluginId: "ubruckhaus.ai-monitor"
      folderName: "AI Monitor"
      active: root.hostWidget ? root.hostWidget.screenshotKey : false
      panelOpen: window.visible
      returnFocus: root.view
      lang: root.hostWidget ? root.hostWidget.lang : "en"
      fg: Commons.Color.popups.text
      dim: Qt.darker(Commons.Color.popups.text, 1.45)
      fontFamily: (root.hostWidget && root.hostWidget.bar) ? root.hostWidget.bar.fontFamily : Style.font.family
      corners: root.hostWidget ? root.hostWidget.corners : ({ radius: Style.cornerRadius, control: Math.min(Style.cornerRadius, 8), small: Math.min(Style.cornerRadius, 4), pill: Style.cornerRadius > 0 ? 999 : 0 })

      Loader {
        id: viewLoader
        anchors.fill: parent
        focus: true
        source: Qt.resolvedUrl("MonitorView.qml") + "?load=" + Date.now()
        onLoaded: {
          var v = viewLoader.item
          v.hostWidget = Qt.binding(function() { return root.hostWidget })
          v.bar = Qt.binding(function() { return root.hostWidget ? root.hostWidget.bar : null })
          v.snapshotAt = Qt.binding(function() { return root.hostWidget ? root.hostWidget.snapshotAt : Date.now() })
          v.snapshot = Qt.binding(function() { return root.hostWidget ? root.hostWidget.snapshot : ({}) })
          v.settingsInfo = Qt.binding(function() {
            return root.hostWidget ? root.hostWidget.settingsInfo : ({ retention_days: 365, agents_read_history: false, problem: "" })
          })
          v.active = Qt.binding(function() { return window.visible })
          v.fixedHeight = true
          v.popOutAvailable = false
          v.shotOverlayOpen = Qt.binding(function() { return shot.overlayOpen })
          Qt.callLater(function() { if (root.view) root.view.forceActiveFocus() })
        }
      }
    }
    // The view's dismissRequested (Esc on the main page, a "More plugins" card
    // opened) is not connected: the window stays open and closes like any other
    // window (its close button, Super+W). Tab does nothing here.
  }
}
