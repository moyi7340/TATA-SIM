import AppKit
import WebKit
import CryptoKit
import Security

enum PrivateGateway {
    static let host = "192.0.2.10"
    static let address = "https://192.0.2.10:8443"
    static let fingerprint = "REPLACE_CERT_SHA256"
    static func credential(_ challenge: URLAuthenticationChallenge) -> URLCredential? {
        let space = challenge.protectionSpace
        guard space.host == host, space.port == 8443,
              space.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = space.serverTrust,
              let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first else { return nil }
        let data = SecCertificateCopyData(leaf) as Data
        let hash = SHA256.hash(data:data).map{String(format:"%02x",$0)}.joined()
        guard hash == fingerprint,
              SecTrustSetAnchorCertificates(trust,[leaf] as CFArray) == errSecSuccess,
              SecTrustSetAnchorCertificatesOnly(trust,true) == errSecSuccess,
              SecTrustEvaluateWithError(trust,nil) else { return nil }
        return URLCredential(trust:trust)
    }
}


// Keep WebKit's store ephemeral. Only the three appearance choices persist here.
@MainActor final class AppearanceBridge: NSObject, WKScriptMessageHandler {
    enum Mode: String {
        case light, dark, system

        var appearance: NSAppearance? {
            switch self {
            case .light: return NSAppearance(named: .aqua)
            case .dark: return NSAppearance(named: .darkAqua)
            case .system: return nil
            }
        }
    }

    private weak var window: NSWindow?
    private let preferences: UserDefaults
    private let key = "tatasim.appearance"

    init(window: NSWindow, web: WKWebView, preferences: UserDefaults = .standard) {
        self.window = window
        self.preferences = preferences
        super.init()
        let mode = Mode(rawValue: preferences.string(forKey: key) ?? "") ?? .system
        window.appearance = mode.appearance
        let script = "if(location.origin === '\(PrivateGateway.address)'){window.tataInitialAppearance = '\(mode.rawValue)'}"
        let controller = web.configuration.userContentController
        controller.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        controller.add(self, name: "tataAppearance")
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        let frame = message.frameInfo
        let origin = frame.securityOrigin
        guard message.name == "tataAppearance", frame.isMainFrame,
              origin.protocol == "https", origin.host == PrivateGateway.host, origin.port == 8443,
              let value = message.body as? String, let mode = Mode(rawValue: value) else { return }
        preferences.set(mode.rawValue, forKey: key)
        window?.appearance = mode.appearance
    }
}

@MainActor final class Desktop:NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate {
    let window = NSWindow(contentRect:NSRect(x:0,y:0,width:1260,height:850),styleMask:[.titled,.closable,.resizable,.miniaturizable],backing:.buffered,defer:false)
    let web: WKWebView = {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.mediaTypesRequiringUserActionForPlayback = []
        return WKWebView(frame:.zero,configuration:config)
    }()
    let privateDir = URL.applicationSupportDirectory.appending(path:"TATA-SIM/Private")
    var didLoad = false
    func accountToken() -> String? {
        let q:[String:Any] = [kSecClass as String:kSecClassGenericPassword,kSecAttrAccount as String:"gateway",kSecAttrService as String:"local.tatasim.live"]
        let boot = privateDir.appending(path:"bootstrap")
        if let data = try? Data(contentsOf:boot), data.count > 32 {
            var item = q
            item[kSecValueData as String] = data
            item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            SecItemDelete(q as CFDictionary)
            if SecItemAdd(item as CFDictionary,nil) == errSecSuccess {try? FileManager.default.removeItem(at:boot)}
            return String(data:data,encoding:.utf8)
        }
        var read = q
        read[kSecReturnData as String] = true
        var result:CFTypeRef?
        if SecItemCopyMatching(read as CFDictionary,&result) == errSecSuccess,let data = result as? Data {return String(data:data,encoding:.utf8)}
        return nil
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        let main = NSMenu()
        let file = main.addItem(withTitle:"TATA SIM",action:nil,keyEquivalent:"")
        let appMenu = NSMenu()
        appMenu.addItem(withTitle:"退出 TATA SIM",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        file.submenu = appMenu
        let edit = main.addItem(withTitle:"编辑",action:nil,keyEquivalent:"")
        let menu = NSMenu(title:"编辑")
        for (name,fn,key) in [("撤销","undo:","z"),("剪切","cut:","x"),("复制","copy:","c"),("粘贴","paste:","v"),("全选","selectAll:","a")] {
            menu.addItem(withTitle:name,action:Selector(fn),keyEquivalent:key)
        }
        edit.submenu = menu
        NSApp.mainMenu = main
        window.title = "TATA SIM · gateway"
        window.minSize = NSSize(width:420,height:600)
        window.setContentSize(NSSize(width:min(1260,(NSScreen.main?.visibleFrame.width ?? 1260)-60),height:min(850,(NSScreen.main?.visibleFrame.height ?? 850)-80)))
        window.center()
        window.contentView = web
        _ = AppearanceBridge(window:window, web:web)
        web.underPageBackgroundColor = .windowBackgroundColor
        web.uiDelegate = self
        web.navigationDelegate = self
        if let token = accountToken(), token.range(of:"^[A-Za-z0-9_-]{40,64}$",options:.regularExpression) != nil {
            let js = "if(location.origin === 'https://192.0.2.10:8443'){window.tataAccess = '\(token)'}"
            web.configuration.userContentController.addUserScript(WKUserScript(source:js,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        }
        web.loadHTMLString("""
            <meta name="color-scheme" content="light dark">
            <style>
            body{background:#f5f7fa;color:#006e62;font:600 22px system-ui;padding:8%}
            @media(prefers-color-scheme:dark){body{background:#000;color:#77e7d3}}
            </style>
            <body>TATA SIM　正在连接树莓派…</body>
            """,baseURL:nil)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        connect()
    }
    func connect() {
        web.load(URLRequest(url:URL(string:PrivateGateway.address)!))
    }
    func webView(_ webView:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping(WKNavigationActionPolicy)->Void) {
        let url = action.request.url
        let allow = url?.absoluteString == "about:blank" || (url?.scheme == "https" && url?.host == PrivateGateway.host && url?.port == 8443)
        decisionHandler(allow ? .allow:.cancel)
    }
    func webView(_ webView:WKWebView,didReceive challenge:URLAuthenticationChallenge,completionHandler:@escaping(URLSession.AuthChallengeDisposition,URLCredential?)->Void){
        if let credential = PrivateGateway.credential(challenge) {completionHandler(.useCredential,credential)}
        else {completionHandler(.cancelAuthenticationChallenge,nil)}
    }
    func webView(_ webView:WKWebView,didFinish navigation:WKNavigation!) {
        guard webView.url?.host == PrivateGateway.host else {return}
        didLoad = true
        DispatchQueue.main.asyncAfter(deadline:.now()+2.5) {
            webView.evaluateJavaScript("document.title.includes('模块在线') ? (window.isSecureContext && navigator.mediaDevices?.getUserMedia && window.RTCPeerConnection && typeof connectCall === 'function' ? 'voice-ready' : 'online') : (document.getElementById('pairCode') ? 'pair' : 'offline')") { value,_ in
                let state = (value as? String) ?? "unknown"
                try? state.write(to:self.privateDir.appending(path:"launch-status"),atomically:true,encoding:.utf8)
            }
        }
    }
    func webView(_ webView:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error) {
        if (error as NSError).code == NSURLErrorCancelled {return}
        try? String((error as NSError).code).write(to:privateDir.appending(path:"launch-status"),atomically:true,encoding:.utf8)
        window.title = "TATA SIM · 正在重新连接树莓派"
        DispatchQueue.main.asyncAfter(deadline:.now()+5){ if !self.didLoad { self.connect() } }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool {true}
    func webView(_ webView:WKWebView,requestMediaCapturePermissionFor origin:WKSecurityOrigin,initiatedByFrame frame:WKFrameInfo,type:WKMediaCaptureType,decisionHandler:@escaping (WKPermissionDecision)->Void) {
        let permitted = type == .microphone && frame.isMainFrame && origin.host == PrivateGateway.host && origin.protocol == "https" && origin.port == 8443
        decisionHandler(permitted ? .prompt : .deny)
    }
    func webView(_ webView:WKWebView,runJavaScriptAlertPanelWithMessage message:String,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping ()->Void){
        let a = NSAlert();a.window.appearance = window.appearance;a.messageText = message;a.runModal();completionHandler()
    }
    func webView(_ webView:WKWebView,runJavaScriptConfirmPanelWithMessage message:String,initiatedByFrame frame:WKFrameInfo,completionHandler:@escaping (Bool)->Void){
        let a = NSAlert();a.window.appearance = window.appearance;a.messageText = message;a.addButton(withTitle:"确定");a.addButton(withTitle:"取消");completionHandler(a.runModal() == .alertFirstButtonReturn)
    }
}
MainActor.assumeIsolated {
    let app = NSApplication.shared
    let desktop = Desktop()
    app.setActivationPolicy(.regular)
    app.delegate = desktop
    withExtendedLifetime(desktop) {app.run()}
}
