import Foundation
import Vision
import AppKit

guard CommandLine.arguments.count > 1 else { exit(1) }
let url = URL(fileURLWithPath: CommandLine.arguments[1])
guard let img = NSImage(contentsOf: url),
      let cgImg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { exit(2) }

let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages = ["zh-Hans", "zh-Hant", "en-US"]
req.usesLanguageCorrection = true

let handler = VNImageRequestHandler(cgImage: cgImg, options: [:])
try handler.perform([req])
let items = (req.results ?? []).compactMap { obs -> (CGFloat, CGFloat, String)? in
    guard let top = obs.topCandidates(1).first else { return nil }
    return (1.0 - obs.boundingBox.midY, obs.boundingBox.minX, top.string)
}
let sorted = items.sorted { abs($0.0 - $1.0) < 0.018 ? $0.1 < $1.1 : $0.0 < $1.0 }
var lines: [String] = []
var curY: CGFloat = -1
var curLine: [String] = []
for it in sorted {
    if curY < 0 || abs(it.0 - curY) < 0.018 {
        curLine.append(it.2)
        if curY < 0 { curY = it.0 }
    } else {
        lines.append(curLine.joined(separator: "  "))
        curLine = [it.2]
        curY = it.0
    }
}
if !curLine.isEmpty { lines.append(curLine.joined(separator: "  ")) }
print(lines.joined(separator: "\n"))
