import AVFoundation
import Foundation

/// Audio is armed only by the user's CallKit answer and its didActivate callback.
@MainActor final class PhoneAudio {
    struct Hello:Decodable {let id,encoding:String;let rate,samples:Int}
    private let engine=AVAudioEngine()
    private let player=AVAudioPlayerNode()
    private let format=AVAudioFormat(standardFormatWithSampleRate:8000,channels:1)!
    private var socket:URLSessionWebSocketTask?
    private var reader:Task<Void,Never>?
    private var sender:Task<Void,Never>?
    private var sendBuffer=[Data]()
    private var enqueued=0
    private var tap=false
    private var voiceProcessingAttempted=false
    private var stopped=false
    private var running=false
    private var rx=0, tx=0
    private var stream:String?
    private var configurationObserver:NSObjectProtocol?
    private var reconfiguring=false
    private(set) var latest=ProcessInfo.processInfo.systemUptime
    private(set) var latestSend=ProcessInfo.processInfo.systemUptime
    var muted=false
    var failure:(()->Void)?
    var confirmedStream:String? {rx>=4 && tx>=4 && running ? stream:nil}

    func prepare() throws {
        let ws=try PhoneTransport.socket()
        socket=ws
        ws.resume()
        reader=Task { [weak self] in
            do {
                while !Task.isCancelled {
                    let message=try await ws.receive()
                    guard let self,!self.stopped else{return}
                    switch message {
                    case .string(let text):
                        let header=try JSONDecoder().decode(Hello.self,from:Data(text.utf8))
                        guard self.stream==nil,header.rate==8000,header.samples==160,header.encoding=="pcm_s16le",
                              header.id.range(of:"^[a-f0-9]{32}$",options:.regularExpression) != nil
                        else {throw LineFailure("网关音频格式不匹配")}
                        self.stream=header.id
                    case .data(let packet):
                        guard self.stream != nil,packet.count==320 else {throw LineFailure("音频包格式错误")}
                        self.rx+=1
                        self.latest=ProcessInfo.processInfo.systemUptime
                        self.play(packet)
                    @unknown default:throw LineFailure("未知音频类型")
                    }
                }
            } catch {if !Task.isCancelled {self?.failure?()}}
        }
    }

    func activate() throws {
        guard !stopped,!running else{return}
        let input=engine.inputNode
        // Enable device echo cancellation on speaker and earpiece routes.
        // Some Bluetooth routes provide their own voice processing.
        if !voiceProcessingAttempted {
            voiceProcessingAttempted=true
            try? input.setVoiceProcessingEnabled(true)
        }
        let hw=input.outputFormat(forBus:0)
        guard hw.channelCount>0, hw.sampleRate>=8000,hw.commonFormat == .pcmFormatFloat32,
              !hw.isInterleaved || hw.channelCount==1 else {
            throw LineFailure("系统麦克风不可用")
        }
        if player.engine==nil {engine.attach(player)}
        engine.connect(player,to:engine.mainMixerNode,format:format)
        let converter=TelephonePCM(rate:hw.sampleRate)
        input.installTap(onBus:0,bufferSize:AVAudioFrameCount(hw.sampleRate*0.02),format:hw) {
            [weak self] buffer,_ in
            guard let samples=buffer.floatChannelData?[0] else{return}
            converter.append(UnsafeBufferPointer(start:samples,count:Int(buffer.frameLength))) { data in
                DispatchQueue.main.async { [weak self] in self?.capture(data) }
            }
        }
        tap=true
        engine.prepare()
        try engine.start()
        running=true
        latestSend=ProcessInfo.processInfo.systemUptime
        if configurationObserver==nil {
            configurationObserver=NotificationCenter.default.addObserver(
                forName:.AVAudioEngineConfigurationChange,object:engine,queue:.main
            ) { [weak self] _ in Task { @MainActor in self?.routeChanged() } }
        }
    }

    private func routeChanged(){
        guard running,!stopped,!reconfiguring,!engine.isRunning else{return}
        reconfiguring=true
        pause()
        Task {
            try? await Task.sleep(for:.milliseconds(150))
            guard !stopped,reconfiguring else{return}
            defer {reconfiguring=false}
            do {try activate()} catch {failure?()}
        }
    }

    private func capture(_ packet:Data){
        guard running,!stopped,stream != nil,let ws=socket else{return}
        if sendBuffer.count>=8 {sendBuffer.removeFirst()}
        sendBuffer.append(muted ? Data(count:320):packet)
        guard sender==nil else{return}
        sender=Task { [weak self] in
            guard let self else{return}
            defer {self.sender=nil}
            do {
                while !self.sendBuffer.isEmpty && !Task.isCancelled {
                    let data=self.sendBuffer.removeFirst()
                    try await ws.send(.data(self.muted ? Data(count:320):data))
                    self.tx+=1
                    self.latestSend=ProcessInfo.processInfo.systemUptime
                }
            } catch {if !Task.isCancelled {self.failure?()}}
        }
    }

    private func play(_ packet:Data){
        guard running,!stopped,engine.isRunning,enqueued<10,
              let buffer=AVAudioPCMBuffer(pcmFormat:format,frameCapacity:160),
              let p=buffer.floatChannelData?[0],TelephonePCM.decode(packet,into:p) else{return}
        buffer.frameLength=160
        enqueued+=1
        player.scheduleBuffer(buffer,completionCallbackType:.dataPlayedBack) { [weak self] _ in
            Task { @MainActor in
                guard let self else{return}
                self.enqueued=max(0,self.enqueued-1)
            }
        }
        if !player.isPlaying && enqueued>=3 {player.play()}
    }

    func pause(){
        running=false
        if tap {engine.inputNode.removeTap(onBus:0);tap=false}
        if player.engine != nil {player.stop()}
        engine.stop()
        sendBuffer.removeAll()
        enqueued=0
    }

    func stop(){
        guard !stopped else{return}
        stopped=true
        failure=nil
        if let observer=configurationObserver {NotificationCenter.default.removeObserver(observer)}
        configurationObserver=nil
        reader?.cancel();sender?.cancel()
        socket?.cancel(with:.normalClosure,reason:nil)
        pause()
    }
}
