import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Ultron's confirmation card: a centered modal card that asks "Ja" or "Nein"
// about one sensitive action, and writes the answer into the file the request
// names. Brain side: brain/src/ultron/confirm.py. Service.qml forwards the IPC:
//   omarchy-shell ultron confirm '<json>'   -> "ok", "busy" or "error: ..."
//
// Request JSON: {"id", "title", "detail", "result", "timeout"?}. Only these
// fields are accepted. "result" is an absolute path named exactly `result`,
// inside a directory under /tmp/ or $XDG_RUNTIME_DIR. The answer "yes" or "no"
// is written there. Limits: title and detail at most 200 characters, timeout
// 5..120 seconds (default 45).
//
// Safety rules:
//  - Nein is selected when the card opens. Enter answers with the selected
//    choice, so Enter answers Ja only when Ja is selected.
//  - Escape answers Nein. A click on the dimmed backdrop does nothing.
//  - When the timeout runs out, the answer is Nein.
//  - Title and detail come from the AI: they are shown as plain text only.
//  - One request at a time: a second one gets "busy".
//  - Only the local buttons and keyboard selection can approve a request.
PanelWindow {
  id: root

  readonly property var allowedFields: ["id", "title", "detail", "result", "timeout"]
  readonly property int defaultTimeout: 45
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR").replace(/\/+$/, "")

  // The request being asked, and whether it still waits for an answer.
  property var pending: null
  property bool asking: false
  // The choice Enter applies: "yes" or "no". Nein is the default.
  property string choice: "no"
  property real deadline: 0          // ms since the epoch
  property int remaining: 0          // seconds left, shown as a hint
  // 1 while asking, eased to 0 after an answer (motion rules: 180 ms in, 120 ms out).
  property real shown: asking ? 1 : 0
  Behavior on shown {
    NumberAnimation {
      duration: Style.duration(root.asking ? 180 : 120)
      easing.type: Easing.Bezier
      easing.bezierCurve: Style.easeOut
    }
  }

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  // ---- Validation ------------------------------------------------------

  // Text from the AI: plain, bounded, no control or bidi-override characters.
  function plainText(value, min, max) {
    return typeof value === "string" && value.length >= min && value.length <= max
      && !/[\u0000-\u001F\u007F-\u009F​-‏‪-‮⁦-⁩]/.test(value)
  }

  // "" when the path may receive the answer, else the reason it may not.
  function resultPathError(path, id) {
    var base = runtimeDir || "/tmp"
    if (path !== base + "/ultron-confirm-" + id + "/result") return "bad result path"
    return ""
  }

  // { error: "" , request: {...} } when valid, else { error: reason }.
  function check(raw) {
    var req
    try {
      req = JSON.parse(raw)
    } catch (e) {
      return { error: "invalid json" }
    }
    if (!req || typeof req !== "object" || Array.isArray(req)) return { error: "request must be an object" }
    var fields = Object.keys(req)
    for (var i = 0; i < fields.length; i++) {
      if (allowedFields.indexOf(fields[i]) < 0) return { error: "unknown field" }
    }
    if (typeof req.id !== "string" || !/^[A-Za-z0-9_-]{8,64}$/.test(req.id)) return { error: "bad id" }
    if (!plainText(req.title, 1, 200)) return { error: "bad title" }
    if (!plainText(req.detail, 0, 200)) return { error: "bad detail" }
    var timeout = defaultTimeout
    if (req.timeout !== undefined) {
      if (typeof req.timeout !== "number" || Math.floor(req.timeout) !== req.timeout
          || req.timeout < 5 || req.timeout > 120) return { error: "bad timeout" }
      timeout = req.timeout
    }
    var pathError = resultPathError(req.result, req.id)
    if (pathError !== "") return { error: pathError }
    return {
      error: "",
      request: { id: req.id, title: req.title, detail: req.detail, result: req.result, timeout: timeout }
    }
  }

  // ---- IPC entry points ------------------------------------------------

  // Shows the card for a request. Returns "ok" when it is shown.
  function ask(raw) {
    if (asking) return "busy"
    var checked = check(String(raw))
    if (checked.error !== "") return "error: " + checked.error
    pending = checked.request
    choice = "no"
    deadline = Date.now() + pending.timeout * 1000
    remaining = pending.timeout
    asking = true
    Qt.callLater(focusKeys)
    return "ok"
  }

  // ---- Answer ----------------------------------------------------------

  // Writes the answer to the request's result file and closes the card.
  // The FileView is pointed at the path only now, so it writes nothing else.
  function decide(value) {
    if (!asking) return
    asking = false
    resultFile.path = pending.result
    resultFile.setText(Date.now() < deadline ? value : "no")
  }

  function focusKeys() {
    if (asking) keys.forceActiveFocus()
  }

  // Writes the answer atomically, so Ultron never reads a half-written file.
  // A failed write is reported in the log; Ultron then times out to "no".
  FileView {
    id: resultFile
    atomicWrites: true
    printErrors: false
    onSaveFailed: console.warn("ultron confirm: answer could not be written")
  }

  // Ticks while asking: updates the countdown and answers "no" at the deadline.
  Timer {
    id: clock
    interval: 250
    repeat: true
    running: root.asking
    onTriggered: {
      var left = Math.ceil((root.deadline - Date.now()) / 1000)
      root.remaining = Math.max(0, left)
      if (Date.now() >= root.deadline) root.decide("no")
    }
  }

  // ---- Window ----------------------------------------------------------

  visible: shown > 0
  color: "transparent"
  anchors { top: true; bottom: true; left: true; right: true }
  exclusionMode: ExclusionMode.Ignore
  WlrLayershell.namespace: "ultron-confirm"
  WlrLayershell.layer: WlrLayer.Overlay
  WlrLayershell.keyboardFocus: asking ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

  // Right-to-left languages read this window mirrored.
  Binding { target: root.contentItem; property: "LayoutMirroring.enabled"; value: Commons.I18n.rightToLeft }
  Binding { target: root.contentItem; property: "LayoutMirroring.childrenInherit"; value: true }

  // Keyboard owner while the card is open. The buttons are not focusable on
  // their own, so this item keeps the keys and the choice follows the keyboard.
  Item {
    id: keys
    anchors.fill: parent
    focus: true

    Keys.onPressed: function(event) {
      if (event.key === Qt.Key_Escape) {
        root.decide("no")
      } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
        root.decide(root.choice)
      } else if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab
          || event.key === Qt.Key_Left || event.key === Qt.Key_Right
          || event.text === "h" || event.text === "l") {
        root.choice = root.choice === "yes" ? "no" : "yes"
      } else {
        return
      }
      event.accepted = true
    }
  }

  Rectangle {
    anchors.fill: parent
    color: Util.alpha(Commons.Color.background, 0.6)
    opacity: root.shown

    // Clicks on the backdrop do nothing: only the buttons or the keys answer.
    MouseArea {
      anchors.fill: parent
      onClicked: root.focusKeys()
    }
  }

  BorderSurface {
    id: card
    width: Math.min(parent.width - Style.space(32), Style.space(400))
    height: card.contentTopInset + card.contentBottomInset + column.implicitHeight
    anchors.centerIn: parent
    opacity: root.shown
    scale: 0.97 + 0.03 * root.shown
    color: Commons.Color.background
    borderSpec: Border.flat(Commons.Color.accent, Style.normalBorderWidth)
    padding: Style.space(18)
    radius: Style.cornerRadius

    // Keeps clicks on the card from reaching the backdrop.
    MouseArea { anchors.fill: parent; onClicked: root.focusKeys() }

    Column {
      id: column
      anchors.top: parent.top
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.topMargin: card.contentTopInset
      anchors.leftMargin: card.contentLeftInset
      anchors.rightMargin: card.contentRightInset
      spacing: Style.space(10)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: root.pending ? root.pending.title : ""
        color: Commons.Color.foreground
        font.family: Style.font.family
        font.pixelSize: Style.font.subtitle
        font.bold: true
        wrapMode: Text.WordWrap
      }

      Text {
        width: parent.width
        visible: text !== ""
        textFormat: Text.PlainText
        text: root.pending ? root.pending.detail : ""
        color: Commons.Color.foreground
        opacity: 0.85
        font.family: Style.font.family
        font.pixelSize: Style.font.body
        wrapMode: Text.WordWrap
        maximumLineCount: 6
        elide: Text.ElideRight
      }

      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: strings.tn("confirm.countdown", root.remaining).arg(Commons.I18n.formatNumber(root.remaining))
        color: Commons.Color.foreground
        opacity: 0.6
        font.family: Style.font.family
        font.pixelSize: Style.font.caption
      }

      Row {
        anchors.right: parent.right
        spacing: Style.space(10)

        Button {
          width: Style.space(104)
          text: strings.t("confirm.yes")
          bordered: true
          selected: root.choice === "yes"
          enabled: root.asking
          onClicked: root.decide("yes")
        }

        Button {
          width: Style.space(104)
          text: strings.t("confirm.no")
          bordered: true
          selected: root.choice === "no"
          enabled: root.asking
          onClicked: root.decide("no")
        }
      }
    }
  }
}
