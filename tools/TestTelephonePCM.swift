// swiftc ios/TelephonePCM.swift tools/TestTelephonePCM.swift -o /tmp/TestTelephonePCM
import Foundation

@main enum TestTelephonePCM {
    static func main(){
        for rate in [8000,16000,24000,32000,44100,48000,96000] {
            let pcm=TelephonePCM(rate:Double(rate))
            let samples=(0..<rate*2).map { idx -> Float in
                Float(0.65*sin(2.0*Double.pi*600*Double(idx)/Double(rate)))
            }
            var frames=[Data]()
            var offset=0
            let blocks=[31,471,1024,833,27,441,256,293]
            while offset<samples.count {
                for n in blocks {
                    let end=min(samples.count,offset+n)
                    let block=Array(samples[offset..<end])
                    block.withUnsafeBufferPointer {p in pcm.append(p) {frames.append($0)}}
                    offset=end
                }
            }
            precondition(frames.count==100)
            var up=0,rms=0.0
            var last:Float=0
            for packet in frames {
                precondition(packet.count==320)
                var down=[Float](repeating:0,count:160)
                precondition(TelephonePCM.decode(packet,into:&down))
                for x in down {
                    if last<=0 && x>0 {up+=1}
                    last=x
                    rms+=Double(x*x)
                }
            }
            let level=sqrt(rms/16000)
            precondition(abs(up-1200)<=1)
            precondition(0.37..<0.48 ~= level)
            print("\(rate) Hz -> \(frames.count) frames, \(up/2) Hz preserved")
        }
        let pcm=TelephonePCM(rate:8000)
        var raw=[Float](repeating:0,count:160)
        raw[0] = -3;raw[1]=2;raw[2]=Float.nan
        var single=Data()
        raw.withUnsafeBufferPointer { pcm.append($0) {single=$0}}
        precondition(Array(single.prefix(6))==[1,128,255,127,0,0])
        precondition(!TelephonePCM.decode(Data(count:319),into:&raw))
        precondition(TelephonePCM.decode(Data(count:320),into:&raw) && raw.allSatisfy{$0==0})
        print("PASS: signed little-endian clipping, invalid input, silence")
    }
}
