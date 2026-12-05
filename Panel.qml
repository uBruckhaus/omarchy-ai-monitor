pragma ComponentBehavior: Bound
import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// AI Monitor panel: the bar popup around MonitorView.qml (the pages, shared with
// the window, MonitorWindow.qml). This file owns what only the panel has: the
// KeyboardPanel card, its size (saved in the widget's shell.json entry) with the
// corner grip, the see-through style, Tab to the next bar panel and the
// "Open in window" hand-over. BarWidget.qml pushes snapshots and results here.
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
  readonly property string font: root.bar ? root.bar.fontFamily : Style.font.family
  function t(key, args) { return root.view ? root.view.t(key, args) : key }

  // ------------------------------------------------------------------ panel size
  // Saved in the widget's shell.json entry (BarWidget: panelWidth 380..900, default
  // 450; panelHeight 0 = auto or 360..1000). While the corner grip is dragged the
  // drag values apply; they are saved when the mouse button is let go.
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

  // ------------------------------------------------------------------ the view
  // Loaded with a per-load query like this file (BarWidget), so a plugin reload
  // also picks up a changed MonitorView.qml instead of an old compiled copy.
  readonly property var view: viewLoader.item
  function open() { root.controller.show() }
  function close() {
    root.controller.hide()
    if (root.view) root.view.resetState()
  }
  function toggle() { if (root.opened) root.close(); else root.open() }
  function handleResult(res) { if (root.view) root.view.handleResult(res) }

  Connections {
    target: root.view
    ignoreUnknownSignals: true
    function onDismissRequested() { root.close() }
    function onTabRequested(direction) { root.switchPanel(direction) }
    // The window opens first, so the helper keeps reading the agents' files.
    function onPopOutRequested() {
      if (root.hostWidget && typeof root.hostWidget.openWindow === "function") root.hostWidget.openWindow()
      root.close()
    }
  }

  // See-through with the window style (Theme Manager → Settings).
  PopupGlass { inside: viewLoader; active: panel.open }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    focusTarget: root.view
    contentWidth: panel.fittedContentWidth(Style.space(root.effectivePanelWidth))
    // A set height is the whole card (the page scrolls inside); auto fits the page.
    contentHeight: root.effectivePanelHeight > 0
      ? panel.cappedContentHeight(Style.space(root.effectivePanelHeight))
      : panel.fittedContentHeight(root.view ? root.view.pageHeight : 0)

    Loader {
      id: viewLoader
      anchors.fill: parent
      focus: true
      source: Qt.resolvedUrl("MonitorView.qml") + "?load=" + Date.now()
      onLoaded: {
        var v = viewLoader.item
        v.hostWidget = Qt.binding(function() { return root.hostWidget })
        v.bar = Qt.binding(function() { return root.bar })
        v.snapshotAt = Qt.binding(function() { return root.snapshotAt })
        v.snapshot = Qt.binding(function() { return root.snapshot })
        v.settingsInfo = Qt.binding(function() { return root.settingsInfo })
        v.active = Qt.binding(function() { return root.opened })
        v.fixedHeight = Qt.binding(function() { return root.effectivePanelHeight > 0 })
        v.popOutAvailable = true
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
      x: resizeGrip.onLeft ? -resizeGrip.inset : viewLoader.width - width + resizeGrip.inset
      y: resizeGrip.onTop ? -resizeGrip.inset : viewLoader.height - height + resizeGrip.inset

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
