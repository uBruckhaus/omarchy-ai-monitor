pragma ComponentBehavior: Bound
import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// AI Monitor panel: the bar popup around MonitorView.qml (the pages, shared with
// the window, MonitorWindow.qml). This file owns what only the panel has: the
// KeyboardPanel card, its size and position (saved in the widget's shell.json
// entry) with the corner grip and the header drag, the see-through style, Tab to
// the next bar panel and the "Open in window" hand-over. BarWidget.qml pushes
// snapshots and results here.
Panel {
  id: root
  moduleName: "ubruckhaus.ai-monitor"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  readonly property var barIdentity: hostWidget || root
  property var snapshot: ({})          // pushed by BarWidget
  property real snapshotAt: Date.now() // when it arrived
  property var settingsInfo: ({ retention_days: 365, agents_read_history: false, problem: "" })

  readonly property color fg: Commons.Color.popups.text
  readonly property color dim: Qt.darker(fg, 1.45)
  readonly property string font: root.bar ? root.bar.fontFamily : Style.font.family
  readonly property string lang: hostWidget ? hostWidget.lang : "en"
  readonly property var corners: hostWidget ? hostWidget.corners : ({ radius: Style.cornerRadius, control: Math.min(Style.cornerRadius, 8), small: Math.min(Style.cornerRadius, 4), pill: Style.cornerRadius > 0 ? 999 : 0 })
  readonly property bool screenshotKey: hostWidget ? hostWidget.screenshotKey : false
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

  // ------------------------------------------------------------------ panel position
  // Saved in the widget's shell.json entry (BarWidget: panelOffsetX / panelOffsetY,
  // screen pixels from where the shell puts the card; 0/0 = no key). The view's
  // header is the move grip (MonitorView: moveStarted/Updated/Finished/Canceled,
  // window coordinates); while it is dragged the drag offset applies, letting go
  // saves it. The shell's KeyboardPanel has no offset of its own: it places its
  // card (a BorderSurface, found once by findCard) at cardOrigin, so a Binding
  // overrides the card's x/y while an offset is set and gives the shell's own
  // binding back when it is 0/0 (Reset position). The moved place is clamped to
  // the panel's screen every time it is worked out (open, resize, the page's
  // height, another screen or bar size), and kept off the bar strip.
  readonly property int panelOffsetXSetting: hostWidget ? hostWidget.panelOffsetXSetting : 0
  readonly property int panelOffsetYSetting: hostWidget ? hostWidget.panelOffsetYSetting : 0
  property bool moving: false
  property point moveStartPt: Qt.point(0, 0)
  property point moveStartOffset: Qt.point(0, 0)
  property real moveOffsetX: 0
  property real moveOffsetY: 0
  readonly property real offsetX: root.moving ? root.moveOffsetX : root.panelOffsetXSetting
  readonly property real offsetY: root.moving ? root.moveOffsetY : root.panelOffsetYSetting
  readonly property bool moved: root.offsetX !== 0 || root.offsetY !== 0
  property Item panelCard: null
  Component.onCompleted: root.panelCard = root.findCard()

  function findCard() {
    for (let it = viewLoader.parent; it; it = it.parent) {
      if (("borderSpec" in it) && ("padding" in it) && ("contentLeftInset" in it) && ("color" in it) && ("radius" in it))
        return it
    }
    return null
  }
  // The card's left/top edge kept on the screen: a margin from the screen
  // edges, and from the bar strip at least the gap the shell leaves.
  function clampCardX(x) {
    var lo = panel.barPos === "left" ? panel.barThickness + panel.gap : panel.margin
    var hi = panel.screenW - panel.contentWidth - (panel.barPos === "right" ? panel.barThickness + panel.gap : panel.margin)
    return Math.round(Math.max(lo, Math.min(x, hi)))
  }
  function clampCardY(y) {
    var lo = panel.barPos === "top" ? panel.barThickness + panel.gap : panel.margin
    var hi = panel.screenH - panel.drawnHeight - (panel.barPos === "bottom" ? panel.barThickness + panel.gap : panel.margin)
    return Math.round(Math.max(lo, Math.min(y, hi)))
  }
  // Where the card stands (the shell's place when there is no offset).
  readonly property real cardX: root.moved ? root.clampCardX(panel.cardOrigin.x + root.offsetX) : panel.cardOrigin.x
  readonly property real cardY: root.moved ? root.clampCardY(panel.cardOrigin.y + root.offsetY) : panel.cardOrigin.y

  function beginMove(x, y) {
    if (!root.opened || root.resizing) return
    if (!root.panelCard) root.panelCard = root.findCard()
    if (!root.panelCard) return
    root.moveStartPt = Qt.point(x, y)
    // From where the card stands now: a saved offset the screen cut short does
    // not make the first pixels of a drag do nothing.
    root.moveStartOffset = Qt.point(root.cardX - panel.cardOrigin.x, root.cardY - panel.cardOrigin.y)
    root.moveOffsetX = root.moveStartOffset.x
    root.moveOffsetY = root.moveStartOffset.y
    root.moving = true
  }
  function updateMove(x, y) {
    if (!root.moving) return
    root.moveOffsetX = root.clampCardX(panel.cardOrigin.x + root.moveStartOffset.x + x - root.moveStartPt.x) - panel.cardOrigin.x
    root.moveOffsetY = root.clampCardY(panel.cardOrigin.y + root.moveStartOffset.y + y - root.moveStartPt.y) - panel.cardOrigin.y
  }
  function finishMove() {
    if (!root.moving) return
    var ox = Math.round(root.moveOffsetX)
    var oy = Math.round(root.moveOffsetY)
    // A press that hardly moved is a click on the header, not a move.
    var moved = Math.abs(ox - root.moveStartOffset.x) + Math.abs(oy - root.moveStartOffset.y) >= 3
    // Saved first, so the card does not jump back for a frame.
    if (moved && root.hostWidget && typeof root.hostWidget.setPanelOffset === "function")
      root.hostWidget.setPanelOffset(ox, oy)
    root.moving = false
  }
  function cancelMove() { root.moving = false }

  Binding {
    target: root.panelCard
    property: "x"
    when: root.panelCard !== null && root.moved
    // Like the shell's own binding: a card taking over from another panel
    // morphs from that one's place (morph is 1 otherwise).
    value: panel.morphed(panel.morphFrom.x, root.cardX)
    restoreMode: Binding.RestoreBindingOrValue
  }
  Binding {
    target: root.panelCard
    property: "y"
    when: root.panelCard !== null && root.moved
    value: panel.morphed(panel.morphFrom.y, root.cardY)
    restoreMode: Binding.RestoreBindingOrValue
  }

  // The bar keeps where the open panel's card stands, so a panel taking over in
  // the same section starts its card from there. KeyboardPanel reports its own
  // place (cardOrigin); with an offset, report the moved one right after it.
  function publishCard() {
    if (!panel.open || !root.bar || !panel.screen || root.bar.activePopout !== root.barIdentity) return
    if (!root.moved) { panel.publishCard(); return }
    if (typeof root.bar.notePopoutCard !== "function") return
    root.bar.notePopoutCard({ screen: panel.screen.name, x: root.cardX, y: root.cardY,
                              width: panel.contentWidth, height: panel.drawnHeight })
  }
  onCardXChanged: Qt.callLater(root.publishCard)
  onCardYChanged: Qt.callLater(root.publishCard)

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
    function onMoveStarted(x, y) { root.beginMove(x, y) }
    function onMoveUpdated(x, y) { root.updateMove(x, y) }
    function onMoveFinished() { root.finishMove() }
    function onMoveCanceled() { root.cancelMove() }
  }

  // See-through with the window style (Theme Manager → Settings).
  PopupGlass { inside: viewLoader; active: panel.open }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    focusTarget: shot.overlayOpen ? shot : root.view
    contentWidth: panel.fittedContentWidth(Style.space(root.effectivePanelWidth))
    // A set height is the whole card (the page scrolls inside); auto fits the page.
    contentHeight: root.effectivePanelHeight > 0
      ? panel.cappedContentHeight(Math.max(Style.space(root.effectivePanelHeight), shot.neededHeight))
      : panel.fittedContentHeight(Math.max(root.view ? root.view.pageHeight : 0, shot.neededHeight))
    // After the shell's own handlers (Qt.callLater): report the moved card.
    onCardTargetChanged: Qt.callLater(root.publishCard)
    onOpenChanged: {
      if (panel.open && !root.panelCard) root.panelCard = root.findCard()
      if (!panel.open) root.moving = false
      Qt.callLater(root.publishCard)
    }

    PanelShot {
      id: shot
      anchors.fill: parent
      pluginId: "ubruckhaus.ai-monitor"
      folderName: "AI Monitor"
      active: root.screenshotKey
      panelOpen: root.opened
      returnFocus: root.view
      lang: root.lang
      fg: root.fg
      dim: root.dim
      fontFamily: root.font
      corners: root.corners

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
          v.movable = true
          v.moving = Qt.binding(function() { return root.moving })
          v.shotOverlayOpen = Qt.binding(function() { return shot.overlayOpen })
        }
      }
    }

    // The resize grip in the panel's free corner: the bottom corner away from the
    // screen edge the panel leans on (the top corner when the bar is at the bottom).
    // Dragging changes width and height live; letting go saves both in shell.json.
    // A drag that hardly moved up or down keeps the automatic height.
    Item {
      id: resizeGrip
      readonly property bool liveLeft: panel.screenW > 0 && root.cardX + panel.contentWidth / 2 > panel.screenW / 2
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
          root.cancelMove()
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
