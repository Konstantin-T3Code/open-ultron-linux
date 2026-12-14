import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Ultron in the bar. The glyph shows its mood: lit while it listens, thinks
// or speaks, dim while asleep. Left click wakes or sleeps it; right click
// opens a card with today's project time and the orb and board actions.
//
// The state comes straight from the orb's service (Service.qml), which the
// shell hands to this widget through bar.shell. Its mood, shown flag and
// project time are plain properties, so the bindings below update on change
// and nothing polls.
BarWidget {
  id: root
  moduleName: "open-ultron.ultron-orb"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  readonly property var ultron: bar && bar.shell
    ? bar.shell.serviceFor("open-ultron.ultron-orb") : null
  readonly property bool connected: !!ultron

  // Defaults while the service is not there (for example in agent look).
  // The bindings below take over as soon as the service exists.
  property string mood: "sleep"
  property bool orbShown: true
  property real projectSeconds: 0

  Binding { target: root; property: "mood"; when: root.connected; value: root.ultron ? root.ultron.mood : "sleep" }
  Binding { target: root; property: "orbShown"; when: root.connected; value: root.ultron ? root.ultron.shown : true }
  Binding { target: root; property: "projectSeconds"; when: root.connected; value: root.ultron ? root.ultron.trackProject : 0 }

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  readonly property string moodKey: ["sleep", "idle", "listen", "think", "speak"].indexOf(mood) >= 0
    ? mood : "sleep"
  readonly property bool awake: moodKey !== "sleep"
  readonly property bool busy: moodKey === "listen" || moodKey === "think" || moodKey === "speak"
  readonly property int projectMinutes: Math.floor(projectSeconds / 60)
  readonly property string timeText: projectMinutes > 0
    ? strings.tn("time.minutes", projectMinutes).arg(Commons.I18n.formatNumber(projectMinutes))
    : strings.t("time.none")

  property bool popupOpen: false
  function close() { popupOpen = false }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    // md-brain
    text: "\u{F09D1}"
    active: root.busy
    tooltipText: strings.t("tooltip." + root.moodKey)
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) {
        root.popupOpen = !root.popupOpen
      } else if (mouseButton === Qt.LeftButton) {
        root.bar.run(root.awake ? "omarchy-shell ultron sleep" : "omarchy-shell ultron wake")
      }
    }
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(260))
    contentHeight: popup.fittedContentHeight(column.implicitHeight)

    Column {
      id: column
      width: parent.width
      spacing: Style.space(6)

      Text {
        textFormat: Text.PlainText
        text: strings.t("title")
        color: Commons.Color.popups.text
        font.family: Style.font.family
        font.pixelSize: Style.font.subtitle
        font.bold: true
      }
      Text {
        textFormat: Text.PlainText
        text: strings.t("mood." + root.moodKey)
        color: Commons.Color.popups.text
        font.family: Style.font.family
        font.pixelSize: Style.font.body
      }
      Text {
        textFormat: Text.PlainText
        width: parent.width
        wrapMode: Text.WordWrap
        text: root.timeText
        color: Qt.darker(Commons.Color.popups.text, 1.3)
        font.family: Style.font.family
        font.pixelSize: Style.font.bodySmall
      }

      Button {
        width: parent.width
        leftAlign: true
        text: root.orbShown ? strings.t("button.hideOrb") : strings.t("button.showOrb")
        foreground: Commons.Color.popups.text
        onClicked: root.bar.run("omarchy-shell ultron toggle")
      }
      Button {
        width: parent.width
        leftAlign: true
        text: strings.t("button.corner")
        foreground: Commons.Color.popups.text
        onClicked: root.bar.run("omarchy-shell ultron reset")
      }
      Button {
        width: parent.width
        leftAlign: true
        text: strings.t("button.board")
        foreground: Commons.Color.popups.text
        onClicked: {
          root.close()
          // The brain installer links the CLI here, independent of the shell PATH.
          Quickshell.execDetached([Quickshell.env("HOME") + "/.config/ultron/ultron", "board"])
        }
      }
      Button {
        width: parent.width
        leftAlign: true
        text: strings.t("button.timeReport")
        foreground: Commons.Color.popups.text
        onClicked: {
          root.close()
          // Today's tracked project time from the orb's own tracker. The text is
          // passed as one argument, never through a shell.
          Quickshell.execDetached(["omarchy-notification-send", "Ultron", root.timeText])
        }
      }
    }
  }
}
