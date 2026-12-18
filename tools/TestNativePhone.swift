// Compiled only by tools/test_ios_loop.py in a fresh disposable Simulator.
// No PushKit registration, no device microphone, no APNs, no real accounts.
#if targetEnvironment(simulator)
import SwiftUI
import WebKit
import Security
import CallKit

@main struct TATASIM:App {
    @ObservedObject private var line=NativeLine.shared
    var body:some Scene {
        WindowGroup {
            NativeProbe().sheet(isPresented:$line.settings) {AlertPreferences(line:line)}
        }
    }
}

struct NativeProbe:UIViewRepresentable {
    func makeCoordinator()->Coordinator {Coordinator()}
    func makeUIView(context:Context)->WKWebView {
        precondition(PhoneTransport.host=="localhost")
        let view=WKWebView()
        view.navigationDelegate=context.coordinator
        view.load(URLRequest(url:URL(string:PhoneTransport.origin+"/fixture")!))
        return view
    }
    func updateUIView(_ uiView:WKWebView,context:Context){}
    @MainActor class Coordinator:NSObject,WKNavigationDelegate {
        private var done=false
        private func log(_ line:String){
            let file=URL.documentsDirectory.appending(path:"qa.txt")
            let old=(try? String(contentsOf:file,encoding:.utf8)) ?? ""
            try? (old+line+"\n").write(to:file,atomically:true,encoding:.utf8)
        }
        func webView(_ view:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error){
            log("FAIL load "+String((error as NSError).code))
        }
        func webView(_ view:WKWebView,didFinish nav:WKNavigation!) {
            guard !done,view.url?.path.hasPrefix("/phone")==true else{return}
            done=true
            Task {
                do {
                    let line=NativeLine.shared
                    line.website=view
                    await line.refresh(offer:true)
                    guard line.paired,line.available else{throw LineFailure("cookie or status "+line.hint)}
                    log("PASS paired by WebKit cookie")
                    for _ in 0..<50 {
                        if (try? await view.evaluateJavaScript("typeof online==='boolean' && online")) as? Bool==true {break}
                        try await Task.sleep(for:.milliseconds(150))
                    }
                    _=try await view.evaluateJavaScript("digits='1234'; window.beforeReload=true")
                    guard !(await line.reloadInterface()) else{throw LineFailure("lost digits")}
                    _=try await view.evaluateJavaScript("digits=''; sessionStorage.setItem('draft','test')")
                    guard !(await line.reloadInterface()) else{throw LineFailure("lost draft")}
                    _=try await view.evaluateJavaScript("sessionStorage.removeItem('draft')")
                    guard await line.reloadInterface() else{throw LineFailure("reload")}
                    for _ in 0..<60 {
                        if (try? await view.evaluateJavaScript("!window.beforeReload && typeof online==='boolean' && online")) as? Bool==true {break}
                        try await Task.sleep(for:.milliseconds(100))
                    }
                    guard (try? await view.evaluateJavaScript("!window.beforeReload && online")) as? Bool==true else{throw LineFailure("refresh")}
                    log("PASS refresh and draft protection")
                    line.destination="sms"
                    line.openDestination()
                    try await Task.sleep(for:.milliseconds(420))
                    guard (try? await view.evaluateJavaScript("page===1 && !!document.querySelector('.msg-inbox .msg-write')")) as? Bool==true else{throw LineFailure("sms navigation")}
                    _=try await view.evaluateJavaScript("""
                    Texting.open('+14155550123')
                    document.querySelector('#reply-text').value='临时草稿'
                    document.querySelector('#reply-text').dispatchEvent(new Event('input',{bubbles:true}))
                    go(1)
                    """)
                    guard !(await line.reloadInterface()) else{throw LineFailure("lost reply")}
                    _=try await view.evaluateJavaScript("Texting.open('+14155550123')")
                    guard (try? await view.evaluateJavaScript("document.querySelector('#reply-text').value")) as? String=="临时草稿" else{throw LineFailure("wrong draft")}
                    _=try await view.evaluateJavaScript("""
                    document.querySelector('#reply-text').value=''
                    document.querySelector('#reply-text').dispatchEvent(new Event('input',{bubbles:true}))
                    go(1)
                    """)
                    log("PASS SMS deep link and individual drafts")
                    guard let key=IncomingKey.read(create:true),key.count==64 else{
                        var out:CFTypeRef?
                        let state=SecItemCopyMatching([kSecClass:kSecClassGenericPassword,
                                kSecAttrService:"com.example.tatasim.incoming"] as CFDictionary,&out)
                        throw LineFailure("keychain "+String(state))
                    }
                    let result=try await PhoneTransport.pairedRequest("bind",method:"POST",body:[
                        "environment":"development","bundle":"com.example.tatasim","call_key":key,
                        "alert":String(repeating:"a",count:64),"voip":String(repeating:"c",count:64)])
                    let summary=try JSONDecoder().decode(PushSummary.self,from:result)
                    guard summary.alert,summary.voip else{throw LineFailure("bind")}
                    log("PASS native registration and Keychain")
                    guard let offer=try await PhoneTransport.active(),offer.status=="ringing",offer.caller==nil else{throw LineFailure("ring")}
                    let first=SystemCalls.callUpdate(nil)
                    guard first.remoteHandle?.type == .generic, first.localizedCallerName=="中国联通来电" else{throw LineFailure("anonymous")}
                    let current=try await PhoneTransport.active(callerFor:offer.id)
                    guard let verified=current?.identity(for:offer.id),current?.identity(for:"stale")==nil else{throw LineFailure("scoped identity")}
                    let updated=SystemCalls.callUpdate(verified)
                    guard updated.remoteHandle?.type == .phoneNumber, updated.remoteHandle?.value=="+14155550123",
                          updated.localizedCallerName=="林楠 · +14155550123",updated.supportsDTMF else{throw LineFailure("CallKit update")}
                    let plain=SystemCalls.callUpdate(.init(number:"+14155550123",name:nil))
                    guard plain.localizedCallerName=="+14155550123" else{throw LineFailure("unsaved caller")}
                    log("PASS CallKit caller handle, saved contact, anonymous and stale calls")
                    let socket=try PhoneTransport.socket()
                    socket.resume()
                    defer {socket.cancel(with:.normalClosure,reason:nil)}
                    guard case .string(let hello)=try await socket.receive() else{throw LineFailure("handshake")}
                    let x=try JSONDecoder().decode(PhoneAudio.Hello.self,from:Data(hello.utf8))
                    guard x.rate==8000,x.samples==160,x.encoding=="pcm_s16le" else{throw LineFailure("format")}
                    for _ in 0..<12 {
                        try await socket.send(.data(Data(count:320)))
                        guard case .data(let chunk)=try await socket.receive(),chunk.count==320 else{throw LineFailure("pcm")}
                    }
                    guard try await PhoneTransport.ready(x.id) else{throw LineFailure("readiness")}
                    log("PASS iOS URLSession WebSocket and bidirectional PCM")
                    _=try await PhoneTransport.callRequest(offer.id+"/answer",body:["session":x.id,"confirmed":true])
                    guard try await PhoneTransport.active()?.status=="answering" else{throw LineFailure("answer")}
                    _=try await PhoneTransport.callRequest(offer.id+"/hangup",body:[:])
                    guard try await PhoneTransport.active()==nil else{throw LineFailure("end")}
                    _=try await PhoneTransport.pairedRequest("native",method:"DELETE")
                    do {
                        _=try await PhoneTransport.active()
                        throw LineFailure("missing rejection")
                    } catch let error as LineFailure where error.code==401 {}
                    log("PASS answer, hangup and key rejection")
                    IncomingKey.clear()
                    log("DONE")
                } catch {
                    let failure=error as NSError
                    log("FAIL "+failure.domain+" "+String(failure.code)+" "+error.localizedDescription)
                }
            }
        }
    }
}
#endif
