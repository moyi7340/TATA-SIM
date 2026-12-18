import SwiftUI
import UserNotifications
import AVFoundation
import PushKit
import WebKit

@MainActor final class Notifications:NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application:UIApplication,didFinishLaunchingWithOptions options:[UIApplication.LaunchOptionsKey:Any]?=nil)->Bool {
        UNUserNotificationCenter.current().delegate=self
        NativeLine.shared.launch()
        return true
    }
    func application(_ application:UIApplication,didRegisterForRemoteNotificationsWithDeviceToken data:Data) {
        NativeLine.shared.receiveAlert(data.hexString)
        if UserDefaults.standard.bool(forKey:"push") {
            NotificationCenter.default.post(name:.init("APNS"),object:data.hexString)
        }
    }
    func application(_ application:UIApplication,didFailToRegisterForRemoteNotificationsWithError error:Error) {
        NativeLine.shared.failed()
    }
    nonisolated func userNotificationCenter(_ center:UNUserNotificationCenter,willPresent notification:UNNotification,
                                            withCompletionHandler completion:@escaping(UNNotificationPresentationOptions)->Void) {
        completion([.banner,.sound,.list])
    }
    nonisolated func userNotificationCenter(_ center:UNUserNotificationCenter,didReceive response:UNNotificationResponse,
                                            withCompletionHandler completion:@escaping()->Void) {
        let kind=response.notification.request.content.userInfo["kind"] as? String
        Task { @MainActor in
            if let kind, ["sms","failed","missed","test"].contains(kind) {
                NativeLine.shared.route(kind)
            }
            completion()
        }
    }
}

@MainActor final class NativeLine:NSObject,ObservableObject, @preconcurrency PKPushRegistryDelegate {
    static let shared=NativeLine()
    private let defaults=UserDefaults.standard
    @Published private(set) var sms=UserDefaults.standard.bool(forKey:"nativeSMS")
    @Published private(set) var calls=UserDefaults.standard.bool(forKey:"nativeVoIP")
    @Published private(set) var paired=false
    @Published private(set) var busy=false
    @Published private(set) var summary:PushSummary?
    @Published private(set) var hint="正在检查通知状态…"
    @Published private(set) var needsSettings=false
    @Published var settings=false
    @Published private(set) var callInProgress=false
    @Published var destination=""
    private var registry:PKPushRegistry?
    private var alertToken=""
    private var callToken=""
    @Published private var updating=false
    private var pending=false
    private var timeout:Task<Void,Never>?
    private var checking=false
    weak var website:WKWebView?
    var available:Bool {summary?.apns==true && summary?.environment==PhoneTransport.environment}
    var callKitReady:Bool {calls && summary?.voip==true && available}
    var smsReady:Bool {sms && summary?.alert==true && available}
    var canEdit:Bool {!busy && !updating && paired && !callInProgress}
    var readyForTest:Bool {canEdit && smsReady}

    func delivery(_ channel:String)->String? {
        guard let signal=summary?.results[channel] else{return nil}
        let time=Date(timeIntervalSince1970:signal.time).formatted(date:.abbreviated,time:.shortened)
        let item=channel=="voip" ? "来电推送":"普通通知"
        let message:String
        switch signal.state {
        case "accepted": message="Apple 已受理"
        case "expired","Unregistered","BadDeviceToken","DeviceTokenNotForTopic":
            message="请重新登记设备"
        case "TopicDisallowed","BadTopic","Forbidden":message="请检查推送范围"
        case "ExpiredProviderToken","InvalidProviderToken":message="请检查推送密钥"
        case "network":message="网关连接 Apple 失败"
        default:message="推送未确认，请重试"
        }
        return item+" · "+message+" · "+time
    }
    func updateSummary() async {
        guard paired,!updating,!busy else{return}
        do {
            let data=try await PhoneTransport.pairedRequest("status")
            summary=try JSONDecoder().decode(PushSummary.self,from:data)
            await permissionState()
        } catch {
            if (error as? LineFailure)?.code==401 {paired=false;summary=nil}
            hint=error.localizedDescription
        }
    }

    func launch(){
        if calls {
            _=SystemCalls.shared
            startPushKit()
        }
        if sms || defaults.bool(forKey:"push") {UIApplication.shared.registerForRemoteNotifications()}
        NotificationCenter.default.addObserver(self,selector:#selector(callChanged),name:.lineChanged,object:nil)
    }

    func route(_ kind:String){
        guard sms || calls else{return}
        defaults.set(true,forKey:"remotePhone")
        destination = kind=="missed" ? "phone" : kind=="test" ? "settings":"sms"
        openDestination()
    }
    func openDestination(){
        guard let web=site, UIApplication.shared.applicationState == .active,paired,
              !destination.isEmpty, !SystemCalls.shared.inProgress else{return}
        let dest=destination
        web.callAsyncJavaScript("return window.TataMobile?.navigate(section) || false;",
            arguments:["section":dest],in:nil,in:.page) { [weak self] result in
                guard let self,case .success(let ok)=result,ok as? Bool==true,self.destination==dest else{return}
                self.destination=""
            }
    }
    private var site:WKWebView? {
        guard let web=website,let u=web.url,u.scheme=="https",u.host==PhoneTransport.host,
              u.path=="/phone/" || u.path=="/phone",u.port==nil || u.port==443 else{return nil}
        return web
    }
    func reloadInterface() async -> Bool {
        guard !callInProgress,let web=site,UIApplication.shared.applicationState == .active else{return false}
        let allowed="""
        typeof activeCall!=='undefined' && !activeCall && !voiceBusy && !connecting &&
            !sending && !D.open && !digits && !sessionStorage.getItem('draft') &&
            !window.Texting?.hasDrafts()
        """
        guard (try? await web.evaluateJavaScript(allowed)) as? Bool == true,
              !callInProgress,site===web,UIApplication.shared.applicationState == .active else{return false}
        return web.reloadFromOrigin() != nil
    }
    @objc func callChanged(){
        let line=SystemCalls.shared
        callInProgress=line.inProgress
        guard let web=site else{return}
        web.callAsyncJavaScript("window.TataMobile?.systemCall(current);",
             arguments:["current":line.currentID ?? ""],in:nil,in:.page) {_ in}
        if !line.inProgress {openDestination()}
    }

    func loaded(_ web:WKWebView) {
        website=web
        guard site != nil else{return}
        Task { await refresh(offer:true) }
    }
    func refresh(offer:Bool=false) async {
        guard !checking else{return}
        checking=true
        defer {checking=false}
        do {
            let data=try await PhoneTransport.pairedRequest("status")
            summary=try JSONDecoder().decode(PushSummary.self,from:data)
            paired=true
            if !available {hint="请检查网关的 Apple 推送设置"}
            else if !sms && !calls {hint="开启后，锁屏时也能收到提醒。"}
            if sms || calls {
                await permissionState()
                startRegistration()
            }
            callChanged()
            if offer && available && !defaults.bool(forKey:"notificationOffer") && !sms && !calls && !SystemCalls.shared.inProgress {
                settings=true
                defaults.set(true,forKey:"notificationOffer")
            }
        } catch {
            if (error as? LineFailure)?.code==401 {paired=false;summary=nil}
            hint=error.localizedDescription
        }
    }

    func signedOut(){
        paired=false
        settings=false
        summary=nil
        destination=""
        defaults.removeObject(forKey:"notificationOffer")
        clearLocal()
        hint="请先完成邮箱配对"
        UNUserNotificationCenter.current().removeAllDeliveredNotifications()
    }

    private func permissionState() async {
        let state=await UNUserNotificationCenter.current().notificationSettings()
        needsSettings=(sms && state.authorizationStatus == .denied) ||
                      (calls && AVAudioApplication.shared.recordPermission == .denied)
    }

    func setEnabled(sms requestedSMS:Bool,calls requestedCalls:Bool) async {
        guard canEdit else{return}
        busy=true
        defer {busy=false}
        if !requestedSMS && !requestedCalls {
            do {
                _=try await PhoneTransport.pairedRequest("native",method:"DELETE")
                clearLocal()
                summary=nil
                hint="已关闭这台 iPhone 的通知"
                await refresh()
            } catch {hint="关闭未确认，请联网重试"}
            return
        }
        var allowSMS=false, allowCalls=false
        if requestedSMS {
            allowSMS=(try? await UNUserNotificationCenter.current().requestAuthorization(options:[.alert,.sound]))==true
        }
        if requestedCalls {
            allowCalls=await AVAudioApplication.requestRecordPermission()
        }
        needsSettings=(requestedSMS && !allowSMS) || (requestedCalls && !allowCalls)
        if !allowSMS && !allowCalls {
            hint="请在系统设置中允许通知和麦克风，再开启提醒。"
            return
        }
        sms=allowSMS
        calls=allowCalls
        defaults.set(sms,forKey:"nativeSMS")
        defaults.set(calls,forKey:"nativeVoIP")
        startRegistration()
    }

    private func startRegistration(){
        guard sms || calls else{return}
        hint="正在登记此设备…"
        if sms {UIApplication.shared.registerForRemoteNotifications()}
        if calls {startPushKit()}
        if (!sms || !alertToken.isEmpty) && (!calls || !callToken.isEmpty) {
            schedule()
        } else {
            timeout?.cancel()
            timeout=Task {
                do {try await Task.sleep(for:.seconds(14))} catch {return}
                if self.sms && self.alertToken.isEmpty || self.calls && self.callToken.isEmpty {
                    self.hint="尚未取得 Apple 通知令牌，请检查网络后重新登记。"
                    // A working channel should not have to wait for a missing first token.
                    self.schedule(allowPartial:true)
                }
            }
        }
    }
    private func clearLocal(){
        timeout?.cancel()
        registry?.desiredPushTypes=[]
        registry=nil
        sms=false;calls=false
        alertToken="";callToken=""
        defaults.removeObject(forKey:"nativeSMS")
        defaults.removeObject(forKey:"nativeVoIP")
        if !defaults.bool(forKey:"push") {UIApplication.shared.unregisterForRemoteNotifications()}
        IncomingKey.clear()
    }

    private func startPushKit(){
        guard registry==nil else{return}
        let reg=PKPushRegistry(queue:.main)
        reg.delegate=self
        registry=reg
        reg.desiredPushTypes=[.voIP]
        if let token=reg.pushToken(for:.voIP) {callToken=token.hexString}
    }
    func receiveAlert(_ token:String){
        if sms {alertToken=token;schedule()}
    }
    func failed(){if sms {hint="Apple 通知注册失败，请检查签名和网络。"}}
    func pushRegistry(_ registry:PKPushRegistry,didUpdate pushCredentials:PKPushCredentials,for type:PKPushType){
        guard type == .voIP,calls else{return}
        callToken=pushCredentials.token.hexString
        schedule()
    }
    func pushRegistry(_ registry:PKPushRegistry,didInvalidatePushTokenFor type:PKPushType){
        guard type == .voIP,calls else{return}
        callToken=""
        hint="来电令牌已失效，请重新登记。"
        schedule(allowPartial:true,invalidate:true)
    }
    func pushRegistry(_ registry:PKPushRegistry,didReceiveIncomingPushWith payload:PKPushPayload,
                      for type:PKPushType,completion:@escaping()->Void) {
        guard type == .voIP else {completion();return}
        SystemCalls.shared.receive(payload.dictionaryPayload,completion:completion)
    }
    @available(iOS 26.4,*)
    func pushRegistry(_ registry:PKPushRegistry,didReceiveIncomingVoIPPushWith payload:PKPushPayload,
                      metadata:PKVoIPPushMetadata,withCompletionHandler completion:@escaping()->Void) {
        if !metadata.mustReport {
            SystemCalls.shared.optionalIncoming(payload.dictionaryPayload,completion:completion)
        } else {
            SystemCalls.shared.receive(payload.dictionaryPayload,completion:completion)
        }
    }

    private func schedule(allowPartial:Bool=false,invalidate:Bool=false) {
        guard paired, sms || calls else{return}
        if updating {pending=true;return}
        let alert=sms ? alertToken:"", voip=calls ? callToken:""
        if !allowPartial && ((sms && alert.isEmpty) || (calls && voip.isEmpty)) {return}
        if !invalidate && alert.isEmpty && voip.isEmpty {return}
        if !invalidate && allowPartial && ((smsReady && alert.isEmpty) || (callKitReady && voip.isEmpty)){return}
        timeout?.cancel()
        updating=true
        Task {
            defer {
                self.updating=false
                if self.pending {self.pending=false;self.schedule()}
            }
            do {
                if invalidate && voip.isEmpty && alert.isEmpty {
                    _=try await PhoneTransport.pairedRequest("native",method:"DELETE")
                    summary=nil
                    return
                }
                guard let key=IncomingKey.read(create:true) else {throw LineFailure("钥匙串暂时不可用，请解锁后重试")}
                let payload=["alert":alert,"voip":voip,"call_key":key,
                         "environment":PhoneTransport.environment,"bundle":Bundle.main.bundleIdentifier ?? ""]
                let result=try await PhoneTransport.pairedRequest("bind",method:"POST",body:payload)
                guard self.paired else{return}
                self.summary=try JSONDecoder().decode(PushSummary.self,from:result)
                if !self.calls {self.registry?.desiredPushTypes=[];self.registry=nil;self.callToken=""}
                if !self.available {self.hint="已登记，等待网关启用 Apple 推送。"}
                else if (self.sms && !self.smsReady) || (self.calls && !self.callKitReady) {
                    self.hint="部分提醒尚未登记，请检查权限或重试。"
                } else {self.hint="登记完成。短信提醒会隐藏号码和短信内容。"}
                self.callChanged()
            } catch {
                self.hint="登记未确认，请重试。"+error.localizedDescription
            }
        }
    }

    func test() async {
        guard readyForTest else{return}
        busy=true
        defer {busy=false}
        do {
            let data=try await PhoneTransport.pairedRequest("test",method:"POST",body:["channel":"alert"])
            let outcome=try JSONDecoder().decode([String:String].self,from:data)["result"] ?? ""
            hint=outcome=="accepted" ? "Apple 已受理，请检查横幅或通知中心。" : "测试未送达，返回 "+outcome
            if let result=try? await PhoneTransport.pairedRequest("status"),
               let fresh=try? JSONDecoder().decode(PushSummary.self,from:result) {summary=fresh}
        } catch {hint=error.localizedDescription}
    }
}

struct AlertPreferences:View {
    @ObservedObject var line:NativeLine
    @AppStorage("showCallerID") private var showCallerID=true
    @Environment(\.dismiss) var dismiss
    @Environment(\.openURL) var openURL
    var body: some View {
        NavigationStack {
            List {
                Section {
                    Label("联通卡有新消息时提醒我",systemImage:"bell.badge.fill")
                        .font(.headline).foregroundStyle(.primary)
                    Text("短信只显示新消息提醒。来电使用 iPhone 系统接听界面，接听后才传送语音。")
                        .font(.subheadline).foregroundStyle(.secondary)
                    if !line.sms && !line.calls {
                        Button {
                            Task {await line.setEnabled(sms:true,calls:true)}
                        } label:{
                            HStack {Spacer();Text("开启短信和来电提醒").font(.headline);Spacer()}.padding(.vertical,6)
                        }.buttonStyle(.borderedProminent).tint(Color(red:0.37,green:0.87,blue:0.80))
                        .foregroundStyle(Color(red:0,green:0.18,blue:0.2)).disabled(!line.canEdit)
                        .accessibilityIdentifier("enable-alerts")
                    }
                }
                Section {
                    Toggle(isOn:Binding(get:{line.sms},set:{value in
                        Task {await line.setEnabled(sms:value,calls:line.calls)}
                    })) {Label("短信与未接来电",systemImage:"message.fill")}
                    Toggle(isOn:Binding(get:{line.calls},set:{value in
                        Task {await line.setEnabled(sms:line.sms,calls:value)}
                    })) {Label("系统来电 · CallKit",systemImage:"phone.fill")}
                    if line.calls {
                        Toggle(isOn:$showCallerID) {
                            Label("来电号码识别",systemImage:"person.crop.circle.badge.checkmark")
                        }.accessibilityIdentifier("show-caller-id")
                    }
                } header: {
                    Text("这台 iPhone")
                } footer: {
                    if line.calls {
                        Text(showCallerID ? "锁屏来电也会显示号码。匹配到 TATA SIM 联系人时一并显示姓名。对方隐藏号码时显示「中国联通来电」。":"系统来电只显示「中国联通来电」。")
                    }
                }.tint(.teal).disabled(!line.canEdit)
                Section {
                    LabeledContent("短信",value:line.smsReady ? "已登记":line.sms ? "等待登记":"已关闭")
                    LabeledContent("来电",value:line.callKitReady ? "已登记":line.calls ? "等待登记":"已关闭")
                    if line.callInProgress {
                        Label("通话结束后可以修改提醒",systemImage:"phone.fill").font(.footnote)
                    } else {
                        Text(line.hint).font(.footnote).foregroundStyle(.secondary)
                    }
                    if let latest=line.delivery("alert") {
                        Text(latest).font(.footnote).foregroundStyle(.secondary)
                    }
                    if let latest=line.delivery("voip") {
                        Text(latest).font(.footnote).foregroundStyle(.secondary)
                    }
                    if line.needsSettings {
                        Button("打开系统设置"){ if let url=URL(string:UIApplication.openSettingsURLString){openURL(url)} }
                    }
                    if line.smsReady {
                        Button("发送测试通知"){Task {await line.test()}}.disabled(!line.readyForTest)
                    }
                    if line.sms || line.calls || !line.paired {
                        Button("重新检查并登记"){Task {await line.refresh()}}.disabled(line.busy || line.callInProgress)
                    }
                } footer:{
                    Text("测试通知只发到本机，不发送短信，也不拨号。接听真实来电可能产生漫游费。")
                }
            }
            .task {await line.updateSummary()}
            .navigationTitle("通知与来电").navigationBarTitleDisplayMode(.inline)
            .toolbar {ToolbarItem(placement:.confirmationAction){Button("完成"){dismiss()}}}
            .tint(Color(red:0.05,green:0.54,blue:0.50))
        }
    }
}
