import SwiftUI
import WebKit
import ContactsUI

@MainActor func numberPicker(_ delegate:CNContactPickerDelegate) -> CNContactPickerViewController {
    let picker=CNContactPickerViewController()
    picker.delegate=delegate
    picker.displayedPropertyKeys=[CNContactPhoneNumbersKey]
    picker.predicateForEnablingContact=NSPredicate(format:"phoneNumbers.@count > 0")
    picker.predicateForSelectionOfContact=NSPredicate(value:false)
    picker.predicateForSelectionOfProperty=NSPredicate(format:"key == %@",CNContactPhoneNumbersKey)
    return picker
}

// The remote phone has its own WebKit storage. LAN credentials, the local
// certificate pin and address must never be sent to the public hostname.
private enum PhoneSite {
    static let host = "sim.example.invalid"
    static let identity = "your-team.cloudflareaccess.com"
    static let home = URL(string:"https://sim.example.invalid/phone/")!

    static func allows(_ url:URL?, main:Bool) -> Bool {
        guard let url, url.scheme=="https", url.user==nil, url.password==nil,
              url.port==nil || url.port==443, let server=url.host?.lowercased() else {return false}
        if server==host || server==identity {return true}
        return !main && server=="challenges.cloudflare.com"
    }
}

struct RemoteEntry: View {
    @AppStorage("remotePhone") private var remote = false
    var dialer=false
    var body:some View {
        Button {
            if dialer {NativeLine.shared.destination="phone"}
            remote = true
        } label: {
            HStack(spacing:14) {
                Image(systemName:"phone.connection").font(.title2)
                VStack(alignment:.leading,spacing:4) {
                    Text(dialer ? "打开拨号盘" : "远程短信和电话").font(.headline)
                    Text("通过 5G 或 Wi-Fi 连接").font(.subheadline).foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName:"chevron.right").font(.footnote).foregroundStyle(.tertiary)
            }.padding(.vertical,6)
        }.accessibilityIdentifier("remote-entry")
    }
}

struct RemoteScreen: View {
    @Environment(\.scenePhase) private var phase
    @AppStorage("remotePhone") private var remote = false
    @ObservedObject private var line=NativeLine.shared
    @State private var confirming=false
    @State private var reload=0
    @State private var error=""
    @State private var loading=true
    @State private var identity=false
    @State private var started=false
    @State private var returning=false
    @State private var refreshBlocked=false

    var body:some View {
        VStack(spacing:0) {
            HStack(spacing:8) {
                Image(systemName:"lock.fill").foregroundStyle(.teal)
                    .accessibilityHidden(true)
                Text(identity ? "邮箱验证" : "TATA SIM")
                    .font(.subheadline.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.8)
                    .accessibilityIdentifier("remote-title")
                if loading {ProgressView().controlSize(.small)}
                Spacer()
                if !identity {
                    Button {line.settings=true} label:{
                        Image(systemName:line.smsReady || line.callKitReady ? "bell.badge.fill":"bell")
                            .foregroundStyle(.teal).frame(width:44,height:44)
                    }.accessibilityLabel("通知与来电").accessibilityIdentifier("native-notifications")
                }
                Button("切换连接") { confirming=true }.font(.footnote)
                    .frame(minHeight:44).accessibilityIdentifier("connection-switch")
            }.padding(.horizontal,16)
            Divider()
            ZStack {
                if started {
                    RemoteWebView(error:$error,loading:$loading,identity:$identity)
                        .id(reload)
                        .allowsHitTesting(phase == .active)
                        .accessibilityHidden(phase != .active)
                }
                if !error.isEmpty {
                    Color(uiColor:.systemBackground)
                    ContentUnavailableView {
                        Label("无法连接",systemImage:"wifi.exclamationmark")
                    } description: { Text(error) } actions: {
                        Button("重新打开") {error="";identity=false;loading=true;reload+=1}
                            .buttonStyle(.borderedProminent)
                    }
                }
            }.frame(maxWidth:.infinity,maxHeight:.infinity)
        }
        .sheet(isPresented:$line.settings) {
            AlertPreferences(line:line)
                .presentationDetents([.large])
                .presentationDragIndicator(.visible)
                .overlay {if phase != .active {Color(uiColor:.systemBackground).ignoresSafeArea()}}
        }
        .onChange(of:phase,initial:true) { _,p in
            // PushKit can launch the app in the background. Only load private pages
            // in the foreground, then keep this WebView and its draft across switches.
            if p == .background {
                returning=started
                line.settings=false
            }
            guard p == .active else{return}
            started=true
            line.openDestination()
            if returning && line.paired {Task {await line.refresh()}}
            returning=false
        }
        .confirmationDialog("连接选项",isPresented:$confirming,titleVisibility:.visible){
            if !identity && !loading && error.isEmpty {
                Button("刷新界面") {
                    Task {refreshBlocked = !(await line.reloadInterface())}
                }
            }
            Button("使用局域网",role:.destructive) {remote=false}
                .disabled(line.callInProgress)
            Button("取消",role:.cancel){}
        } message:{
            Text("切回局域网会关闭当前页面，通话可能中断，未发送的内容可能丢失。远程配对将保留。")
        }
        .alert("暂时无法刷新",isPresented:$refreshBlocked){
            Button("好",role:.cancel){}
        } message:{
            Text("请先结束通话、处理正在编辑的内容并关闭弹窗，再刷新界面。")
        }
    }
}

private struct RemoteWebView: UIViewRepresentable {
    @Binding var error:String
    @Binding var loading:Bool
    @Binding var identity:Bool
    func makeCoordinator()->Coordinator {Coordinator(self)}
    func makeUIView(context:Context)->WKWebView {
        let options=WKWebViewConfiguration()
        options.websiteDataStore = .default()
        options.applicationNameForUserAgent="TATA-iOS/1.10.0"
        options.userContentController.add(context.coordinator,name:"tataLine")
        options.userContentController.addUserScript(WKUserScript(source:"window.tataContactPicker = true",
                                                   injectionTime:.atDocumentStart,forMainFrameOnly:true))
        options.allowsInlineMediaPlayback=true
        options.mediaTypesRequiringUserActionForPlayback=[.video]
        let view=WKWebView(frame:.zero,configuration:options)
        view.navigationDelegate=context.coordinator
        view.uiDelegate=context.coordinator
        view.allowsBackForwardNavigationGestures=false
        view.allowsLinkPreview=false
        let build=Bundle.main.infoDictionary?["CFBundleVersion"] as? String ?? "9"
        let start=PhoneSite.home.appending(queryItems:[URLQueryItem(name:"ios",value:build)])
        view.load(URLRequest(url:start,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:24))
        return view
    }
    func updateUIView(_ view:WKWebView,context:Context){context.coordinator.parent=self}
    static func dismantleUIView(_ view:WKWebView, coordinator:Coordinator) {
        coordinator.cancelSelection()
        view.configuration.userContentController.removeScriptMessageHandler(forName:"tataLine")
        NativeLine.shared.website=nil
        view.stopLoading()
        view.setMicrophoneCaptureState(.none,completionHandler:nil)
        view.navigationDelegate=nil
        view.uiDelegate=nil
    }

    @MainActor final class Coordinator:NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, @MainActor CNContactPickerDelegate {
        var parent:RemoteWebView
        init(_ view:RemoteWebView){self.parent=view}
        private weak var selectionView:WKWebView?
        private weak var picker:CNContactPickerViewController?
        private var ticket:String?
        private func presentSelection(_ view:WKWebView,_ value:String?) {
            guard let value,UUID(uuidString:value) != nil,
                  UIApplication.shared.applicationState == .active,
                  !NativeLine.shared.callInProgress, !NativeLine.shared.settings,
                  let root=view.window?.rootViewController,root.presentedViewController==nil,
                  picker==nil else{return}
            let sheet=numberPicker(self)
            selectionView=view
            ticket=value
            picker=sheet
            view.endEditing(true)
            root.present(sheet,animated:true)
        }
        func cancelSelection(){
            selectionView=nil
            ticket=nil
            picker?.dismiss(animated:false)
            picker=nil
        }
        func contactPickerDidCancel(_ picker:CNContactPickerViewController) {
            if picker===self.picker {selectionView=nil;ticket=nil;self.picker=nil}
        }
        func contactPicker(_ picker:CNContactPickerViewController,didSelect contactProperty:CNContactProperty){
            guard picker===self.picker else{return}
            defer {selectionView=nil;ticket=nil;self.picker=nil}
            // Only return the explicitly selected number to the original compose sheet.
            guard let value=contactProperty.value as? CNPhoneNumber,let ticket,let view=selectionView,
                  view.window != nil, UIApplication.shared.applicationState == .active,
                  !NativeLine.shared.callInProgress,PhoneSite.allows(view.url,main:true),
                  view.url?.host==PhoneSite.host,view.url?.path=="/phone/" || view.url?.path=="/phone" else{return}
            view.callAsyncJavaScript("window.Texting?.pickedNumber(ticket, number)",
                arguments:["ticket":ticket,"number":value.stringValue],in:nil,in:.page){_ in}
        }
#if DEBUG
        // A developer launch can check the paired view without capturing phone content.
        // The local receipt contains a layout result only. Normal launches skip this.
        private var checked=false
        private func verifyLayout(_ view:WKWebView) {
            let launch=ProcessInfo.processInfo
            guard !checked, launch.environment["TATA_CHECK_PHONE"]=="1" ||
                  launch.arguments.contains("--check-tata-layout") else{return}
            checked=true
            let script="""
            (() => {
            if (typeof activeCall==='undefined' || activeCall || voiceBusy || sending || D.open || digits || connecting ||
                document.hidden || window.Texting?.hasDrafts() || window.TataMobile?.nativeID ||
                !window.TataMobile?.navigate('phone')) return 'busy';
            const keys=document.querySelectorAll('.dial-key'), history=document.querySelector('.history-link');
            if(keys.length!==12 || !history || document.querySelector('.log-row'))return 'keypad';
            const key=keys[0].getBoundingClientRect(), card=history.getBoundingClientRect();
            const ok=online && key.width>=44 && Math.abs(key.width-key.height)<1 &&
              getComputedStyle(keys[0]).borderRadius==='50%' &&
              card.height>=44 && card.top>key.bottom && card.bottom<=document.querySelector('nav').getBoundingClientRect().top+1;
            if (activeCall || connecting || voiceBusy || digits || D.open || !TataMobile.navigate('sms'))return 'interrupted';
            const inbox=document.querySelector('.msg-inbox'), write=inbox?.querySelector('.msg-write');
            if(!ok)return 'card';
            if(window.tataContactPicker!==true)return 'picker';
            if(!window.Texting || page!==1 || !inbox || inbox.clientHeight<=200)return 'inbox';
            if(!write || write.getBoundingClientRect().width<44)return 'compose';
            if(!document.querySelector('#msg-search') || document.querySelector('#msg-search').clientWidth<=100)return 'search';
            return inbox.querySelectorAll('.msg-filter button').length===4 && !document.querySelector('.msg-thread') ? 'ready' : 'filters';
            })()
            """
            Task { @MainActor [weak view] in
                for _ in 0..<30 {
                    if UIApplication.shared.applicationState == .active && view?.window != nil {break}
                    try? await Task.sleep(for:.milliseconds(150))
                }
                guard let view, UIApplication.shared.applicationState == .active,view.window != nil,
                      view.url?.host==PhoneSite.host, !NativeLine.shared.callInProgress else{return}
                let state:String
                do {state=try await view.evaluateJavaScript(script) as? String ?? "result"}
                catch {
                    #if targetEnvironment(simulator)
                    print("Layout verification failed",error)
                    #endif
                    state="script-"+String((error as NSError).code)
                }
                let receipt=URL.cachesDirectory.appending(path:"tata-layout-9.txt")
                try? state.write(to:receipt,atomically:true,encoding:.utf8)
            }
        }
#endif
        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void){
            let main=navigationAction.targetFrame?.isMainFrame ?? true
            let allowed=PhoneSite.allows(navigationAction.request.url,main:main)
            if main && allowed {parent.identity=navigationAction.request.url?.host==PhoneSite.identity}
            if main && !allowed { parent.error="已阻止转到未授权的网站。请从专用入口重新打开。" }
            decisionHandler(allowed ? .allow:.cancel)
        }
        func webView(_ view:WKWebView,didStartProvisionalNavigation nav:WKNavigation!){cancelSelection();parent.loading=true}
        func webView(_ view:WKWebView,didFinish nav:WKNavigation!){
            parent.loading=false
            if view.url?.host==PhoneSite.host {NativeLine.shared.loaded(view)}
        }
        func userContentController(_ controller:WKUserContentController,didReceive message:WKScriptMessage){
            let origin=message.frameInfo.securityOrigin
            guard message.name=="tataLine",message.frameInfo.isMainFrame,
                  origin.protocol=="https", origin.host==PhoneSite.host, origin.port==0 || origin.port==443,
                  let view=message.webView, PhoneSite.allows(view.url,main:true),view.url?.host==PhoneSite.host,
                  view.url?.path=="/phone" || view.url?.path=="/phone/",
                  let data=message.body as? [String:String] else{return}
            let line=NativeLine.shared
            switch data["kind"] {
            case "selectNumber":presentSelection(view,data["ticket"])
            case "settings": if UIApplication.shared.applicationState == .active {line.settings=true}
            case "ringing":
                cancelSelection()
                if let id=data["id"],line.callKitReady,UIApplication.shared.applicationState == .active {
                    SystemCalls.shared.foreground(id)
                }
            case "revoked":cancelSelection();line.signedOut()
            case "ready":
                line.openDestination()
                line.callChanged()
#if DEBUG
                verifyLayout(view)
#endif
            default:break
            }
        }
        func webView(_ view:WKWebView,didFail nav:WKNavigation!,withError error:Error){lost(error)}
        func webView(_ view:WKWebView,didFailProvisionalNavigation nav:WKNavigation!,withError error:Error){lost(error)}
        func webViewWebContentProcessDidTerminate(_ view:WKWebView){
            parent.error="连接已中断。请先核对通话和短信记录，避免重复发送。"
        }
        func lost(_ error: Error){
            guard (error as NSError).code != NSURLErrorCancelled else {return}
            parent.loading=false
            parent.error="请确认手机数据网络和家里的树莓派在线。"
        }
        func webView(_ view:WKWebView,requestMediaCapturePermissionFor origin:WKSecurityOrigin,
                     initiatedByFrame frame:WKFrameInfo,type:WKMediaCaptureType,
                     decisionHandler:@escaping (WKPermissionDecision)->Void){
            let ok=frame.isMainFrame && origin.protocol=="https" && origin.host==PhoneSite.host &&
                (origin.port==0 || origin.port==443) && type == .microphone &&
                PhoneSite.allows(view.url,main:true) && view.url?.host==PhoneSite.host
            decisionHandler(ok ? .prompt:.deny)
        }
        func prompt(_ view:WKWebView,_ frame:WKFrameInfo,_ text:String,confirm:Bool,
                    completion:@escaping(Bool)->Void){
            guard frame.isMainFrame, frame.securityOrigin.host==PhoneSite.host,
                frame.securityOrigin.protocol=="https", let root=view.window?.rootViewController,
                root.presentedViewController==nil, UIApplication.shared.applicationState == .active else{
                completion(false);return
            }
            let alert=UIAlertController(title:"TATA SIM",message:text,preferredStyle:.alert)
            if confirm {alert.addAction(UIAlertAction(title:"取消",style:.cancel){_ in completion(false)})}
            alert.addAction(UIAlertAction(title:confirm ? "确认":"好",style:.default){_ in completion(true)})
            root.present(alert,animated:true)
        }
        func webView(_ view:WKWebView,runJavaScriptConfirmPanelWithMessage text:String,initiatedByFrame frame:WKFrameInfo,
                     completionHandler:@escaping(Bool)->Void){prompt(view,frame,text,confirm:true,completion:completionHandler)}
        func webView(_ view:WKWebView,runJavaScriptAlertPanelWithMessage text:String,initiatedByFrame frame:WKFrameInfo,
                     completionHandler:@escaping()->Void){prompt(view,frame,text,confirm:false){_ in completionHandler()}}
    }
}
