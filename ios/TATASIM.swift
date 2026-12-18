import SwiftUI
import UserNotifications
import ContactsUI

@main struct TATASIM: App {
    @UIApplicationDelegateAdaptor(Notifications.self) var delegate
    @StateObject private var g = Gateway()
    @AppStorage("remotePhone") var remote = false
    @Environment(\.scenePhase) var phase
    @AppStorage("theme") var theme = 0
    var body: some Scene {
        WindowGroup {
            Group {
                if remote { RemoteScreen() }
                else if !g.paired { Pairing() }
                else if !g.unlocked {
                    Button("解锁 TATA SIM",systemImage:"lock.open") { Task { await g.unlock() } }
                        .buttonStyle(.borderedProminent)
                } else { Tabs() }
            }
            .environmentObject(g)
            .preferredColorScheme(AppearanceMode(rawValue:theme)?.scheme)
            .overlay { if phase != .active { Color(uiColor:.systemBackground).ignoresSafeArea() } }
            .onChange(of:phase) { _,v in
                if v == .background { g.persist(); g.compose = false; g.unlocked = false; g.connected = false }
            }
            .onReceive(NotificationCenter.default.publisher(for:.init("APNS"))) { n in
                if let t = n.object as? String { g.register(t) }
            }
            .task(id:!remote && g.unlocked && phase == .active) {
                while !remote && g.unlocked && phase == .active && !Task.isCancelled {
                    await g.sync()
                    try? await Task.sleep(for:.seconds(1.5))
                }
            }
            .alert("TATA SIM",isPresented:Binding(get:{!g.notice.isEmpty && !g.compose},set:{if !$0 {g.notice = ""}})) {
                Button("好"){g.notice = ""}
            } message:{Text(g.notice)}
        }
    }
}
struct Pairing: View {
    @EnvironmentObject var g: Gateway
    @Environment(\.colorScheme) var colors
    @AppStorage("remotePhone") private var remote=false
    @State private var code=""
    @State private var expanded=false
    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment:.leading,spacing:22) {
                    VStack(alignment:.leading,spacing:24) {
                        HStack {
                            Image(systemName:"simcard.fill").font(.system(size:37)).foregroundStyle(Color(red:1,green:0.87,blue:0.62))
                            Spacer()
                            Label("私人网关",systemImage:"lock.fill")
                                .font(.caption.weight(.semibold)).foregroundStyle(Color(red:0.57,green:0.97,blue:0.89))
                        }
                        VStack(alignment:.leading,spacing:8) {
                            Text("远程短信和电话").font(.title2.bold())
                            Text("在家或出门，都能用联通卡收发短信、拨打和接听电话。")
                                .font(.subheadline).foregroundStyle(.white.opacity(0.85))
                        }
                        Button { remote=true } label: {
                            HStack {
                                Text("连接 TATA SIM")
                                Spacer()
                                Image(systemName:"arrow.right")
                            }.font(.headline).padding(.horizontal,18).frame(minHeight:52)
                                .foregroundStyle(Color(red:0,green:0.2,blue:0.2))
                                .background(Color(red:0.46,green:0.91,blue:0.83),in:RoundedRectangle(cornerRadius:13))
                        }.buttonStyle(.plain).accessibilityIdentifier("remote-entry")
                    }.padding(22).foregroundStyle(.white)
                        .background {
                            ZStack {
                                LinearGradient(colors:[Color(red:0.025,green:0.18,blue:0.24),Color(red:0.025,green:0.385,blue:0.39)],startPoint:.topLeading,endPoint:.bottomTrailing)
                                Canvas {ctx,size in
                                    for i in 0..<22 {
                                        let n=CGFloat(i)
                                        var path=Path()
                                        path.move(to:CGPoint(x:0,y:size.height-26+n*3))
                                        path.addCurve(to:CGPoint(x:size.width+5,y:35+n*3),
                                            control1:CGPoint(x:size.width*0.72,y:size.height+42),
                                            control2:CGPoint(x:size.width*0.65,y:72+n*4))
                                        ctx.stroke(path,with:.color(.white.opacity(0.09)),lineWidth:0.8)
                                    }
                                }
                            }.clipShape(RoundedRectangle(cornerRadius:23,style:.continuous))
                        }
                    VStack(alignment:.leading,spacing:16) {
                        info("envelope.badge","邮箱配对","新设备首次使用时，用已授权的邮箱收取验证码。")
                        info("phone.badge.waveform","锁屏来电","配对后开启短信提醒和系统来电。接听需要麦克风，可能产生漫游费用。")
                    }.padding(.horizontal,6)
                    DisclosureGroup(isExpanded:$expanded) {
                        VStack(alignment:.leading,spacing:14) {
                            Text("仅限家庭网络，网关已绑定本机证书。").font(.subheadline).foregroundStyle(.secondary)
                            Text(PrivateGateway.address).font(.caption.monospaced()).textSelection(.enabled)
                            SecureField("五分钟内有效的本地配对码",text:$code)
                                .textContentType(.oneTimeCode).textInputAutocapitalization(.never)
                                .autocorrectionDisabled().textFieldStyle(.roundedBorder)
                            Button("局域网配对并解锁") { Task { await g.pair(PrivateGateway.address,code);code="" } }
                                .buttonStyle(.borderedProminent).disabled(g.busy || code.isEmpty)
                        }.padding(.top,12)
                    } label:{
                        Label("局域网连接",systemImage:"house").font(.headline)
                    }.padding(18).background(Color(uiColor:.secondarySystemGroupedBackground),in:RoundedRectangle(cornerRadius:16))
                }.padding(18).frame(maxWidth:600)
            }
            .background(colors == .dark ? Color.black:Color(uiColor:.systemGroupedBackground))
            .navigationTitle("TATA SIM")
            .toolbar { ToolbarItem(placement:.topBarTrailing) { AppearanceMenu() } }
        }.tint(colors == .dark ? Color(red:0.46,green:0.91,blue:0.83) : Color(red:0.01,green:0.41,blue:0.38))
    }
    func info(_ symbol:String,_ label:String,_ copy:String) -> some View {
        HStack(alignment:.top,spacing:14) {
            Image(systemName:symbol).font(.title3).foregroundStyle(.tint).frame(width:26)
            VStack(alignment:.leading,spacing:4){
                Text(label).font(.subheadline.bold())
                Text(copy).font(.subheadline).foregroundStyle(.secondary)
            }
        }
    }
}
struct Tabs: View {
    @EnvironmentObject var g: Gateway
    var body: some View {
        VStack(spacing:0) {
            if !g.connected {
                Text("离线 · 状态待确认 · 上次同步 "+(g.data.device.map{local($0.at)} ?? "暂无"))
                    .font(.caption).foregroundStyle(.orange)
            } else if g.data.device?.mode == "demo" { Text("演示模式").foregroundStyle(.orange) }
            TabView {
                NavigationStack { Dashboard() }.tabItem { Label("首页",systemImage:"house.fill") }
                NavigationStack { Inbox() }.tabItem { Label("短信",systemImage:"message.fill") }.badge(g.data.messages.filter{!$0.read}.count)
                NavigationStack { Phone() }.tabItem { Label("电话",systemImage:"phone.fill") }
                NavigationStack { People() }.tabItem { Label("联系人",systemImage:"person.2.fill") }
                NavigationStack { Settings() }.tabItem { Label("设置",systemImage:"gearshape.fill") }
            }
        }.sheet(isPresented:$g.compose) { Composer().environmentObject(g) }
    }
}
struct Dashboard: View {
    @EnvironmentObject var g: Gateway
    var body: some View {
        List {
            Section {
                VStack(alignment:.leading,spacing:18) {
                    HStack {
                        Label("中国联通",systemImage:"simcard.fill").font(.title3.bold())
                        Spacer()
                        Text(!g.connected ? "离线" : g.data.device?.online == true ? "模块已连接" : "模块离线").font(.footnote)
                    }
                    Text("SIM 01").font(.title.bold())
                    HStack {
                        Text(g.data.device?.model ?? "等待连接")
                        Spacer()
                        Text(g.data.device?.signal.map{"\($0) dBm"} ?? "信号未知")
                    }.font(.footnote)
                }.padding(.vertical).foregroundStyle(.white)
            }.listRowBackground(LinearGradient(colors:[Color(red:0.05,green:0.2,blue:0.29),Color(red:0.06,green:0.43,blue:0.41)],startPoint:.topLeading,endPoint:.bottomTrailing))
            Section {
                NavigationLink { PolicyView() } label:{ LabeledContent("通话功能",value:g.state) }
                Button("发送短信",systemImage:"square.and.pencil"){ g.compose = true }
                NavigationLink { Codes() } label:{ Label("验证码",systemImage:"number.square") }
                NavigationLink { DeviceView() } label:{ Label("设备状态",systemImage:"cpu") }
            }
            Section("最近概览") {
                LabeledContent("未读短信",value:String(g.data.messages.filter{!$0.read}.count))
                LabeledContent("未接来电",value:String(g.data.history.filter{$0.status == "missed"}.count))
                LabeledContent("发送失败",value:String(g.data.messages.filter{$0.status == "failed"}.count))
            }
        }.navigationTitle("TATA SIM").refreshable { await g.sync(true) }
         .toolbar { ToolbarItem(placement:.topBarTrailing) { AppearanceMenu() } }
    }
}

private struct MessageAvatar:View {
    let peer:String
    let name:String
    var size:CGFloat=49
    private var tint:Color {
        let colors:[Color]=[.blue,.indigo,.teal,.orange,.purple,.cyan]
        return name==peer ? .gray : colors[peer.utf8.reduce(0){$0+Int($1)} % colors.count]
    }
    var body:some View {
        ZStack {
            Circle().fill(LinearGradient(colors:[tint.opacity(0.66),tint],startPoint:.top,endPoint:.bottom))
            if name==peer {
                Image(systemName:peer.count<=7 ? "message.fill":"person.fill").font(.system(size:size*0.46))
            } else {
                Text(String(name.prefix(2))).font(.system(size:size*0.34,weight:.semibold)).lineLimit(1).minimumScaleFactor(0.7)
            }
        }.frame(width:size,height:size).foregroundStyle(.white).accessibilityHidden(true)
    }
}

struct Inbox:View {
    @EnvironmentObject var g:Gateway
    @State private var query=""
    @State private var mode=0
    private var pinned:[String] {g.data.threads?.pins ?? []}
    private var archived:[String] {g.data.threads?.arch ?? []}
    private func set(_ item:SMS,_ kind:String,_ enabled:Bool){
        Task { _=await g.act("sms/preferences","POST",["id":item.id,"kind":kind,"enabled":enabled]) }
    }
    private var unread:Set<String> { Set(g.data.messages.filter{!$0.read && $0.direction=="in"}.map(\.peer)) }
    private var rows:[SMS] {
        var seen=Set<String>()
        let fresh=unread
        return g.data.messages.filter { item in
            let who=item.peer
            guard archived.contains(who) == (mode==3),
                  mode != 1 || fresh.contains(who),
                  mode != 2 || (item.code != nil && item.incomplete != true),
                  query.isEmpty || (who+item.content+g.name(who)).localizedCaseInsensitiveContains(query) else{return false}
            return seen.insert(who).inserted
        }.sorted { pinned.contains($0.peer) && !pinned.contains($1.peer) }
    }
    private func preview(_ m:SMS)->Text {
        if let draft=g.replies[m.peer],query.isEmpty {
            return Text("草稿 ").foregroundColor(.red)+Text(draft.text)
        }
        let masked=m.code.map{m.content.replacingOccurrences(of:$0,with:"••••••")} ?? m.content
        return Text((m.direction=="out" ? "我：" : "")+masked)
    }
    private func row(_ m:SMS,marked:Bool) -> some View {
        let tag=m.peer
        let date=Date(timeIntervalSince1970:m.created)
        let time=Calendar.current.isDateInToday(date) ? date.formatted(date:.omitted,time:.shortened) : date.formatted(date:.abbreviated,time:.omitted)
        return NavigationLink { ThreadView(peer:m.peer) } label:{
            HStack(spacing:8){
                Circle().fill(marked ? Color.blue:.clear).frame(width:8,height:8)
                    .accessibilityLabel(marked ? "未读":"")
                MessageAvatar(peer:m.peer,name:g.name(m.peer))
                VStack(alignment:.leading,spacing:4) {
                    HStack(spacing:5){
                        Text(g.name(m.peer)).font(.headline).lineLimit(1)
                        if pinned.contains(tag){Image(systemName:"pin.fill").font(.caption2).foregroundStyle(.blue)}
                        Spacer(minLength:4)
                        Text(time).font(.footnote).foregroundStyle(.secondary)
                    }
                    preview(m).foregroundStyle(.secondary).font(.subheadline).lineLimit(2,reservesSpace:true)
                }.padding(.leading,4)
            }.padding(.vertical,5)
        }
        .listRowInsets(EdgeInsets(top:5,leading:8,bottom:5,trailing:16))
        .swipeActions(allowsFullSwipe:false) {
            Button(mode==3 ? "还原":"归档",systemImage:"archivebox"){
                set(m,"arch",mode != 3)
            }.tint(.indigo).disabled(!g.connected || g.busy)
            Button(pinned.contains(tag) ? "取消置顶":"置顶",systemImage:"pin"){
                set(m,"pins",!pinned.contains(tag))
            }.tint(.orange).disabled(!g.connected || g.busy)
        }
    }
    var body:some View {
        let records=rows, marked=unread
        List {
            Picker("筛选",selection:$mode) {
                Text("全部").tag(0)
                Text("未读").tag(1)
                Text("验证码").tag(2)
                Text("归档").tag(3)
            }.pickerStyle(.segmented).listRowSeparator(.hidden)
            ForEach(records){item in row(item,marked:marked.contains(item.peer))}
            if records.isEmpty {
                ContentUnavailableView(query.isEmpty ? "暂无短信":"没有匹配的短信",systemImage:query.isEmpty ? "message":"magnifyingglass")
                    .listRowSeparator(.hidden)
            }
        }.listStyle(.plain)
        .searchable(text:$query,placement:.navigationBarDrawer(displayMode:.always),prompt:"搜索联系人、号码或短信")
        .navigationTitle("短信")
        .refreshable { await g.sync(true) }
        .toolbar { Button("新建短信",systemImage:"square.and.pencil"){g.compose=true}.tint(.blue) }
    }
}

private struct TextBar:View {
    @Binding var text:String
    let enabled:Bool
    let busy:Bool
    let send:()->Void
    var body:some View {
        let measure=SMSMeasure(text)
        VStack(alignment:.trailing,spacing:4){
            HStack(alignment:.bottom,spacing:9) {
                Menu {
                    ForEach(["好的，收到了。","我现在不方便接听，稍后回复。","请问您是哪位？","谢谢！"],id:\.self){part in
                        Button(part){text+=part}
                    }
                } label:{Image(systemName:"plus").font(.title2).foregroundStyle(.secondary)
                    .frame(width:40,height:40).background(.quaternary,in:Circle())}
                .disabled(busy).accessibilityLabel("快捷短语")
                HStack(alignment:.bottom,spacing:2) {
                    TextField("短信 · 中国联通",text:$text,axis:.vertical)
                        .lineLimit(1...6).padding(.vertical,7).padding(.leading,13).disabled(busy)
                    Button(action:send){
                        Image(systemName:"arrow.up.circle.fill").font(.system(size:32)).symbolRenderingMode(.palette)
                            .foregroundStyle(.white,enabled ? Color.blue:Color.gray.opacity(0.4)).frame(width:39,height:39)
                            .contentShape(Rectangle())
                    }.buttonStyle(.plain).disabled(!enabled).accessibilityLabel("发送短信")
                }.overlay(RoundedRectangle(cornerRadius:21).stroke(.tertiary,lineWidth:1).allowsHitTesting(false))
            }
            if !text.isEmpty {
                Text(measure.label).font(.caption2).foregroundStyle(measure.parts>10 ? Color.red:Color.secondary).padding(.trailing,5)
            }
        }.padding(.horizontal,13).padding(.vertical,9).background(.bar)
    }
}

struct ThreadView:View {
    @EnvironmentObject var g:Gateway
    let peer:String
    @State private var pending:SMS?
    @State private var retry:SMS?
    @State private var forward:SMS?
    @State private var confirmation=""
    @State private var copied=""
    private var draft:Binding<String> {
        Binding(get:{g.replies[peer]?.text ?? ""},set:{g.setReply($0,to:peer)})
    }
    private func copy(_ text:String,id:String) {
        UIPasteboard.general.setItems([["public.utf8-plain-text":text]],
                                      options:[.localOnly:true,.expirationDate:Date().addingTimeInterval(60)])
        copied=id
    }
    private func newMessage(_ text:String) {
        g.recipient=""
        g.draft=text
        g.key=UUID().uuidString
        g.compose=true
    }
    private func stamp(_ item:SMS)->String {
        let date=Date(timeIntervalSince1970:item.created)
        if Calendar.current.isDateInToday(date) {return "今天 "+date.formatted(date:.omitted,time:.shortened)}
        return date.formatted(date:.abbreviated,time:.shortened)
    }
    private func balloon(_ item:SMS,latest:Bool) -> some View {
        let fromMe=item.direction=="out", failed=["failed","unknown"].contains(item.status)
        return HStack {
            if fromMe { Spacer(minLength:58) }
            VStack(alignment:fromMe ? .trailing:.leading,spacing:4) {
                Text(item.content).font(.body).padding(.horizontal,14).padding(.vertical,9)
                    .foregroundStyle(fromMe ? Color.white:Color.primary)
                    .background(fromMe ? Color.blue:Color(uiColor:.systemGray5),in:RoundedRectangle(cornerRadius:20))
                    .contextMenu {
                        Button("复制内容",systemImage:"doc.on.doc"){copy(item.content,id:"")}
                        Button("转发",systemImage:"arrowshape.turn.up.right"){
                            if g.draft.isEmpty {newMessage(item.content)} else {forward=item}
                        }
                        if failed { Button("重新编辑",systemImage:"pencil"){retry=item} }
                        ShareLink(item:item.content)
                        if !["queued","sending"].contains(item.status) {
                            Button("删除",systemImage:"trash",role:.destructive){pending=item}
                        }
                    }
                    .accessibilityHint(stamp(item)+" · "+item.label)
                if let code=item.code,!fromMe,item.incomplete != true {
                    Button(copied==item.id ? "已复制":"复制验证码",systemImage:"doc.on.doc"){copy(code,id:item.id)}
                        .font(.footnote).buttonStyle(.borderless)
                }
                if item.incomplete==true {Text("分段接收中").font(.caption).foregroundStyle(.secondary)}
                if fromMe && (latest || item.status != "submitted") {
                    Text(item.label).font(.caption2).foregroundStyle(failed ? Color.red:Color.secondary)
                }
                if failed {Button("核实后重新编辑"){retry=item}.font(.footnote)}
            }
            if !fromMe { Spacer(minLength:58) }
        }.task(id:item.id) {
            guard !fromMe,!item.read,g.connected,g.unlocked else{return}
            try? await Task.sleep(for:.milliseconds(250))
            guard !Task.isCancelled,g.unlocked else{return}
            _=try? await g.request("sms/messages/"+item.id+"/read","POST")
        }
    }
    private func stream(_ messages:[SMS])->some View {
        let latest=messages.last{$0.direction=="out"}?.id
        return ScrollViewReader { reader in
            ScrollView {
                LazyVStack(spacing:6) {
                    if messages.isEmpty {Text("通过中国联通发送短信").font(.footnote).foregroundStyle(.secondary).padding()}
                    ForEach(Array(messages.enumerated()),id:\.element.id){index,item in
                        if index==0 || item.created-messages[index-1].created>300 {
                            Text(stamp(item)).font(.caption2.weight(.medium)).foregroundStyle(.secondary).padding(.top,12).padding(.bottom,4)
                        }
                        balloon(item,latest:latest==item.id).id(item.id)
                    }
                }.padding(.horizontal,15).padding(.bottom,8)
            }.defaultScrollAnchor(.bottom).scrollDismissesKeyboard(.interactively)
            .onChange(of:messages.last?.id){_,new in
                if let new,messages.last?.direction=="out" {withAnimation{reader.scrollTo(new,anchor:.bottom)}}
            }
        }
    }
    private var bar:some View {
        Group {
            if SMSMeasure.valid(peer) {
                TextBar(text:draft,enabled:g.canSend(draft.wrappedValue,to:peer),busy:g.busy) {
                    confirmation=g.replies[peer]?.key ?? ""
                }
            } else {Text("此发件人无法接收短信").font(.footnote).foregroundStyle(.secondary).padding()}
        }
    }
    var body:some View {
        let items=Array(g.data.messages.filter{$0.peer==peer}.reversed())
        let confirmed=confirmation
        stream(items)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement:.principal){
                HStack(spacing:7){
                    MessageAvatar(peer:peer,name:g.name(peer),size:34)
                    Text(g.name(peer)).font(.subheadline.bold()).lineLimit(1)
                }
            }
            ToolbarItem(placement:.topBarTrailing) {
                Menu {
                    Button("复制号码",systemImage:"doc.on.doc"){copy(peer,id:"")}
                    Text(peer)
                } label:{Image(systemName:"ellipsis.circle")}.accessibilityLabel("会话信息")
            }
        }
        .safeAreaInset(edge:.bottom,spacing:0){bar}
        .confirmationDialog("使用中国联通向 "+peer+" 发送？"+SMSMeasure(draft.wrappedValue).label+"，可能产生国际或漫游费用。",
            isPresented:Binding(get:{!confirmation.isEmpty},set:{if !$0{confirmation=""}}),titleVisibility:.visible) {
                Button("确认发送"){Task{await g.reply(to:peer,key:confirmed)}}
        }
        .alert("从网关删除这条短信？所有配对设备都会同步删除。",isPresented:Binding(get:{pending != nil},set:{if !$0 {pending=nil}}),presenting:pending) { m in
            Button("删除",role:.destructive){Task { _=await g.act("sms/messages/"+m.id,"DELETE") }}
            Button("取消",role:.cancel){}
        }
        .alert("原短信可能已提交。核实后继续编辑将替换当前回复草稿，重发可能重复计费。",isPresented:Binding(get:{retry != nil},set:{if !$0 {retry=nil}}),presenting:retry) { m in
            Button("已核实，重新编辑"){g.setReply(m.content,to:peer)}
            Button("取消",role:.cancel){}
        }
        .alert("用转发内容替换正在编辑的新短信草稿？",isPresented:Binding(get:{forward != nil},set:{if !$0 {forward=nil}}),presenting:forward){m in
            Button("替换",role:.destructive){newMessage(m.content)}
            Button("取消",role:.cancel){}
        }
    }
}
struct PickerContact: UIViewControllerRepresentable {
    let choose: (String)->Void
    final class Coordinator: NSObject,CNContactPickerDelegate {
        let choose:(String)->Void
        init(_ choose:@escaping(String)->Void){self.choose = choose}
        func contactPicker(_ picker:CNContactPickerViewController,didSelect contactProperty:CNContactProperty){
            if let number = contactProperty.value as? CNPhoneNumber { choose(number.stringValue) }
        }
    }
    func makeCoordinator()->Coordinator {Coordinator(choose)}
    func makeUIViewController(context:Context)->CNContactPickerViewController {
        numberPicker(context.coordinator)
    }
    func updateUIViewController(_ vc:CNContactPickerViewController,context:Context){}
}
struct Composer:View {
    @EnvironmentObject var g:Gateway
    @State private var confirmation=""
    @State private var pick=false
    @FocusState private var recipientFocus:Bool
    @FocusState private var messageFocus:Bool
    private var matches:[Person] {
        g.data.people.filter{g.recipient.isEmpty || $0.name.localizedCaseInsensitiveContains(g.recipient) ||
            $0.peer.contains(SMSMeasure.clean(g.recipient))}
    }
    private func choose(_ number:String){
        g.recipient=SMSMeasure.clean(number)
        recipientFocus=false
        messageFocus=true
    }
    var body:some View {
        let confirmed=confirmation
        NavigationStack {
            VStack(spacing:0) {
                Divider()
                HStack {
                    Text("收件人").foregroundStyle(.secondary)
                    TextField("姓名或号码",text:$g.recipient)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                        .foregroundStyle(.blue).focused($recipientFocus)
                    Button("从通讯录选择",systemImage:"plus.circle"){pick=true}.labelStyle(.iconOnly).font(.title2)
                }.padding(.horizontal,18).frame(minHeight:52).disabled(g.busy)
                Divider()
                List(matches){person in
                    Button {choose(person.peer)} label:{
                        HStack(spacing:12) {
                            MessageAvatar(peer:person.peer,name:person.name,size:42)
                            VStack(alignment:.leading,spacing:3){
                                Text(person.name).font(.headline).foregroundStyle(.primary)
                                Text(person.peer).font(.subheadline).foregroundStyle(.secondary)
                            }
                        }
                    }.tint(.primary).disabled(g.busy)
                }.listStyle(.plain).scrollDismissesKeyboard(.interactively)
                if !g.notice.isEmpty {Text(g.notice).font(.footnote).foregroundStyle(.orange)}
                TextBar(text:$g.draft,enabled:g.canSend(g.draft,to:g.recipient),busy:g.busy){
                    confirmation=g.key
                }.focused($messageFocus)
            }.navigationTitle("新短信").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement:.cancellationAction) {
                    Button("关闭",systemImage:"xmark"){g.persist();g.compose=false}.disabled(g.busy)
                }
            }
            .onAppear{recipientFocus=g.recipient.isEmpty}
            .onChange(of:g.draft){_,_ in g.key=UUID().uuidString}
            .onChange(of:g.recipient){_,_ in g.key=UUID().uuidString}
            .onDisappear {if g.paired {g.persist()}}
            .sheet(isPresented:$pick){PickerContact {pick=false;choose($0)}}
            .confirmationDialog("使用中国联通向 "+SMSMeasure.clean(g.recipient)+" 发送？"+SMSMeasure(g.draft).label+"，可能产生国际或漫游费用。",
                isPresented:Binding(get:{!confirmation.isEmpty},set:{if !$0 {confirmation=""}}),titleVisibility:.visible) {
                    Button("确认发送"){Task{await g.send(confirmed:confirmed)}}
            }
        }.interactiveDismissDisabled(g.busy)
    }
}
struct Codes: View {
    @EnvironmentObject var g: Gateway
    @State var copied = ""
    var body: some View {
        List {
            ForEach(g.data.messages.filter{$0.code != nil && $0.incomplete != true}) { m in
                Section(m.peer+" · "+m.time) {
                    Text(m.code ?? "").font(.largeTitle.monospacedDigit().bold())
                    if Date().timeIntervalSince1970-m.created > 300 {Text("可能已过期").foregroundStyle(.secondary)}
                    Button(copied == m.id ? "已复制":"复制验证码"){
                        UIPasteboard.general.setItems([["public.utf8-plain-text":m.code ?? ""]],options:[.localOnly:true,.expirationDate:Date().addingTimeInterval(60)])
                        copied = m.id
                    }
                    NavigationLink("查看原文"){ThreadView(peer:m.peer)}
                }
            }
        }.navigationTitle("验证码")
    }
}
struct Phone: View {
    @EnvironmentObject var g: Gateway
    @State private var history=false
    var body: some View {
        List {
            Section {
                RemoteEntry(dialer:true)
            } footer: { Text("进入远程模式后即可拨号或接听。首次使用请允许麦克风，运营商可能收取漫游费。") }
            Section {
                Button {history=true} label:{
                    HStack(spacing:12) {
                        Image(systemName:"clock.arrow.circlepath").font(.title3).foregroundStyle(.teal)
                            .frame(width:40,height:40).background(.teal.opacity(0.12),in:RoundedRectangle(cornerRadius:13))
                        VStack(alignment:.leading,spacing:4) {
                            Text("通话记录").font(.headline)
                            Text(g.data.history.first.map{"最近通话 · "+local($0.at)} ?? "暂无通话记录")
                                .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                        }
                        Spacer()
                        let missed=g.data.history.filter{$0.status=="missed"}.count
                        if missed>0 {
                            Text("\(missed) 通未接").font(.caption.weight(.medium)).foregroundStyle(.red)
                                .padding(.vertical,5).padding(.horizontal,9).background(.red.opacity(0.09),in:Capsule())
                        }
                        Image(systemName:"chevron.right").font(.footnote.bold()).foregroundStyle(.secondary)
                    }.padding(.vertical,4).contentShape(Rectangle())
                }.buttonStyle(.plain).accessibilityIdentifier("local-call-history")
            }
            NavigationLink { PolicyView() } label:{LabeledContent("通话功能",value:g.state)}
        }.navigationTitle("电话")
        .sheet(isPresented:$history) {
            LocalCallHistory().environmentObject(g).presentationDragIndicator(.visible)
        }
    }
}

private struct LocalCallHistory:View {
    @EnvironmentObject var g:Gateway
    @Environment(\.dismiss) var dismiss
    @State private var query=""
    @State private var filter="all"
    private var rows:[Call] {
        let q=query.trimmingCharacters(in:.whitespacesAndNewlines)
        return g.data.history.filter { item in
            (filter=="all" || (filter=="missed" ? item.status=="missed" : item.direction==filter)) &&
            (q.isEmpty || item.peer.contains(q) || g.name(item.peer).localizedCaseInsensitiveContains(q))
        }
    }
    var body:some View {
        NavigationStack {
            VStack {
                Picker("筛选通话",selection:$filter) {
                    Text("全部").tag("all")
                    Text("未接").tag("missed")
                    Text("呼入").tag("in")
                    Text("呼出").tag("out")
                }.pickerStyle(.segmented).padding(.horizontal)
                let shown=rows
                if shown.isEmpty {
                    ContentUnavailableView(query.isEmpty ? "暂无通话记录":"没有匹配的通话",systemImage:"clock")
                } else {
                    List(shown) { x in
                        let missed=x.status=="missed"
                        let out=x.direction=="out"
                        HStack(spacing:12) {
                            Image(systemName:missed ? "phone.down.fill":out ? "phone.arrow.up.right":"phone.arrow.down.left")
                                .foregroundStyle(missed ? Color.red:out ? Color.blue:Color.teal)
                            VStack(alignment:.leading,spacing:4) {
                                Text(g.name(x.peer)).font(.headline).foregroundStyle(missed ? Color.red:.primary)
                                if g.name(x.peer) != x.peer {Text(x.peer).font(.subheadline)}
                                Text(outcome(x)+" · "+local(x.at)).font(.caption).foregroundStyle(.secondary)
                            }
                        }.padding(.vertical,3)
                    }.listStyle(.plain)
                }
            }
            .navigationTitle("通话记录").navigationBarTitleDisplayMode(.inline)
            .searchable(text:$query,placement:.navigationBarDrawer(displayMode:.always),prompt:"搜索联系人或号码")
            .toolbar {ToolbarItem(placement:.confirmationAction){Button("完成"){dismiss()}}}
        }
    }
    private func outcome(_ x:Call) -> String {
        if let d=x.duration, d>0 {return String(format:"%02d:%02d",Int(d)/60,Int(d)%60)}
        return ["blocked":"已拦截","ended":"已结束","missed":"未接来电","connected":"通话中","ringing":"来电"][x.status] ?? "通话记录"
    }
}
struct PolicyView: View {
    @EnvironmentObject var g: Gateway
    @State var minutes = 0
    func update(_ value:Bool) {
        Task {
            guard let v = g.data.policy?.version, await g.authorize("修改通话设置") else {return}
            var args:[String:Any] = ["enabled":value,"expected_version":v]
            if minutes != 0 {args["auto_close_minutes"] = minutes}
            _ = await g.act("calls/policy","PUT",args)
        }
    }
    var body: some View {
        Form {
            LabeledContent("语音线路",value:g.state)
            Picker("自动关闭",selection:$minutes) {
                Text("手动关闭").tag(0)
                ForEach([15,30,60],id:\.self){Text("\($0) 分钟").tag($0)}
            }
            Button(g.data.policy?.enabled == true ? "关闭通话":"开启通话"){
                update(g.data.policy?.enabled != true)
            }.disabled(!g.connected || g.busy || (g.data.device?.mode != "demo" && g.data.policy?.enabled != true))
            Text("语音未验证。真实线路仅支持尝试静默拒接并记录结果，短信服务独立运行。")
        }.navigationTitle("电话设置")
    }
}
struct People: View {
    @EnvironmentObject var g: Gateway
    @State var name = ""
    @State var phone = ""
    @State var blocked = false
    @State var q = ""
    var body: some View {
        List {
            Section("添加或按号码更新") {
                TextField("姓名",text:$name)
                TextField("号码",text:$phone).keyboardType(.phonePad)
                Toggle("静音短信通知",isOn:$blocked)
                Button("保存"){
                    Task {
                        if await g.act("contacts","POST",["name":name,"peer":phone,"blocked":blocked]) {name = "";phone = "";blocked = false}
                    }
                }.disabled(name.isEmpty || phone.isEmpty || !g.connected)
            }
            ForEach(g.data.people.filter{q.isEmpty || ($0.name+$0.peer).localizedCaseInsensitiveContains(q)}) { p in
                NavigationLink {ThreadView(peer:p.peer)} label:{LabeledContent(p.name+(p.blocked ? " · 静音":""),value:p.peer)}
                .swipeActions {
                    Button("删除",role:.destructive){ Task{_ = await g.act("contacts/"+p.id,"DELETE")} }
                    Button("编辑"){name = p.name;phone = p.peer;blocked = p.blocked}.tint(.blue)
                }
            }
        }.searchable(text:$q).navigationTitle("联系人")
    }
}
struct DeviceView: View {
    @EnvironmentObject var g: Gateway
    var body: some View {
        Form {
            if let d = g.data.device {
                LabeledContent("模块",value:d.model)
                LabeledContent("连接",value:!g.connected ? "离线":d.online ? "串口已连接":"未连接")
                LabeledContent("更新时间",value:local(d.at))
                LabeledContent("剩余磁盘",value:"\(d.disk) GB")
                LabeledContent("服务版本",value:d.version)
                LabeledContent("加密备份",value:d.backup ?? "暂无")
                LabeledContent("APNs",value:d.push ? "已配置":"未配置")
            }
            Button("运行连接测试"){Task {await g.sync(true);g.notice = g.connected ? "网关连接成功":"网关离线"}}
            Button("立即备份"){ Task {if await g.act("device/backup"){g.notice = "备份完成"}} }.disabled(!g.connected)
        }.navigationTitle("设备状态")
    }
}
private enum AppearanceMode: Int, CaseIterable, Identifiable {
    // Keep the existing AppStorage values when upgrading.
    case light = 1, dark = 2, system = 0
    var id: Int { rawValue }
    var scheme: ColorScheme? {
        switch self {
        case .light: return .light
        case .dark: return .dark
        case .system: return nil
        }
    }
    var name: String {
        switch self {
        case .light: return "白色"
        case .dark: return "黑色"
        case .system: return "跟随系统"
        }
    }
    var icon: String {
        switch self {
        case .light: return "sun.max"
        case .dark: return "moon.stars"
        case .system: return "circle.lefthalf.filled"
        }
    }
}

private struct AppearanceMenu: View {
    @AppStorage("theme") private var theme = 0
    var body: some View {
        let selected = AppearanceMode(rawValue:theme) ?? .system
        Menu {
            Picker("外观",selection:$theme) {
                ForEach(AppearanceMode.allCases) { mode in
                    Label(mode.name,systemImage:mode.icon).tag(mode.rawValue)
                }
            }
        } label: {
            Image(systemName:selected.icon)
        }
        .accessibilityLabel("切换外观")
        .accessibilityValue(selected.name)
    }
}

private struct AppearancePreview: View {
    let mode: AppearanceMode
    let selected: Bool
    let accent: Color

    // These thumbnails are drawn locally and never contain message data.
    private func screen(dark: Bool) -> some View {
        let surface = dark ? Color(white:0.15) : Color.white
        let ink = dark ? Color(white:0.93) : Color(white:0.25)
        return VStack(spacing:5) {
            HStack {
                Capsule().fill(ink).frame(width:22,height:4)
                Spacer()
                Capsule().fill(dark ? Color.mint : Color.teal).frame(width:10,height:4)
            }
            RoundedRectangle(cornerRadius:4)
                .fill(LinearGradient(colors:[Color(red:0.04,green:0.26,blue:0.3),
                                             Color(red:0.09,green:0.47,blue:0.42)],
                                     startPoint:.topLeading,endPoint:.bottomTrailing))
                .overlay(alignment:.topLeading) {
                    RoundedRectangle(cornerRadius:2).fill(Color(red:0.94,green:0.85,blue:0.6))
                        .frame(width:11,height:8).padding(6)
                }
            ForEach(0..<2,id:\.self) { _ in
                HStack(spacing:4) {
                    Circle().fill(ink.opacity(0.5)).frame(width:5,height:5)
                    Capsule().fill(ink.opacity(0.24)).frame(height:3)
                    Spacer(minLength:8)
                }.padding(4).background(surface,in:RoundedRectangle(cornerRadius:3))
            }
        }
        .padding(8)
        .background(dark ? Color(white:0.07) : Color(red:0.93,green:0.95,blue:0.97))
    }

    var body: some View {
        screen(dark:mode == .dark)
            .overlay {
                if mode == .system {
                    screen(dark:true).mask { HStack(spacing:0) { Color.clear; Color.black } }
                }
            }
            .clipShape(RoundedRectangle(cornerRadius:10))
            .overlay {
                RoundedRectangle(cornerRadius:10).strokeBorder(selected ? accent : Color.secondary.opacity(0.35), lineWidth:selected ? 2.5 : 1)
            }
            .overlay(alignment:.bottomTrailing) {
                if selected {
                    Image(systemName:"checkmark.circle.fill")
                        .font(.system(size:19,weight:.bold))
                        .foregroundStyle(.white,Color(red:0.02,green:0.46,blue:0.41))
                        .background(.white,in:Circle()).padding(5)
                }
            }
            .frame(height:84)
            .accessibilityHidden(true)
    }
}

private struct AppearanceSection: View {
    @Binding var theme: Int
    @Environment(\.colorScheme) private var scheme
    @Environment(\.dynamicTypeSize) private var textSize

    var body: some View {
        let selected = AppearanceMode(rawValue:theme) ?? .system
        let current: AppearanceMode = scheme == .dark ? .dark : .light
        let accent = scheme == .dark ? Color(red:0.46,green:0.9,blue:0.81) : Color(red:0,green:0.43,blue:0.38)
        Section {
            if textSize.isAccessibilitySize {
                ForEach(AppearanceMode.allCases) { mode in
                    Button {
                        theme = mode.rawValue
                    } label: {
                        HStack {
                            Label(mode.name,systemImage:mode.icon)
                            Spacer()
                            if mode == selected { Image(systemName:"checkmark").foregroundStyle(accent) }
                        }
                    }.buttonStyle(.plain).accessibilityAddTraits(mode == selected ? .isSelected : [])
                }
            } else {
                HStack(alignment:.top,spacing:10) {
                    ForEach(AppearanceMode.allCases) { mode in
                        Button {
                            theme = mode.rawValue
                        } label: {
                            VStack(spacing:10) {
                                AppearancePreview(mode:mode,selected:mode == selected,accent:accent)
                                HStack(spacing:4) {
                                    Image(systemName:mode.icon)
                                    Text(mode.name)
                                }
                                .font(.caption.weight(mode == selected ? .semibold : .medium))
                                .foregroundStyle(mode == selected ? accent : Color.primary)
                                .lineLimit(1).minimumScaleFactor(0.7)
                            }.frame(maxWidth:.infinity).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityElement(children:.ignore)
                        .accessibilityLabel(mode.name)
                        .accessibilityAddTraits(mode == selected ? .isSelected : [])
                    }
                }.padding(.vertical,6)
            }
        } header: {
            HStack {
                Text("外观")
                Spacer()
                Label("当前为"+current.name,systemImage:current.icon)
                    .labelStyle(.titleAndIcon)
            }
        }
    }
}

struct Settings: View {
    @EnvironmentObject var g: Gateway
    @AppStorage("theme") var theme = 0
    @AppStorage("push") var push = false
    @State var confirm = false
    var body: some View {
        Form {
            AppearanceSection(theme:$theme)
            Section("通信与设备") {
                RemoteEntry()
                NavigationLink("设备状态"){DeviceView()}
                NavigationLink("电话设置"){PolicyView()}
            }
            Button(push ? "关闭通知":"开启隐私通知") {
                Task {
                    if push {
                        if await g.act("push","DELETE"){push = false;if !NativeLine.shared.sms {UIApplication.shared.unregisterForRemoteNotifications()}}
                    } else if (try? await UNUserNotificationCenter.current().requestAuthorization(options:[.alert,.sound,.badge])) == true {
                        push = true;UIApplication.shared.registerForRemoteNotifications()
                    } else {g.notice = "请在系统设置中允许通知"}
                }
            }
            Text("通知隐藏短信正文和验证码。进入后台自动锁定。").font(.footnote)
            Button("立即锁定"){g.unlocked = false}
            Button("撤销本机授权",role:.destructive){confirm = true}
        }.navigationTitle("设置")
        .confirmationDialog("撤销授权并清除本机缓存？",isPresented:$confirm,titleVisibility:.visible) {
            Button("解除绑定",role:.destructive){
                Task {
                    if await g.authorize("解除绑定") {
                        do { _ = try await g.request("auth/revoke","POST");g.clear() }
                        catch {g.notice = error.localizedDescription}
                    }
                }
            }
        }
    }
}
