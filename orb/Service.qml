import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import qs.Commons

// Ultron's body: a plasma orb that lives in the bottom-right corner of the
// desktop. It sleeps (small, dim, slow breathing) until woken, turns and
// breathes while idle, and ripples while speaking.
// The orb can be dragged with the mouse (only the orb itself takes input,
// everything around it stays click-through), double-click toggles sleep and
// wake, and the position is saved to ~/.local/state/ultron/orb.json.
// It also keeps track of active project time (see "Active-time tracker"
// below), saved per day in ~/.local/state/ultron/time/YYYY-MM-DD.json.
// Other programs (later: Ultron's brain) drive it over IPC:
//   omarchy-shell ultron sleep | wake | idle | listen | think | speak | level <0..1> | state
//   omarchy-shell ultron show | hide | toggle | reset | time
//   omarchy-shell ultron move <spot> | wander on | off
// where <spot> is top-left, top, top-right, left, center, right, bottom-left,
// bottom or bottom-right, or a nudge: nudge-left, nudge-right, nudge-up, nudge-down.
// Moves glide, and dragging with the mouse cancels them.
// Confirmations (ConfirmCard.qml): a centered card asks Ja or Nein and writes
// the answer to the result file in the request:
//   omarchy-shell ultron confirm '<json>'      | "ok", "busy" or "error: ..."
// IPC cannot approve the card.
// While the card waits, the orb thinks; afterwards it returns to its mood.
Item {
  id: root

  property var shell: null

  // sleep, idle, listen, think, speak
  property string mood: "sleep"
  property bool shown: true

  // Size of the orb on screen and its default distance from the corner, in logical px.
  // Window size in px; "size" in ~/.config/ultron/orb.json (80..260) overrides it.
  property int orbSize: 140
  readonly property int cornerMargin: 18

  // Current distance from the right and bottom screen edges, in logical px.
  // Changed by dragging and restored from orb.json.
  property int offsetRight: cornerMargin
  property int offsetBottom: cornerMargin

  // Animated values the shader reads.
  property real clock: 0
  property real spin: 0
  property real energy: 0          // eased towards energyTarget
  property real level: 0           // eased towards levelTarget
  property real levelTarget: 0
  property double lastExternalLevel: 0
  property real awake: 0           // 0 asleep .. 1 awake, eased
  property real breathPhase: 0

  readonly property real energyTarget: {
    switch (mood) {
    case "speak": return 1.0
    case "listen": return 0.35
    case "think": return 0.2
    default: return 0.0
    }
  }
  readonly property real spinSpeed: {
    switch (mood) {
    // Only turns while thinking; otherwise it stays still and just breathes.
    case "think": return 1.2
    default: return 0.0
    }
  }

  function setMood(next) {
    if (["sleep", "idle", "listen", "think", "speak"].indexOf(next) < 0) return "unknown mood"
    mood = next
    if (next !== "speak") levelTarget = 0
    return "ok"
  }

  // The mood the orb had before a confirmation card asked, restored after it.
  property string moodBeforeConfirm: "idle"

  function confirmMood(waiting) {
    if (waiting) {
      moodBeforeConfirm = mood
      if (mood !== "speak") setMood("think")
    } else if (mood === "think") {
      setMood(moodBeforeConfirm)
    }
  }

  // The confirmation card (see ConfirmCard.qml). Its asking flag drives the orb's mood.
  ConfirmCard {
    id: confirmCard
    onAskingChanged: root.confirmMood(confirmCard.asking)
  }

  // Keeps the orb fully on screen: 0 <= offset <= screen size - orb size.
  function clampRight(v) {
    var maxV = window.screen ? window.screen.width - orbSize : v
    return Math.round(Math.max(0, Math.min(v, maxV)))
  }
  function clampBottom(v) {
    var maxV = window.screen ? window.screen.height - orbSize : v
    return Math.round(Math.max(0, Math.min(v, maxV)))
  }

  // Position persistence. FileView does not create the directory, so it is
  // created on startup.
  FileView {
    id: posFile
    path: Quickshell.env("HOME") + "/.local/state/ultron/orb.json"
    blockLoading: true
    printErrors: false
  }

  function savePosition() {
    posFile.setText(JSON.stringify({ right: offsetRight, bottom: offsetBottom }) + "\n")
  }

  Component.onCompleted: {
    Quickshell.execDetached(["mkdir", "-p", Quickshell.env("HOME") + "/.local/state/ultron"])
    try {
      var saved = JSON.parse(posFile.text())
      var r = saved.right
      var b = saved.bottom
      if (typeof r === "number" && isFinite(r) && r >= 0
          && typeof b === "number" && isFinite(b) && b >= 0) {
        offsetRight = clampRight(r)
        offsetBottom = clampBottom(b)
      }
    } catch (e) {
      // No saved position yet, or the file is unreadable: keep the corner.
    }
    readTrackConfig()
    startTracking()
  }
  Component.onDestruction: saveDay()

  // ---- Active-time tracker ----------------------------------------------
  // Counts time in 15 s steps while the user is active (not idle, see
  // IdleMonitor) and the focused window belongs to the Ultron project:
  //   - T3 Code ("com.t3tools.T3Code") with a title "<t3Project> / <thread>"
  //     counts for that thread;
  //   - any other window whose title contains one of the trackTitles
  //     (editor, terminal, Obsidian note, ...) counts as "Andere Fenster".
  // Both come from the optional ~/.config/ultron/orb.json, read at startup:
  //   {"trackTitles": ["ultron"], "t3Project": "Ultron"}
  // Missing or invalid values fall back to the defaults below.
  // Totals are kept per local day in ~/.local/state/ultron/time/YYYY-MM-DD.json
  // and read by brain/src/ultron/timereport.py.
  readonly property var trackDefaults: ({ titles: ["ultron"], t3Project: "Ultron" })
  property var trackConfig: trackDefaults
  readonly property int trackStep: 15
  readonly property string trackDir: Quickshell.env("HOME") + "/.local/state/ultron/time"
  property string trackDay: ""
  property real trackProject: 0      // seconds of project time today
  property var trackThreads: ({})    // thread title -> seconds
  property var trackWindows: ({})    // window class -> seconds

  FileView {
    id: trackConfigFile
    path: Quickshell.env("HOME") + "/.config/ultron/orb.json"
    blockLoading: true
    printErrors: false
  }

  // A short single-line label, trimmed, or "" if the value is not one.
  function cleanLabel(v) {
    if (typeof v !== "string") return ""
    var s = v.trim()
    if (s.length === 0 || s.length > 80) return ""
    if (s.indexOf("\n") >= 0 || s.indexOf("\r") >= 0) return ""
    return s
  }

  // Reads orb.json. A list with no valid entries and an invalid project name
  // count as missing, so the defaults apply.
  function readTrackConfig() {
    var titles = trackDefaults.titles
    var project = trackDefaults.t3Project
    try {
      var saved = JSON.parse(trackConfigFile.text())
      if (saved && Array.isArray(saved.trackTitles)) {
        var list = []
        for (var i = 0; i < saved.trackTitles.length && list.length < 20; i++) {
          var label = cleanLabel(saved.trackTitles[i])
          if (label !== "") list.push(label.toLowerCase())
        }
        if (list.length > 0) titles = list
      }
      if (saved && typeof saved.size === "number" && saved.size >= 80 && saved.size <= 260)
        orbSize = Math.round(saved.size)
      var p = cleanLabel(saved ? saved.t3Project : "")
      if (p !== "") project = p
    } catch (e) {
      // No file yet, or not JSON: keep the defaults.
    }
    trackConfig = { titles: titles, t3Project: project }
  }

  // Idle after 30 s without input. Inhibitors (video, presentations) do not
  // count as activity, so a playing video does not keep the timer going.
  IdleMonitor {
    id: idle
    timeout: 30
    respectInhibitors: false
  }

  // Today's file is read at startup and after midnight; writes go to it too.
  FileView {
    id: dayFile
    path: root.dayPath(root.dayKey(new Date()))
    blockLoading: true
    printErrors: false
  }

  // Used only at midnight, to write the day that just ended.
  FileView {
    id: oldDayFile
    blockLoading: true
    printErrors: false
  }

  Timer {
    id: trackTimer
    interval: root.trackStep * 1000
    repeat: true
    running: true
    onTriggered: root.trackTick()
  }

  Timer {
    id: saveTimer
    interval: 60000
    repeat: true
    running: true
    onTriggered: root.saveDay()
  }

  function pad2(n) { return n < 10 ? "0" + n : "" + n }
  function dayKey(d) { return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()) }
  function dayPath(key) { return trackDir + "/" + key + ".json" }

  function finiteSeconds(v) {
    return typeof v === "number" && isFinite(v) && v >= 0 ? v : 0
  }

  // Copies only the valid numeric entries of a saved map.
  function cleanMap(obj) {
    var out = {}
    if (obj && typeof obj === "object") {
      var keys = Object.keys(obj)
      for (var i = 0; i < keys.length; i++) out[keys[i]] = finiteSeconds(obj[keys[i]])
    }
    return out
  }

  function dayJson() {
    return JSON.stringify({
      date: trackDay,
      project_seconds: trackProject,
      threads: trackThreads,
      windows: trackWindows,
      updated: new Date().toISOString()
    }, null, 2) + "\n"
  }

  function saveDay() {
    if (trackDay === "") return
    dayFile.setText(dayJson())
  }

  // Loads today's totals from disk. A file for another day counts as empty.
  function loadDay() {
    trackProject = 0
    trackThreads = ({})
    trackWindows = ({})
    try {
      var saved = JSON.parse(dayFile.text())
      if (saved && saved.date === trackDay) {
        trackProject = finiteSeconds(saved.project_seconds)
        trackThreads = cleanMap(saved.threads)
        trackWindows = cleanMap(saved.windows)
      }
    } catch (e) {
      // No file yet, or unreadable: start from zero.
    }
  }

  // Switches to today's file. At midnight the finished day is written first.
  function checkDay() {
    var key = dayKey(new Date())
    if (key === trackDay) return
    if (trackDay !== "") {
      oldDayFile.path = dayPath(trackDay)
      oldDayFile.setText(dayJson())
    }
    trackDay = key
    dayFile.path = dayPath(key)
    loadDay()
  }

  // Which window counts as project time right now, or null.
  function classify() {
    var top = Hyprland.activeToplevel
    if (!top) return null
    var title = top.title || ""
    var cls = ""
    var ipc = top.lastIpcObject
    if (ipc && ipc["class"]) cls = String(ipc["class"])
    else if (top.wayland && top.wayland.appId) cls = String(top.wayland.appId)
    var lower = title.toLowerCase()
    var prefix = trackConfig.t3Project.toLowerCase() + " / "
    if (cls === "com.t3tools.T3Code" && lower.indexOf(prefix) === 0) {
      var thread = title.slice(prefix.length).trim()
      return { cls: cls, thread: thread || "(ohne Titel)" }
    }
    for (var i = 0; i < trackConfig.titles.length; i++) {
      if (lower.indexOf(trackConfig.titles[i]) >= 0) {
        return { cls: cls, thread: "Andere Fenster: " + (cls || "unbekannt") }
      }
    }
    return null
  }

  function trackTick() {
    checkDay()
    if (idle.isIdle) return
    var hit = classify()
    if (!hit) return
    var cls = hit.cls || "unbekannt"
    trackProject += trackStep
    trackThreads[hit.thread] = (trackThreads[hit.thread] || 0) + trackStep
    trackWindows[cls] = (trackWindows[cls] || 0) + trackStep
  }

  // One line for the IPC: today's project minutes and the top thread.
  function trackSummary() {
    if (trackProject <= 0) return "heute keine aktive Zeit erfasst"
    var best = ""
    var bestSeconds = 0
    var keys = Object.keys(trackThreads)
    for (var i = 0; i < keys.length; i++) {
      if (trackThreads[keys[i]] > bestSeconds) {
        best = keys[i]
        bestSeconds = trackThreads[keys[i]]
      }
    }
    var text = "Projekt heute " + Math.floor(trackProject / 60) + " Min"
    if (best !== "") text += ", oben: " + best + " (" + Math.floor(bestSeconds / 60) + " Min)"
    return text
  }

  function startTracking() {
    Quickshell.execDetached(["mkdir", "-p", trackDir])
    checkDay()
  }

  // ---- Movement ---------------------------------------------------------
  // Moves run on a critically damped spring towards targetRight/targetBottom
  // (margins in px), so the orb glides in without overshooting. Each axis has
  // its own velocity. motionRight/motionBottom are the real-valued positions;
  // offsetRight/offsetBottom get them rounded to whole px, which keeps the
  // edges sharp. A move arrives in about 0.7 s. Wandering uses a softer spring
  // so the orb drifts. Dragging cancels all motion (see drag.onPressed).
  readonly property real moveOmega: 7       // rad/s, arrives in ~0.7 s
  readonly property real wanderOmega: 0.9   // rad/s, slow drift
  readonly property int nudgeStep: 160
  readonly property int topInset: 48        // top bar (~30 px) plus the margin
  readonly property var validMoves: ["top-left", "top", "top-right", "left", "center",
    "right", "bottom-left", "bottom", "bottom-right", "nudge-left", "nudge-right",
    "nudge-up", "nudge-down"]
  property real springOmega: moveOmega
  property bool moving: false
  property bool wandering: false
  property real targetRight: 0
  property real targetBottom: 0
  property real motionRight: 0
  property real motionBottom: 0
  property real velRight: 0
  property real velBottom: 0

  function screenWidth() { return window.screen ? window.screen.width : 1280 }
  function screenHeight() { return window.screen ? window.screen.height : 800 }
  function within(v, lo, hi) { return Math.round(Math.max(lo, Math.min(v, hi))) }
  // Limits for moves and wandering, as margins from the right and bottom edges.
  function safeRight(v) { return within(v, cornerMargin, screenWidth() - orbSize - cornerMargin) }
  function safeBottom(v) { return within(v, cornerMargin, screenHeight() - orbSize - topInset) }

  // Margins (right, bottom) of a named spot, or null for an unknown name.
  function spotFor(where) {
    var midR = safeRight((screenWidth() - orbSize) / 2)
    var midB = safeBottom((screenHeight() - orbSize) / 2)
    var farLeft = safeRight(1e9)
    var farTop = safeBottom(1e9)
    switch (where) {
    case "top-left": return [farLeft, farTop]
    case "top": return [midR, farTop]
    case "top-right": return [cornerMargin, farTop]
    case "left": return [farLeft, midB]
    case "center": return [midR, midB]
    case "right": return [cornerMargin, midB]
    case "bottom-left": return [farLeft, cornerMargin]
    case "bottom": return [midR, cornerMargin]
    case "bottom-right": return [cornerMargin, cornerMargin]
    }
    return null
  }

  // Offsets (right, bottom) of a nudge, or null.
  function nudgeFor(where) {
    switch (where) {
    case "nudge-left": return [nudgeStep, 0]
    case "nudge-right": return [-nudgeStep, 0]
    case "nudge-up": return [0, nudgeStep]
    case "nudge-down": return [0, -nudgeStep]
    }
    return null
  }

  // Starts a glide to (right, bottom). Mid-glide the velocity is kept, so a
  // new target blends in smoothly.
  function startMove(right, bottom, omega) {
    if (!moving) {
      motionRight = offsetRight
      motionBottom = offsetBottom
      velRight = 0
      velBottom = 0
    }
    targetRight = safeRight(right)
    targetBottom = safeBottom(bottom)
    springOmega = omega
    moving = true
  }

  function moveCommand(where) {
    var spot = spotFor(where)
    var nudge = nudgeFor(where)
    if (!spot && !nudge) return "unknown position '" + where + "', use one of: " + validMoves.join(", ")
    wanderTimer.stop()
    wandering = false
    if (spot) {
      startMove(spot[0], spot[1], moveOmega)
    } else {
      // Nudges start from where the orb is heading, so repeated nudges add up.
      var baseR = moving ? targetRight : offsetRight
      var baseB = moving ? targetBottom : offsetBottom
      startMove(baseR + nudge[0], baseB + nudge[1], moveOmega)
    }
    return "ok"
  }

  function startWander() {
    wandering = true
    pickWanderTarget()
  }

  // Glides to a random point on screen, then the timer picks the next one.
  // A wander glide can take longer than its interval (the spring has a long
  // tail), so it never "arrives" on its own: the spot is saved at each pick.
  function pickWanderTarget() {
    var r = cornerMargin + Math.random() * (safeRight(1e9) - cornerMargin)
    var b = cornerMargin + Math.random() * (safeBottom(1e9) - cornerMargin)
    startMove(r, b, wanderOmega)
    savePosition()
    wanderTimer.interval = 6000 + Math.floor(Math.random() * 4000)
    wanderTimer.restart()
  }

  // The orb brakes to a stop where it is; the spot is saved when it arrives.
  function stopWander() {
    wanderTimer.stop()
    wandering = false
    if (moving) startMove(motionRight, motionBottom, moveOmega)
    else savePosition()
  }

  // Drag takes over: whatever was moving or wandering stops where it is.
  function cancelMotion() {
    var was = moving || wandering
    wanderTimer.stop()
    wandering = false
    moving = false
    velRight = 0
    velBottom = 0
    targetRight = offsetRight
    targetBottom = offsetBottom
    if (was) savePosition()
  }

  // One spring step, called every frame while moving. Saves when it arrives.
  function stepMove(dt) {
    var w2 = springOmega * springOmega
    var damp = 2 * springOmega
    velRight += (w2 * (targetRight - motionRight) - damp * velRight) * dt
    velBottom += (w2 * (targetBottom - motionBottom) - damp * velBottom) * dt
    motionRight += velRight * dt
    motionBottom += velBottom * dt
    var arrived = Math.abs(targetRight - motionRight) < 0.3 && Math.abs(velRight) < 2
      && Math.abs(targetBottom - motionBottom) < 0.3 && Math.abs(velBottom) < 2
    if (arrived) {
      motionRight = targetRight
      motionBottom = targetBottom
      velRight = 0
      velBottom = 0
      moving = false
      offsetRight = Math.round(targetRight)
      offsetBottom = Math.round(targetBottom)
      savePosition()
      return
    }
    offsetRight = Math.round(motionRight)
    offsetBottom = Math.round(motionBottom)
  }

  Timer {
    id: wanderTimer
    repeat: false
    onTriggered: if (root.wandering) root.pickWanderTarget()
  }

  // Constant clock for the shader; frame-time based so it is smooth at any
  // refresh rate and stops costing anything while the orb is hidden. It also
  // runs while the orb glides, even when hidden, so moves finish in place.
  FrameAnimation {
    running: root.shown || root.moving
    onTriggered: {
      var dt = Math.min(frameTime, 0.05)
      root.clock += dt
      root.spin += dt * root.spinSpeed
      root.breathPhase += dt * (root.mood === "sleep" ? 0.55 : 1.25)
      var awakeTarget = root.mood === "sleep" ? 0 : 1
      root.awake += (awakeTarget - root.awake) * Math.min(1, dt * (awakeTarget > root.awake ? 6 : 1.5))
      // Exponential easing towards the targets.
      root.energy += (root.energyTarget - root.energy) * Math.min(1, dt * 4)
      var k = root.levelTarget > root.level ? 18 : 7
      root.level += (root.levelTarget - root.level) * Math.min(1, dt * k)
      if (root.moving) root.stepMove(dt)
    }
  }

  // Speech-like envelope while speaking and nobody feeds real loudness:
  // syllables of random strength with the odd short pause.
  Timer {
    id: syllables
    running: root.shown && root.mood === "speak"
      && Date.now() - root.lastExternalLevel > 400
    repeat: true
    interval: 120
    onTriggered: {
      if (Date.now() - root.lastExternalLevel <= 400) return
      root.levelTarget = Math.random() < 0.15 ? 0.0 : 0.25 + Math.random() * 0.75
      interval = 80 + Math.floor(Math.random() * 140)
    }
    onRunningChanged: if (!running && root.mood !== "speak") root.levelTarget = 0
  }

  ShellIpc {
    target: "ultron"
    function sleep(): string { return root.setMood("sleep") }
    function wake(): string { return root.setMood("listen") }
    function idle(): string { return root.setMood("idle") }
    function listen(): string { return root.setMood("listen") }
    function think(): string { return root.setMood("think") }
    function speak(): string { return root.setMood("speak") }
    function level(value: string): string {
      var v = Number(value)
      if (!isFinite(v)) return "not a number"
      root.lastExternalLevel = Date.now()
      root.levelTarget = Math.max(0, Math.min(1, v))
      return "ok"
    }
    function show(): string { root.shown = true; return "ok" }
    function hide(): string { root.shown = false; return "ok" }
    function toggle(): string { root.shown = !root.shown; return root.shown ? "shown" : "hidden" }
    function state(): string { return root.shown ? root.mood : "hidden" }
    function time(): string { return root.trackSummary() }
    function move(where: string): string { return root.moveCommand(where) }
    function wander(on: string): string {
      if (on === "on") { root.startWander(); return "ok" }
      if (on === "off") { root.stopWander(); return "ok" }
      return "use on or off"
    }
    function reset(): string { return root.moveCommand("bottom-right") }
    function confirm(requestJson: string): string { return confirmCard.ask(requestJson) }
  }

  PanelWindow {
    id: window
    visible: root.shown
    color: "transparent"
    implicitWidth: root.orbSize
    implicitHeight: root.orbSize
    anchors { bottom: true; right: true }
    // Grow around the sleeping orb's centre during a drag. Saved offsets
    // always describe its resting size.
    readonly property real restingScale: 0.55 + 0.45 * root.awake
    readonly property int growth: drag.dragged ? Math.round(root.orbSize * (1 - restingScale) / 2) : 0
    margins {
      bottom: Math.max(0, root.offsetBottom - window.growth)
      right: Math.max(0, root.offsetRight - window.growth)
    }
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.namespace: "ultron-orb"
    WlrLayershell.layer: WlrLayer.Top
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

    mask: Region {}

    Image {
      id: plasma
      source: Qt.resolvedUrl("plasma.png")
      visible: false
      smooth: true
      mipmap: true
    }

    ShaderEffect {
      anchors.fill: parent
      // Asleep: shrunk into the corner and dimmed; waking grows it back.
      transformOrigin: Item.BottomRight
      scale: drag.dragged ? 1 : window.restingScale
      opacity: drag.dragged ? 1 : 0.38 + 0.62 * root.awake
      property variant source: plasma
      property real time: root.clock
      property real energy: root.energy
      property real level: root.level
      property real spin: root.spin
      property real breath: Math.sin(root.breathPhase)
      fragmentShader: Qt.resolvedUrl("shaders/orb.frag.qsb")
    }
  }

  // Wayland keeps the press and release on the same surface. This transparent
  // panel receives the initial press through an orb-sized mask, then takes
  // full-screen input until release. Its origin stays fixed throughout.
  PanelWindow {
    id: inputWindow
    screen: window.screen
    visible: root.shown && !confirmCard.visible
    color: "transparent"
    anchors { top: true; bottom: true; left: true; right: true }
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.namespace: "ultron-orb-input"
    WlrLayershell.layer: drag.pressed ? WlrLayer.Overlay : WlrLayer.Top
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    mask: Region { item: drag.pressed ? drag : hitArea }

    // The central 62% of the shader, scaled about its bottom-right corner.
    Item {
      id: hitArea
      readonly property real size: root.orbSize * window.restingScale
      width: size * 0.62
      height: width
      x: inputWindow.width - root.offsetRight - size * 0.81
      y: inputWindow.height - root.offsetBottom - size * 0.81
    }

    MouseArea {
      id: drag
      anchors.fill: parent
      enabled: inputWindow.visible
      cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor

      property point pressPos
      property point grabOffset
      property bool dragged: false

      onPressed: (mouse) => {
        root.cancelMotion()
        pressPos = Qt.point(mouse.x, mouse.y)
        grabOffset = Qt.point(width - mouse.x - root.offsetRight, height - mouse.y - root.offsetBottom)
        dragged = false
      }

      onPositionChanged: (mouse) => {
        if (!pressed) return
        if (!dragged && Math.hypot(mouse.x - pressPos.x, mouse.y - pressPos.y)
            < Qt.styleHints.startDragDistance) return
        dragged = true
        root.offsetRight = root.clampRight(width - mouse.x - grabOffset.x)
        root.offsetBottom = root.clampBottom(height - mouse.y - grabOffset.y)
      }

      onCanceled: dragged = false

      onReleased: {
        if (dragged) {
          dragged = false
          root.savePosition()
        }
      }

      onDoubleClicked: {
        if (root.mood === "sleep") root.setMood("listen")
        else root.setMood("sleep")
      }
    }
  }
}
