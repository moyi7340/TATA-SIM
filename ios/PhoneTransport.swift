import Foundation
import Security
import WebKit

// Only a single-purpose, random incoming-call credential is usable while locked.
// The full device session stays with WebKit and is read only during enrollment.
enum IncomingKey {
    private static let lookup: [String:Any] = [
        kSecClass as String:kSecClassGenericPassword,
        kSecAttrService as String:"com.example.tatasim.incoming",
        kSecAttrAccount as String:"line"
    ]
    static func read(create: Bool = false) -> String? {
        var q = lookup
        q[kSecReturnData as String] = true
        var result: CFTypeRef?
        let state = SecItemCopyMatching(q as CFDictionary,&result)
        if state == errSecSuccess, let bytes=result as? Data, bytes.count == 32 {
            return bytes.hexString
        }
        guard create, state == errSecItemNotFound else {return nil}
        var bytes = [UInt8](repeating:0,count:32)
        guard SecRandomCopyBytes(kSecRandomDefault,bytes.count,&bytes)==errSecSuccess else {return nil}
        var item=lookup
        item[kSecAttrAccessible as String]=kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        item[kSecValueData as String]=Data(bytes)
        guard SecItemAdd(item as CFDictionary,nil)==errSecSuccess else {return nil}
        return Data(bytes).hexString
    }
    static func clear() {SecItemDelete(lookup as CFDictionary)}
}

extension Data {
    var hexString:String {map {String(format:"%02x",$0)}.joined()}
}

struct LineFailure: LocalizedError {
    var code:Int
    var detail:String
    init(_ detail:String,_ code:Int=0) {self.code=code;self.detail=detail}
    var errorDescription: String? {detail}
}

struct PushSummary: Decodable {
    let apns, alert, voip: Bool
    let environment: String
    struct Delivery: Decodable {let state:String;let time:TimeInterval}
    let results: [String:Delivery]
}

struct RingState: Decodable {
    struct Caller: Decodable, Equatable {
        let number:String
        let name:String?
        var displayName:String {
            guard let name, !name.isEmpty, name != number else{return number}
            return String(name.prefix(24))+" · "+number
        }
    }
    let id,status:String
    let audio_ready:Bool
    let caller:Caller?
    func identity(for incomingID:String)->Caller? {
        guard id==incomingID, let caller,
              caller.number.range(of:#"\A(?:\+[1-9][0-9]{2,14}|[0-9]{3,15})\z"#,options:.regularExpression) != nil,
              caller.number.contains(where:{$0 != "0"}) else{return nil}
        return caller
    }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session:URLSession,task:URLSessionTask,willPerformHTTPRedirection response:HTTPURLResponse,
                    newRequest request:URLRequest,completionHandler:@escaping(URLRequest?)->Void) {
        completionHandler(nil)
    }
}

enum PhoneTransport {
    static let host="sim.example.invalid"
    static let origin="https://"+host
    static let api=origin+"/phone/api/v1/"
    static let session:URLSession = {
        let c=URLSessionConfiguration.ephemeral
        c.httpShouldSetCookies=false
        c.httpCookieStorage=nil
        c.urlCache=nil
        c.urlCredentialStorage=nil
        c.waitsForConnectivity=false
        c.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration:c,delegate:NoRedirect(),delegateQueue:nil)
    }()
    static var environment:String {
        (Bundle.main.infoDictionary?["TataPushEnvironment"] as? String) ?? "development"
    }

    @MainActor static func pairedRequest(_ path:String, method:String="GET", body:[String:String]?=nil) async throws -> Data {
        guard ["status","bind","native","test"].contains(path) else {throw LineFailure("请求无效")}
        let cookies=await WKWebsiteDataStore.default().httpCookieStore.allCookies()
        guard let cookie=cookies.first(where:{
            $0.name=="__Host-tata" && $0.domain==host && $0.path=="/" && $0.isSecure && $0.isHTTPOnly &&
            ($0.expiresDate ?? Date.distantFuture)>Date()
        }) else {throw LineFailure("请先通过邮箱配对这台 iPhone",401)}
        var request=URLRequest(url:URL(string:api+"push/"+path)!, timeoutInterval:12)
        request.httpMethod=method
        request.setValue(cookie.name+"="+cookie.value,forHTTPHeaderField:"Cookie")
        if let body {request.httpBody=try JSONSerialization.data(withJSONObject:body)}
        return try await send(request)
    }

    private static func send(_ input:URLRequest) async throws -> Data {
        var request=input
        request.setValue(origin,forHTTPHeaderField:"Origin")
        request.setValue("application/json",forHTTPHeaderField:"Content-Type")
        let (data,response)=try await session.data(for:request)
        guard let http=response as? HTTPURLResponse, http.url?.host==host,
              http.mimeType=="application/json",data.count<32768 else {
            throw LineFailure("请检查家庭网关或重新验证邮箱")
        }
        guard (200...299).contains(http.statusCode) else {
            let code=(try? JSONDecoder().decode([String:String].self,from:data))?["code"]
            switch http.statusCode {
            case 401,403: throw LineFailure("配对已失效，请重新验证邮箱",http.statusCode)
            case 429: throw LineFailure("请等 20 秒后再试",429)
            case 409 where code=="PUSH_ENVIRONMENT": throw LineFailure("签名与网关的推送环境不匹配",409)
            case 409: throw LineFailure("来电状态已变化或设备尚未登记",409)
            default: throw LineFailure("家庭网关暂时不可用",http.statusCode)
            }
        }
        return data
    }

    static func callRequest(_ path:String, body:[String:Any]?=nil, callerFor:String?=nil) async throws -> Data {
        guard let key=IncomingKey.read(),
              path.range(of:"^(active|media/[a-f0-9]{32}|[a-f0-9]{32}/(answer|reject|hangup|dtmf))$",options:.regularExpression) != nil
        else {throw LineFailure("请重新启用来电",401)}
        var request=URLRequest(url:URL(string:api+"calls/"+path)!,timeoutInterval:4)
        request.setValue(key,forHTTPHeaderField:"X-Tata-Call-Key")
        if let callerFor {
            guard path=="active", body==nil,
                  callerFor.range(of:#"\A[a-f0-9]{32}\z"#,options:.regularExpression) != nil
            else {throw LineFailure("来电标识无效")}
            request.setValue(callerFor,forHTTPHeaderField:"X-Tata-Caller-For")
        }
        if let body {
            request.httpMethod="POST"
            request.httpBody=try JSONSerialization.data(withJSONObject:body)
        }
        return try await send(request)
    }

    static func active(callerFor id:String?=nil) async throws -> RingState? {
        let data=try await callRequest("active",callerFor:id)
        return try JSONDecoder().decode(RingState?.self,from:data)
    }

    static func ready(_ stream:String) async throws -> Bool {
        let data=try await callRequest("media/"+stream)
        return try JSONDecoder().decode([String:Bool].self,from:data)["ready"]==true
    }

    static func socket() throws -> URLSessionWebSocketTask {
        guard let key=IncomingKey.read() else {throw LineFailure("请重新启用来电",401)}
        var request=URLRequest(url:URL(string:"wss://"+host+"/phone/api/v1/calls/media/stream")!,timeoutInterval:15)
        request.setValue(origin,forHTTPHeaderField:"Origin")
        request.setValue(key,forHTTPHeaderField:"X-Tata-Call-Key")
        let socket=session.webSocketTask(with:request)
        socket.maximumMessageSize=2048
        return socket
    }
}
