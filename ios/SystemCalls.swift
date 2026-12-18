import CallKit
import AVFoundation
import UIKit

extension Notification.Name {
    static let lineChanged=Notification.Name("tataLineChanged")
}

@MainActor final class SystemCalls:NSObject,@preconcurrency CXProviderDelegate {
    static let shared=SystemCalls()
    private let provider:CXProvider
    private var current:UUID?
    private var reportedCaller:RingState.Caller?
    private static var callerIDEnabled:Bool {
        UserDefaults.standard.object(forKey:"showCallerID") as? Bool ?? true
    }
    private(set) var currentID:String?
    private var audio:PhoneAudio?
    private var observing:Task<Void,Never>?
    private var answering:Task<Void,Never>?
    private var didSendAnswer=false
    private var connected=false
    private var activated=false
    private var background:UIBackgroundTaskIdentifier = .invalid
    private var lastEnd:String?
    var inProgress:Bool {current != nil}

    override init(){
        let config=CXProviderConfiguration()
        config.supportedHandleTypes=[.generic,.phoneNumber]
        config.supportsVideo=false
        config.maximumCallsPerCallGroup=1
        config.maximumCallGroups=1
        config.includesCallsInRecents=false
        provider=CXProvider(configuration:config)
        super.init()
        provider.setDelegate(self,queue:DispatchQueue.main)
    }
    private func data(_ payload:[AnyHashable:Any])->String? {
        guard payload["kind"] as? String=="incoming",let id=payload["call_id"] as? String,
              id.range(of:"^[a-f0-9]{32}$",options:.regularExpression) != nil else{return nil}
        return id
    }

    // iOS 26.4 permits foreground and stale pushes to be checked before presentation.
    func optionalIncoming(_ payload:[AnyHashable:Any],completion:@escaping()->Void){
        guard let id=data(payload), currentID != id else {completion();return}
        foreground(id,completion:completion)
    }
    func foreground(_ id:String, completion:@escaping()->Void={}) {
        guard current==nil,id != lastEnd,NativeLine.shared.calls, IncomingKey.read() != nil,
              id.range(of:"^[a-f0-9]{32}$",options:.regularExpression) != nil else {completion();return}
        Task {
            guard let call=try? await PhoneTransport.active(callerFor:Self.callerIDEnabled ? id:nil),
                  call.id==id,call.status=="ringing",current==nil,id != lastEnd else {completion();return}
            receive(["kind":"incoming","call_id":id],verified:call,completion:completion)
        }
    }

    static func callUpdate(_ caller:RingState.Caller?)->CXCallUpdate {
        let update=CXCallUpdate()
        if let caller {
            update.remoteHandle=CXHandle(type:.phoneNumber,value:caller.number)
            update.localizedCallerName=caller.displayName
        } else {
            update.remoteHandle=CXHandle(type:.generic,value:"中国联通")
            update.localizedCallerName="中国联通来电"
        }
        update.hasVideo=false
        update.supportsDTMF=true
        update.supportsHolding=false
        update.supportsGrouping=false
        update.supportsUngrouping=false
        return update
    }

    // For required PushKit callbacks the CallKit report must be made synchronously,
    // before network requests, user verification, or completion of the callback.
    func receive(_ payload:[AnyHashable:Any],verified:RingState?=nil,completion:@escaping()->Void){
        let id=data(payload)
        let uuid=id.flatMap { value -> UUID? in
            let bytes=Array(value)
            let text=[0..<8,8..<12,12..<16,16..<20,20..<32].map {String(bytes[$0])}.joined(separator:"-")
            return UUID(uuidString:text)
        } ?? UUID()
        let duplicate=current==uuid
        let allowed=current==nil && id != nil && id != lastEnd && NativeLine.shared.calls
        let caller=allowed && Self.callerIDEnabled ? id.flatMap{verified?.identity(for:$0)} : nil
        let update=Self.callUpdate(caller)
        if allowed {current=uuid;currentID=id;reportedCaller=caller}
        provider.reportNewIncomingCall(with:uuid,update:update) { [weak self] error in
            Task { @MainActor in
                defer { completion() }
                guard let self,!duplicate else{return}
                guard allowed,let id,self.current==uuid else {
                    if error==nil {self.provider.reportCall(with:uuid,endedAt:Date(),reason:.remoteEnded)}
                    return
                }
                guard error==nil, IncomingKey.read() != nil else {
                    self.finish(.failed,report:error==nil)
                    return
                }
                self.protect()
                self.observe(id)
                NotificationCenter.default.post(name:.lineChanged,object:nil)
            }
        }
    }

    private func protect(){
        guard background == .invalid else{return}
        background=UIApplication.shared.beginBackgroundTask(withName:"确认家庭网关的来电状态") { [weak self] in
            Task { @MainActor in self?.release() }
        }
    }
    private func release(){
        if background != .invalid {
            let task=background
            background = .invalid
            UIApplication.shared.endBackgroundTask(task)
        }
    }
    private func observe(_ id:String) {
        observing?.cancel()
        observing=Task { [weak self] in
            var lastSuccess=ProcessInfo.processInfo.systemUptime
            let start=lastSuccess
            while !Task.isCancelled {
                guard let self,self.currentID==id else{return}
                do {
                    let requesting=Self.callerIDEnabled && self.reportedCaller==nil
                    let snapshot=try await PhoneTransport.active(callerFor:requesting ? id:nil)
                    guard !Task.isCancelled,self.currentID==id else{return}
                    guard let snapshot,snapshot.id==id else {
                        self.finish(.remoteEnded)
                        return
                    }
                    lastSuccess=ProcessInfo.processInfo.systemUptime
                    // Only enrich this UUID, including when CLCC provides the number late.
                    if requesting, Self.callerIDEnabled, let uuid=self.current,
                       let caller=snapshot.identity(for:id),caller != self.reportedCaller {
                        self.reportedCaller=caller
                        self.provider.reportCall(with:uuid,updated:Self.callUpdate(caller))
                    }
                    if snapshot.status=="connected" {
                        if !self.didSendAnswer {self.finish(.answeredElsewhere);return}
                        self.connected=true
                        self.release()
                    } else if snapshot.status=="ringing" && lastSuccess-start>85 {
                        self.finish(.unanswered);return
                    }
                } catch {
                    guard !Task.isCancelled,self.currentID==id else{return}
                    let age=ProcessInfo.processInfo.systemUptime-lastSuccess
                    if (error as? LineFailure)?.code==401 || age>8 {
                        self.finish(.failed)
                        return
                    }
                }
                if self.connected,let audio=self.audio,
                   ProcessInfo.processInfo.systemUptime-min(audio.latest,audio.latestSend)>5 {
                    self.audioFailed(id)
                    return
                }
                try? await Task.sleep(for:.milliseconds(self.connected ? 900:500))
            }
        }
    }

    func provider(_ provider:CXProvider,perform action:CXAnswerCallAction){
        guard current==action.callUUID,let id=currentID,audio==nil,
              AVAudioApplication.shared.recordPermission == .granted else {
            action.fail()
            if current==action.callUUID {finish(.failed)}
            return
        }
        do {
            let session=AVAudioSession.sharedInstance()
            try session.setCategory(.playAndRecord,mode:.voiceChat,options:[.allowBluetoothHFP])
            try? session.setPreferredIOBufferDuration(0.02)
            let audio=PhoneAudio()
            audio.failure={ [weak self] in self?.audioFailed(id) }
            self.audio=audio
            try audio.prepare()
            // CallKit owns setActive. The gateway won't answer until actual mic
            // packets have gone out and its PCM readiness check has succeeded.
            if activated {try audio.activate()}
            action.fulfill()
            answering=Task { [weak self] in
                guard let self else{return}
                let deadline=ProcessInfo.processInfo.systemUptime+9
                while !Task.isCancelled && self.currentID==id && ProcessInfo.processInfo.systemUptime<deadline {
                    if let stream=audio.confirmedStream {
                        do {
                            if try await PhoneTransport.ready(stream) {
                                guard !Task.isCancelled,self.currentID==id else{return}
                                self.didSendAnswer=true
                                _=try await PhoneTransport.callRequest(id+"/answer",body:["confirmed":true,"session":stream])
                                return
                            }
                        } catch {
                            if self.currentID==id && !Task.isCancelled {self.audioFailed(id)}
                            return
                        }
                    }
                    try? await Task.sleep(for:.milliseconds(110))
                }
                if self.currentID==id && !Task.isCancelled {self.audioFailed(id)}
            }
        } catch {
            action.fail()
            finish(.failed)
        }
    }

    func provider(_ provider:CXProvider,didActivate audioSession:AVAudioSession){
        activated=true
        guard let id=currentID,let audio else{return}
        do {try audio.activate()} catch {audioFailed(id)}
    }
    func provider(_ provider:CXProvider,didDeactivate audioSession:AVAudioSession){
        activated=false
        audio?.pause()
    }
    func provider(_ provider:CXProvider,perform action:CXEndCallAction){
        guard current==action.callUUID,let id=currentID else {action.fail();return}
        let answered=didSendAnswer
        finish(.remoteEnded,report:false)
        // End locally at once. Never send a line-wide hangup after another device answers.
        endOnGateway(id,answered:answered)
        action.fulfill()
    }
    private func endOnGateway(_ id:String,answered:Bool){
        let task=UIApplication.shared.beginBackgroundTask(withName:"结束本次来电")
        Task {
            defer { if task != .invalid {UIApplication.shared.endBackgroundTask(task)} }
            let op=answered ? "hangup":"reject"
            do {
                _=try await PhoneTransport.callRequest(id+"/"+op,body:[:])
            } catch {
                guard let latest=try? await PhoneTransport.active(),latest.id==id else{return}
                let retry=latest.status=="ringing" ? "reject":"hangup"
                if answered || retry=="reject" {
                    _=try? await PhoneTransport.callRequest(id+"/"+retry,body:[:])
                }
            }
        }
    }
    func provider(_ provider:CXProvider,perform action:CXSetMutedCallAction){
        guard current==action.callUUID,let audio else{action.fail();return}
        audio.muted=action.isMuted
        action.fulfill()
    }
    func provider(_ provider:CXProvider,perform action:CXPlayDTMFCallAction){
        guard current==action.callUUID,let id=currentID,connected,
              action.digits.range(of:"^[0-9*#]{1,8}$",options:.regularExpression) != nil else{action.fail();return}
        Task {
            do {
                for digit in action.digits {
                    guard currentID==id else {action.fail();return}
                    _=try await PhoneTransport.callRequest(id+"/dtmf",body:["tone":String(digit)])
                }
                action.fulfill()
            } catch {action.fail()}
        }
    }
    func providerDidReset(_ provider:CXProvider){
        if let id=currentID,didSendAnswer {endOnGateway(id,answered:true)}
        finish(.failed,report:false)
    }
    func provider(_ provider:CXProvider,timedOutPerforming action:CXAction){
        guard let call=action as? CXCallAction,call.callUUID==current else{return}
        if let id=currentID,didSendAnswer {endOnGateway(id,answered:true)}
        finish(.failed)
    }
    private func audioFailed(_ id:String){
        guard id==currentID else{return}
        if didSendAnswer {endOnGateway(id,answered:true)}
        finish(.failed)
    }
    private func finish(_ reason:CXCallEndedReason,report:Bool=true){
        guard let uuid=current else{return}
        lastEnd=currentID
        current=nil;currentID=nil;reportedCaller=nil
        observing?.cancel();observing=nil
        answering?.cancel();answering=nil
        audio?.stop();audio=nil
        activated=false;didSendAnswer=false;connected=false
        if report {provider.reportCall(with:uuid,endedAt:Date(),reason:reason)}
        release()
        NotificationCenter.default.post(name:.lineChanged,object:nil)
    }
}
