import SwiftUI
import LocalAuthentication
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

final class PrivateSession: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session:URLSession,didReceive challenge:URLAuthenticationChallenge,completionHandler:@escaping (URLSession.AuthChallengeDisposition,URLCredential?)->Void) {
        if challenge.protectionSpace.host != PrivateGateway.host { completionHandler(.performDefaultHandling,nil);return }
        if let credential = PrivateGateway.credential(challenge) {completionHandler(.useCredential,credential)}
        else {completionHandler(.cancelAuthenticationChallenge,nil)}
    }
    func urlSession(_ session:URLSession,task:URLSessionTask,willPerformHTTPRedirection response:HTTPURLResponse,newRequest request:URLRequest,completionHandler:@escaping(URLRequest?)->Void) {completionHandler(nil)}
}

import UserNotifications

struct SMS: Codable, Identifiable {
    let id, peer, content, direction, status, at: String
    let read: Bool
    let created: Double
    let code: String?
    let incomplete: Bool?
    var time: String { local(at) }
    var label: String {
        ["received":"已接收","queued":"排队中","sending":"发送中","submitted":"已提交 · 未确认送达","unknown":"状态未知，请先核实","failed":"发送失败"][status] ?? status
    }
}
func local(_ iso: String) -> String {
    ISO8601DateFormatter().date(from:iso)?.formatted(date:.abbreviated,time:.shortened) ?? iso
}
struct Person: Codable, Identifiable { let id, name, peer: String; let blocked: Bool }
struct ReplyDraft {
    let text:String
    let key=UUID().uuidString
}
struct SMSMeasure {
    private static let basic=Set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà".unicodeScalars)
    private static let extended=Set("\u{c}^{}\\[~]|€".unicodeScalars)
    let parts:Int
    let count:Int
    let gsm:Bool
    init(_ text:String) {
        let scalars=text.unicodeScalars
        let isGSM=scalars.allSatisfy { Self.basic.contains($0) || Self.extended.contains($0) }
        let limit=isGSM ? 160:70, chunk=isGSM ? 153:67
        var used=0,segments=1,total=0
        for c in scalars {
            let units=isGSM ? (Self.extended.contains(c) ? 2:1) : (c.value>65535 ? 2:1)
            if used+units>chunk {segments+=1;used=0}
            used+=units
            total+=units
        }
        gsm=isGSM
        count=scalars.count
        parts=total==0 ? 0:(total<=limit ? 1:segments)
    }
    var label:String {parts>10 ? "超过 10 段，请缩短内容":"\(count) 字 · \(parts) 段"+(parts>1 ? " · 将分段计费":"")}
    static func clean(_ input:String) -> String {
        input.replacingOccurrences(of:"[\\s()（）.\u{200e}\u{200f}\u{2010}\u{2011}-]",with:"",options:.regularExpression)
    }
    static func valid(_ input:String)->Bool {
        clean(input).range(of:"^[+]?[0-9]{3,15}$",options:.regularExpression) != nil
    }
}
struct Policy: Codable { let enabled: Bool; let version: Int; let expires_at: String? }
struct Device: Codable {
    let model, mode, version, at: String
    let signal: Int?
    let disk: Double
    let online, push: Bool
    let backup: String?
}
struct Call: Codable, Identifiable {
    let id, peer, status, at: String
    let direction:String?
    let duration:Double?
}
struct Event: Decodable { let seq: Int }
struct Credential: Codable { let token: String }
struct MessagePreferences:Codable {let pins,arch:[String];let version:Int}
struct Snapshot: Codable {
    var messages: [SMS] = []
    var threads:MessagePreferences?
    var people: [Person] = []
    var history: [Call] = []
    var policy: Policy?
    var device: Device?
    var cursor = 0
}
enum Vault {
    static let query: [String:Any] = [kSecClass as String:kSecClassGenericPassword,kSecAttrService as String:"TATASIM",kSecAttrAccount as String:"gateway"]
    static func read() -> String {
        var q = query
        q[kSecReturnData as String] = true
        var value: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary,&value) == errSecSuccess, let data = value as? Data else { return "" }
        return String(decoding:data,as:UTF8.self)
    }
    static func write(_ value: String) throws {
        SecItemDelete(query as CFDictionary)
        if value.isEmpty { return }
        var q = query
        q[kSecValueData as String] = Data(value.utf8)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(q as CFDictionary,nil) == errSecSuccess else { throw GatewayError("无法保存至钥匙串") }
    }
}
struct GatewayError: LocalizedError {
    var errorDescription: String?
    init(_ text: String) { errorDescription = text }
}
@MainActor final class Gateway: ObservableObject {
    @Published var data = Snapshot()
    @Published var paired = false
    @Published var unlocked = false
    @Published var connected = false
    @Published var notice = ""
    @Published var busy = false
    @Published var draft = ""
    @Published private(set) var replies:[String:ReplyDraft]=[:]
    @Published var recipient = ""
    @Published var compose = false
    @Published var key = UUID().uuidString
    private let session = URLSession(configuration:.ephemeral,delegate:PrivateSession(),delegateQueue:nil)
    private var token = ""
    private var endpoint = UserDefaults.standard.string(forKey:"host") ?? ""
    private var syncing = false
    private var pendingPush: String?
    private let dir = URL.applicationSupportDirectory
    private var cache: URL { dir.appending(path:"cache.json") }
    private var saved: URL { dir.appending(path:"draft.json") }
    init() {
        try? FileManager.default.createDirectory(at:dir,withIntermediateDirectories:true)
        token = Vault.read()
        paired = !token.isEmpty && !endpoint.isEmpty
        if paired {
            if let d = try? Data(contentsOf:cache), let snap = try? JSONDecoder().decode(Snapshot.self,from:d) { data = snap }
            if let d = try? Data(contentsOf:saved), let a = try? JSONDecoder().decode([String].self,from:d), a.count == 3 {
                recipient = a[0]; draft = a[1]; key = a[2]
            }
        }
    }
    func authorize(_ why: String) async -> Bool {
        do { return try await LAContext().evaluatePolicy(.deviceOwnerAuthentication,localizedReason:why) }
        catch { notice = error.localizedDescription; return false }
    }
    func unlock() async {
        unlocked = await authorize("查看私人通信")
        if unlocked && UserDefaults.standard.bool(forKey:"push") { UIApplication.shared.registerForRemoteNotifications() }
    }
    func persist() {
        try? JSONEncoder().encode([recipient,draft,key]).write(to:saved,options:[.atomic,.completeFileProtection])
    }
    func request(_ path: String,_ method: String = "GET",_ json: [String:Any]? = nil,_ id: String? = nil) async throws -> Data {
        guard let url = URL(string:endpoint+"/api/v1/"+path), url.scheme == "https" else { throw GatewayError("请使用私网 HTTPS 地址") }
        var r = URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:12)
        r.httpMethod = method
        r.setValue("application/json",forHTTPHeaderField:"Content-Type")
        if path != "auth/pair" { r.setValue("Bearer "+token,forHTTPHeaderField:"Authorization") }
        r.setValue(id ?? UUID().uuidString,forHTTPHeaderField:"Idempotency-Key")
        if let json { r.httpBody = try JSONSerialization.data(withJSONObject:json) }
        let (d,response) = try await session.data(for:r)
        guard let http = response as? HTTPURLResponse, (200...299).contains(http.statusCode) else {
            let code = (try? JSONSerialization.jsonObject(with:d) as? [String:Any])?["code"] as? String ?? "连接失败"
            if code == "UNAUTHORIZED" { clear() }
            throw GatewayError(["PAIR_FAILED":"配对码无效或已过期","VOICE_UNVERIFIED":"语音尚未验证","SMS_LIMIT":"超过发送限制","STALE_POLICY":"通话设置已更新，请刷新","INVALID_NUMBER":"号码格式错误","UNAUTHORIZED":"设备授权已撤销","MODEM_OFFLINE":"模块离线"][code] ?? code)
        }
        return d
    }
    func fetch<T:Decodable>(_ path: String) async throws -> T {
        let bytes = try await request(path)
        return try JSONDecoder().decode(T.self,from:bytes)
    }
    func pair(_ host: String,_ code: String) async {
        guard !busy else { return }
        busy = true; defer { busy = false }
        guard let u = URL(string:host),u.scheme == "https",u.host != nil,u.user == nil,u.password == nil,u.query == nil,u.fragment == nil,u.path.isEmpty || u.path == "/" else { notice = "请输入 HTTPS 网关根地址"; return }
        endpoint = host.hasSuffix("/") ? String(host.dropLast()) : host
        do {
            let bytes = try await request("auth/pair","POST",["code":code])
            token = try JSONDecoder().decode(Credential.self,from:bytes).token
            try Vault.write(token)
            UserDefaults.standard.set(endpoint,forKey:"host")
            paired = true
            await unlock()
        } catch { notice = error.localizedDescription }
    }
    func clear() {
        token = ""; try? Vault.write("")
        replies.removeAll()
        paired = false; connected = false; unlocked = false
        data = Snapshot(); recipient = ""; draft = ""; key = UUID().uuidString
        for url in [cache,saved] { try? FileManager.default.removeItem(at:url) }
        UserDefaults.standard.removeObject(forKey:"host")
        UserDefaults.standard.removeObject(forKey:"push")
    }
    func sync(_ force: Bool = false) async {
        guard paired,unlocked,!syncing else { return }
        syncing = true; defer { syncing = false }
        let original = token
        do {
            let events: [Event] = try await fetch("sync?after=\(data.cursor)")
            let device: Device = try await fetch("device/status")
            var next = data
            next.device = device
            if force || !connected || !events.isEmpty {
                next.messages = try await fetch("sms/messages?limit=500")
                next.threads = try await fetch("sms/preferences")
                next.people = try await fetch("contacts")
                next.history = try await fetch("calls/history")
                next.policy = try await fetch("calls/policy")
                next.cursor = events.last?.seq ?? next.cursor
                guard original == token else { return }
                try JSONEncoder().encode(next).write(to:cache,options:[.atomic,.completeFileProtection])
            }
            guard original == token,unlocked else { return }
            data = next; connected = true
            if let t = pendingPush {
                _ = try await request("push/register","POST",["token":t])
                pendingPush = nil
            }
        } catch { connected = false }
    }
    func register(_ t: String) { pendingPush = t }
    func act(_ path: String,_ method: String = "POST",_ json: [String:Any]? = nil,_ id: String? = nil) async -> Bool {
        guard !busy else { return false }
        busy = true; defer { busy = false }
        do {
            _ = try await request(path,method,json,id)
            await sync(true)
            return true
        } catch { notice = error.localizedDescription; connected = false; return false }
    }
    func setReply(_ text:String,to peer:String) {
        if text.isEmpty {replies.removeValue(forKey:peer)}
        else if replies[peer]?.text != text {replies[peer]=ReplyDraft(text:text)}
    }
    func canSend(_ text:String,to peer:String)->Bool {
        guard paired,unlocked,connected,!busy,data.device?.online==true,SMSMeasure.valid(peer),
              !text.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty else{return false}
        return SMSMeasure(text).parts<=10
    }
    func reply(to peer:String,key:String) async {
        guard let draft=replies[peer],draft.key==key,canSend(draft.text,to:peer) else{return}
        if await act("sms/send","POST",["recipient":SMSMeasure.clean(peer),"content":draft.text],key),
           replies[peer]?.key==key {replies.removeValue(forKey:peer)}
    }
    func send(confirmed:String) async {
        guard key==confirmed,canSend(draft,to:recipient) else{return}
        persist()
        if await act("sms/send","POST",["recipient":SMSMeasure.clean(recipient),"content":draft],confirmed),key==confirmed {
            draft = ""; recipient = ""; key = UUID().uuidString; persist(); compose = false
        }
    }
    func name(_ peer: String) -> String { data.people.first{$0.peer == peer}?.name ?? peer }
    var state: String {
        guard connected,let policy = data.policy else { return "状态待确认" }
        if !policy.enabled { return "已关闭" }
        return policy.expires_at.map{"开启至 "+local($0)} ?? "已开启"
    }
}
