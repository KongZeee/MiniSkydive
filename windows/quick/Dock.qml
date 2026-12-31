import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Window {
    id: dock
    objectName: "dock"
    title: "MiniSkydive Quick"
    color: "transparent"
    flags: Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint
    width: Math.min(glass ? 560 : 610, Screen.desktopAvailableWidth-24)
    height: glass ? 52 : 66
    property bool clearMaterial: false
    property bool demo: false
    property bool pending: false
    property bool opening: false
    property bool taskBusy: false
    property bool canPause: false
    property bool manualPause: false
    property bool handingOff: false
    property bool busy: pending || taskBusy || handingOff || hearing
    property bool live: false
    property string liveMode: ""
    property bool speechHold: false
    property bool hearing: false
    property bool transcribing: false
    property string voiceDraft: ""
    readonly property bool redirecting: busy && entry.text.trim().length>0 && !entry.inputMethodComposing
    property bool online: false
    property string phase: ""
    property string lastReceipt: ""
    property real taskStart: 0
    property real phaseStart: 0
    property int phaseElapsed: 0
    property int elapsed: 0
    onBusyChanged:{
        taskStart=phaseStart=bridge.clockSeconds();elapsed=phaseElapsed=0
        if(!busy){canPause=false;manualPause=false}
    }
    onPhaseChanged:{phaseStart=bridge.clockSeconds();phaseElapsed=0}
    Timer {
        interval:250; running:dock.busy && dock.visible; repeat:true
        onTriggered:{
            let now=bridge.clockSeconds()
            dock.elapsed=Math.floor(now-dock.taskStart)
            dock.phaseElapsed=Math.floor(now-dock.phaseStart)
        }
    }
    function phaseText() {
        if (handingOff) return t("正在切换指令…","Switching tasks…")
        if (hearing) {
            if (voiceDraft.length) return voiceDraft
            if (transcribing) return t("正在识别…","Transcribing…")
            return taskBusy ? t("已暂停，正在听…","Paused · listening…") : t("正在听…","Listening…")
        }
        if (manualPause) return t("已暂停 · 说“继续”或点播放","Paused · say resume or tap play")
        if (opening) return t("正在本机打开目标…","Opening on this PC…")
        if (pending) return t("正在启动本地服务…","Starting local service…")
        if (phase==="Local") return t("正在切换应用…","Switching apps…")
        if (phase==="LocalWeb") return t("正在打开网页…","Opening the page…")
        if (phase==="LocalLinks") return t("正在读取 B 站排行榜…","Reading the Bilibili chart…")
        if (phase==="LocalVideo") return t("正在确认视频页…","Checking the video page…")
        if (phase==="LocalVision") return t("正在本机识别窗口文字…","Reading the window locally…")
        if (phase==="LocalAction") return t("正在本机操作并核对结果…","Acting and verifying locally…")
        if (phase==="Waiting") return phaseElapsed>=10 ? t("模型响应较慢…","Still waiting…") :
                                                   t("等待模型回复…","Waiting for model…")
        if (phase==="Planning") return t("正在规划…","Planning…")
        if (phase==="Verifying") return t("操作已执行，正在复核…","Actions ran. Verifying…")
        if (phase==="Tool") return t("正在使用工具…","Using a tool…")
        if (phase==="Search") return t("正在检索…","Searching…")
        return lastReceipt || t("正在执行任务…","Working…")
    }
    property string lastText: ""
    property bool partialText: false
    property var cfg: bridge.initial()
    property bool systemLight:bridge.systemLight()
    property string hotkey:bridge.chord()
    property bool light: cfg.theme==="light" || (cfg.theme==="auto" && systemLight)
    property bool glass: cfg.theme==="glass"
    property bool cn: cfg.zh
    readonly property color fg:light?"#14203a":glass?"#ffffff":"#f5f9ff"
    readonly property color sub:light?"#495c72":glass?"#f5f9ff":"#bed2e8"
    readonly property color muted:light?"#63778d":glass?"#f1f5fc":"#afc2da"
    readonly property color accent: light?"#005cc2":glass?"#c6faff":"#81deff"
    readonly property color card: light?"#91ffffff":"#1173a5da"
    readonly property color edge: light?"#2d0c385d":"#23b3daff"
    readonly property string family:cn?"Microsoft YaHei UI":"Segoe UI Variable"
    property var recent:[]
    property int queued: 0
    property real cursorX: 0.35
    property real highlight: hover.hovered||demo?1:0
    Behavior on cursorX {NumberAnimation {duration:140;easing.type:Easing.OutQuad}}
    Behavior on highlight {NumberAnimation {duration:260}}
    function t(zh,en) { return cn?zh:en }
    function openTab(index){panel.openTab(index)}
    function note(txt, partial, ttl, accent) {
        if (!dock.visible || dock.handingOff || !txt || !String(txt).trim().length) return
        if (reply.visible && (reply.choiceToken || reply.retryId)) return
        lastText=String(txt)
        partialText=!!partial
        if (cfg.route_replies_to_captions!==false) {
            if (reply.visible) reply.hide()
            annotations.caption(lastText,partialText,ttl,accent)
        } else if (!partialText) {
            reply.showMessage(lastText)
        }
    }
    function dismissAnswer() {
        annotations.dismissCaption()
        if (partialText) lastText=""
        partialText=false
    }
    function reviewAnswer() {
        if (!lastText || partialText || reply.choiceToken || reply.retryId) return
        if (reply.visible) {reply.hide();return}
        annotations.dismissCaption()
        reply.showMessage(lastText,"",true)
    }
    function restoreTask(txt) {entry.text=txt;entry.forceActiveFocus()}
    function attempt() {
        if (!entry.inputMethodComposing && entry.text.trim().length && bridge.submit(entry.text.trim()))entry.clear()
    }
    function sample(){
        live=true; hearing=true; online=true
        note(t("已准备好。点击左边的声波可以暂停语音。","Ready. Tap the waveform to pause."))
    }
    function bench(){
        demo=true; live=true; hearing=true; online=true
        marks.simulate()
        benchTimer.start()
    }
    property bool benchRight: false
    Timer {
        id:benchTimer; interval:150; repeat:true
        onTriggered:{
            dock.benchRight=!dock.benchRight
            dock.cursorX=dock.benchRight?.89:.07
            optics.aim(dock.benchRight?.89:.07,dock.benchRight?.68:-.68)
            marks.simulate()
        }
    }
    Connections {
        target: bridge
        function onChanged(kind,v) {
            switch(kind){
            case "system_light":dock.systemLight=v;break
            case "llada_state":
                dock.liveMode=String(v);dock.live=!!v;dock.hearing=dock.transcribing=false
                if(!v)dock.speechHold=false
                if(!v && dock.partialText)dock.dismissAnswer()
                break
            case "speech_hold":dock.speechHold=!!v;break
            case "llada_silence":if(dock.partialText)dock.dismissAnswer();break
            case "live_state": dock.live=!!v.on; dock.hearing=dock.transcribing=false;dock.voiceDraft="";break
            case "draft": if(dock.live)dock.voiceDraft=String(v);break
            case "handoff":dock.handingOff=v;if(v)dock.dismissAnswer();break
            case "withdrawn":dock.taskBusy=dock.recent.some(function(e){return e.state==="active"});break
            case "settings":dock.cfg=v; if(!dock.cfg.virtual_cursor)marks.hideCursor()
                if(v.route_replies_to_captions===false)dock.dismissAnswer()
                break
            case "history":dock.recent=v;break
            case "queued":dock.queued=Number(v);break
            case "session_started":dock.online=true;break
            case "reset_model":dock.online=false;dock.taskBusy=false;dock.phase="";dock.dismissAnswer();dock.lastText="";reply.hide();break
            case "started":dock.lastReceipt="";dock.taskBusy=true;dock.phase="";if(dock.partialText)dock.dismissAnswer();reply.hide();break
            case "receipt":dock.lastReceipt=v;break
            case "manual_pause":dock.manualPause=v;break
            case "pending":dock.pending=v;if(v){reply.hide();if(dock.partialText)dock.dismissAnswer()}break
            case "opening":dock.opening=v;break
            case "restore":if(v && !entry.text.length)entry.text=v;break
            case "task":
                if (!dock.recent.length || dock.recent[0].id!==v.id) break
                dock.taskBusy=v.state==="active"
                dock.canPause=v.canPause===true && dock.taskBusy
                dock.manualPause=dock.canPause && v.paused===true
                if (!v.verified || !v.verified.length) dock.lastReceipt=""
                if (!dock.taskBusy) dock.phase=""
                if (dock.taskBusy && reply.visible && !reply.choiceToken && !reply.retryId) reply.hide()
                if (dock.visible && v.artifact && v.verified && !dock.taskBusy)
                    dock.note(v.verified[v.verified.length-1])
                if (dock.visible && v.failureText) {dock.dismissAnswer();reply.showFailure(v)}
                if (dock.visible && v.state==="unverified")
                    dock.note(dock.t("已执行部分操作，复核未完成。请确认当前结果。","Some actions ran. Verification was unavailable. Check the result."))
                if (dock.visible && v.state==="completed_unverified" && !reply.visible)
                    dock.note(dock.t("操作已执行，未能完成复核。","Actions ran. Verification was unavailable."))
                if (dock.visible && v.state==="partial")
                    dock.note(dock.t("部分步骤已核对，已停止后续操作。","Some steps were verified. Stopped here."))
                if (dock.visible && v.state==="waiting_user")
                    dock.note(dock.t("没有找到唯一可用的目标，请核对窗口和控件名称。","Check the active window and the target name."))
                if (dock.visible && v.state==="taken_over")
                    dock.note(v.stopReason || dock.t("无法确认操作目标，已停止。","Could not verify the target. Stopped."))
                break
            case "panel":dock.openTab(v);break
            case "choices":if(dock.visible){dock.dismissAnswer();reply.showChoices(v)}break
            case "dismiss_choices":if(reply.choiceToken)reply.hide();break
            case "ink":
                if(v.shape==="caption")dock.note(v.params.text,false,v.ttl_ms,v.color)
                else if(v.shape==="clear"){
                    if (dock.partialText) dock.dismissAnswer()
                    marks.clearAll();annotations.retireAll()
                    if (!reply.choiceToken && !reply.retryId) reply.hide()
                }
                else annotations.ink(v)
                break
            case "answer_delta":dock.note(v,true);break
            case "clear_overlay":dock.dismissAnswer();marks.clearAll();annotations.clearAll();break
            case "say":case "uipi_warn":dock.note(v);break
            case "status":
                var label=String(v[0]).toLowerCase()
                dock.transcribing=dock.live && label==="transcribing"
                dock.hearing=dock.live && (label==="hearing" || dock.transcribing)
                if(!dock.hearing)dock.voiceDraft=""
                if (["thinking","planning","working","search","action","tool"].indexOf(label)>=0) {
                    dock.taskBusy=true
                    dock.phase=(v[1]!==v[0]) ? String(v[1]):""
                }
                if(["paused","idle","listening","offline","reconnecting"].indexOf(label)>=0) {
                    dock.phase=""
                    dock.taskBusy=dock.recent.some(function(e){return e.state==="active"})
                }
                if(["offline","reconnecting"].indexOf(label)>=0) {
                    dock.online=false
                    if(dock.visible)dock.note(dock.t("连接已断开，请检查本地服务后重试。","Disconnected. Check the local service and retry."))
                }
                break
            case "cursor":annotations.aim(v[0],v[1]);if(dock.cfg.virtual_cursor)marks.moveAt(v[0],v[1],v[2]);break
            case "ripple":if(dock.cfg.virtual_cursor)marks.pulse(v[0],v[1]);break
            case "stop":
                dock.opening=dock.pending=dock.taskBusy=dock.hearing=dock.transcribing=dock.handingOff=false
                dock.voiceDraft=dock.phase="";dock.dismissAnswer();marks.clearAll();annotations.clearAll();reply.hide();break
            case "clear":dock.dismissAnswer();marks.clearAll();annotations.clearAll();if(!reply.choiceToken&&!reply.retryId)reply.hide();break
            }
        }
    }
    onClosing: function(close) { close.accepted=false; bridge.action("quit") }
    onXChanged: if(reply.visible) bridge.place("reply")
    onYChanged: if(reply.visible) bridge.place("reply")
    Shortcut {sequence:"Ctrl+,";onActivated:dock.openTab(0)}
    Shortcut {sequence:"Ctrl+Q";onActivated:bridge.action("quit")}
    Shortcut {sequence:"Escape";onActivated:bridge.action("stop")}
    Frost {
        id: shell; anchors.fill:parent
        light:dock.light; glass:dock.glass;clearMaterial:dock.clearMaterial
        shine:dock.cursorX;glow:dock.highlight
    }
    GlassMotion {
        id:optics
        anchors.fill:parent
        enabledGlass:dock.glass && dock.clearMaterial
        hot:entry.activeFocus || dock.hearing
    }
    HoverHandler {
        id:hover
        blocking:false
        onPointChanged:{
            if(hovered) {
                if(dock.clearMaterial)optics.aim(point.position.x/dock.width,2*point.position.y/dock.height-1)
                else dock.cursorX=Math.max(.01,Math.min(.99,point.position.x/dock.width))
            }
        }
        onHoveredChanged:if(!hovered && !dock.demo)optics.leave()
    }
    MouseArea {
        anchors.fill:parent
        cursorShape:Qt.OpenHandCursor
        onPressed:bridge.drag("dock")
    }
    RowLayout {
        anchors.fill:parent; anchors.leftMargin:dock.glass?4:9; anchors.rightMargin:dock.glass?9:12
        spacing:dock.glass?0:3
        Glyph {
            name:"grip"; ink:dock.muted;stroke:3.4
            Layout.preferredWidth:dock.glass?12:15; Layout.preferredHeight:15
            opacity:.78
        }
        AbstractButton {
            id: mic
            objectName:"mic"
            readonly property string stateKey: dock.hearing ? "st_hearing" : dock.pending ? "st_connecting" :
                dock.busy ? "st_working" : !dock.live ? "st_paused" : "st_listening"
            readonly property color statusColor: !dock.live ? dock.sub : dock.hearing || dock.busy ? "#c6faff" : "#adffe0"
            Layout.preferredWidth:dock.glass ? statusLabel.width+44 : 46
            Layout.preferredHeight:dock.glass ? 36 : 46
            hoverEnabled:true
            Accessible.name:dock.live?dock.t("暂停语音","Pause voice"):dock.t("开启语音","Start voice")
            ToolTip.text:Accessible.name;ToolTip.visible:hovered;ToolTip.delay:480
            onClicked: bridge.action("mic")
            padding:0
            scale:down?.88:hovered?1.06:1
            Behavior on scale{ NumberAnimation{duration:155;easing.type:Easing.OutCubic} }
            HoverHandler{cursorShape:Qt.PointingHandCursor}
            background:Rectangle {
                radius:height/2
                color:mic.down?"#4affffff":mic.hovered||mic.activeFocus?"#36ffffff":"#17f5f9ff"
                border.width:dock.glass?0:1;border.color:mic.activeFocus?"#fcffff":"#9df3faff"
                gradient:dock.glass ? null : colorFill
                Gradient {
                    id:colorFill
                    GradientStop {position:0;color:dock.live?"#58f5c2":"#79e9ff";Behavior on color{ColorAnimation{duration:220}}}
                    GradientStop {position:.55;color:dock.live?"#08a6b0":"#347afa";Behavior on color{ColorAnimation{duration:220}}}
                    GradientStop {position:1;color:dock.live?"#0953a8":"#5542cf";Behavior on color{ColorAnimation{duration:220}}}
                }
                Rectangle {visible:!dock.glass;anchors.fill:parent; anchors.margins:3;radius:width/2;color:"transparent";border.color:"#52f4ffff"}
            }
            contentItem: Item {
                GlassInk {
                    id:statusLabel; x:36; chinese:dock.cn
                    key:dock.glass ? mic.stateKey : ""
                }
                GlassInk {
                    x:6; key:dock.glass?"mic_off":"";icon:true
                    opacity:dock.live?0:1
                    Behavior on opacity {NumberAnimation{duration:160}}
                }
                Glyph {
                    visible:!dock.glass;anchors.centerIn:parent
                    name:"mic";width:23;height:width;stroke:2
                    ink:"white"
                    opacity:dock.live?0:1
                    Behavior on opacity {NumberAnimation{duration:160}}
                }
                Row {
                    spacing:2.6;anchors.verticalCenter:parent.verticalCenter
                    x:dock.glass?8:(parent.width-width)/2;opacity:dock.live?1:0
                    layer.enabled:dock.clearMaterial && dock.live
                    layer.effect:InkShadow {}
                    Behavior on opacity {NumberAnimation{duration:160}}
                    Repeater {
                        model:5
                        Rectangle{
                            id: waveBar
                            required property int index
                            width:2.55;height:[10,18,25,16,11][index];radius:1.26
                            color:dock.glass?mic.statusColor:"white";anchors.verticalCenter:parent.verticalCenter
                            SequentialAnimation on scale {
                                running:dock.live && dock.visible
                                loops:Animation.Infinite
                                ScaleAnimator {from:.38;to:1;duration:(dock.hearing?145:440)+waveBar.index*27; easing.type:Easing.InOutSine}
                                ScaleAnimator {from:1;to:.38;duration:(dock.hearing?170:360)+(5-waveBar.index)*18; easing.type:Easing.InOutSine}
                            }
                        }
                    }
                }
            }
        }
        Item {
            Layout.fillWidth:true;Layout.fillHeight:true;Layout.leftMargin:10;Layout.rightMargin:5
            TextInput {
                id:entry
                objectName:"command"
                width:parent.width;anchors.verticalCenter:parent.verticalCenter
                verticalAlignment:TextInput.AlignVCenter
                font.family:dock.family;font.pixelSize:15;font.hintingPreference:Font.PreferNoHinting
                color:dock.fg;clip:true
                layer.enabled:dock.clearMaterial && entry.activeFocus
                layer.effect:InkShadow {}
                selectionColor:"#446aff";selectedTextColor:"white"
                selectByMouse:true
                onTextEdited: if (dock.taskBusy) bridge.editing(text.trim().length>0 || inputMethodComposing)
                onPreeditTextChanged: if (dock.taskBusy && preeditText.length) bridge.editing(true)
                onInputMethodComposingChanged: if (dock.taskBusy && !inputMethodComposing)
                    Qt.callLater(function() {if (dock.taskBusy && !entry.inputMethodComposing && !entry.text.length) bridge.editing(false)})
                onAccepted:dock.attempt()
            }
            GlassInk {
                id:prompt; x:-4; chinese:dock.cn
                key:dock.glass?(dock.live?"bar_placeholder":"bar_placeholder_paused"):""
                visible:dock.glass && !dock.liveMode && !dock.busy && !entry.activeFocus && !entry.displayText.length &&
                        !entry.preeditText.length && width<=parent.width+8 && status===Image.Ready
                MouseArea {anchors.fill:parent;cursorShape:Qt.IBeamCursor;onClicked:entry.forceActiveFocus()}
            }
            Text {
                objectName:"phaseLabel"
                visible:!prompt.visible && !entry.displayText.length && !entry.preeditText.length &&
                        (dock.busy || !!dock.liveMode || !dock.glass || !entry.activeFocus)
                anchors.fill:parent;verticalAlignment:Text.AlignVCenter
                anchors.leftMargin:dock.busy && entry.activeFocus ? 4 : 0
                layer.enabled:dock.clearMaterial && visible
                layer.effect:InkShadow {}
                font:entry.font;color:dock.busy||dock.live?dock.accent:dock.sub
                elide:dock.hearing && dock.voiceDraft.length ? Text.ElideLeft : Text.ElideRight
                textFormat:Text.PlainText
                text:dock.speechHold && dock.busy?dock.t("操作已暂停，正在听你说…","Actions paused · Listening…"):
                     dock.busy?dock.phaseText()+(dock.queued?dock.t("  排队 ","  Queued ")+dock.queued:""):
                     dock.liveMode==="connecting"?dock.t("正在连接 LLaDA Live…","Connecting to LLaDA Live…"):
                     dock.liveMode==="thinker"?dock.t("Live · 正在听，文字回复","Live · Listening, text replies"):
                     dock.liveMode==="web"?dock.t("Live · 正在听，随时可以改口","Live · Listening, interrupt anytime"):
                     dock.glass?(dock.live ? dock.t("向 MiniSkydive 提问，或直接说话…","Ask MiniSkydive, or just speak…"):
                        dock.t("语音已暂停，仍可输入指令…","Voice paused. Type a request…")):
                     dock.hearing?dock.t("正在听…","Listening…"):
                     dock.live?dock.t("语音已开启，随时可以打断","Listening · interrupt anytime"):
                     dock.t("输入指令，或点击麦克风说话","Type a request or tap the mic")
                MouseArea {anchors.fill:parent; cursorShape:Qt.IBeamCursor;onClicked:entry.forceActiveFocus()}
            }
            Rectangle {
                anchors.bottom:parent.bottom;anchors.bottomMargin:12
                width:parent.width;height:1; opacity:entry.activeFocus?.62:0
                color:dock.accent
                Behavior on opacity {NumberAnimation{duration:190}}
            }
            Item {
                anchors.bottom:parent.bottom;anchors.bottomMargin:6;width:parent.width;height:2;clip:true;visible:dock.busy
                Rectangle{
                    width:parent.width*.38;height:2
                    gradient:Gradient {
                        orientation: Gradient.Horizontal
                        GradientStop{position:0;color:"transparent"}
                        GradientStop{position:.52;color:dock.accent}
                        GradientStop{position:1;color:"transparent"}
                    }
                    XAnimator on x { from:-100; to:375;duration:1250;loops:Animation.Infinite;running:dock.busy && dock.visible }
                }
            }
        }
        Rectangle {
            objectName:"waitBadge"
            visible:dock.busy && !dock.redirecting
            Layout.preferredWidth:58; Layout.preferredHeight:26; Layout.rightMargin:6
            radius:13; color:dock.light?"#160054bb":"#3f0b2335"
            Text {
                objectName:"elapsedTime"
                anchors.centerIn:parent; font.family:"Consolas";font.pixelSize:14;font.bold:true
                color:dock.phaseElapsed>=10 && dock.phase==="Waiting" ? (dock.light?"#904100":"#ffdf91") : dock.fg
                text:String(Math.floor(dock.elapsed/60)).padStart(2,"0")+":"+String(dock.elapsed%60).padStart(2,"0")
                layer.enabled:dock.clearMaterial && visible
                layer.effect:InkShadow {}
            }
        }
        Tool {
            id:redirectButton;objectName:"redirect";visible:dock.redirecting
            glyph:"send";ink:"white";tinted:true;fill:"#276deb";Layout.rightMargin:5
            tip:dock.t("回车改口 · /ask 并行问答 · /next 排队","Enter to replace · /ask a question · /next to queue")
            background:Rectangle{radius:width/2;color:redirectButton.fill}
            onClicked:dock.attempt()
        }
        Tool {
            objectName:"pauseTask";visible:dock.canPause && dock.taskBusy && !dock.redirecting && !dock.handingOff
            glyph:dock.manualPause?"play":"pause";ink:dock.fg;size:19
            tip:dock.manualPause?dock.t("重新检查并继续","Recheck and resume"):dock.t("暂停任务","Pause task")
            onClicked:bridge.action(dock.manualPause?"resume":"pause")
        }
        Tool {
            id:sendButton;objectName:"send"
            visible:dock.busy || entry.text.trim().length>0; glyph:dock.busy?"stop":"send"
            tip:dock.busy?dock.t("停止任务 · Esc","Stop · Esc"):dock.t("发送 · Enter","Send · Enter")
            ink:"white";tinted:true;fill:dock.busy?"#e54c61":"#276deb"
            background:Rectangle{radius:width/2;color:sendButton.fill}
            onClicked:dock.busy?bridge.action("stop"):dock.attempt()
        }
        Rectangle {Layout.preferredHeight:23;Layout.preferredWidth:1;Layout.leftMargin:5;Layout.rightMargin:6;color:dock.light?"#30081530":"#42b2caef"}
        Tool {
            objectName:"reviewAnswer";glyph:"transcript";ink:dock.fg
            visible:dock.lastText.length>0 && !dock.partialText && !dock.busy && !reply.choiceToken && !reply.retryId
            tip:dock.t("查看或复制上次回复","Review or copy last answer")
            onClicked:dock.reviewAnswer()
        }
        Tool {glyph:"clear";tip:dock.t("清除标注","Clear annotations");ink:dock.sub; onClicked:bridge.action("clear")
            layer.enabled:dock.clearMaterial; layer.effect:InkShadow {}}
        Tool {glyph:"history";originalIcon:dock.glass?"list":"";tip:dock.t("任务记录","History");ink:dock.sub; onClicked:dock.openTab(4)}
        Tool {glyph:"sliders";originalIcon:dock.glass?"gear":"";tip:dock.t("设置 · Ctrl+,","Settings · Ctrl+,");ink:dock.fg; onClicked:dock.openTab(0)}
        Rectangle {Layout.preferredHeight:21;Layout.preferredWidth:1;Layout.leftMargin:2;Layout.rightMargin:2;color:dock.light?"#30081530":"#42b2caef"}
        Tool {objectName:"hideButton";glyph:"hide";size:20;ink:dock.fg
              layer.enabled:dock.clearMaterial; layer.effect:InkShadow {}
              tip:dock.t("隐藏到托盘并暂停","Hide and pause")+(dock.hotkey?" · "+dock.hotkey:"")
              onClicked:bridge.action("hide")}
        Tool {objectName:"quitButton";glyph:"close";tip:dock.t("退出程序 · Ctrl+Q","Quit · Ctrl+Q")
              originalIcon:dock.glass&&!hovered?"close":""
              ink:hovered?"#ff8e98":dock.fg;size:20;onClicked:bridge.action("quit")}
    }
    Panel { id:panel; ui:dock;transientParent:null }
    Marks { id:annotations; ui:dock;transientParent:null }
    Pointer { id:marks; ui:dock;viewport:annotations;transientParent:null }
    Window {
        id:reply; objectName:"reply"; title:"MiniSkydive"
        property bool clearMaterial:false
        property string retryId:""
        property string choiceToken:""
        property var choices:[]
        flags:Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint|Qt.NoDropShadowWindowHint|Qt.WindowDoesNotAcceptFocus
        transientParent:null
        color:"transparent";width:Math.min(dock.cfg.route_replies_to_captions ? 550:440,dock.width)
        height:choices.length ? 58+choiceList.implicitHeight : Math.min(202,Math.max(58,replyTxt.contentHeight+34))
        function showChoices(data) {
            showMessage(dock.t("找到多个匹配项，请选择一个","Choose a match"),"",true)
            choiceToken=data.token
            choices=data.names
        }
        onVisibleChanged:if(!visible) {
            retryId=""
            if(choiceToken){
                var token=choiceToken
                choiceToken=""
                choices=[]
                bridge.dismiss(token)
            }
        }
        function showFailure(row) {
            showMessage(row.failureText,row.retryable ? row.id : "",true)
        }
        function showMessage(txt,taskId,persistent){
            expire.stop()
            if(choiceToken)bridge.dismiss(choiceToken)
            choiceToken=""
            choices=[]
            retryId=taskId || ""
            replyTxt.text=txt
            bridge.place("reply")
            if(!visible){show();fade.restart()}
            if(!persistent)expire.restart()
        }
        onHeightChanged:if(visible)bridge.place("reply")
        Timer {id:expire; interval:Math.min(30000,7500+replyTxt.text.length*55);onTriggered:if(!replyHover.hovered)reply.hide();else restart()}
        HoverHandler {id:replyHover}
        Frost {
            anchors.fill:parent; radius:17; light:dock.light;glass:dock.glass; sheet:true
            clearMaterial:reply.clearMaterial
            layer.enabled:reply.clearMaterial
            layer.effect:InkShadow {}
            NumberAnimation on opacity {id:fade;from:.08;to:1;duration:150;running:false}
            Flickable {
                x:18;y:14;width:Math.max(1,replyActions.x-x-8);height:reply.choices.length ? 28 : parent.height-28
                contentHeight:replyTxt.contentHeight;clip:true
                boundsBehavior:Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar{}
                Text {id:replyTxt; objectName:"replyText"; width:parent.width; font.family:dock.family; font.pixelSize:15;color:dock.fg
                    textFormat:Text.PlainText;wrapMode:Text.Wrap;lineHeight:1.22; onTextChanged:parent.parent.contentY=0}
            }
            Column {
                id:choiceList
                x:12;y:46;width:parent.width-24;spacing:5
                Repeater {
                    model:reply.choices
                    delegate: Rectangle {
                        id:option
                        required property int index
                        required property string modelData
                        objectName:"choice"+index
                        width:choiceList.width; height:Math.max(36,optionLabel.implicitHeight+12); radius:9
                        color:buttonHover.hovered ? (dock.light?"#220863ce":"#454d9fff") :
                                                  (dock.light?"#0f203860":"#1fffffff")
                        border.width:1;border.color:buttonHover.hovered?dock.accent:dock.edge
                        Text {
                            id:optionLabel
                            anchors.left:parent.left;anchors.right:parent.right;anchors.margins:12
                            anchors.verticalCenter:parent.verticalCenter
                            font.family:dock.family;font.pixelSize:14;color:dock.fg
                            textFormat:Text.PlainText;text:option.modelData;wrapMode:Text.WrapAnywhere
                        }
                        HoverHandler {id:buttonHover;cursorShape:Qt.PointingHandCursor}
                        TapHandler {
                            enabled:!dock.busy
                            onTapped:bridge.choose(reply.choiceToken,option.index)
                        }
                    }
                }
            }
            Row {
                id:replyActions
                anchors.right:parent.right;anchors.top:parent.top;anchors.rightMargin:10
                anchors.topMargin:reply.retryId ? (parent.height-height)/2 : 10
                RetryButton {
                    objectName:"retryButton"; ui:dock
                    visible:!!reply.retryId; enabled:!dock.busy
                    onClicked:if(bridge.retry(reply.retryId))reply.hide()
                }
                Tool {visible:!reply.retryId && !reply.choiceToken;glyph:"copy";ink:dock.sub;size:16;tip:dock.t("复制","Copy");onClicked:bridge.clipboard(replyTxt.text)}
                Tool {glyph:"close";ink:dock.sub;size:16;tip:dock.t("关闭","Close");onClicked:reply.hide()}
            }
        }
    }
}
