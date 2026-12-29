import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Window {
    id: panel
    required property var ui
    objectName:"panel"
    flags:Qt.Tool|Qt.FramelessWindowHint|Qt.WindowStaysOnTopHint|Qt.NoDropShadowWindowHint
    color:"transparent"
    width:Math.min(782,Screen.desktopAvailableWidth-24)
    height:Math.min(548,Screen.desktopAvailableHeight-34)
    title:"MiniSkydive · "+t("设置","Settings")
    property int current:0
    property color fg:ui.fg
    property color sub:ui.sub
    property color muted:ui.muted
    property color accent:ui.accent
    property color edge:ui.edge
    property bool light:ui.light
    property bool clearMaterial:false
    property string family:ui.family
    property string notice:""
    property var nav:[t("模型连接","Connection"),t("语音","Voice"),t("桌面控制","Desktop"),t("外观","Appearance"),t("任务记录","History")]
    property var icons:["model","mic","desktop","sliders","history"]
    property var protocols:["deepseek","openai_realtime","gemini_live"]
    property var profiles:["sensevoice-small","paraformer-zh","whisper-small"]
    property var themes:["glass","light","dark","auto"]
    property var langList:["auto","zh-CN","en"]
    property var screens:["auto"].concat(ui.cfg.displays.map(function(i){return i.id}))
    function t(a,b){return ui.t(a,b)}
    function retryTask(taskId){
        // Retrying refreshes the list and destroys the clicked delegate synchronously.
        hide()
        bridge.retry(taskId)
    }
    function index(a,k){return Math.max(0,a.indexOf(k))}
    function openTab(n){
        current=n
        if(!visible){
            loadForm()
            bridge.place("panel")
            show()
            lift.restart()
        }
        raise();requestActivate()
    }
    function loadForm(){
        let v=ui.cfg
        protocol.selected=index(protocols,v.dialect)
        endpoint.text=v.url
        modelName.text=v.model==="your-vision-model"?"":v.model
        credential.clear(); asrKey.clear()
        asrMode.selected=v.asr_mode==="http"?1:0
        asrProfile.selected=index(profiles,v.asr_profile)
        speechUrl.text=v.asr_endpoint||""; speechModel.text=v.asr_model||""
        tts.checked=v.tts_enabled;voice.text=v.tts_voice||""
        ttsMode.selected=v.tts_mode==="http"?1:0
        ttsUrl.text=v.tts_endpoint||"";ttsModel.text=v.tts_model||""
        device.selected=v.device_target==="android"?1:0
        display.selected=index(screens,v.display_target)
        edgeSize.value=v.capture_max_edge
        quality.value=v.capture_jpeg_quality
        cursorSwitch.checked=v.virtual_cursor
        localApps.checked=v.local_app_commands
        localWorkflows.checked=v.local_workflows
        localWeb.checked=v.local_web_commands
        quickPlan.checked=v.guarded_navigation
        captions.checked=v.route_replies_to_captions
        theme.selected=index(themes,v.theme)
        language.selected=index(langList,v.ui_language)
        notice=""
    }
    function apply(){
        let rec={
            dialect:protocols[protocol.selected], url:endpoint.text,model:modelName.text.trim()||"your-vision-model",
            token:credential.text, asr_api_key:asrKey.text, asr_mode:asrMode.selected?"http":"local",
            asr_profile:profiles[asrProfile.selected], asr_endpoint:speechUrl.text, asr_model:speechModel.text,
            tts_enabled:tts.checked,tts_mode:ttsMode.selected?"http":"native",
            tts_voice:voice.text,tts_endpoint:ttsUrl.text,tts_model:ttsModel.text,
            device_target:device.selected?"android":"windows", display_target:screens[display.selected],
            capture_max_edge:Math.round(edgeSize.value),capture_jpeg_quality:Math.round(quality.value),
            virtual_cursor:cursorSwitch.checked,route_replies_to_captions:captions.checked,
            local_app_commands:localApps.checked,
            local_workflows:localWorkflows.checked,
            local_web_commands:localWeb.checked,
            guarded_navigation:quickPlan.checked,
            theme:themes[theme.selected],ui_language:langList[language.selected]
        }
        if (protocol.selected===0 && !rec.url.match(/^https?:\/\/./)){
            current=0;notice=t("请填写 HTTP(S) 地址","Use an HTTP(S) endpoint");return
        }
        if(protocol.selected!==0 && !rec.url.match(/^wss?:\/\/./)){
            current=0;notice=t("请填写 WebSocket 地址","Use a WebSocket endpoint");return
        }
        let err=bridge.save(rec)
        if (err){ notice= err==="key"?t("新服务需要单独填写密钥","Enter a key for the new endpoint"):t("未保存，请检查字段","Not saved. Check the fields.");return }
        credential.clear();asrKey.clear()
        notice=t("设置已保存","Settings saved");cleanNotice.restart()
    }
    Timer {id:cleanNotice;interval:2700;onTriggered:panel.notice=""}
    onClosing: function(e){e.accepted=false;hide()}
    onVisibleChanged:if(!visible){credential.clear();asrKey.clear()}
    Shortcut {sequence:"Escape";onActivated:panel.hide()}
    Shortcut {sequence:"Ctrl+S";onActivated:panel.apply()}

    component Txt:Text {
        color:panel.fg;font.family:panel.family;font.pixelSize:14
        textFormat:Text.PlainText;verticalAlignment:Text.AlignVCenter
        layer.enabled:panel.clearMaterial
        layer.effect:InkShadow {}
    }
    component Head:Txt {
        Layout.fillWidth:true; Layout.topMargin:2; font.pixelSize:13;color:panel.sub
    }
    component Foot: Txt {
        color:panel.muted;font.pixelSize:12;wrapMode:Text.Wrap
        lineHeight:1.35;Layout.fillWidth:true
    }
    component Field:TextField {
        id:box;Layout.fillWidth:true; Layout.preferredHeight:39
        font.family:panel.family;font.pixelSize:14;color:panel.fg
        leftPadding:13;rightPadding:14;verticalAlignment:TextInput.AlignVCenter
        selectByMouse:true;selectionColor:"#4477ee"; selectedTextColor:"white"
        placeholderTextColor:panel.muted
        background:Rectangle{radius:10;color:panel.light?"#bfffffff":panel.clearMaterial?"#64161a1e":"#4a050e1d"
            border.color:box.activeFocus?panel.accent:panel.edge
            Behavior on border.color{ColorAnimation{duration:150}}}
    }
    component Rail:Rectangle {
        id:rail
        required property var options
        property int selected:0
        signal picked(int pos)
        Layout.fillWidth:true; Layout.preferredHeight:39
        radius:12; color:panel.light?"#0c15356a":"#45121c2a"
        border.color:panel.edge
        Rectangle {
            radius:9; x:4+rail.selected*width;y:4;height:parent.height-8
            width:(parent.width-8)/rail.options.length;color:panel.light?"#fcfeff":"#304967"
            border.color:panel.edge
            Behavior on x { NumberAnimation{duration:190;easing.type:Easing.OutCubic} }
        }
        Row {
            anchors.fill:parent; anchors.margins:4
            Repeater {
                model:rail.options
                delegate:AbstractButton {
                    id:opt
                    required property int index
                    required property string modelData
                    height:parent.height;width:parent.width/rail.options.length
                    hoverEnabled:true;Accessible.name:modelData
                    onClicked:{if(rail.selected!==index){rail.selected=index;rail.picked(index)}}
                    HoverHandler{cursorShape:Qt.PointingHandCursor}
                    contentItem:Txt {
                        text:opt.modelData;horizontalAlignment:Text.AlignHCenter;font.pixelSize:13
                        color:rail.selected===opt.index?panel.fg:panel.sub
                        font.weight:rail.selected===opt.index?Font.DemiBold:Font.Normal
                    }
                    background: Rectangle {radius:9;color:opt.hovered?"#1689bfff":"transparent"}
                }
            }
        }
    }
    component Toggle:AbstractButton {
        id:to
        Layout.fillWidth:true;Layout.preferredHeight:36;checkable:true
        HoverHandler{cursorShape:Qt.PointingHandCursor}
        contentItem: Txt{text:to.text;rightPadding:54}
        background:Item{
            Rectangle {
                width:39;height:23;radius:12;anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter
                color:to.checked?"#217aed":panel.light?"#c6d1dd":"#4a576d"
                Behavior on color {ColorAnimation{duration:140}}
                Rectangle { x:to.checked?19:3;y:3;width:17;height:17;radius:9;color:"white"
                    Behavior on x {NumberAnimation{duration:165;easing.type:Easing.OutCubic}}}
            }
        }
    }
    component Btn:AbstractButton {
        id:b
        property bool accent:false
        padding:12;leftPadding:17;rightPadding:17
        implicitHeight:36;implicitWidth:Math.ceil(contentItem.implicitWidth+leftPadding+rightPadding)
        HoverHandler{cursorShape:Qt.PointingHandCursor}
        hoverEnabled:true; scale:down?.97:1
        Behavior on scale{NumberAnimation{duration:115}}
        contentItem:Txt {text:b.text; color:b.accent?"white":panel.fg; font.pixelSize:13;horizontalAlignment:Text.AlignHCenter}
        background: Rectangle{
            radius:11;color:b.accent?(b.hovered?"#3786ff":"#2569e8"):(b.hovered?"#268898cb":panel.ui.card)
            border.color:b.accent?"#5568baff":panel.edge
            Behavior on color{ColorAnimation{duration:130}}
        }
    }
    component Page:ScrollView {
        id:pg
        default property alias fields: inner.data
        clip:true;contentWidth:availableWidth
        ScrollBar.horizontal.policy:ScrollBar.AlwaysOff
        ColumnLayout {id:inner;width:pg.availableWidth-10;spacing:10}
    }
    component ScaleBar:Slider {
        id:s;Layout.fillWidth:true;Layout.preferredHeight:23
        background:Rectangle {
            anchors.verticalCenter:parent.verticalCenter;x:s.leftPadding
            width:s.availableWidth; height:5;radius:2.5;color:panel.light?"#dae2ec":"#47566c"
            Rectangle {width:parent.width*s.position;height:5;radius:2.5;color:panel.accent}
        }
        handle:Rectangle {
            width:17;height:17;radius:9;color:"white";border.color:"#89bbdf"
            x:s.leftPadding+(s.availableWidth-width)*s.visualPosition;anchors.verticalCenter:parent.verticalCenter
        }
    }
    Frost {
        id:sheet
        anchors.fill:parent;sheet:true;radius:22;light:panel.light;glass:panel.ui.glass
        panelSurface:true;clearMaterial:panel.clearMaterial
        NumberAnimation on opacity {id:lift;from:.4;to:1;duration:170;easing.type:Easing.OutQuad;running:false}
        MouseArea {width:parent.width-65;height:65;onPressed:bridge.drag("panel")}
        Rectangle {
            anchors.fill:parent;anchors.margins:1;radius:21;color:"transparent";visible:!panel.clearMaterial
            gradient:Gradient {
                orientation:Gradient.Horizontal
                GradientStop {position:0;color:panel.light?"#1687c1ff":"#0c68aaff"}
                GradientStop {position:1;color:"#00000000"}
            }
        }
        Item {
            id:side;anchors.left:parent.left;anchors.bottom:parent.bottom;anchors.top:parent.top;width:191
            Row {
                x:23;y:25;spacing:10
                Rectangle {
                    width:31;height:31;radius:11;border.color:"#7acdedff"
                    gradient:Gradient{GradientStop{position:0;color:"#40dbff"}GradientStop{position:1;color:"#3848de"}}
                    Glyph {anchors.centerIn:parent;name:"pointer";width:20;height:20;stroke:2}
                }
                Txt {text:"MiniSkydive";font.pixelSize:18;font.weight:Font.DemiBold;height:31}
            }
            Rectangle {
                x:15;y:86+panel.current*48;width:161;height:41;radius:12
                color:panel.light?"#ccffffff":"#264e83c6";border.color:panel.edge
                Behavior on y {NumberAnimation{duration:210;easing.type:Easing.OutCubic}}
            }
            Column {
                x:15;y:86;spacing:7
                Repeater {
                    model:panel.nav
                    delegate:AbstractButton {
                        id:navBtn;required property int index;required property string modelData
                        width:161; height:41;hoverEnabled:true;Accessible.name:modelData
                        onClicked:panel.current=index
                        HoverHandler{cursorShape:Qt.PointingHandCursor}
                        background:Rectangle{radius:12;color:navBtn.hovered?"#1390aaf0":"transparent"}
                        contentItem:Row{
                            leftPadding:14;spacing:12
                            Glyph{anchors.verticalCenter:parent.verticalCenter;name:panel.icons[navBtn.index];ink:navBtn.index===panel.current?panel.accent:panel.sub}
                            Txt{height:parent.height;text:navBtn.modelData;color:navBtn.index===panel.current?panel.fg:panel.sub}
                        }
                    }
                }
            }
            Row {
                x:25;anchors.bottom:parent.bottom;anchors.bottomMargin:81;spacing:8
                Rectangle{width:8;height:8;radius:4;color:panel.ui.online?"#27d3a3":"#839ab5";anchors.verticalCenter:parent.verticalCenter}
                Txt{font.pixelSize:12;color:panel.sub;text:panel.ui.online?panel.t("已连接","Connected"):panel.t("等待指令","On standby")}
            }
            Row {
                x:17;anchors.bottom:parent.bottom;anchors.bottomMargin:18;spacing:8
                Tool {glyph:"hide";tip:panel.t("隐藏到托盘并暂停","Hide and pause");ink:panel.sub;onClicked:{panel.hide();bridge.action("hide")}}
                Tool {glyph:"power";tip:panel.t("退出程序","Quit");ink:panel.sub;onClicked:bridge.action("quit")}
            }
        }
        Rectangle{x:191;y:1;height:parent.height-2;width:1;color:panel.edge}
        Item {
            anchors.left:side.right;anchors.right:parent.right;anchors.bottom:parent.bottom;anchors.top:parent.top
            anchors.leftMargin:29;anchors.rightMargin:21
            Txt {x:0;y:25;text:panel.nav[panel.current];font.pixelSize:21;font.weight:Font.DemiBold}
            Tool {anchors.right:parent.right;y:18;glyph:"close";ink:panel.sub;tip:panel.t("关闭","Close");onClicked:panel.hide()}
            StackLayout {
                id:stack
                anchors.fill:parent;anchors.topMargin:78;anchors.bottomMargin:panel.current===4?22:79
                currentIndex:panel.current
                onCurrentIndexChanged:pageFade.restart()
                NumberAnimation on opacity{ id:pageFade; from:.42;to:1; duration:175; running:false }
                Page {
                    Head{text:panel.t("接口类型","Protocol")}
                    Rail {
                        id:protocol; options:["HTTP VLM","OpenAI Realtime","Gemini Live"]
                        onPicked:function(i){
                            if(i===panel.index(panel.protocols,ui.cfg.dialect)){
                                endpoint.text=ui.cfg.url;modelName.text=ui.cfg.model==="your-vision-model"?"":ui.cfg.model
                            }else{
                                endpoint.text=["","wss://api.openai.com/v1/realtime","wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"][i]
                                modelName.text=""
                            }
                            credential.clear()
                        }
                    }
                    RowLayout {
                        Layout.fillWidth:true
                        Head{text:panel.t("接口地址","Endpoint")}
                        AbstractButton {
                            visible:protocol.selected===0
                            implicitWidth:contentItem.implicitWidth;implicitHeight:23
                            contentItem:Txt {text:panel.t("填入 DeepSeek 地址","DeepSeek endpoint");font.pixelSize:12;color:panel.accent}
                            HoverHandler{cursorShape:Qt.PointingHandCursor}
                            onClicked:{endpoint.text="https://api.deepseek.com/v1";modelName.clear();credential.clear();modelName.forceActiveFocus()}
                        }
                    }
                    Field {id:endpoint;objectName:"url";placeholderText:"https://api.example.com/v1"}
                    Head{text:panel.t("视觉模型","Vision model")}
                    Field {id:modelName;objectName:"model";placeholderText:panel.t("填写支持图像输入的模型名称","Enter a vision model ID")}
                    Head{text:panel.t("API 密钥","API key")}
                    Field {id:credential;objectName:"secret";echoMode:TextInput.Password;placeholderText:ui.cfg.hasKey?panel.t("已保存 · 留空保留","Saved · leave blank to keep"):panel.t("使用本地模型时可留空","Optional for local inference")}
                    Foot {text:panel.t("使用云端模型会发送屏幕画面和指令，可能产生费用。密钥沿用原版的本机设置文件。","Cloud providers receive screen images and requests and may charge fees. Keys use the original local settings file.")}
                }
                Page {
                    Head {text:panel.t("语音识别","Speech recognition")}
                    Rail{id:asrMode;options:[panel.t("本地识别","On device"),panel.t("远程接口","Remote API")]}
                    Head {visible:!asrMode.selected;text:panel.t("本地语音模型","On-device model")}
                    Rail {id:asrProfile;visible:!asrMode.selected;options:["SenseVoice","Paraformer","Whisper"]}
                    Foot {visible:!asrMode.selected;text:panel.t("已内置 SenseVoice。其他模型首次使用时会下载。实时接口由模型直接处理语音。","SenseVoice is included. Other local models download on first use. Live APIs process audio directly.")}
                    Field {id:speechUrl;visible:!!asrMode.selected;placeholderText:panel.t("语音识别接口地址","Transcription endpoint")}
                    Field {id:speechModel;visible:!!asrMode.selected;placeholderText:panel.t("识别模型","ASR model")}
                    Field {id:asrKey;visible:!!asrMode.selected;echoMode:TextInput.Password;placeholderText:ui.cfg.hasAsrKey?panel.t("已保存 · 留空保留","Saved · leave blank to keep"):"API Key"}
                    Toggle{id:tts;text:panel.t("朗读回复","Read replies aloud")}
                    Rail {id:ttsMode;visible:tts.checked;options:[panel.t("系统语音","System voice"),"HTTP"]}
                    Field{id:voice;visible:tts.checked;placeholderText:panel.t("音色名称，留空使用默认值","Voice name (optional)")}
                    Field{id:ttsUrl;visible:tts.checked && ttsMode.selected===1;placeholderText:panel.t("语音合成接口","Speech endpoint")}
                    Field{id:ttsModel;visible:ttsUrl.visible;placeholderText:panel.t("语音合成模型","Speech model")}
                }
                Page {
                    Head{text:panel.t("操作设备","Control target")}
                    Rail {id:device;options:["Windows","Android · ADB"]}
                    Toggle{id:quickPlan;visible:!device.selected;text:panel.t("加速文字任务和连续导航","Speed up typed tasks and navigation")}
                    Foot{visible:quickPlan.visible && quickPlan.checked;text:panel.t("语音暂停时，模型可一次规划多步。只连续选择你点名的标签、列表项和树节点，切换窗口时停止。","With voice paused, Quick can select named tabs, list and tree items in sequence. Changing windows stops the sequence.")}
                    Toggle{id:localApps;visible:!device.selected;text:panel.t("在本机打开或切换常用应用","Open or switch supported apps locally")}
                    Foot{visible:localApps.checked && !device.selected;text:panel.t("语音暂停时，输入「打开微信」等单条指令可直接执行，无需模型。","When voice is paused, typed commands like “Open Calculator” run without a model.")}
                    Toggle{id:localWorkflows;visible:localApps.checked && !device.selected;text:panel.t("在本机识别窗口文字并执行多步指令","Read windows and run multi-step commands locally")}
                    Foot{visible:localWorkflows.visible && localWorkflows.checked;text:panel.t("试试「打开计算器，计算12×7」或「在看板里选步道，再切到地图」。支持窗口名和控件简称，有多个匹配时由你点选。","Try “在看板里选步道，再切到地图”. Short names and initials work for windows and items. Choose from ties.")}
                    Toggle{id:localWeb;visible:localApps.checked && !device.selected;text:panel.t("直接打开常用网站和搜索结果","Open supported sites and searches directly")}
                    Foot{visible:localWeb.visible && localWeb.checked;text:panel.t("搜索词只交给指定网站。输入「打开 B 站，找个好看的视频」会从公开排行榜选取视频。","Queries go to the selected site. For Bilibili picks, Quick reads links on the public chart.")}
                    Head{visible:!device.selected;text:panel.t("显示器","Display")}
                    Rail {id:display;visible:!device.selected;options:panel.screens.map(function(s){return s==="auto"?panel.t("自动跟随","Auto"):"#"+s})}
                    Head {text:panel.t("截图长边","Capture size")+"     "+Math.round(edgeSize.value)+" px"}
                    ScaleBar {id:edgeSize;from:640;to:3840;stepSize:40}
                    Head{text:panel.t("JPEG 质量","JPEG quality")+"     "+Math.round(quality.value)}
                    ScaleBar {id:quality;from:30;to:95;stepSize:1}
                    Toggle{id:cursorSwitch;text:panel.t("显示 AI 光标与点击波纹","AI pointer and click ripple")}
                    Toggle{id:captions;text:panel.t("以宽幅字幕显示回复","Wide reply captions")}
                    Foot{text:panel.t("Esc 停止当前任务，连续按两次暂停监听。","Esc stops a task. Press twice to pause voice input.")}
                }
                Page {
                    Head{text:panel.t("悬浮条与窗口","Bar and windows")}
                    Rail {id:theme;options:[panel.t("液态玻璃","Glass"),panel.t("浅色","Light"),panel.t("深色","Dark"),panel.t("跟随系统","System")]}
                    Head{text:panel.t("界面语言","Language")}
                    Rail {id:language;options:[panel.t("跟随系统","System"),"简体中文","English"]}
                    Rectangle {
                        Layout.fillWidth:true; Layout.preferredHeight:106; Layout.topMargin:14;radius:16
                        gradient:Gradient {
                            orientation:Gradient.Horizontal
                            GradientStop{position:0;color:"#174280"} GradientStop{position:.52;color:"#588bbc"} GradientStop{position:1;color:"#573d7a"}
                        }
                        Frost {
                            height:52;width:parent.width-64;anchors.centerIn:parent
                            light:theme.selected===1 || (theme.selected===3 && panel.ui.systemLight)
                            glass:theme.selected===0; glow:1
                            SequentialAnimation on shine {
                                running:panel.visible && panel.current===3
                                loops:Animation.Infinite
                                NumberAnimation{from:0;to:1;duration:1850;easing.type:Easing.InOutSine}
                                NumberAnimation{from:1;to:0;duration:1850;easing.type:Easing.InOutSine}
                            }
                            Glyph {anchors.left:parent.left;anchors.leftMargin:19;anchors.verticalCenter:parent.verticalCenter;name:"mic";ink:parent.light?"#226ede":"#9deaff"}
                            Txt {anchors.centerIn:parent;text:"MiniSkydive";color:parent.light?"#152341":"white";font.weight:Font.DemiBold}
                            Glyph{anchors.right:parent.right;anchors.rightMargin:19;anchors.verticalCenter:parent.verticalCenter;name:"sliders";ink:parent.light?"#112248":"white"}
                        }
                    }
                    Foot{text:panel.t("拖动左侧六个点移动悬浮条。点击 − 隐藏并暂停，点击 × 退出。","Drag the grip to move. Click − to hide and pause or × to quit.")}
                    Foot{text:(ui.hotkey?ui.hotkey+panel.t(" 显示或隐藏。"," to show or hide. "):"")+panel.t("单击托盘图标可恢复窗口。","Click the tray icon to restore the window.")}
                }
                Item {
                    Column {
                        visible:!taskList.count
                        anchors.centerIn:parent;spacing:14
                        Glyph {anchors.horizontalCenter:parent.horizontalCenter;name:"history";ink:panel.muted;width:34;height:34}
                        Txt {anchors.horizontalCenter:parent.horizontalCenter;text:panel.t("本次会话暂无任务","No tasks in this session");color:panel.muted}
                    }
                    ListView {
                        id:taskList;anchors.fill:parent;clip:true;spacing:10
                        model:panel.ui.recent; boundsBehavior:Flickable.StopAtBounds
                        ScrollBar.vertical:ScrollBar{}
                        delegate:Rectangle {
                            id:task
                            required property var modelData
                            width:taskList.width-11;height:body.implicitHeight+28;radius:14;color:panel.ui.card;border.color:panel.edge
                            ColumnLayout {
                                id:body;x:16;y:14;width:parent.width-32;spacing:6
                                RowLayout {
                                    Txt{
                                        text:task.modelData.time+"     "+(panel.ui.cn?
                                             ({active:"执行中",done:"已完成",stopped:"已停止",failed:"失败",timeout:"响应超时",
                                               choice:"待选择",dispatched:"已交给浏览器",partial:"部分完成",completed_unverified:"已执行 · 未复核",unverified:"结果待确认"})[task.modelData.state]||task.modelData.state:
                                             ({choice:"Choose a match",dispatched:"Sent to browser",partial:"Partial",completed_unverified:"Executed · not verified",unverified:"Check result"})[task.modelData.state]||task.modelData.state)
                                             +(task.modelData.waitSeconds>=0 ? "  ·  "+task.modelData.waitSeconds+panel.t(" 秒"," s") : "")
                                        color:panel.accent;font.pixelSize:12;Layout.fillWidth:true
                                    }
                                    RetryButton {
                                        objectName:"historyRetry";ui:panel.ui
                                        visible:task.modelData.retryable===true;enabled:!panel.ui.busy
                                        onClicked:panel.retryTask(task.modelData.id)
                                    }
                                    Tool {glyph:"copy";tip:panel.t("复制任务","Copy");size:15;ink:panel.sub;Layout.preferredHeight:25;onClicked:bridge.clipboard(task.modelData.title)}
                                    Tool {glyph:"refresh";tip:panel.t("填入输入框","Put back in bar");size:15;ink:panel.sub; Layout.preferredHeight:25;onClicked:{ui.restoreTask(task.modelData.title);panel.hide()}}
                                }
                                Txt {text:task.modelData.title;wrapMode:Text.Wrap;Layout.fillWidth:true}
                                Foot {visible:!!text;text:(task.modelData.notes||[]).join("\n")}
                            }
                        }
                    }
                }
            }
            RowLayout {
                anchors.left:parent.left;anchors.right:parent.right; anchors.rightMargin:10
                anchors.bottom:parent.bottom;anchors.bottomMargin:22;spacing:12;visible:panel.current!==4
                Txt {text:panel.notice;color:panel.accent;Layout.fillWidth:true;font.pixelSize:12;wrapMode:Text.Wrap}
                Btn {text:panel.t("取消","Cancel");onClicked:panel.hide()}
                Btn {objectName:"save";text:panel.t("保存并应用","Save & apply");accent:true;onClicked:panel.apply()}
            }
        }
    }
}
