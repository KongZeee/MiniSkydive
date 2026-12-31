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
    height:Math.min(660,Screen.desktopAvailableHeight-34)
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
    property int catalogId:0
    property bool fetching:false
    property var modelChoices:[]
    readonly property var connectionsList:ui.cfg.modelProfiles||[]
    readonly property var activeProfile:connectionsList[0]||({})
    property var selectedProfile:({})
    property string deleting:""
    function loadProfile(profile){
        resetCatalog()
        cleanNotice.stop()
        selectedProfile=profile||({})
        profileName.text=selectedProfile.name||""
        protocol.selected=index(protocols,selectedProfile.dialect)
        effort.selected=index(effortLevels,selectedProfile.reasoning_effort||"auto")
        endpoint.text=selectedProfile.url||""
        modelName.text=selectedProfile.model==="your-vision-model"?"":(selectedProfile.model||"")
        credential.clear()
        notice=profile && profile.id!==activeProfile.id?t("保存后切换到选中的配置","Save to switch profiles."):""
        if(!profile)profileName.forceActiveFocus()
    }
    function chooseTerra(){
        let url="https://api.openai.com/v1"
        let model="gpt-6.1-terra"
        let saved=connectionsList.find(function(p){
            return p.dialect==="deepseek" && p.model===model && [url,url+"/",url+"/responses"].indexOf(p.url)>=0
        })
        if(saved){loadProfile(saved);return}
        // Keep the current profile intact, even if the user clicks Save immediately.
        let label="OpenAI Terra", n=1
        while(connectionsList.some(function(p){return p.name.toLowerCase()===label.toLowerCase()}))
            label="OpenAI Terra "+(++n)
        loadProfile(null)
        profileName.text=label
        endpoint.text=url
        modelName.text=model
        credential.forceActiveFocus()
    }
    function saveError(code){
        switch(code){
        case "key":return t("地址已变更，请重新填写密钥","Endpoint changed. Re-enter the key.")
        case "name":return t("请填写配置名称","Enter a profile name.")
        case "duplicate":return t("配置名称已存在，请换一个","That profile name is in use.")
        case "vault":return t("无法读取密钥，请重新填写","Key unavailable. Re-enter the key.")
        case "busy":return t("请先结束任务并暂停语音，再切换模型","Finish the task and pause voice first.")
        case "llada":return t("请检查 LLaDA WebSocket 地址","Check the LLaDA WebSocket URL")
        case "write":return t("无法保存，请检查文件权限","Cannot write settings.")
        default:return t("未保存，请检查字段","Not saved. Check the fields.")
        }
    }
    function resetCatalog(){
        ++catalogId
        fetching=false
        modelChoices=[]
        picker.close()
    }
    function fetchModels(){
        if(fetching)return
        cleanNotice.stop()
        notice=""
        fetching=true
        bridge.fetchModels(++catalogId, endpoint.text.trim(), protocols[protocol.selected], credential.text,selectedProfile.id||"")
    }
    function catalogError(code){
        switch(code){
        case "url":return t("请检查接口地址和协议","Check the endpoint and protocol.")
        case "key":return t("地址已变更，请重新填写密钥","Endpoint changed. Re-enter the key.")
        case "invalid_key":return t("密钥包含无效字符","Invalid characters in the key.")
        case "401":case "403":return t("请检查密钥或访问权限","Check the key or permissions.")+" ("+code+")"
        case "404":case "405":case "unsupported":return t("接口不支持列出模型，请手填","Listing unavailable. Enter a model ID.")
        case "429":return t("请求过于频繁，请稍后重试","Rate limited. Try again later.")
        case "redirect":return t("已阻止重定向，请填写最终地址","Redirect blocked. Use the final URL.")
        case "timeout":return t("拉取超时，请稍后重试","Request timed out. Try again.")
        case "format":return t("无法解析列表，请检查接口地址","Unexpected response. Check the URL.")
        case "empty":return t("未返回可用模型，请手填","No models listed. Enter a model ID.")
        case "large":return t("列表过大，请手填模型名","List too large. Enter a model ID.")
        case "provider":return t("服务返回错误，请稍后重试","Provider error. Try again later.")
        case "preview":return t("预览模式不连接服务","Offline preview.")
        default:return t("无法连接，请检查网络或接口","Check your connection and endpoint.")
        }
    }
    property int probeId:0
    property bool probing:false
    property string probeText:""
    Connections {
        target:bridge
        function onChanged(kind,v){
            if(kind==="live_probe" && v.id===panel.probeId){
                panel.probing=false
                panel.probeText=v.text
                return
            }
            if(kind!=="models" || v.id!==panel.catalogId || !panel.fetching)return
            panel.fetching=false
            if(v.error){panel.notice=panel.catalogError(v.error);return}
            panel.modelChoices=v.models
            if(panel.visible && panel.current===0)picker.open()
        }
    }
    property var nav:[t("模型连接","Connection"),t("语音","Voice"),t("桌面控制","Desktop"),t("外观","Appearance"),t("任务记录","History")]
    property var icons:["model","mic","desktop","sliders","history"]
    property var protocols:["deepseek","openai_realtime","gemini_live","qwen4"]
    readonly property var effortLevels:["auto","none","minimal","low","medium","high","xhigh","max"]
    readonly property var effortLabels:[t("自动","Auto"),t("不思考","Off"),"Minimal","Low","Medium","High","XHigh","Max"]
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
        loadProfile(activeProfile)
        asrKey.clear()
        asrMode.selected=v.llada_enabled?2:v.asr_mode==="http"?1:0
        liveUrl.text=v.llada_url||"ws://127.0.0.1:18884/api/conversation"
        liveAudio.checked=v.llada_playback!==false
        liveVision.checked=v.llada_vision===true
        liveFast.checked=v.llada_fast===true
        probeText=""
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
        takeover.checked=v.stop_on_takeover!==false
        captions.checked=v.route_replies_to_captions
        theme.selected=index(themes,v.theme)
        language.selected=index(langList,v.ui_language)
        notice=""
    }
    function apply(){
        cleanNotice.stop()
        let rec={
            profileId:selectedProfile.id||"",profileName:profileName.text.trim(),
            dialect:protocols[protocol.selected], url:endpoint.text.trim(),model:modelName.text.trim()||"your-vision-model",
            reasoning_effort:(protocol.selected===0 || protocol.selected===3)?effortLevels[effort.selected]:"auto",
            token:credential.text, asr_api_key:asrKey.text,
            asr_mode:asrMode.selected===2?ui.cfg.asr_mode:asrMode.selected?"http":"local",
            llada_enabled:asrMode.selected===2, llada_playback:liveAudio.checked, llada_vision:liveVision.checked,
            llada_fast:liveFast.checked && liveVision.checked,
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
            stop_on_takeover:takeover.checked,
            theme:themes[theme.selected],ui_language:langList[language.selected]
        }
        if(asrMode.selected===2)rec.llada_url=liveUrl.text.trim()
        if(!rec.profileName){
            current=0;notice=saveError("name");profileName.forceActiveFocus();return
        }
        const http=rec.dialect==="deepseek" || rec.dialect==="qwen4"
        if (http && !rec.url.match(/^https?:\/\/./)){
            current=0;notice=t("请填写 HTTP(S) 地址","Use an HTTP(S) endpoint");return
        }
        if(!http && !rec.url.match(/^wss?:\/\/./)){
            current=0;notice=t("请填写 WebSocket 地址","Use a WebSocket endpoint");return
        }
        let err=bridge.save(rec)
        if(err){notice=saveError(err);return}
        selectedProfile=activeProfile
        profileName.text=activeProfile.name
        credential.clear();asrKey.clear()
        notice=t("设置已保存","Settings saved");cleanNotice.restart()
    }
    Timer {id:cleanNotice;interval:2700;onTriggered:panel.notice=""}
    onClosing: function(e){e.accepted=false;hide()}
    onVisibleChanged:if(!visible){resetCatalog();profilesMenu.close();credential.clear();asrKey.clear()}
    Shortcut {sequence:"Escape";enabled:!picker.visible && !profilesMenu.visible;onActivated:panel.hide()}
    Shortcut {sequence:"Ctrl+S";enabled:!picker.visible && !profilesMenu.visible;onActivated:panel.apply()}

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
    Popup {
        id:profilesMenu;objectName:"profilesMenu"
        parent:panel.contentItem
        x:204;y:64;width:panel.width-x-18;height:Math.min(panel.height-y-18,131+profileList.contentHeight)
        modal:true;focus:true;padding:18
        closePolicy:Popup.CloseOnEscape|Popup.CloseOnPressOutside
        onClosed:panel.deleting=""
        background:Rectangle{radius:17;color:panel.light?"#f4f8fd":"#182536";border.color:panel.edge}
        contentItem:ColumnLayout {
            spacing:10
            RowLayout {
                Layout.fillWidth:true
                Txt {text:panel.t("选择模型配置","Model profiles");font.weight:Font.DemiBold;font.pixelSize:17;Layout.fillWidth:true}
                Tool {glyph:"close";ink:panel.sub;tip:panel.t("关闭","Close");onClicked:profilesMenu.close()}
            }
            ListView {
                id:profileList;objectName:"profileList"
                Layout.fillHeight:true;Layout.fillWidth:true;clip:true;spacing:5
                model:panel.connectionsList
                ScrollBar.vertical:ScrollBar{}
                delegate:Rectangle {
                    id:pr;required property var modelData;required property int index
                    readonly property bool active:modelData.id===panel.activeProfile.id
                    width:profileList.width-10;height:65;radius:11
                    color:pickProfile.hovered?"#26538def":pr.active?"#1c538def":panel.ui.card
                    border.color:pr.active?panel.accent:panel.edge
                    AbstractButton {
                        id:pickProfile;objectName:"pickProfile"+pr.index
                        anchors.fill:parent;anchors.rightMargin:removeProfile.visible?removeProfile.width+15:0
                        hoverEnabled:true;Accessible.name:pr.modelData.name
                        HoverHandler{cursorShape:Qt.PointingHandCursor}
                        onClicked:{panel.loadProfile(pr.modelData);profilesMenu.close()}
                        contentItem:Column {
                            leftPadding:13;topPadding:10;spacing:4
                            Txt {
                                width:parent.width-20;elide:Text.ElideRight;font.weight:Font.DemiBold
                                text:(pr.active?panel.t("使用中  ·  ","Active  ·  "):"")+pr.modelData.name
                                color:pr.active?panel.accent:panel.fg
                            }
                            Txt {
                                width:parent.width-20;elide:Text.ElideMiddle;font.pixelSize:12;color:panel.sub
                                text:pr.modelData.model+"  ·  "+pr.modelData.url.replace(/^\w+:\/\//,"").split("/")[0]
                                     +"  ·  "+panel.effortLabels[panel.index(panel.effortLevels,pr.modelData.reasoning_effort||"auto")]
                            }
                        }
                    }
                    Btn {
                        id:removeProfile;objectName:"removeProfile"+pr.index
                        anchors.verticalCenter:parent.verticalCenter;anchors.right:parent.right;anchors.rightMargin:10
                        visible:!pr.active;leftPadding:12;rightPadding:12
                        text:panel.deleting===pr.modelData.id?panel.t("确认删除","Confirm"):panel.t("删除","Remove")
                        onClicked:{
                            let id=pr.modelData.id
                            if(panel.deleting!==id){panel.deleting=id;return}
                            panel.deleting=""
                            if(!bridge.deleteProfile(id)){
                                profilesMenu.close()
                                panel.notice=panel.t("删除失败","Could not remove profile.")
                            }else if(panel.selectedProfile.id===id)panel.loadProfile(panel.activeProfile)
                        }
                    }
                }
            }
            Foot {text:panel.t("选中后可编辑，点击「保存并应用」完成切换。","Select to edit. Save & apply to switch.")}
        }
    }
    Popup {
        id:picker;objectName:"modelPicker"
        parent:panel.contentItem
        x:204;y:64;width:panel.width-x-18;height:panel.height-y-18
        modal:true;focus:true;padding:18
        closePolicy:Popup.CloseOnEscape|Popup.CloseOnPressOutside
        background:Rectangle{radius:17;color:panel.light?"#f4f8fd":"#182536";border.color:panel.edge}
        function choose(i){
            if(i<0 || i>=choices.count)return
            modelName.text=choices.model[i]
            close()
            modelName.forceActiveFocus()
            panel.notice=panel.t("已选中，保存后生效","Save to apply this model.")
            cleanNotice.restart()
        }
        onOpened:{
            search.clear()
            let i=panel.modelChoices.indexOf(modelName.text)
            choices.currentIndex=Math.max(0,i)
            choices.positionViewAtIndex(choices.currentIndex,ListView.Contain)
            search.forceActiveFocus()
        }
        contentItem:ColumnLayout {
            spacing:10
            RowLayout {
                Layout.fillWidth:true
                Txt {text:panel.t("选择模型","Choose a model");font.weight:Font.DemiBold;font.pixelSize:17}
                Txt {text:choices.count+" / "+panel.modelChoices.length;Layout.fillWidth:true;color:panel.sub;font.pixelSize:12}
                Tool {glyph:"close";ink:panel.sub;tip:panel.t("关闭","Close");onClicked:picker.close()}
            }
            Field {
                id:search;objectName:"modelSearch";placeholderText:panel.t("搜索模型名称","Search model IDs")
                Keys.onDownPressed:choices.incrementCurrentIndex()
                Keys.onUpPressed:choices.decrementCurrentIndex()
                onAccepted:picker.choose(choices.currentIndex)
            }
            ListView {
                id:choices;objectName:"modelList"
                Layout.fillHeight:true;Layout.fillWidth:true;clip:true;spacing:2
                model:{
                    let term=search.text.trim().toLowerCase()
                    return term?panel.modelChoices.filter(s=>s.toLowerCase().includes(term)):panel.modelChoices
                }
                onModelChanged:currentIndex=count?0:-1
                ScrollBar.vertical:ScrollBar{}
                Txt {
                    visible:!choices.count;anchors.centerIn:parent;color:panel.sub
                    text:panel.t("没有匹配的模型","No matching models")
                }
                delegate:AbstractButton {
                    id:option
                    required property int index
                    required property string modelData
                    objectName:"modelOption"+index
                    width:choices.width-12;height:37;leftPadding:11;rightPadding:11
                    hoverEnabled:true;Accessible.name:modelData
                    onClicked:picker.choose(index)
                    HoverHandler{cursorShape:Qt.PointingHandCursor}
                    contentItem:Txt {
                        text:(option.modelData===modelName.text?"✓  ":"")+option.modelData
                        elide:Text.ElideMiddle;color:option.modelData===modelName.text?panel.accent:panel.fg
                    }
                    background:Rectangle {
                        radius:9;color:option.down||option.ListView.isCurrentItem?"#33538def":option.hovered?"#2189bfff":"transparent"
                    }
                    ToolTip.visible:hovered && contentItem.truncated
                    ToolTip.text:modelData;ToolTip.delay:500
                }
            }
            Foot {text:panel.t("列表由服务商提供，请选择支持图像输入的模型。","Check that your chosen model supports image input.")}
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
            Txt {
                visible:panel.current===0;x:161;y:28;width:parent.width-x-55
                horizontalAlignment:Text.AlignRight;elide:Text.ElideRight;font.pixelSize:13;color:panel.accent
                text:panel.t("使用中  ·  ","Active  ·  ")+(panel.activeProfile.name||"")
            }
            Tool {anchors.right:parent.right;y:18;glyph:"close";ink:panel.sub;tip:panel.t("关闭","Close");onClicked:panel.hide()}
            StackLayout {
                id:stack
                anchors.fill:parent;anchors.topMargin:78;anchors.bottomMargin:panel.current===4?22:79
                currentIndex:panel.current
                onCurrentIndexChanged:pageFade.restart()
                NumberAnimation on opacity{ id:pageFade; from:.42;to:1; duration:175; running:false }
                Page {
                    RowLayout {
                        Layout.fillWidth:true;spacing:9
                        Txt {text:panel.t("配置名称","Name");font.pixelSize:13;color:panel.sub}
                        Field {
                            id:profileName;objectName:"profileName";maximumLength:64
                            placeholderText:panel.t("本地模型","Profile name")
                            Accessible.name:panel.t("配置名称","Profile name")
                        }
                        Btn {
                            objectName:"showProfiles";text:panel.t("选择配置  ▾","Profiles  ▾")
                            Layout.preferredHeight:39
                            onClicked:profilesMenu.open()
                        }
                        Btn {
                            objectName:"addProfile";text:panel.t("＋ 新建","+ New")
                            Layout.preferredHeight:39
                            onClicked:panel.loadProfile(null)
                        }
                    }
                    Rail {
                        id:protocol; objectName:"protocol"
                        options:["HTTP VLM","OpenAI Realtime","Gemini Live","Qwen HTTP"]
                        onPicked:function(i){
                            panel.resetCatalog()
                            let p=panel.selectedProfile
                            effort.selected=p.id && i===panel.index(panel.protocols,p.dialect)?
                                    panel.index(panel.effortLevels,p.reasoning_effort||"auto"):0
                            if(p.id && i===panel.index(panel.protocols,p.dialect)){
                                endpoint.text=p.url;modelName.text=p.model==="your-vision-model"?"":p.model
                            }else{
                                endpoint.text=["","wss://api.openai.com/v1/realtime","wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent",""][i]
                                modelName.text=""
                            }
                            credential.clear()
                        }
                    }
                    RowLayout {
                        Layout.fillWidth:true
                        Head{text:panel.t("接口地址","Endpoint")}
                        AbstractButton {
                            objectName:"openaiTerra";visible:protocol.selected===0
                            implicitWidth:contentItem.implicitWidth+15;implicitHeight:23
                            contentItem:Txt {text:"OpenAI · Terra";font.pixelSize:12;color:panel.accent}
                            HoverHandler{cursorShape:Qt.PointingHandCursor}
                            onClicked:panel.chooseTerra()
                        }
                        AbstractButton {
                            visible:protocol.selected===0
                            implicitWidth:contentItem.implicitWidth;implicitHeight:23
                            contentItem:Txt {text:panel.t("填入 DeepSeek 地址","DeepSeek endpoint");font.pixelSize:12;color:panel.accent}
                            HoverHandler{cursorShape:Qt.PointingHandCursor}
                            onClicked:{panel.resetCatalog();endpoint.text="https://api.deepseek.com/v1";modelName.clear();credential.clear();modelName.forceActiveFocus()}
                        }
                    }
                    Field {
                        id:endpoint;objectName:"url";placeholderText:"https://api.example.com/v1"
                        onTextEdited:{panel.resetCatalog();credential.clear();panel.notice=""}
                    }
                    RowLayout {
                        Layout.fillWidth:true
                        Head{text:panel.t("视觉模型","Vision model")}
                        AbstractButton {
                            objectName:"reopenModels";visible:panel.modelChoices.length>0
                            implicitWidth:contentItem.implicitWidth;implicitHeight:20
                            contentItem:Txt {text:panel.t("查看列表","View list")+" ("+panel.modelChoices.length+")";font.pixelSize:12;color:panel.accent}
                            HoverHandler{cursorShape:Qt.PointingHandCursor}
                            onClicked:picker.open()
                        }
                    }
                    RowLayout {
                        Layout.fillWidth:true;spacing:9
                        Field {id:modelName;objectName:"model";placeholderText:panel.t("填写或选择视觉模型","Enter or select a vision model")}
                        Btn {
                            objectName:"fetchModels";Layout.preferredHeight:39
                            text:panel.fetching?panel.t("拉取中…","Loading…"):panel.t("拉取模型列表","Fetch models")
                            enabled:!panel.fetching && !!endpoint.text.trim()
                            opacity:enabled?1:.58
                            onClicked:panel.fetchModels()
                        }
                    }
                    Head{text:panel.t("思考强度","Reasoning effort");visible:effort.visible}
                    Rail {
                        id:effort; objectName:"reasoningEffort"
                        visible:protocol.selected===0 || protocol.selected===3
                        options:panel.effortLabels
                        Accessible.name:panel.t("思考强度","Reasoning effort")
                    }
                    Foot {
                        objectName:"effortHint"
                        text:bridge.effortHint(panel.protocols[protocol.selected]||"", endpoint.text,
                             modelName.text,panel.effortLevels[effort.selected]||"auto",panel.ui.cn)
                    }
                    Head{text:panel.t("API 密钥","API key")}
                    Field {
                        id:credential;objectName:"secret";echoMode:TextInput.Password
                        placeholderText:panel.selectedProfile.hasKey && endpoint.text.trim()===panel.selectedProfile.url?
                            panel.t("已保存 · 留空保留","Saved · leave blank to keep"):
                            (protocol.selected===0 && /^https:\/\/api\.openai\.com\/v1(\/responses|\/chat\/completions)?\/?$/.test(endpoint.text.trim())?
                             panel.t("填写密钥，或留空读取 OPENAI_API_KEY","Enter a key or leave blank for OPENAI_API_KEY"):
                             panel.t("使用本地模型时可留空","Optional for local inference"))
                        onTextEdited:{panel.resetCatalog();panel.notice=""}
                    }
                    Foot {text:panel.t("云端推理会发送屏幕画面和指令，可能产生费用。拉取列表只查询模型。","Cloud inference sends screen images and instructions and may incur fees. Fetch only requests model names.")}
                }
                Page {
                    Head {text:panel.t("语音模式","Voice mode")}
                    Rail{id:asrMode;objectName:"voiceMode";options:[panel.t("本地识别","On device"),panel.t("远程识别","Remote ASR"),"LLaDA Live"]}
                    Head {visible:asrMode.selected===2;text:panel.t("LLaDA3.0-Live 全双工服务","LLaDA3.0-Live  ·  Full duplex")}
                    Field {
                        id:liveUrl;objectName:"liveUrl";visible:asrMode.selected===2
                        placeholderText:"ws://127.0.0.1:18884/api/conversation"
                        onTextChanged:{++panel.probeId;panel.probing=false;panel.probeText=""}
                    }
                    RowLayout {
                        visible:liveUrl.visible;Layout.fillWidth:true;spacing:10
                        Btn {
                            objectName:"probeLive";accent:true
                            enabled:!panel.probing && !!liveUrl.text.trim()
                            text:panel.probing?panel.t("检测中…","Checking…"):panel.t("测试连接","Test connection")
                            onClicked:{panel.probing=true;panel.probeText="";bridge.probeLive(++panel.probeId,liveUrl.text)}
                        }
                        Foot {objectName:"liveProbeResult";text:panel.probeText||panel.t("仅测试握手，不开麦、不截图。","Handshake only. No mic or screenshots.")}
                    }
                    Toggle {
                        id:liveAudio;objectName:"livePlayback"
                        visible:liveUrl.visible && liveUrl.text.trim().endsWith("/api/conversation")
                        text:panel.t("播放 Live 语音回复","Play Live voice replies")
                    }
                    Foot {
                        visible:liveUrl.visible
                        text:liveAudio.visible?
                            panel.t("建议戴耳机。保存后点击悬浮条麦克风，语音会持续发给 Live 服务。只有完整任务才交给所选的桌面模型。","Use headphones. Save and tap the mic to stream speech to Live. Only complete tasks go to your desktop agent."):
                            panel.t("Thinker 地址通常为 ws://127.0.0.1:18777。仅提供文字和任务委派，需在服务端启用 gui 提示词。","Thinker typically uses ws://127.0.0.1:18777. Text and delegation only. Enable the gui preset on the server.")
                    }
                    Toggle {id:liveVision;objectName:"liveVision";visible:liveUrl.visible
                        text:panel.t("开口时预处理画面 · 仅本机 Agent-Venus","Start vision on speech · local Agent-Venus only")}
                    Toggle {id:liveFast;objectName:"liveFast";visible:liveUrl.visible && liveVision.checked
                        text:panel.t("语音快速操作 · 本地识别句尾","Fast voice actions · Local endpoint detection")}
                    Foot {visible:liveFast.visible && liveFast.checked;text:panel.t("本地识别明确的选择或查看指令，可在 Live 回复前执行。短暂停顿可能被当成句尾。","Clear selections can run before Live replies. A pause may end the request.")}
                    Foot {visible:liveUrl.visible && liveVision.checked;text:panel.t("开口时可能向本机 Agent-Venus 发送当前画面，包括普通聊天。快速模式还会预判比较条件，执行前重新核对。","Speech can send a screen to local Agent-Venus, even in chat. Fast mode can preview comparisons. Actions use a fresh frame.")}
                    Foot {visible:liveUrl.visible;text:panel.t("只连接可信服务。开口会暂停待执行的动作，普通对话结束后继续。按 Esc 停止任务并关闭 Live。","Use a trusted service. Speech pauses pending actions. Chat resumes them. Esc stops the task and Live.")}
                    Head {visible:!asrMode.selected;text:panel.t("本地语音模型","On-device model")}
                    Rail {id:asrProfile;visible:!asrMode.selected;options:["SenseVoice","Paraformer","Whisper"]}
                    Foot {visible:!asrMode.selected;text:panel.t("已内置 SenseVoice。其他模型首次使用时会下载。实时接口由模型直接处理语音。","SenseVoice is included. Other local models download on first use. Live APIs process audio directly.")}
                    Field {id:speechUrl;visible:asrMode.selected===1;placeholderText:panel.t("语音识别接口地址","Transcription endpoint")}
                    Field {id:speechModel;visible:asrMode.selected===1;placeholderText:panel.t("识别模型","ASR model")}
                    Field {id:asrKey;visible:asrMode.selected===1;echoMode:TextInput.Password;placeholderText:ui.cfg.hasAsrKey?panel.t("已保存 · 留空保留","Saved · leave blank to keep"):"API Key"}
                    Toggle{id:tts;visible:!liveUrl.visible;text:panel.t("朗读回复","Read replies aloud")}
                    Rail {id:ttsMode;visible:tts.visible && tts.checked;options:[panel.t("系统语音","System voice"),"HTTP"]}
                    Field{id:voice;visible:ttsMode.visible;placeholderText:panel.t("音色名称，留空使用默认值","Voice name (optional)")}
                    Field{id:ttsUrl;visible:ttsMode.visible && ttsMode.selected===1;placeholderText:panel.t("语音合成接口","Speech endpoint")}
                    Field{id:ttsModel;visible:ttsUrl.visible;placeholderText:panel.t("语音合成模型","Speech model")}
                }
                Page {
                    Head{text:panel.t("操作设备","Control target")}
                    Rail {id:device;options:["Windows","Android · ADB"]}
                    Toggle{id:takeover;objectName:"stopOnTakeover";visible:!device.selected;text:panel.t("接管时自动停止","Stop on manual takeover")}
                    Foot{visible:takeover.visible && !takeover.checked;text:panel.t("点击、按键和切换窗口时任务会继续。新窗口画面可能发送给当前模型。按 Esc 或点停止可中断。","Tasks continue through clicks, keystrokes and window changes. New windows may be visible to the model. Press Esc or click Stop to interrupt.")}
                    Toggle{id:quickPlan;visible:!device.selected;text:panel.t("加速指令和连续导航","Speed up actions and navigation")}
                    Foot{visible:quickPlan.visible && quickPlan.checked;text:panel.t("模型输出完整动作后立即执行，逐项核对。打字或说话可暂缓下一步，直接发新指令会切换任务。","Complete streamed actions run as they arrive, with individual checks. Start typing or speaking to hold the next action. Submit a new command to switch tasks.")}
                    Toggle{id:localApps;visible:!device.selected;text:panel.t("在本机打开或切换常用应用","Open or switch supported apps locally")}
                    Foot{visible:localApps.checked && !device.selected;text:panel.t("「打开微信」等指令在本机执行。下次请求桌面模型时会附上两分钟内最多四条操作摘要，包含应用名或点名的按钮和执行状态。","Commands like “Open Calculator” run locally. The next desktop model request includes up to four actions from the last two minutes, with app or button names and their status.")}
                    Toggle{id:localWorkflows;visible:localApps.checked && !device.selected;text:panel.t("在本机识别窗口文字并执行多步指令","Read windows and run multi-step commands locally")}
                    Foot{visible:localWorkflows.visible && localWorkflows.checked;text:panel.t("试试“启用自动换行，标题设为周报”。与指令加速一起开启时，可核对控件、跟踪移动目标，在文档文件夹生成 Office 文件。","Try “Enable Wrap and set Title to Report”. With acceleration enabled, Quick verifies controls, tracks moving targets and creates Office files in Documents.")}
                    Toggle{id:localWeb;visible:localApps.checked && !device.selected;text:panel.t("直接打开常用网站和搜索结果","Open supported sites and searches directly")}
                    Foot{visible:localWeb.visible && localWeb.checked;text:panel.t("本机搜索直达指定网站。让模型理解网页时，画面和当前页可见文字可发送到所选服务。","Local searches go to the selected site. Web tasks can send the screenshot and visible page text to the chosen model.")}
                    Head{visible:!device.selected;text:panel.t("显示器","Display")}
                    Rail {id:display;visible:!device.selected;options:panel.screens.map(function(s){return s==="auto"?panel.t("自动跟随","Auto"):"#"+s})}
                    Head {text:panel.t("截图长边","Capture size")+"     "+Math.round(edgeSize.value)+" px"}
                    ScaleBar {id:edgeSize;from:640;to:3840;stepSize:40}
                    Head{text:panel.t("JPEG 质量","JPEG quality")+"     "+Math.round(quality.value)}
                    ScaleBar {id:quality;from:30;to:95;stepSize:1}
                    Toggle{id:cursorSwitch;text:panel.t("显示 AI 光标与点击波纹","AI pointer and click ripple")}
                    Toggle{id:captions;text:panel.t("在桌面动态显示回复","Show live replies on the desktop")}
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
                                        text:task.modelData.time+"     "+(task.modelData.paused && task.modelData.state==="active"?panel.t("已暂停","Paused"):panel.ui.cn?
                                             ({active:"执行中",done:"已完成",stopped:"已停止",failed:"失败",timeout:"响应超时",interrupted:"已中断 · 结果待确认",
                                               choice:"待选择",dispatched:"已交给浏览器",partial:"部分完成",waiting_user:"待处理",taken_over:"已停止",completed_unverified:"已执行 · 未复核",unverified:"结果待确认"})[task.modelData.state]||task.modelData.state:
                                             ({choice:"Choose a match",interrupted:"Interrupted · Check result",dispatched:"Sent to browser",partial:"Partial",waiting_user:"Needs input",taken_over:"Stopped",completed_unverified:"Executed · not verified",unverified:"Check result"})[task.modelData.state]||task.modelData.state)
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
                                Btn {
                                    objectName:"showDocuments"; visible:!!task.modelData.artifact; enabled:!panel.ui.busy
                                    text:panel.t("打开所在文件夹","Open containing folder")
                                    onClicked:bridge.showDocuments(task.modelData.id)
                                }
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
