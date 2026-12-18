import Foundation

/// One direction of the SIM7600 USB voice link. Preserve fractional phase across
/// hardware callbacks (44.1 kHz is not a whole multiple of 8 kHz).
final class TelephonePCM {
    static let framesPerPacket=160
    static let bytesPerPacket=320
    private let inputRate:Double
    private var phase=0.0, sum=0.0
    private var packet=Data(capacity:bytesPerPacket)
    private var a=0.0,b=0.0,c=0.0,d=0.0
    private let coefficient:Double
    init(rate:Double) {
        inputRate=rate
        coefficient=1-exp(-2*Double.pi*3900/rate)
    }
    func append(_ samples:UnsafeBufferPointer<Float>,send:(Data)->Void) {
        for sample in samples {
            let x=sample.isFinite ? Double(sample):0
            let value:Double
            if inputRate>8000 {
                a+=coefficient*(x-a)
                b+=coefficient*(a-b)
                c+=coefficient*(b-c)
                d+=coefficient*(c-d)
                value=d
            } else {value=x}
            var left=8000.0
            while left>0 {
                let portion=min(left,inputRate-phase)
                sum+=portion*value
                phase+=portion
                left-=portion
                if phase>=inputRate {
                    let signed=Int16((min(1,max(-1,sum/inputRate))*32767).rounded())
                    let bits=UInt16(bitPattern:signed)
                    packet.append(UInt8(truncatingIfNeeded:bits))
                    packet.append(UInt8(truncatingIfNeeded:bits>>8))
                    if packet.count==Self.bytesPerPacket {
                        send(packet)
                        packet=Data(capacity:Self.bytesPerPacket)
                    }
                    phase=0;sum=0
                }
            }
        }
    }

    static func decode(_ packet:Data,into output:UnsafeMutablePointer<Float>) -> Bool {
        guard packet.count==bytesPerPacket else{return false}
        packet.withUnsafeBytes { (p:UnsafeRawBufferPointer) in
            for n in 0..<framesPerPacket {
                let signed=Int16(bitPattern:UInt16(p[n*2]) | (UInt16(p[n*2+1])<<8))
                output[n]=Float(signed)/32768
            }
        }
        return true
    }
}
