.pragma library

// One AI Monitor window per shell, although the bar widget runs once per monitor:
// this library is shared by every BarWidget.qml in the shell, and `owner` is the
// widget whose window is open (null when none is). BarWidget.openWindow() asks it
// first; the owner clears it when its window closes or the widget goes away.
var owner = null

// The widget whose window is open, or null. A widget that was torn down without
// clearing it (it always does in Component.onDestruction) reads as null.
function current() {
  if (!owner) return null
  try {
    if (owner.windowShown === true) return owner
  } catch (e) { /* a destroyed widget */ }
  owner = null
  return null
}

function claim(widget) { owner = widget }

function release(widget) { if (owner === widget) owner = null }
